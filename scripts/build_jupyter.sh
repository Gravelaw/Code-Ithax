#!/usr/bin/env bash
# Build codeithax-jupyter: the panel page and the JupyterLab extension, then the wheel and sdist, then check them.
#   scripts/build_jupyter.sh   (into dist-jupyter/, apart from the dist/ of scripts/build_release.sh)
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/release_prereqs.sh
rm -rf dist-jupyter jupyter/src/codeithax_jupyter/static jupyter/src/codeithax_jupyter/labextension
scripts/check_web.sh build-jupyter
uv build --sdist --wheel -o dist-jupyter jupyter
uv run python scripts/check_wheel.py dist-jupyter --jupyter
