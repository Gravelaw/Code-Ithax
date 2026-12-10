"""Start the user's own editor command (NAV-03, ADR-29). No shell, a filtered environment, detached:
the editor outlives the request and its output is not kept."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from codeithax.runner.limits import safe_env

# What a desktop editor needs to find the user's display and session; nothing else is passed on.
GUI_ENV = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "LANG")
# Windows runs a .bat or .cmd program through cmd.exe, and Python does not escape cmd's own
# metacharacters in its arguments: a file name holding one could run a command of the repository's.
_BATCH = (".bat", ".cmd")
_CMD_META = re.compile(r'[&|<>^%!"()\r\n]')


def resolve(program: str, path_var: str | None) -> str:
    """The program as an absolute path, looked up only in the absolute entries of ``path_var``: an
    empty or relative entry would depend on the server's own working folder."""
    if os.path.isabs(program):
        return program
    if os.sep in program or (os.altsep and os.altsep in program):
        raise OSError(f"{program!r} must be a bare program name or an absolute path")
    # Our own lookup: shutil.which on Windows also tries the current folder first.
    windows = sys.platform == "win32"
    exts = [""]
    if windows and not os.path.splitext(program)[1]:
        exts = [e.lower() for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
    for d in (d for d in (path_var or "").split(os.pathsep) if d and os.path.isabs(d)):
        for ext in exts:
            cand = os.path.join(d, program + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    raise FileNotFoundError(f"{program!r} is not on PATH")


def check_batch(program: str, args: Sequence[str], windows: bool) -> None:
    """Refuse to hand cmd.exe an argument it would read as a command (Windows batch programs only)."""
    if windows and program.lower().endswith(_BATCH) and any(_CMD_META.search(a) for a in args):
        raise OSError(f"{os.path.basename(program)} is a batch file and an argument holds a cmd metacharacter")


def launch(argv: Sequence[str]) -> None:
    """Start ``argv`` and return without waiting. Raises OSError when it cannot start. It starts in the
    user's home folder, never the workspace: cmd.exe, DLL loading and editors' own start-up files look
    in the working folder, so a repository could otherwise slip its own code in."""
    windows = sys.platform == "win32"
    env = safe_env({k: v for k in GUI_ENV if (v := os.environ.get(k))})
    program = resolve(argv[0], env.get("PATH"))
    check_batch(program, argv[1:], windows)
    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: the editor is not tied to the server's console
    flags = 0x00000008 | 0x00000200 if windows else 0
    subprocess.Popen(  # argv from the user's own setting, never a shell
        [program, *argv[1:]],
        cwd=Path.home(),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=not windows,
    )
