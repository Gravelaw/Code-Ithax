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


def find_python(root: Path) -> PythonEnv | None:
    for name in (".venv", "venv", "env"):
        if (p := _venv_python(root / name)) is not None:
            return PythonEnv(p, "venv")
    own = Path(sys.prefix).resolve()
    conda = os.environ.get("CONDA_PREFIX")
    if conda and any((root / n).is_file() for n in ("environment.yml", "environment.yaml")):
        for rel in ("bin/python", "python.exe"):
            if (Path(conda) / rel).is_file() and Path(conda).resolve() != own:
                return PythonEnv(Path(conda) / rel, "conda")
    active = os.environ.get("VIRTUAL_ENV")
    if active and Path(active).resolve() != own and (p := _venv_python(Path(active))) is not None:
        return PythonEnv(p, "active")
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found and Path(found).resolve().parent.parent != own:
            return PythonEnv(Path(found), "path")
    return None
