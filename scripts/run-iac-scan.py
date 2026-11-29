"""Run Checkov only on unignored, tracked or ordinary untracked IaC files."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAC_SUFFIXES = {".tf", ".json", ".yaml", ".yml", ".template", ".bicep", ".arm"}

if not (ROOT / "infra").is_dir():
    print("Skipping Checkov: no infra/ directory exists yet.")
    raise SystemExit(0)

listed = subprocess.run(
    ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    cwd=ROOT,
    check=True,
    stdout=subprocess.PIPE,
).stdout
iac_files: list[str] = []
for item in listed.split(b"\0"):
    if not item:
        continue
    relative_path = item.decode("utf-8")
    path = ROOT / relative_path
    if not relative_path.startswith("infra/"):
        continue
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--quiet", "--", relative_path],
        cwd=ROOT,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0
    if ignored:
        continue
    if path.is_symlink():
        continue
    is_iac = path.suffix.lower() in IAC_SUFFIXES or path.name.lower().startswith("dockerfile")
    if is_iac and path.is_file():
        iac_files.append(relative_path)

if not iac_files:
    print("Skipping Checkov: infra/ contains no unignored IaC files.")
    raise SystemExit(0)

command = ["checkov", "--quiet"]
for iac_file in iac_files:
    command.extend(("--file", iac_file))
raise SystemExit(subprocess.run(command, cwd=ROOT, check=False).returncode)
