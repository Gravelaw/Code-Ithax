"""The release build check (build plan, Phase 0: release pipeline): what stops a broken wheel."""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path
from types import ModuleType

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
    f"codeithax-{V}.dist-info/licenses/LICENSE",
]


def _dist(tmp: Path, wheel: list[str], sdist: list[str] | None = None) -> Path:
    dist = tmp / "dist"
    dist.mkdir()
    with zipfile.ZipFile(dist / f"codeithax-{V}-py3-none-any.whl", "w") as z:
        for name in wheel:
            z.writestr(name, "x")
    with tarfile.open(dist / f"codeithax-{V}.tar.gz", "w:gz") as t:
        for name in sdist or ["src/codeithax/__init__.py"]:
            info = tarfile.TarInfo(f"codeithax-{V}/{name}")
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
    (dist / "codeithax-0.0.0-py3-none-any.whl").write_bytes((dist / f"codeithax-{V}-py3-none-any.whl").read_bytes())
    assert any("expected one wheel" in p for p in check.problems(dist, V))
    assert check.main([str(dist)]) == 1
