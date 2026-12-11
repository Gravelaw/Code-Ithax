from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
# Sample projects hold their own tests (tests/fixtures/g2/pytest): they are run on purpose, not collected.
collect_ignore_glob = ["fixtures/*"]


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


def make_venv(root: Path) -> Path:
    """A virtual environment in ``root/.venv`` whose interpreter runs this one, with its packages (pytest)
    on the path. POSIX: a shell wrapper. Windows: a copy of the venv launcher with a ``.pth`` file."""
    import site
    import sys

    venv = root / ".venv"
    if sys.platform == "win32":
        (venv / "Scripts").mkdir(parents=True)
        shutil.copy2(Path(sys.prefix) / "pyvenv.cfg", venv / "pyvenv.cfg")
        py = venv / "Scripts" / "python.exe"
        shutil.copy2(sys.executable, py)
        packages = venv / "Lib" / "site-packages"
        packages.mkdir(parents=True)
        (packages / "codeithax_test_env.pth").write_text("\n".join(site.getsitepackages()) + "\n")
        return py
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr\n")
    py = venv / "bin" / "python"
    py.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    py.chmod(0o755)
    return py
