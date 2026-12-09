from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own ~/.codeithax and runtime folder."""
    home = tmp_path / "home"
    monkeypatch.setenv("CODEITHAX_HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    return home


@pytest.fixture
def py_small(tmp_path: Path) -> Path:
    """A writable copy of the small Python fixture project."""
    dest = tmp_path / "py_small"
    shutil.copytree(FIXTURES / "py_small", dest)
    return dest
