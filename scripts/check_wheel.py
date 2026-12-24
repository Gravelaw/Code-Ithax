"""Check a release build before it is published: one wheel and one sdist of the project's version, and a
wheel that ships the built web app and the files the server runs (build plan, Phase 0: release pipeline).

Usage: uv run python scripts/check_wheel.py DIST [--tag vX.Y.Z] [--jupyter]

``--jupyter`` checks a build of codeithax-jupyter (jupyter/, scripts/build_jupyter.sh) instead.

A wheel built from the sdist has no web app (it is gitignored, so the sdist leaves it out), which is why
scripts/build_release.sh builds both from the source tree. This check is what catches a wheel without it.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
# The server's distribution name in file names (PyPI's `code-ithax`, normalized as wheels and sdists spell it).
DIST = "code_ithax"

# Files the installed server needs at run time, beside the Python modules.
REQUIRED = (
    "codeithax/__init__.py",
    "codeithax/webui/index.html",
    "codeithax/runner/py_block/codeithax_block.py",
    "codeithax/store/schema_index.sql",
    "codeithax/store/schema_state.sql",
    "codeithax/sample/tinyshop/README.md",
    "codeithax/sample/tinyshop/tinyshop/cart.py",
    "codeithax/sample/tinyshop/tests/test_cart.py",
)
# The tutorial's sample project is shipped whole, its own tests too.
SAMPLE = "codeithax/sample/"
# The same for codeithax-jupyter: the panel page, what turns the server extension on, and the JupyterLab extension
# where JupyterLab looks for it. All but the second are built and ignored by git.
JUPYTER_DATA = "codeithax_jupyter-{version}.data/data"
LABEXTENSION = "share/jupyter/labextensions/@codeithax/jupyterlab-extension"
JUPYTER_REQUIRED = (
    "codeithax_jupyter/static/panel.js",
    "codeithax_jupyter/static/panel.css",
    f"{JUPYTER_DATA}/etc/jupyter/jupyter_server_config.d/codeithax_jupyter.json",
    f"{JUPYTER_DATA}/{LABEXTENSION}/install.json",
    f"{JUPYTER_DATA}/{LABEXTENSION}/package.json",
)
# Project-URL labels PyPI shows in the sidebar.
URLS = ("Homepage", "Documentation", "Source", "Issues")
# Never shipped: secrets, dependencies, sources of the web app, tests.
FORBIDDEN = (".env", "node_modules/", "tests/", "web/")


def project_version(root: Path = ROOT) -> str:
    return str(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])


def problems(dist: Path, version: str, tag: str | None = None, jupyter: bool = False) -> list[str]:
    """What is wrong with the build in ``dist``; empty when it can be published."""
    name = "codeithax_jupyter" if jupyter else DIST
    out: list[str] = []
    if tag is not None and tag != f"v{version}":
        out.append(f"tag {tag} does not match the project version {version} (expected v{version})")
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if [w.name for w in wheels] != [f"{name}-{version}-py3-none-any.whl"]:
        out.append(f"expected one wheel {name}-{version}-py3-none-any.whl, found {[w.name for w in wheels]}")
    if [s.name for s in sdists] != [f"{name}-{version}.tar.gz"]:
        out.append(f"expected one sdist {name}-{version}.tar.gz, found {[s.name for s in sdists]}")
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as z:
            names = z.namelist()
            scripts = _labextension_problems(z, version) if jupyter else []
        required = [r.format(version=version) for r in JUPYTER_REQUIRED] if jupyter else REQUIRED
        out += [f"{wheel.name}: missing {need}" for need in required if need not in names]
        out += [f"{wheel.name}: {p}" for p in scripts]
        if not jupyter and not any(n.startswith("codeithax/webui/assets/") and n.endswith(".js") for n in names):
            out.append(f"{wheel.name}: no web app script under codeithax/webui/assets/")
        if not jupyter and "codeithax/__init__.py" in names:  # a missing one is named with REQUIRED
            with zipfile.ZipFile(wheel) as z:
                said = re.search(r'^__version__ = "([^"]*)"', z.read("codeithax/__init__.py").decode(), re.M)
            if not said or said[1] != version:
                found = said[1] if said else "none"
                out.append(f"{wheel.name}: codeithax.__version__ is {found}, the project version is {version}")
        if f"{name}-{version}.dist-info/licenses/LICENSE" not in names:
            out.append(f"{wheel.name}: no LICENSE in its dist-info")
        out += [f"{wheel.name}: ships {n}" for n in names if any(_forbidden(n, f) for f in _never(n))]
        out += [f"{wheel.name}: {p}" for p in _metadata_problems(wheel, f"{name}-{version}.dist-info/METADATA")]
    for sdist in sdists:
        with tarfile.open(sdist) as t:
            names = [m.name.split("/", 1)[-1] for m in t.getmembers()]
        if jupyter:  # pip builds the wheel from it where no wheel fits, so it holds the built parts too
            built = ("src/codeithax_jupyter/static/panel.js", "src/codeithax_jupyter/labextension/package.json")
            out += [f"{sdist.name}: missing {need}" for need in built if need not in names]
        out += [f"{sdist.name}: ships {n}" for n in names if _forbidden(n, ".env") or "node_modules/" in n]
    return out


def _labextension_problems(z: zipfile.ZipFile, version: str) -> list[str]:
    """What keeps JupyterLab from loading the extension: its package.json names the script to load first."""
    folder = f"{JUPYTER_DATA.format(version=version)}/{LABEXTENSION}/"
    names = z.namelist()
    if f"{folder}package.json" not in names:
        return []  # said as missing
    built = json.loads(z.read(f"{folder}package.json")).get("jupyterlab", {}).get("_build", {})
    load = built.get("load")
    entries = [n.removeprefix(folder) for n in names if n.startswith(f"{folder}static/remoteEntry.")]
    if load is None:
        return ["the JupyterLab extension is not built (no jupyterlab._build in its package.json)"]
    if load not in entries:
        return [f"the JupyterLab extension loads {load}, which is not there"]
    return [f"leftover of an earlier build: {n}" for n in entries if n != load]


def _metadata_problems(wheel: Path, member: str) -> list[str]:
    """What PyPI would show wrong: no Markdown description, a link that only works in the repository, or a
    missing project link."""
    with zipfile.ZipFile(wheel) as z:
        if member not in z.namelist():
            return [f"no {member}"]
        text = z.read(member).decode("utf-8")
    head, _, body = text.partition("\n\n")
    out: list[str] = []
    if "Description-Content-Type: text/markdown" not in head.splitlines():
        out.append("the description is not Markdown (Description-Content-Type: text/markdown)")
    if not body.strip():
        out.append("no description (the README)")
    out += [f"relative link in the description: {t}" for t in _pypi_readme().relative_links(body)]
    urls = [line.removeprefix("Project-URL:") for line in head.splitlines() if line.startswith("Project-URL:")]
    labels = {url.split(",", 1)[0].strip() for url in urls}
    out += [f"no Project-URL {label}" for label in URLS if label not in labels]
    return out


def _pypi_readme() -> ModuleType:
    spec = importlib.util.spec_from_file_location("pypi_readme", Path(__file__).with_name("pypi_readme.py"))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _never(name: str) -> tuple[str, ...]:
    return tuple(f for f in FORBIDDEN if f != "tests/") if name.startswith(SAMPLE) else FORBIDDEN


def _forbidden(name: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        return name.startswith(pattern) or f"/{pattern}" in name
    base = name.rsplit("/", 1)[-1]
    return base == pattern or base.startswith(f"{pattern}.")  # .env, and .env.local, .env.production


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dist", type=Path)
    ap.add_argument("--tag")
    ap.add_argument("--jupyter", action="store_true", help="check a build of codeithax-jupyter")
    args = ap.parse_args(argv)
    version = project_version(ROOT / "jupyter" if args.jupyter else ROOT)
    found = problems(args.dist, version, args.tag, args.jupyter)
    for p in found:
        print(f"check_wheel: {p}", file=sys.stderr)
    if not found:
        print(f"check_wheel: {args.dist} holds a publishable build of {version}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
