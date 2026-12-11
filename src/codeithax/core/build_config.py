"""The build command run before a workspace's C++ tests (WS-02, ADR-36), kept per workspace in its data
folder (``~/.codeithax/workspaces/<key>/build.json``), never in the repository. Only the CLI writes it
(``codeithax build set``), as for the editor command (ADR-30): holding the server's session token is
not enough to choose a program that the server will run.

No file means the default (CMake: configure when needed, then build); ``{"command": []}`` means no build.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import workspace_data_dir

MAX_ARGS, MAX_ARG = 64, 4096
_lock = threading.Lock()


def _file(root: Path) -> Path:
    return workspace_data_dir(root) / "build.json"


def check_command(argv: Any) -> list[str]:
    """A list of strings whose first item names the program; [] for no build."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise CodeIthaxError("bad_request", "command must be a list of strings")
    if argv and (len(argv) > MAX_ARGS or any(len(a) > MAX_ARG for a in argv) or not argv[0].strip()):
        raise CodeIthaxError("bad_request", f"command takes 1 to {MAX_ARGS} items, the first naming a program")
    if any("\0" in a for a in argv):
        raise CodeIthaxError("bad_request", "an argument holds a NUL character")
    if argv and not os.path.isabs(argv[0]) and (os.sep in argv[0] or (os.altsep and os.altsep in argv[0])):
        raise CodeIthaxError("bad_request", "the program must be a bare name on PATH or an absolute path")
    return list(argv)


def load_command(root: Path) -> list[str] | None:
    """The workspace's build command, [] for none, or None for the default (also when the file is
    unreadable or invalid)."""
    try:
        return check_command(json.loads(_file(root).read_text("utf-8"))["command"])
    except (OSError, ValueError, KeyError, TypeError, CodeIthaxError):
        return None


def save_command(root: Path, argv: Any) -> list[str] | None:
    """Store ``argv`` ([] for no build), or go back to the default when it is None."""
    checked = None if argv is None else check_command(argv)
    with _lock:
        f = _file(root)
        if checked is None:
            f.unlink(missing_ok=True)
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"command": checked}, indent=2), "utf-8")
        tmp.replace(f)
    return checked
