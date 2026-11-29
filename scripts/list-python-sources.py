"""Print unignored Python files in this repository as NUL-separated paths."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
listed = subprocess.run(
    ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
    cwd=ROOT,
    check=True,
    stdout=subprocess.PIPE,
).stdout

for item in listed.split(b"\0"):
    if not item:
        continue
    relative_path = item.decode("utf-8")
    path = ROOT / relative_path
    if path.suffix != ".py":
        continue
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "--quiet", "--", relative_path],
        cwd=ROOT,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0
    if not ignored and not path.is_symlink():
        print(relative_path, end="\0")
