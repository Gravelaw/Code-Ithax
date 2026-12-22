"""Files Code-Ithax keeps in the project for git to carry (``.codeithax/notes``, ``.codeithax/views``). A cloned
repository chooses what these paths are, so a link in them is never followed, for reading or writing."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from codeithax.core.logging import get_logger

log = get_logger("repo_files")


def safe_folder(root: Path, folder: Path) -> Path | None:
    """``root``/``folder``, or None when a part of ``folder`` is a link or it leads out of ``root``."""
    root = root.resolve()
    path = root
    for part in folder.parts:
        path = path / part
        if path.is_symlink():
            log.warning("folder not used: %s is a link", path)
            return None
    if path.exists() and not path.resolve().is_relative_to(root):
        return None
    return path


def write(folder: Path, name: str, data: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=folder)  # a new file: never a link's target
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, folder / name)  # replaces a link there, never writes through it; never half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read(path: Path, most: int) -> bytes | None:
    """The file's bytes, or None when it is a link, no plain file, larger than ``most`` or unreadable."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > most:
            return None
        return path.read_bytes()
    except OSError:
        return None
