# Sourced by scripts/check_web.sh and scripts/release_prereqs.sh: find a pnpm that starts, and put it first
# on PATH so that pnpm's own scripts (`pnpm --filter ...` in web/package.json) run it too.
#
# web/package.json pins pnpm in "packageManager". Corepack's `pnpm` downloads that version from the npm
# registry on first use, and fails where the registry cannot be reached (a proxy that re-signs TLS: the
# owner's beta build on WSL). A pnpm installed another way (npm install -g, the standalone installer)
# works offline once it does not try to switch to the pinned version itself, so it is used instead:
#   1. $PNPM, when set (a path to a pnpm program);
#   2. each `pnpm` on PATH, in order;
#   3. $PNPM_HOME/pnpm and ~/.local/share/pnpm/pnpm (where pnpm's installer puts it).
# Any pnpm of the pinned major version will do. `web_pnpm_error` holds why none started.
#   use_web_pnpm WEB_DIR   returns 0 with PATH set (and web_pnpm_bin, a folder to remove after), or 1
#                          with web_pnpm_error set

# Only bash itself is used to read versions and output, so the checks run with nothing else on PATH.
web_pnpm_error=""
web_pnpm_bin=""

_last_line() {
  # The last line of $1 that is not blank.
  local line last=""
  while IFS= read -r line; do
    [[ "$line" =~ [^[:space:]] ]] && last=$line
  done <<<"$1"
  printf '%s' "$last"
}

_web_pnpm_works() {
  # $1: a pnpm program; $2: web folder; $3: the major version wanted. Prints why when it does not start.
  local out
  if ! out=$(cd "$2" && COREPACK_ENABLE_DOWNLOAD_PROMPT=0 npm_config_manage_package_manager_versions=false \
    "$1" --version 2>&1 </dev/null); then
    _last_line "$out"
    return 1
  fi
  out=$(_last_line "$out")
  if [[ "${out%%.*}" != "$3" ]]; then
    echo "it is pnpm $out, and pnpm $3 is needed"
    return 1
  fi
}

use_web_pnpm() {
  local web=$1 pinned="" major first="" c why line candidates=()
  while IFS= read -r line; do
    [[ "$line" =~ \"packageManager\":\ *\"pnpm@([0-9][0-9.]*) ]] && pinned=${BASH_REMATCH[1]}
  done <"$web/package.json"
  major=${pinned%%.*}
  [[ -n "$major" ]] || major=10
  [[ -n "${PNPM:-}" ]] && candidates+=("$PNPM")
  while IFS= read -r c; do
    [[ -z "$first" ]] && first=$c
    candidates+=("$c")
  done < <(type -ap pnpm 2>/dev/null)
  [[ -n "${PNPM_HOME:-}" ]] && candidates+=("$PNPM_HOME/pnpm")
  candidates+=("$HOME/.local/share/pnpm/pnpm")
  web_pnpm_error=""
  for c in "${candidates[@]}"; do
    [[ -x "$c" ]] || continue
    if why=$(_web_pnpm_works "$c" "$web" "$major"); then
      # Pinned versions are not fetched by this pnpm: it runs as it is.
      export npm_config_manage_package_manager_versions=false
      if [[ "$c" != "$first" ]]; then
        web_pnpm_bin=$(mktemp -d) # the caller removes it when done
        ln -s "$c" "$web_pnpm_bin/pnpm"
        export PATH="$web_pnpm_bin:$PATH"
        echo "Using the pnpm at $c (the first pnpm on PATH did not start)." >&2
      fi
      return 0
    fi
    [[ -z "$web_pnpm_error" ]] && web_pnpm_error="$c: $why"
  done
  if [[ -z "$web_pnpm_error" ]]; then
    web_pnpm_error="pnpm is missing. Turn it on with Node's corepack: corepack enable pnpm. Where Node has no corepack (Node 25 and newer), install it: npm install -g pnpm@$pinned"
  else
    web_pnpm_error="pnpm $major could not start ($web_pnpm_error). If corepack cannot download pnpm $pinned (a proxy or TLS error), install it without corepack: npm install -g pnpm@$pinned, or set PNPM to a pnpm $major program. Behind a proxy that re-signs TLS, NODE_EXTRA_CA_CERTS=<its certificate file> lets corepack reach the registry."
  fi
  return 1
}
