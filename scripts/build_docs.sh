#!/usr/bin/env bash
# Build the docs site into site/ (ADR-79): the reference pages from the code, then MkDocs in strict mode.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run python scripts/gen_reference.py
NO_MKDOCS_2_WARNING=1 uv run mkdocs build --strict "$@"
