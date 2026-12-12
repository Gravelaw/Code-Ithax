#!/usr/bin/env bash
# Build a release: the web app, then the wheel and sdist from the source tree, then check them.
#   scripts/build_release.sh [TAG]   (TAG, e.g. v0.1.0, must match pyproject's version)
# Both are built from the tree with --sdist --wheel: plain `uv build` builds the wheel from the sdist,
# which has no web app (src/codeithax/webui is gitignored), so the wheel would ship without one.
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/release_prereqs.sh
rm -rf dist
scripts/check_web.sh build
uv build --sdist --wheel -o dist
uv run python scripts/check_wheel.py dist ${1:+--tag "$1"}
