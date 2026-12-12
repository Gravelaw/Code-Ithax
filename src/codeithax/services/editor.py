"""Open a symbol in the user's editor (NAV-03, ADR-30).

The server builds links that the browser opens (VS Code's ``vscode://file`` and JetBrains'
``idea://open``), so the common editors need nothing set up. A custom command is an argument list
with ``{path}``, ``{line}`` and ``{column}`` placeholders, set only with the CLI
(``core/editor_config.py``); the server reads it and runs it without a shell and with a filtered
environment. Opening a file runs no project code, so no workspace trust is needed; the path is always
an indexed file under the workspace root.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from codeithax.core import editor_config
from codeithax.core.errors import CodeIthaxError
from codeithax.runner import editor
from codeithax.store.repo import Store


def _target(root: Path, store: Store, symbol_id: str = "", path: str = "") -> tuple[Path, int, int]:
    """(absolute file, line, column) of a symbol, or of an indexed file's first line. ``path`` is
    already checked to be workspace-relative without ``..`` (``Services._relative``)."""
    if path:
        if store.file_row(path) is None:
            raise CodeIthaxError("not_found", f"no indexed file {path}")
        rel, line, col = path, 1, 0
    else:
        sym = store.get_symbol(symbol_id)
        if sym is None:
            raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
        rel, line, col = sym.path, sym.start_line, sym.start_col
        if rel.endswith(".ipynb"):
            line, col = 1, 0  # its lines count the code cells, not the JSON an editor opens (ADR-61)
    full = (root / rel).resolve()
    if not full.is_relative_to(root.resolve()):
        raise CodeIthaxError("bad_request", "path leads outside the workspace root")
    return full, line, _column(full, line, col)


def _column(path: Path, line: int, byte_col: int) -> int:
    """The 1-based character column of a 0-based byte offset on a 1-based line, as editors count
    columns; 1 when the file cannot be read or has no such line."""
    if byte_col <= 0:
        return 1
    try:
        with path.open("rb") as f:
            for n, raw in enumerate(f, start=1):
                if n == line:
                    return len(raw[:byte_col].decode("utf-8", errors="replace")) + 1
    except OSError:
        pass
    return 1


def links(root: Path, store: Store, symbol_id: str = "", path: str = "") -> dict[str, Any]:
    full, line, column = _target(root, store, symbol_id, path)
    path = full.as_posix()
    return {
        "path": str(full),
        "line": line,
        "column": column,
        "links": {
            "vscode": f"vscode://file/{quote(path.lstrip('/'), safe='/:')}:{line}:{column}",
            "jetbrains": f"idea://open?file={quote(path, safe='')}&line={line}&column={column}",
        },
        "command": bool(editor_config.load_command()),
    }


def open_symbol(root: Path, store: Store, symbol_id: str = "", path: str = "") -> dict[str, Any]:
    argv = editor_config.load_command()
    if not argv:
        raise CodeIthaxError("conflict", "no editor command is set: run `codeithax editor set -- PROGRAM ARGS`")
    full, line, column = _target(root, store, symbol_id, path)
    values = {"path": str(full), "line": line, "column": column}
    args = [a.format(**values) for a in argv]
    if not any("path" in editor_config.fields(a) for a in argv):
        args.append(str(full))  # a command without {path} gets the file as its last argument
    try:
        editor.launch(args)
    except OSError as e:
        raise CodeIthaxError("unsupported", f"cannot start {args[0]!r}: {e.strerror or e}") from None
    return {"launched": True, "path": str(full), "line": line}
