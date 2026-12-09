"""Fail when an installed runtime dependency has a licence outside the allowlist (ADR-17).

Run: uv run python scripts/check_licenses.py
"""

from __future__ import annotations

import json
import subprocess
import sys

ALLOWED = ("MIT", "BSD", "Apache", "ISC", "PSF", "Python Software Foundation", "Unlicense", "0BSD", "Zlib")
# Exceptions with a reason. Keep this list short and reviewed.
EXCEPTIONS = {
    "pathspec": "MPL-2.0, file-level copyleft; used unmodified as a library",
    "certifi": "MPL-2.0, CA bundle used unmodified",
    "pygit2": "GPLv2 with linking exception (Phase 4, history); used unmodified",
}


def runtime_closure(root: str = "codeithax") -> set[str]:
    """Names of the packages codeithax needs at run time (dev tools are not shipped)."""
    from importlib.metadata import PackageNotFoundError, requires

    from packaging.requirements import Requirement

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


def main() -> int:
    out = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json", "--from=mixed", "--with-system"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    shipped = runtime_closure()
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
