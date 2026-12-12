#!/usr/bin/env bash
# Frontend checks: install from the lockfile, generate tokens and the API client, lint, typecheck,
# test, check npm licences, build. Run before every push that touches web/ or design/system/tokens.json.
#   scripts/check_web.sh          all checks
#   scripts/check_web.sh build    install, generate and build only (the server then serves the app)
set -euo pipefail
cd "$(dirname "$0")/../web"

pnpm install --frozen-lockfile
pnpm tokens
pnpm api
if [[ "${1:-}" == "build" ]]; then
  pnpm --filter @codeithax/app build
  exit 0
fi
pnpm lint
pnpm typecheck
pnpm test
(cd .. && uv run python scripts/check_licenses.py --web)
pnpm --filter @codeithax/app build
pnpm --filter @codeithax/vscode build
