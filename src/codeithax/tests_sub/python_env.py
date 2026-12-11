"""Find the project's own Python interpreter (TEST-08). Facts only: nothing here runs it.

Tests never run in Code-Ithax's interpreter. In order: a virtual environment folder in the project
(``.venv``, which uv and Poetry's in-project setting create, then ``venv`` and ``env``); the conda
environment the server was started in, when the project has an ``environment.yml``; the virtual
environment the server was started in, when it is not Code-Ithax's own; then ``python3`` or ``python``
on PATH.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class PythonEnv:
    python: Path
    how: str  # venv | conda | active | path


def _venv_python(folder: Path) -> Path | None:
    for rel in ("bin/python", "Scripts/python.exe"):
        p = folder / rel
        if p.is_file() and (folder / "pyvenv.cfg").is_file():
            return p
    return None


def _ours(python: Path) -> bool:
    """Whether ``python`` is Code-Ithax's own interpreter: ours, or one in our environment's own scripts
    folder. A venv's python is a link to the base interpreter, so paths are compared as given, never
    resolved; an environment nested below ours (a conda env under the base) is not ours."""
    here = Path(os.path.abspath(python))
    own = Path(os.path.abspath(sys.prefix))
    return here == Path(os.path.abspath(sys.executable)) or here.parent in (own / "bin", own / "Scripts", own)


def find_python(root: Path) -> PythonEnv | None:
    for name in (".venv", "venv", "env"):
        if (p := _venv_python(root / name)) is not None and not _ours(p):
            return PythonEnv(p, "venv")
    conda = os.environ.get("CONDA_PREFIX")
    if conda and any((root / n).is_file() for n in ("environment.yml", "environment.yaml")):
        for rel in ("bin/python", "python.exe"):
            if (Path(conda) / rel).is_file() and not _ours(Path(conda) / rel):
                return PythonEnv(Path(conda) / rel, "conda")
    active = os.environ.get("VIRTUAL_ENV")
    if active and (p := _venv_python(Path(active))) is not None and not _ours(p):
        return PythonEnv(p, "active")
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for name in ("python3", "python", "python.exe"):
            found = shutil.which(name, path=folder) if folder else None
            if found and not _ours(Path(found)):
                return PythonEnv(Path(found), "path")
    return None
