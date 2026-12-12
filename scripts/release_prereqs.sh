#!/usr/bin/env bash
# Check the tools a release build needs (scripts/build_release.sh runs this first), so a missing one is
# named up front instead of failing halfway through the web build.
#   scripts/release_prereqs.sh
# Node's minimum matches "engines" in web/package.json; pnpm's version comes from its packageManager.
set -euo pipefail
NODE_MIN=(22 22 2)

fail() {
  echo "build_release: $1" >&2
  exit 1
}

command -v uv >/dev/null || fail "uv is missing. Install it: https://docs.astral.sh/uv/getting-started/installation/"
command -v node >/dev/null ||
  fail "Node.js ${NODE_MIN[0]} is missing (${NODE_MIN[0]}.${NODE_MIN[1]}.${NODE_MIN[2]} or later). With nvm: nvm install ${NODE_MIN[0]}"
version=$(node --version)
IFS=. read -r major minor patch <<<"${version#v}"
patch=${patch%%[!0-9]*}
if ! [[ "$major" =~ ^[0-9]+$ && "$minor" =~ ^[0-9]+$ && "$patch" =~ ^[0-9]+$ ]]; then
  fail "cannot read the Node.js version from '$version'"
fi
if ((major < NODE_MIN[0] || (major == NODE_MIN[0] && (minor < NODE_MIN[1] || (minor == NODE_MIN[1] && patch < NODE_MIN[2]))))); then
  fail "Node.js $version is too old: ${NODE_MIN[0]}.${NODE_MIN[1]}.${NODE_MIN[2]} or later is needed. With nvm: nvm install ${NODE_MIN[0]}"
fi
command -v pnpm >/dev/null || fail "pnpm is missing. Turn it on with Node's corepack: corepack enable pnpm"
