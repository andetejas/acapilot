#!/bin/sh
# Turn on the repository's git hooks for this clone.
set -eu
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
chmod +x .githooks/commit-msg scripts/check-signatures.sh 2>/dev/null || true
echo "Hooks enabled (core.hooksPath = .githooks)."
