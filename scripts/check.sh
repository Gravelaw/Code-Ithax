#!/usr/bin/env bash
# Run everything CI's lint and test jobs run, in the same order, stopping at the first failure.
# Usage: scripts/check.sh [--lint]   (--lint skips the test suite)
set -euo pipefail
cd "$(dirname "$0")/.."
run() { echo "+ $*" >&2; "$@"; }
run uv run ruff check src tests scripts
run uv run ruff format --check src tests scripts
run uv run mypy src
run uv run python scripts/check_licenses.py
run uv run python scripts/check_traceability.py
if [[ "${1:-}" != "--lint" ]]; then
  run uv run pytest -q
fi
