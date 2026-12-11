"""Read-only graph queries over documented views of index.db (query_graph, ADR-51 addendum 2).

A query is one SQL SELECT that reads only the views below. It runs on a connection of its own that opens
index.db read-only (never state.db, which holds notes and approvals), with ``query_only`` set, an
authorizer that allows only reads of the views (and of the tables those views read), an allowlist of
functions and recursive CTEs, a time limit and a row cap.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError

VIEWS: dict[str, str] = {
    "v_symbols": "id, kind, name, qualname, parent_id, path, lang, start_line, end_line, signature, is_test",
    "v_edges": "src, dst, kind, confidence, resolver, state (active|disputed), site_count",
    "v_files": "path, lang, subproject, size, loc_code, loc_comment, loc_blank, is_test_file, is_generated, state",
    "v_entry_points": "id, kind (main|cli|route|test), framework, detail, declared_path, declared_line",
}
# fmt: off
FUNCTIONS = frozenset({
    "count", "sum", "total", "min", "max", "avg", "group_concat", "string_agg", "length", "lower", "upper",
    "substr", "substring", "instr", "replace", "trim", "ltrim", "rtrim", "coalesce", "ifnull", "iif", "nullif",
    "abs", "round", "like", "glob", "printf", "format", "typeof", "hex", "quote", "char", "unicode", "sign",
    "json", "json_object", "json_array", "json_group_array", "json_group_object", "json_extract",
    "row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value", "ntile",
})
# fmt: on
MAX_ROWS = 1000
_OK, _DENY = sqlite3.SQLITE_OK, sqlite3.SQLITE_DENY
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_WORDS = re.compile(r'"((?:[^"]|"")*)"|`([^`]*)`|\[([^\]]*)\]|([A-Za-z_][A-Za-z0-9_]*)')


def _authorizer(action: int, a: str | None, b: str | None, db: str | None, inner: str | None) -> int:
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return _OK
    if action == sqlite3.SQLITE_READ:
        # A view, or a table one of the views reads; or no column at all (count(*), a CTE's rows), which reads
        # no values. Tables are never named directly: run_query refuses their names first.
        return _OK if a in VIEWS or inner in VIEWS or b == "" else _DENY
    if action == sqlite3.SQLITE_FUNCTION:
        return _OK if (b or "").lower() in FUNCTIONS else _DENY
    return _DENY


def _names(sql: str) -> set[str]:
    """Identifiers in ``sql``, quoted ones unquoted, outside string literals, lower-cased."""
    out: set[str] = set()
    for m in _WORDS.finditer(_STRINGS.sub("''", sql)):
        word = next(g for g in m.groups() if g is not None)
        out.add(word.replace('""', '"').lower())
    return out


def run_query(index_path: Path, sql: str, limit: int = 100, seconds: float = 2.0) -> dict[str, Any]:
    """Run one SELECT over the views: ``columns``, up to ``limit`` ``rows`` (at most 1,000), and whether
    more were left (``truncated``). Refused (``bad_request``) when it names a table of index.db rather
    than a view, reads anything else, calls a function off the list, is not a single SELECT, or runs
    longer than ``seconds``."""
    limit = max(1, min(limit, MAX_ROWS))
    conn = sqlite3.connect(f"{index_path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    try:
        conn.execute("PRAGMA query_only=ON")
        tables = {str(r[0]).lower() for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        named = sorted(_names(sql) & (tables | {"sqlite_master", "sqlite_schema", "sqlite_temp_master"}))
        if named:
            raise CodeIthaxError("bad_request", f"query the views ({', '.join(VIEWS)}), not the table {named[0]}")
        deadline = time.monotonic() + seconds
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        conn.set_authorizer(_authorizer)
        try:
            cur = conn.execute(sql)
            if cur.description is None:
                raise CodeIthaxError("bad_request", "query_graph runs one SELECT")
            rows = cur.fetchmany(limit + 1)
        except sqlite3.OperationalError as e:
            if time.monotonic() > deadline:
                raise CodeIthaxError("bad_request", f"query ran over {seconds:g} s") from None
            raise CodeIthaxError("bad_request", f"query refused: {e}") from None
        except (sqlite3.DatabaseError, sqlite3.ProgrammingError, sqlite3.Warning) as e:
            raise CodeIthaxError("bad_request", f"query refused: {e}") from None
        columns = [d[0] for d in cur.description]
    finally:
        conn.close()
    return {
        "columns": columns,
        "rows": [[v.hex() if isinstance(v, bytes) else v for v in r] for r in rows[:limit]],
        "truncated": len(rows) > limit,
    }
