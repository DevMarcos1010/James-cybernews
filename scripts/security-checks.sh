#!/usr/bin/env bash
set -euo pipefail

python3 -m unittest discover -s tests -v
mapfile -d '' python_files < <(python3 scripts/list-python-sources.py)
bandit -ll "${python_files[@]}"
pip-audit -r requirements.txt
pip-audit -r requirements-dev.txt
python3 scripts/run-iac-scan.py
