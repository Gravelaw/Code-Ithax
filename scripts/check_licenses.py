"""Fail when an installed runtime dependency has a licence outside the allowlist (ADR-17).

Run: uv run python scripts/check_licenses.py          (Python runtime dependencies)
     uv run python scripts/check_licenses.py --web    (npm production dependencies of web/, via pnpm)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ALLOWED = ("MIT", "BSD", "Apache", "ISC", "PSF", "Python Software Foundation", "Unlicense", "0BSD", "Zlib")
# Exceptions with a reason. Keep this list short and reviewed.
EXCEPTIONS = {
    "pathspec": "MPL-2.0, file-level copyleft; used unmodified as a library",
    "certifi": "MPL-2.0, CA bundle used unmodified",
    "pygit2": "GPLv2 with linking exception (Phase 4, history); used unmodified",
}
NPM_EXCEPTIONS = {
    "@fontsource/inter": "OFL-1.1 font, bundled unmodified so the UI makes no font request (NFR-09)",
    "@fontsource/jetbrains-mono": "OFL-1.1 font, bundled unmodified so the UI makes no font request (NFR-09)",
    # Reached only through the @jupyterlab/* packages the JupyterLab extension builds against: JupyterLab
    # provides those at run time, so the prebuilt extension bundles none of them (its
    # third-party-licenses.json lists css-loader and style-loader only; ADR-65 addendum 3).
    "elkjs": "EPL-2.0, a mermaid dependency of JupyterLab's own packages; not shipped by Code-Ithax",
    "khroma": "MIT in its license file (no licence field in package.json); a mermaid dependency of JupyterLab",
}
WEB = Path(__file__).resolve().parents[1] / "web"


def runtime_closure(root: str = "code-ithax") -> set[str]:
    """Names of the packages ``root`` (an installed distribution we publish) needs at run time; dev tools are
    not shipped. A ``root`` that is not installed is an error: an empty closure would let any licence through."""
    from importlib.metadata import PackageNotFoundError, requires

    from packaging.requirements import Requirement

    requires(root)  # raises PackageNotFoundError when the name is wrong or the package is not installed
    seen: set[str] = set()
    todo = [root]
    while todo:
        name = todo.pop()
        try:
            reqs = requires(name) or []
        except PackageNotFoundError:
            continue
        for r in reqs:
            req = Requirement(r)
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue
            n = req.name.lower().replace("_", "-")
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


def web_violations(listing: dict[str, list[dict[str, str]]]) -> list[str]:
    """``pnpm licenses list --json --prod`` output -> packages outside the allowlist."""
    bad = []
    for lic, pkgs in listing.items():
        for pkg in pkgs:
            if pkg["name"] in NPM_EXCEPTIONS or any(a.lower() in lic.lower() for a in ALLOWED):
                continue
            bad.append(f"{pkg['name']} {', '.join(pkg.get('versions', []))}: {lic}")
    return bad


def check_web() -> list[str]:
    out = subprocess.run(
        ["pnpm", "licenses", "list", "--json", "--prod"], cwd=WEB, check=True, capture_output=True, text=True
    ).stdout
    return web_violations(json.loads(out))


def main() -> int:
    if "--web" in sys.argv[1:]:
        bad = check_web()
        for b in bad:
            print("not allowed:", b, file=sys.stderr)
        return 1 if bad else 0
    out = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json", "--from=mixed", "--with-system"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    shipped = runtime_closure() | runtime_closure("codeithax-jupyter")  # both packages we publish
    bad = []
    for pkg in json.loads(out):
        name, lic = pkg["Name"].lower().replace("_", "-"), pkg["License"]
        if name not in shipped or name in EXCEPTIONS:
            continue
        if not any(a.lower() in lic.lower() for a in ALLOWED):
            bad.append(f"{pkg['Name']} {pkg['Version']}: {lic}")
    for b in bad:
        print("not allowed:", b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
