#!/usr/bin/env bash
# Run the checks of CI's lint and test jobs, in the same order, stopping at the first failure.
# CI also runs `uv sync --locked` and `codeithax doctor`; changes under web/ need scripts/check_web.sh.
# Usage: scripts/check.sh [--lint]   (--lint skips the test suite)
set -euo pipefail
cd "$(dirname "$0")/.."
lint_only=false
for arg in "$@"; do
  case "$arg" in
    --lint) lint_only=true ;;
    *) echo "usage: scripts/check.sh [--lint]" >&2; exit 2 ;;
  esac
done
run() { echo "+ $*" >&2; "$@"; }
run uv run ruff check src tests scripts jupyter/src
run uv run ruff format --check src tests scripts jupyter/src
run uv run mypy src jupyter/src
run uv run python scripts/check_licenses.py
run uv run python scripts/check_traceability.py
run uv run python scripts/check_secrets.py
if [[ "$lint_only" == false ]]; then
  run uv run pytest -q
fi
