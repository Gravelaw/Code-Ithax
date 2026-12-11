"""Find the project's own Python interpreter (TEST-08). Facts only: nothing here runs it.

Tests never run in Code-Ithax's interpreter. In order: a virtual environment folder in the project
(``.venv``, which uv and Poetry's in-project setting create, then ``venv`` and ``env``); a uv project's
``UV_PROJECT_ENVIRONMENT``; a Poetry project's environment in Poetry's own folder; the conda environment
an ``environment.yml`` names, else the one the server was started in when the project has that file; the
virtual environment the server was started in, when it is not Code-Ithax's own; then ``python3`` or
``python`` on PATH. Nothing is run to find them (no ``poetry env info``): a tool's config could.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class PythonEnv:
    python: Path
    how: str  # venv | uv | poetry | conda | active | path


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


def _conda_python(prefix: Path) -> Path | None:
    for rel in ("bin/python", "python.exe"):
        if (prefix / rel).is_file() and not _ours(prefix / rel):
            return prefix / rel
    return None


def _poetry_dirs() -> list[Path]:
    """Where Poetry keeps environments: ``POETRY_VIRTUALENVS_PATH``, else ``virtualenvs`` in its cache
    folder (``POETRY_CACHE_DIR``, or the platform's user cache folder)."""
    if v := os.environ.get("POETRY_VIRTUALENVS_PATH"):
        return [Path(v).expanduser()]
    if v := os.environ.get("POETRY_CACHE_DIR"):
        return [Path(v).expanduser() / "virtualenvs"]
    home = Path.home()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "pypoetry" / "Cache"
    elif sys.platform == "darwin":
        base = home / "Library" / "Caches" / "pypoetry"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "pypoetry"
    return [base / "virtualenvs"]


def _poetry_python(root: Path) -> Path | None:
    """A Poetry project's environment outside the project: ``<name>-<8 characters of the base64 SHA-256 of
    the project path>-py<version>``, as Poetry names it. The newest Python wins when there are several."""
    try:
        meta = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    tool, project = meta.get("tool"), meta.get("project")  # the repository's file: any shape
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    name = poetry.get("name") if isinstance(poetry, dict) else None
    name = name or (project.get("name") if isinstance(project, dict) else None)
    if not isinstance(name, str) or not ((root / "poetry.lock").is_file() or isinstance(poetry, dict)):
        return None
    canonical = re.sub(r"[-_.]+", "-", name).lower()  # the package name as Poetry canonicalizes it
    clean = re.sub(r'[ $`!*@"\\\r\n\t]', "_", canonical)[:42]
    digest = hashlib.sha256(os.path.normcase(os.path.realpath(root)).encode()).digest()
    stem = f"{clean}-{base64.urlsafe_b64encode(digest).decode()[:8]}-py"
    for folder in _poetry_dirs():
        try:
            envs = sorted(
                (p for p in folder.iterdir() if p.name.startswith(stem)),
                key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.name[len(stem) :])),
                reverse=True,
            )
        except OSError:
            continue
        for env in envs:
            if (p := _venv_python(env)) is not None and not _ours(p):
                return p
    return None


def _conda_named(root: Path) -> Path | None:
    """The environment an ``environment.yml`` names (``name:``), in the ``envs`` folder of the conda
    install the server knows of (``CONDA_EXE``, ``CONDA_PREFIX``) or of the usual installs in the home
    folder."""
    for f in ("environment.yml", "environment.yaml"):
        try:
            m = re.search(r"^name:\s*['\"]?([\w.+-]+)", (root / f).read_text("utf-8"), re.MULTILINE)
        except OSError:
            continue
        if m is None:
            return None
        bases: list[Path] = []
        if exe := os.environ.get("CONDA_EXE"):
            bases.append(Path(exe).parent.parent)
        if prefix := os.environ.get("CONDA_PREFIX"):
            p = Path(prefix)
            bases.append(p.parent.parent if p.parent.name == "envs" else p)
        home = Path.home()
        bases += [home / ".conda"] + [home / n for n in ("miniforge3", "mambaforge", "miniconda3", "anaconda3")]
        for base in bases:
            if (found := _conda_python(base / "envs" / m.group(1))) is not None:
                return found
        return None
    return None


def find_python(root: Path) -> PythonEnv | None:
    for name in (".venv", "venv", "env"):
        if (p := _venv_python(root / name)) is not None and not _ours(p):
            return PythonEnv(p, "venv")
    uv_env = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if uv_env and (root / "uv.lock").is_file():
        uv_dir = Path(uv_env) if os.path.isabs(uv_env) else root / uv_env
        if (p := _venv_python(uv_dir)) is not None and not _ours(p):
            return PythonEnv(p, "uv")
    if (p := _poetry_python(root)) is not None:
        return PythonEnv(p, "poetry")
    if (p := _conda_named(root)) is not None:
        return PythonEnv(p, "conda")
    conda = os.environ.get("CONDA_PREFIX")
    has_file = any((root / n).is_file() for n in ("environment.yml", "environment.yaml"))
    if conda and has_file and (p := _conda_python(Path(conda))) is not None:
        return PythonEnv(p, "conda")
    active = os.environ.get("VIRTUAL_ENV")
    if active and (p := _venv_python(Path(active))) is not None and not _ours(p):
        return PythonEnv(p, "active")
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        for name in ("python3", "python", "python.exe"):
            found = shutil.which(name, path=folder) if folder else None
            if found and not _ours(Path(found)):
                return PythonEnv(Path(found), "path")
    return None
