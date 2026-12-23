#!/usr/bin/env bash
# Frontend checks: install from the lockfile, generate tokens and the API client, lint, typecheck,
# test, check npm licences, build. Run before every push that touches web/ or design/system/tokens.json.
#   scripts/check_web.sh          all checks
#   scripts/check_web.sh build    install, generate and build only (the server then serves the app)
#   scripts/check_web.sh build-jupyter   the same for the parts of codeithax-jupyter
set -euo pipefail
cd "$(dirname "$0")/../web"
# shellcheck source=web_pnpm.sh
source ../scripts/web_pnpm.sh
trap '[[ -z "$web_pnpm_bin" ]] || rm -rf "$web_pnpm_bin"' EXIT
if ! use_web_pnpm .; then
  echo "check_web: $web_pnpm_error" >&2
  exit 1
fi

pnpm install --frozen-lockfile
pnpm tokens
pnpm api
if [[ "${1:-}" == "build" ]]; then
  pnpm --filter @codeithax/app build
  exit 0
elif [[ "${1:-}" == "build-jupyter" ]]; then
  pnpm --filter @codeithax/jupyterlab build
  pnpm --filter @codeithax/jupyterlab-extension build
  exit 0
fi
pnpm lint
pnpm typecheck
pnpm test
(cd .. && uv run python scripts/check_licenses.py --web)
pnpm --filter @codeithax/app build
pnpm --filter codeithax build
pnpm --filter codeithax package   # codeithax.vsix, the file the Marketplace and Open VSX take
pnpm --filter @codeithax/jupyterlab build
pnpm --filter @codeithax/jupyterlab-extension build
