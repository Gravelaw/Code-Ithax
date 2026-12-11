#!/usr/bin/env bash
# Gate G2: run every test framework end to end on its sample project (tests/e2e/test_g2_frameworks.py)
# and fail when any framework was skipped for a missing tool, so a pass means all eight ran (unittest
# through the pytest adapter).
# Needs: CODEITHAX_E2E_NODE_MODULES naming a node_modules folder with vitest, @vitest/coverage-v8,
# jest, mocha and c8; CMake, Ninja, clang++ with llvm-profdata and llvm-cov, GoogleTest, and
# Catch2 3.7 or later where CMake finds them (CMAKE_PREFIX_PATH).
# Usage: scripts/g2_check.sh
set -euo pipefail
cd "$(dirname "$0")/.."
report=$(mktemp)
trap 'rm -f "$report"' EXIT
status=0
uv run pytest tests/e2e/test_g2_frameworks.py -rs -p no:cacheprovider --junitxml="$report" || status=$?
if grep -q "<skipped" "$report"; then
  echo "G2 check: some frameworks were skipped (above); install their tools and run again" >&2
  exit 1
fi
exit "$status"
