#!/usr/bin/env bash
# End-to-end tests of the editor extensions against real hosts and a real Code-Ithax server:
# JupyterLab with Galata (web/packages/jupyterlab-e2e). Needs Playwright's Chromium
# (`pnpm --filter @codeithax/jupyterlab-e2e exec playwright install chromium` once, where none is
# installed). Not part of check_web.sh: it starts JupyterLab and takes about a minute.
#   scripts/check_e2e.sh
set -euo pipefail
cd "$(dirname "$0")/../web"
# shellcheck source=web_pnpm.sh
source ../scripts/web_pnpm.sh
trap '[[ -z "$web_pnpm_bin" ]] || rm -rf "$web_pnpm_bin"' EXIT
if ! use_web_pnpm .; then
  echo "check_e2e: $web_pnpm_error" >&2
  exit 1
fi

pnpm install --frozen-lockfile
pnpm tokens
pnpm api
pnpm --filter @codeithax/jupyterlab build
pnpm --filter @codeithax/jupyterlab-extension build
pnpm --filter @codeithax/jupyterlab-e2e e2e
