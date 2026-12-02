#!/usr/bin/env bash
# Regenerate the hash-locked dependency files used by the release and the nightly security scan.
# Run after changing dependencies in pyproject.toml or requirements/*.in, then commit requirements/*.txt.
#   pip install uv && scripts/lock-deps.sh
set -euo pipefail
cd "$(dirname "$0")/.."
common=(--universal --generate-hashes --python-version 3.12 --custom-compile-command "scripts/lock-deps.sh")
uv pip compile pyproject.toml requirements/build-tools.in "${common[@]}" -o requirements/build.txt
uv pip compile requirements/tools.in "${common[@]}" -o requirements/tools.txt
