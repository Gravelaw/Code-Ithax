"""Where Code-Ithax keeps its files. Indexes live outside the repo by default, so network
and WSL ``/mnt/c`` folders never hold a WAL database (principal-engineer review, gap 4)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def home() -> Path:
    env = os.environ.get("CODEITHAX_HOME")
    return Path(env).expanduser() if env else Path.home() / ".codeithax"


def workspace_key(root: Path) -> str:
    real = os.path.normcase(str(root.resolve()))
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:16]


def workspace_data_dir(root: Path) -> Path:
    return home() / "workspaces" / workspace_key(root)


def logs_dir() -> Path:
    return home() / "logs"


def runtime_dir() -> Path:
    """User-only folder for the discovery file (port and token)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    d = Path(base) / "codeithax" if base else home() / "run"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        d.chmod(0o700)
    except OSError:
        pass
    return d
