"""The release build check (build plan, Phase 0: release pipeline): what stops a broken wheel."""

from __future__ import annotations

import importlib.util
import io
import json
import tarfile
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "check_wheel.py"
    spec = importlib.util.spec_from_file_location("scripts_check_wheel", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load()
V = "1.2.3"
GOOD = [
    "codeithax/__init__.py",
    "codeithax/webui/index.html",
    "codeithax/webui/assets/index-abc.js",
    "codeithax/runner/py_block/codeithax_block.py",
    "codeithax/store/schema_index.sql",
    "codeithax/store/schema_state.sql",
    "codeithax/sample/tinyshop/README.md",
    "codeithax/sample/tinyshop/tinyshop/cart.py",
    "codeithax/sample/tinyshop/tests/test_cart.py",
    f"code_ithax-{V}.dist-info/licenses/LICENSE",
    f"code_ithax-{V}.dist-info/METADATA",
]
URLS = "".join(f"Project-URL: {label}, https://example.org/{label}\n" for label in check.URLS)
METADATA = (
    f"Metadata-Version: 2.4\nName: codeithax\nVersion: {V}\n{URLS}Description-Content-Type: text/markdown\n\n"
    "# Code-Ithax\n\nSee the [guide](https://github.com/Gravelaw/Code-Ithax/blob/v1.2.3/docs/guides/first-run.md).\n"
)


def _dist(tmp: Path, wheel: list[str], sdist: list[str] | None = None, metadata: str = METADATA) -> Path:
    dist = tmp / "dist"
    dist.mkdir()
    with zipfile.ZipFile(dist / f"code_ithax-{V}-py3-none-any.whl", "w") as z:
        for name in wheel:
            text = metadata if name.endswith("/METADATA") else "x"
            z.writestr(name, f'__version__ = "{V}"\n' if name == "codeithax/__init__.py" else text)
    with tarfile.open(dist / f"code_ithax-{V}.tar.gz", "w:gz") as t:
        for name in sdist or ["src/codeithax/__init__.py"]:
            info = tarfile.TarInfo(f"code_ithax-{V}/{name}")
            info.size = 1
            t.addfile(info, io.BytesIO(b"x"))
    return dist


def test_a_complete_build_passes(tmp_path: Path) -> None:
    assert check.problems(_dist(tmp_path, [*GOOD, "codeithax/environment.py", "codeithax/x.envy"]), V, f"v{V}") == []
    assert check.project_version() == check.project_version(Path(__file__).resolve().parents[2])


def test_a_wheel_without_the_web_app_fails(tmp_path: Path) -> None:
    # what plain `uv build` makes: the wheel comes from the sdist, which has no web app
    found = check.problems(_dist(tmp_path, [n for n in GOOD if "/webui/" not in n]), V)
    assert any("missing codeithax/webui/index.html" in p for p in found)
    assert any("no web app script" in p for p in found)


@pytest.mark.parametrize(
    "name",
    [
        "codeithax/.env",
        "codeithax/.env.local",
        ".env.production",
        "node_modules/x/index.js",
        "tests/unit/t.py",
        "codeithax/sample/tinyshop/.env",
        "web/packages/app/src/main.tsx",
    ],
)
def test_files_that_must_never_ship(tmp_path: Path, name: str) -> None:
    assert any(f"ships {name}" in p for p in check.problems(_dist(tmp_path, [*GOOD, name]), V))


def test_the_built_web_app_is_not_the_web_sources(tmp_path: Path) -> None:
    webui = [n for n in GOOD if "/webui/" in n]
    assert webui and not any("ships" in p for p in check.problems(_dist(tmp_path, GOOD), V))


def test_the_tag_the_version_the_files_and_the_licence(tmp_path: Path) -> None:
    dist = _dist(tmp_path, [n for n in GOOD if not n.endswith(("LICENSE", "schema_state.sql"))], [".env"])
    found = check.problems(dist, V, "v9.9.9")
    assert "tag v9.9.9 does not match the project version 1.2.3 (expected v1.2.3)" in found
    assert any("no LICENSE" in p for p in found) and any("missing codeithax/store/schema_state.sql" in p for p in found)
    assert any(p.endswith("ships .env") for p in found)
    (dist / "code_ithax-0.0.0-py3-none-any.whl").write_bytes((dist / f"code_ithax-{V}-py3-none-any.whl").read_bytes())
    assert any("expected one wheel" in p for p in check.problems(dist, V))
    assert check.main([str(dist)]) == 1


@pytest.mark.parametrize(
    ("metadata", "problem"),
    [
        (
            METADATA.replace("https://github.com/Gravelaw/Code-Ithax/blob/v1.2.3/", ""),
            "relative link in the description: docs/guides/first-run.md",
        ),
        (
            METADATA.replace("# Code-Ithax", "![shot](docs/media/explorer.png)"),
            "relative link in the description: docs/media/explorer.png",
        ),
        (METADATA.replace("Description-Content-Type: text/markdown\n", ""), "the description is not Markdown"),
        (METADATA.split("\n\n")[0] + "\n\n", "no description (the README)"),
        (METADATA.replace("Project-URL: Issues, https://example.org/Issues\n", ""), "no Project-URL Issues"),
    ],
)
def test_what_pypi_would_show_wrong(tmp_path: Path, metadata: str, problem: str) -> None:
    found = check.problems(_dist(tmp_path, GOOD, metadata=metadata), V)
    assert any(problem in p for p in found), found


def test_a_wheel_without_metadata_fails(tmp_path: Path) -> None:
    found = check.problems(_dist(tmp_path, [n for n in GOOD if not n.endswith("METADATA")]), V)
    assert any(p.endswith(f"no code_ithax-{V}.dist-info/METADATA") for p in found)


def _jupyter(
    tmp: Path, drop: str = "", extra: tuple[str, ...] = (), load: str | None = "static/remoteEntry.a1.js"
) -> Path:
    """A build of codeithax-jupyter without the files whose path holds ``drop``, and with ``extra`` ones."""
    share = f"codeithax_jupyter-{V}.data/data/{check.LABEXTENSION}/"
    info = f"codeithax_jupyter-{V}.dist-info/"
    names = [r.format(version=V) for r in check.JUPYTER_REQUIRED]
    names += [f"{share}static/remoteEntry.a1.js", f"{info}licenses/LICENSE", f"{info}METADATA", *extra]
    built = {"jupyterlab": {"_build": {"load": load}} if load else {}}
    dist = tmp / "dist"
    dist.mkdir()
    with zipfile.ZipFile(dist / f"codeithax_jupyter-{V}-py3-none-any.whl", "w") as z:
        for name in names:
            text = (
                METADATA if name.endswith("/METADATA") else json.dumps(built) if name.endswith("package.json") else "x"
            )
            if not drop or drop not in name:
                z.writestr(name.format(share=share), text)
    with tarfile.open(dist / f"codeithax_jupyter-{V}.tar.gz", "w:gz") as t:
        for name in ("static/panel.js", "labextension/package.json"):
            if not drop or drop not in name:
                t.addfile(tarfile.TarInfo(f"codeithax_jupyter-{V}/src/codeithax_jupyter/{name}"), io.BytesIO())
    return dist


def test_a_complete_build_of_the_jupyter_package_passes(tmp_path: Path) -> None:
    dist = _jupyter(tmp_path)
    assert check.problems(dist, V, jupyter=True) == []
    assert any("expected one wheel code_ithax-" in p for p in check.problems(dist, V))  # not a build of the server
    assert check.project_version(Path(__file__).resolve().parents[2] / "jupyter")


@pytest.mark.parametrize(
    ("change", "problems"),
    [
        ({"drop": "panel.js"}, [".whl: missing codeithax_jupyter/static/panel.js", ".tar.gz: missing src/codeithax_"]),
        ({"drop": "jupyter_server_config.d"}, ["etc/jupyter/jupyter_server_config.d/codeithax_jupyter.json"]),
        ({"drop": "labextension"}, ["/package.json", ".tar.gz: missing src/codeithax_jupyter/labextension"]),
        ({"drop": "remoteEntry"}, ["loads static/remoteEntry.a1.js, which is not there"]),
        ({"load": None}, ["the JupyterLab extension is not built"]),
        ({"extra": ("{share}static/remoteEntry.b2.js",)}, ["leftover of an earlier build: static/remoteEntry.b2.js"]),
        ({"extra": ("codeithax_jupyter/.env",)}, ["ships codeithax_jupyter/.env"]),
    ],
)
def test_what_a_build_of_the_jupyter_package_lacks(tmp_path: Path, change: dict[str, Any], problems: list[str]) -> None:
    found = check.problems(_jupyter(tmp_path, **change), V, jupyter=True)
    assert all(any(want in p for p in found) for want in problems), found


def test_the_version_the_package_reports_must_be_the_release(tmp_path: Path) -> None:
    # codeithax --version and the server's /hello read codeithax.__version__, set apart from pyproject's
    dist = _dist(tmp_path, [n for n in GOOD if n != "codeithax/__init__.py"])
    with zipfile.ZipFile(dist / f"code_ithax-{V}-py3-none-any.whl", "a") as z:
        z.writestr("codeithax/__init__.py", '__version__ = "0.0.1"\n')
    found = check.problems(dist, V)
    assert any("codeithax.__version__ is 0.0.1, the project version is 1.2.3" in p for p in found), found


def test_a_wheel_without_the_package_version_file_is_refused(tmp_path: Path) -> None:
    dist = _dist(tmp_path, [n for n in GOOD if n != "codeithax/__init__.py"])
    found = check.problems(dist, V)
    assert any(p.endswith("missing codeithax/__init__.py") for p in found), found


def test_the_checkout_reports_the_project_version() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / "src" / "codeithax" / "__init__.py").read_text(encoding="utf-8")
    assert f'__version__ = "{check.project_version(root)}"' in text
