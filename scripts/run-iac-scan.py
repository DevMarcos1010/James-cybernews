"""Run Trivy on explicitly selected, unignored IaC files under infra/."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IAC_SUFFIXES = {".tf", ".tfvars", ".json", ".yaml", ".yml", ".template"}

if not (ROOT / "infra").is_dir():
    print("Skipping Trivy: no infra/ directory exists yet.")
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
    if ignored or path.is_symlink():
        continue
    if path.is_file() and (path.suffix.lower() in IAC_SUFFIXES or path.name.lower().startswith("dockerfile")):
        iac_files.append(relative_path)

if not iac_files:
    print("Skipping Trivy: infra/ contains no unignored IaC files.")
    raise SystemExit(0)

if shutil.which("trivy") is None:
    print("Trivy is required to scan infra/ files. Install it with scripts/install-trivy.sh.", file=sys.stderr)
    raise SystemExit(2)

failed = False
for iac_file in iac_files:
    result = subprocess.run(
        [
            "trivy", "config", "--config=", "--ignorefile=", "--exit-code", "1",
            "--severity", "UNKNOWN,LOW,MEDIUM,HIGH,CRITICAL", iac_file,
        ],
        cwd=ROOT,
        check=False,
    )
    failed |= result.returncode != 0

raise SystemExit(1 if failed else 0)
