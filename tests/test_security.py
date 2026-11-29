"""Basic security regression checks for James."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from access_control import is_authorized, parse_allowed_user_ids
from schedule_config import parse_briefing_hours
from state_data import normalize_state, save_state_file
from state_paths import get_state_path
from telegram_messages import TELEGRAM_MESSAGE_LIMIT, format_story_message, text_units
from model_fallback import should_try_fallback
from feed_sources import FEEDS, MAX_FEED_BYTES, is_configured_feed

ROOT = Path(__file__).resolve().parents[1]
SECRET_PATTERNS = {
    "Telegram bot token": re.compile(r"\b\d{8,}:[A-Za-z0-9_-]{30,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    "OpenAI API key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{30,}\b"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    "Private key header": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}


def unignored_repo_files() -> list[Path]:
    """Return repository files without opening paths excluded by .gitignore."""
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    paths = [item.decode("utf-8") for item in listed.split(b"\0") if item]
    allowed = []
    for relative_path in paths:
        ignored = subprocess.run(
            ["git", "check-ignore", "--no-index", "--quiet", "--", relative_path],
            cwd=ROOT,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
        if not ignored:
            allowed.append(ROOT / relative_path)
    return allowed


class SecretChecks(unittest.TestCase):
    def test_runtime_env_files_are_ignored(self) -> None:
        for filename in (".env", "gemini.env", "data/james_state.json"):
            with self.subTest(filename=filename):
                result = subprocess.run(
                    ["git", "check-ignore", "--no-index", "--quiet", "--", filename],
                    cwd=ROOT,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, f"Add {filename} to .gitignore")

                tracked = subprocess.run(
                    ["git", "ls-files", "--error-unmatch", "--", filename],
                    cwd=ROOT,
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.assertNotEqual(tracked.returncode, 0, f"Sensitive runtime file must not be tracked: {filename}")

    def test_no_provider_key_formats_in_unignored_repo_files(self) -> None:
        findings = []
        for path in unignored_repo_files():
            if path.is_symlink() or not path.is_file() or path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".pdf"}:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for line_number, line in enumerate(content.splitlines(), 1):
                for label, pattern in SECRET_PATTERNS.items():
                    if pattern.search(line):
                        findings.append(f"{path.relative_to(ROOT)}:{line_number} ({label})")
        self.assertEqual(findings, [], "Possible credentials found: " + ", ".join(findings))

    def test_github_actions_are_pinned_to_full_commit_shas(self) -> None:
        action_pattern = re.compile(r"^\s*-\s*uses:\s*[^\s@]+@([0-9a-fA-F]+)(?:\s+#.*)?\s*$")
        findings = []
        workflow_dir = ROOT / ".github" / "workflows"
        workflows = list(workflow_dir.glob("*.yml")) + list(workflow_dir.glob("*.yaml"))
        for workflow in workflows:
            for line_number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
                if "uses:" not in line:
                    continue
                match = action_pattern.match(line)
                if not match or len(match.group(1)) != 40:
                    findings.append(f"{workflow.relative_to(ROOT)}:{line_number}")
        self.assertEqual(findings, [], "GitHub Actions must be pinned to full commit SHAs: " + ", ".join(findings))


class StaticSecurityChecks(unittest.TestCase):
    def test_python_parses_and_avoids_dynamic_code_execution(self) -> None:
        findings = []
        for path in unignored_repo_files():
            if path.is_symlink() or path.suffix != ".py" or not path.is_file():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    function = node.func
                    if isinstance(function, ast.Name) and function.id in {"eval", "exec"}:
                        findings.append(f"{path.relative_to(ROOT)}:{node.lineno} uses {function.id}()")
                    if (
                        isinstance(function, ast.Attribute)
                        and function.attr in {"run", "Popen", "call", "check_call", "check_output"}
                        and any(keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True for keyword in node.keywords)
                    ):
                        findings.append(f"{path.relative_to(ROOT)}:{node.lineno} starts a shell command with shell=True")
        self.assertEqual(findings, [], "Static security findings: " + "; ".join(findings))


class StatePathChecks(unittest.TestCase):
    def test_accepts_filename_within_state_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            state_dir = root / "data"
            self.assertEqual(get_state_path(state_dir, "james_state.json"), state_dir / "james_state.json")

    def test_rejects_traversal_absolute_and_non_json_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            state_dir = Path(temporary_directory) / "data"
            for filename in ("../outside.json", str(state_dir.parent / "outside.json"), "state.txt", "..\\outside.json"):
                with self.subTest(filename=filename):
                    with self.assertRaises(ValueError):
                        get_state_path(state_dir, filename)

    def test_rejects_symlink_target_outside_state_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            state_dir = root / "data"
            state_dir.mkdir()
            outside_file = root / "outside.json"
            outside_file.write_text("{}", encoding="utf-8")
            (state_dir / "linked.json").symlink_to(outside_file)
            with self.assertRaises(ValueError):
                get_state_path(state_dir, "linked.json")


class TelegramAllowlistChecks(unittest.TestCase):
    def test_parses_one_or_multiple_positive_user_ids(self) -> None:
        self.assertEqual(parse_allowed_user_ids("12345, 67890"), {12345, 67890})

    def test_rejects_missing_or_invalid_user_ids(self) -> None:
        for value in (None, "", "123,abc", "-123", "0"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_allowed_user_ids(value)

    def test_only_allowlisted_user_in_private_chat_is_authorized(self) -> None:
        allowed_ids = {12345}
        self.assertTrue(is_authorized(12345, "private", allowed_ids))
        self.assertFalse(is_authorized(67890, "private", allowed_ids))
        self.assertFalse(is_authorized(12345, "group", allowed_ids))
        self.assertFalse(is_authorized(None, "private", allowed_ids))


class FeedSourceChecks(unittest.TestCase):
    def test_configured_feed_sources_are_unique_and_use_https(self) -> None:
        names = [name for name, _ in FEEDS]
        urls = [url for _, url in FEEDS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(urls), len(set(urls)))
        for source, url in FEEDS:
            with self.subTest(source=source):
                self.assertTrue(is_configured_feed(source, url))

    def test_feed_fetcher_rejects_unlisted_or_insecure_urls(self) -> None:
        self.assertFalse(is_configured_feed("Unknown", "https://example.com/feed"))
        self.assertFalse(is_configured_feed("CISA", "http://127.0.0.1/admin"))
        self.assertFalse(is_configured_feed("CISA", "https://user:password@www.cisa.gov/news.xml"))

    def test_feed_response_limit_is_positive_and_bounded(self) -> None:
        self.assertGreater(MAX_FEED_BYTES, 0)
        self.assertLessEqual(MAX_FEED_BYTES, 10 * 1024 * 1024)


class BriefingScheduleChecks(unittest.TestCase):
    def test_parses_multiple_hours_and_removes_duplicates(self) -> None:
        self.assertEqual(parse_briefing_hours("8, 14,20,14"), [8, 14, 20])

    def test_accepts_midnight_and_last_hour(self) -> None:
        self.assertEqual(parse_briefing_hours("0,23"), [0, 23])

    def test_rejects_empty_non_numeric_and_out_of_range_hours(self) -> None:
        for value in (None, "", "8,,14", "noon", "-1", "24"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_briefing_hours(value)


class PersistedStateChecks(unittest.TestCase):
    def test_migrates_legacy_sent_list_to_per_chat_mapping(self) -> None:
        self.assertEqual(normalize_state({"chats": {"123": {"topics": ["threats"]}}, "sent": []}), {
            "chats": {"123": {"topics": ["threats"]}},
            "sent": {},
        })

    def test_discards_invalid_state_fields_without_crashing(self) -> None:
        self.assertEqual(normalize_state({"chats": [], "sent": {"123": "bad", "456": ["story"]}}), {
            "chats": {},
            "sent": {"456": ["story"]},
        })

    def test_defaults_non_object_state(self) -> None:
        self.assertEqual(normalize_state([]), {"chats": {}, "sent": {}})

    def test_state_save_is_atomic_json_with_private_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "state.json"
            payload = {"chats": {"123": {"language": "English"}}, "sent": {"123": ["story-1"]}}
            save_state_file(path, payload)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), payload)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])


class TelegramMessageChecks(unittest.TestCase):
    def test_plain_text_output_handles_html_characters_and_fits_limit(self) -> None:
        message = format_story_message("<CVE> & RCE", "Details <script>alert(1)</script>" * 500, "Publisher", "https://example.com/story")
        self.assertIn("<CVE> & RCE", message)
        self.assertIn("https://example.com/story", message)
        self.assertLessEqual(text_units(message), TELEGRAM_MESSAGE_LIMIT)

    def test_truncation_does_not_split_supplementary_unicode(self) -> None:
        message = format_story_message("Title", "🙂" * 5000, "Publisher", "https://example.com/story")
        self.assertLessEqual(text_units(message), TELEGRAM_MESSAGE_LIMIT)
        message.encode("utf-16-le")


class GeminiFallbackChecks(unittest.TestCase):
    def test_uses_fallback_for_transient_or_quota_errors(self) -> None:
        for code in (404, 408, 429, 500, 502, 503, 504, "503"):
            with self.subTest(code=code):
                self.assertTrue(should_try_fallback(code))

    def test_does_not_hide_configuration_or_auth_errors(self) -> None:
        for code in (400, 401, 403, None, "unknown"):
            with self.subTest(code=code):
                self.assertFalse(should_try_fallback(code))


if __name__ == "__main__":
    unittest.main()
