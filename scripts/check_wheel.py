"""Check a release build before it is published: one wheel and one sdist of the project's version, and a
wheel that ships the built web app and the files the server runs (build plan, Phase 0: release pipeline).

Usage: uv run python scripts/check_wheel.py DIST [--tag vX.Y.Z]

A wheel built from the sdist has no web app (it is gitignored, so the sdist leaves it out), which is why
scripts/build_release.sh builds both from the source tree. This check is what catches a wheel without it.
"""

from __future__ import annotations

import argparse
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Files the installed server needs at run time, beside the Python modules.
REQUIRED = (
    "codeithax/webui/index.html",
    "codeithax/runner/py_block/codeithax_block.py",
    "codeithax/store/schema_index.sql",
    "codeithax/store/schema_state.sql",
)
# Never shipped: secrets, dependencies, sources of the web app, tests.
FORBIDDEN = (".env", "node_modules/", "tests/", "web/")


def project_version(root: Path = ROOT) -> str:
    return str(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])


def problems(dist: Path, version: str, tag: str | None = None) -> list[str]:
    """What is wrong with the build in ``dist``; empty when it can be published."""
    out: list[str] = []
    if tag is not None and tag != f"v{version}":
        out.append(f"tag {tag} does not match the project version {version} (expected v{version})")
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if [w.name for w in wheels] != [f"codeithax-{version}-py3-none-any.whl"]:
        out.append(f"expected one wheel codeithax-{version}-py3-none-any.whl, found {[w.name for w in wheels]}")
    if [s.name for s in sdists] != [f"codeithax-{version}.tar.gz"]:
        out.append(f"expected one sdist codeithax-{version}.tar.gz, found {[s.name for s in sdists]}")
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as z:
            names = z.namelist()
        out += [f"{wheel.name}: missing {need}" for need in REQUIRED if need not in names]
        if not any(n.startswith("codeithax/webui/assets/") and n.endswith(".js") for n in names):
            out.append(f"{wheel.name}: no web app script under codeithax/webui/assets/")
        if f"codeithax-{version}.dist-info/licenses/LICENSE" not in names:
            out.append(f"{wheel.name}: no LICENSE in its dist-info")
        out += [f"{wheel.name}: ships {n}" for n in names if any(_forbidden(n, f) for f in FORBIDDEN)]
    for sdist in sdists:
        with tarfile.open(sdist) as t:
            names = [m.name.split("/", 1)[-1] for m in t.getmembers()]
        out += [f"{sdist.name}: ships {n}" for n in names if _forbidden(n, ".env") or "node_modules/" in n]
    return out


def _forbidden(name: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        return name.startswith(pattern) or f"/{pattern}" in name
    base = name.rsplit("/", 1)[-1]
    return base == pattern or base.startswith(f"{pattern}.")  # .env, and .env.local, .env.production


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dist", type=Path)
    ap.add_argument("--tag")
    args = ap.parse_args(argv)
    found = problems(args.dist, project_version(), args.tag)
    for p in found:
        print(f"check_wheel: {p}", file=sys.stderr)
    if not found:
        print(f"check_wheel: {args.dist} holds a publishable build of {project_version()}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
