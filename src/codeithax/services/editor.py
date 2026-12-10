"""Open a symbol in the user's editor (NAV-03, ADR-29).

The server builds links that the browser opens (VS Code's ``vscode://file`` and JetBrains'
``idea://open``), so the common editors need nothing set up. A custom command is an argument list
with ``{path}``, ``{line}`` and ``{column}`` placeholders (``{{`` for a literal brace), kept in the
workspace's state.db settings.
Only the user sets it, through the token-checked local API (never through MCP), and the server runs
it without a shell and with a filtered environment. Opening a file runs no project code, so no
workspace trust is needed; the path is always an indexed file under the workspace root.
"""

from __future__ import annotations

import json
import string
from pathlib import Path
from typing import Any
from urllib.parse import quote

from codeithax.core.errors import CodeIthaxError
from codeithax.runner import editor
from codeithax.store.repo import Store

SETTING = "editor.command"
PLACEHOLDERS = frozenset({"path", "line", "column"})
MAX_ARGS, MAX_ARG = 32, 1024


def _target(root: Path, store: Store, symbol_id: str) -> tuple[Path, int, int]:
    sym = store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    full = (root / sym.path).resolve()
    if not full.is_relative_to(root.resolve()):
        raise CodeIthaxError("bad_request", "path leads outside the workspace root")
    return full, sym.start_line, 1


def _fields(arg: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(arg) if f is not None}


def get_command(store: Store) -> list[str]:
    raw = store.get_setting(SETTING)
    return list(json.loads(raw)) if raw else []


def check_command(argv: Any) -> list[str]:
    """The command as stored: a list of strings whose first item names the program, with only the
    known placeholders. An empty list removes the command."""
    if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise CodeIthaxError("bad_request", "command must be a list of strings")
    if not argv:
        return []
    if len(argv) > MAX_ARGS or any(len(a) > MAX_ARG for a in argv) or not argv[0].strip():
        raise CodeIthaxError("bad_request", f"command takes 1 to {MAX_ARGS} items, the first naming a program")
    for a in argv:
        try:
            names = _fields(a)
        except ValueError as e:
            raise CodeIthaxError("bad_request", f"bad placeholder in {a!r}: {e}") from None
        if names - PLACEHOLDERS:
            raise CodeIthaxError("bad_request", f"unknown placeholder in {a!r}: use {{path}}, {{line}} or {{column}}")
    if "{" in argv[0]:
        raise CodeIthaxError("bad_request", "the program name cannot hold a placeholder")
    return list(argv)


def set_command(store: Store, argv: Any) -> dict[str, Any]:
    checked = check_command(argv)
    store.set_setting(SETTING, json.dumps(checked))
    return {"command": checked}


def links(root: Path, store: Store, symbol_id: str) -> dict[str, Any]:
    full, line, column = _target(root, store, symbol_id)
    path = full.as_posix()
    return {
        "path": str(full),
        "line": line,
        "column": column,
        "links": {
            "vscode": f"vscode://file/{quote(path.lstrip('/'), safe='/:')}:{line}:{column}",
            "jetbrains": f"idea://open?file={quote(path, safe='')}&line={line}&column={column}",
        },
        "command": bool(get_command(store)),
    }


def open_symbol(root: Path, store: Store, symbol_id: str) -> dict[str, Any]:
    argv = get_command(store)
    if not argv:
        raise CodeIthaxError("conflict", "no editor command is set for this workspace")
    full, line, column = _target(root, store, symbol_id)
    values = {"path": str(full), "line": line, "column": column}
    args = [a.format(**values) for a in argv]
    if not any("path" in _fields(a) for a in argv):
        args.append(str(full))  # a command without {path} gets the file as its last argument
    try:
        editor.launch(args, root)
    except OSError as e:
        raise CodeIthaxError("unsupported", f"cannot start {args[0]!r}: {e.strerror or e}") from None
    return {"launched": True, "path": str(full), "line": line}
