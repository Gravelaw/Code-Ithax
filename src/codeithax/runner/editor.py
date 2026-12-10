"""Start the user's own editor command (NAV-03, ADR-29). No shell, a filtered environment, detached:
the editor outlives the request and its output is not kept."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from codeithax.runner.limits import safe_env

# What a desktop editor needs to find the user's display and session; nothing else is passed on.
GUI_ENV = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LANG")


def launch(argv: Sequence[str], cwd: Path) -> None:
    """Start ``argv`` in ``cwd`` and return without waiting. Raises OSError when it cannot start."""
    extra = {k: v for k in GUI_ENV if (v := os.environ.get(k))}
    windows = sys.platform == "win32"
    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: the editor is not tied to the server's console
    flags = 0x00000008 | 0x00000200 if windows else 0
    subprocess.Popen(  # argv from the user's own setting, never a shell
        list(argv),
        cwd=cwd,
        env=safe_env(extra),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=not windows,
    )
