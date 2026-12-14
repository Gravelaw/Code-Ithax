#!/usr/bin/env bash
# End-to-end tests of the editor extensions against real hosts and a real Code-Ithax server:
# JupyterLab with Galata (web/packages/jupyterlab-e2e) and VS Code with @vscode/test-electron
# (web/packages/vscode-e2e). Needs Playwright's Chromium
# (`pnpm --filter @codeithax/jupyterlab-e2e exec playwright install chromium` once, where none is
# installed); VS Code is downloaded into web/packages/vscode-e2e/.vscode-test on the first run
# (CODEITHAX_E2E_VSCODE picks a version, default stable). On Linux without a display it runs VS Code
# under xvfb-run. Not part of check_web.sh: it starts JupyterLab and VS Code and takes a few minutes.
#   scripts/check_e2e.sh
set -euo pipefail
cd "$(dirname "$0")/../web"
# shellcheck source=web_pnpm.sh
source ../scripts/web_pnpm.sh
# The Code-Ithax server JupyterLab starts outlives it: stop it by its discovery file, then remove the
# folders the run used.
CODEITHAX_E2E_ROOT=$(mktemp -d -t codeithax-e2e-XXXXXX)
export CODEITHAX_E2E_ROOT
cleanup() {
  local found="$CODEITHAX_E2E_ROOT/run/codeithax/server.json" pid
  if [[ -f "$found" ]]; then
    pid=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["pid"])' "$found" 2>/dev/null || true)
    [[ -z "$pid" ]] || kill "$pid" 2>/dev/null || true
  fi
  rm -rf "$CODEITHAX_E2E_ROOT"
  [[ -z "$web_pnpm_bin" ]] || rm -rf "$web_pnpm_bin"
}
trap cleanup EXIT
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

pnpm --filter @codeithax/vscode build
pnpm --filter @codeithax/vscode-e2e build
if [[ "$(uname)" == Linux && -z "${DISPLAY:-}" ]]; then
  xvfb-run -a pnpm --filter @codeithax/vscode-e2e e2e
else
  pnpm --filter @codeithax/vscode-e2e e2e
fi
