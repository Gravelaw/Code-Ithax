"""The user's own editor command (NAV-03, ADR-29), kept in ``~/.codeithax/editor.json`` next to
``trust.json``. Only the CLI writes it (``codeithax editor set``): no HTTP route and no MCP tool can, so
holding the server's session token is not enough to choose a program that the server will start.
"""

from __future__ import annotations

import json
import string
import threading
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import home

PLACEHOLDERS = frozenset({"path", "line", "column"})
MAX_ARGS, MAX_ARG = 32, 1024
_lock = threading.Lock()


def _file() -> Path:
    return home() / "editor.json"


def fields(arg: str) -> set[str]:
    """The placeholders an argument names."""
    return {f for _, f, _, _ in string.Formatter().parse(arg) if f is not None}


def check_command(argv: Any) -> list[str]:
    """The command as stored: a list of strings whose first item names the program, with only the
    plain placeholders ``{path}``, ``{line}`` and ``{column}`` (no format spec or conversion). An empty
    list removes the command."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise CodeIthaxError("bad_request", "command must be a list of strings")
    if not argv:
        return []
    if len(argv) > MAX_ARGS or any(len(a) > MAX_ARG for a in argv) or not argv[0].strip():
        raise CodeIthaxError("bad_request", f"command takes 1 to {MAX_ARGS} items, the first naming a program")
    if "{" in argv[0] or "}" in argv[0]:
        raise CodeIthaxError("bad_request", "the program name cannot hold a placeholder")
    for a in argv:
        try:
            parts = [(f, spec, conv) for _, f, spec, conv in string.Formatter().parse(a) if f is not None]
        except ValueError as e:
            raise CodeIthaxError("bad_request", f"bad placeholder in {a!r}: {e}") from None
        for f, spec, conv in parts:
            if f not in PLACEHOLDERS or spec or conv:
                raise CodeIthaxError(
                    "bad_request", f"unknown placeholder in {a!r}: use {{path}}, {{line}} or {{column}}"
                )
    return list(argv)


def load_command() -> list[str]:
    """The stored command, or [] when none is set or the file is unreadable or invalid."""
    try:
        return check_command(json.loads(_file().read_text("utf-8")).get("command"))
    except (OSError, ValueError, AttributeError, CodeIthaxError):
        return []


def save_command(argv: Any) -> list[str]:
    checked = check_command(argv)
    with _lock:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps({"command": checked}, indent=2), "utf-8")
        tmp.replace(f)
    return checked
