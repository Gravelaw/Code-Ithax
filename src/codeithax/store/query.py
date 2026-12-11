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
_TOKENS = re.compile(
    r"--[^\n]*|/\*.*?(?:\*/|\Z)"  # comments: skipped
    r'|"((?:[^"]|"")*)"?|`([^`]*)`?|\[([^\]]*)\]?|([A-Za-z_][A-Za-z0-9_$]*)|\'((?:[^\']|\'\')*)\'?|(\S)',
    re.DOTALL,
)
MAX_LENGTH = 1_000_000  # bytes in one string or blob the query makes
MAX_BYTES = 8_000_000  # text and blob bytes in all the rows returned: past it the result is cut


def _shown_tables(conn: sqlite3.Connection) -> set[str]:
    """Tables the views read. SQLite flattens a count over a view into a column-less read of them, so the
    authorizer allows those reads; a table no view reads (``meta``, ``sqlite_master``) stays refused."""
    seen: set[str] = set()

    def note(action: int, a: str | None, b: str | None, db: str | None, inner: str | None) -> int:
        if action == sqlite3.SQLITE_READ and a:
            seen.add(a.lower())
        return _OK

    conn.set_authorizer(note)
    try:
        for view in VIEWS:
            conn.execute(f"SELECT * FROM {view} LIMIT 0").fetchall()  # names from VIEWS, never from the query
    finally:
        conn.set_authorizer(None)
    return seen - set(VIEWS)


def _authorizer(tables: set[str], shown: set[str]) -> Any:
    def check(action: int, a: str | None, b: str | None, db: str | None, inner: str | None) -> int:
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return _OK
        if action == sqlite3.SQLITE_READ:
            # A view, or a table one of the views reads on its behalf (CTEs named like views are refused
            # first). No column at all (count(*)): of a CTE, or of a table a view reads, never of another.
            if a in VIEWS or inner in VIEWS:
                return _OK
            name = (a or "").lower()
            return _OK if b == "" and (name in shown or name not in tables) else _DENY
        if action == sqlite3.SQLITE_FUNCTION:
            return _OK if (b or "").lower() in FUNCTIONS else _DENY
        return _DENY

    return check


_ID, _STR, _PUNCT = "id", "str", "punct"


def _tokens(sql: str) -> list[tuple[str, str]]:
    """(text, kind) for each token outside comments: identifiers unquoted and lower-cased, string literals
    unquoted and lower-cased (SQLite takes ``'name'`` where a name goes), and punctuation."""
    out: list[tuple[str, str]] = []
    for m in _TOKENS.finditer(sql):
        word = next((g for g in m.groups()[:4] if g is not None), None)
        if word is not None:
            out.append((word.replace('""', '"').lower(), _ID))
        elif m.group(5) is not None:
            out.append((m.group(5).replace("''", "'").lower(), _STR))
        elif m.group(6) is not None:
            out.append((m.group(6), _PUNCT))
    return out


def _defines(toks: list[tuple[str, str]], n: int) -> bool:
    """Whether the tokens from ``n`` on (after a name) define it: ``[(columns)] AS [NOT] [MATERIALIZED] (``,
    as a CTE or a window is defined."""
    if n < len(toks) and toks[n] == ("(", _PUNCT):  # a CTE's column list
        depth = 0
        while n < len(toks):
            depth += {"(": 1, ")": -1}.get(toks[n][0], 0) if toks[n][1] == _PUNCT else 0
            n += 1
            if depth == 0:
                break
    if n < len(toks) and toks[n] == ("as", _ID):
        n += 1
        while n < len(toks) and toks[n] in (("not", _ID), ("materialized", _ID)):
            n += 1
        return n < len(toks) and toks[n] == ("(", _PUNCT)
    return False


def _refused(sql: str, tables: set[str]) -> str | None:
    """A reason to refuse ``sql`` before it runs: it names a table rather than a view, or defines a CTE or
    window named like a view, whose reads the authorizer would take for the view's own.

    An identifier names a table anywhere but as an ``AS`` alias. A string names one wherever a table may
    stand, as SQLite takes a string there as a name: after ``FROM``, ``JOIN`` or a dot, and after any comma
    or ``(`` outside a value list (select lists and ``GROUP BY`` included: clauses are not told apart by
    keywords, which a quoted alias such as ``"where"`` would fool). A join through one would compare its
    columns unseen by the authorizer (``USING``, ``NATURAL``). Inside the parentheses of an ``IN`` list or
    a function call a string is a value (``kind IN ('imports')``), unless a ``SELECT`` starts there."""
    toks = _tokens(sql)
    table_ctx = [True]  # per parenthesis depth: whether a table can stand after a comma or "(" there
    for k, (word, kind) in enumerate(toks):
        before = toks[k - 1] if k else None
        if kind == _PUNCT:
            if word == "(":
                opens_table = before in (("from", _ID), ("join", _ID)) or (
                    before in ((",", _PUNCT), ("(", _PUNCT)) and table_ctx[-1]
                )
                table_ctx.append(opens_table)
            elif word == ")" and len(table_ctx) > 1:
                table_ctx.pop()
            continue
        if kind == _ID and word == "select":
            table_ctx[-1] = True
        if word in tables:
            if kind == _ID:
                named = before != ("as", _ID)
            else:
                named = before in (("from", _ID), ("join", _ID), (".", _PUNCT)) or (
                    before in ((",", _PUNCT), ("(", _PUNCT)) and table_ctx[-1]
                )
            if named:
                return f"query the views ({', '.join(VIEWS)}), not the table {word}"
        if word in VIEWS and _defines(toks, k + 1):
            return f"{word} names a view: give the CTE another name"
    return None


def run_query(index_path: Path, sql: str, limit: int = 100, seconds: float = 2.0) -> dict[str, Any]:
    """Run one SELECT over the views: ``columns``, up to ``limit`` ``rows`` (at most 1,000), and whether
    more were left (``truncated``). Refused (``bad_request``) when it names a table of index.db rather
    than a view, reads anything else, calls a function off the list, is not a single SELECT, or runs
    longer than ``seconds``."""
    limit = max(1, min(limit, MAX_ROWS))
    conn = sqlite3.connect(f"{index_path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_LENGTH)
        tables = {str(r[0]).lower() for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        tables |= {"sqlite_master", "sqlite_schema", "sqlite_temp_master"}
        shown = _shown_tables(conn)
        reason = _refused(sql, tables)
        if reason:
            raise CodeIthaxError("bad_request", reason)
        deadline = time.monotonic() + seconds
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 500)
        conn.set_authorizer(_authorizer(tables, shown))
        try:
            cur = conn.execute(sql)
            if cur.description is None:
                raise CodeIthaxError("bad_request", "query_graph runs one SELECT")
            rows: list[tuple[Any, ...]] = []
            size, cut = 0, False
            for row in cur:  # one at a time, so that neither the clock nor the size cap waits on a batch
                size += sum(len(v) for v in row if isinstance(v, (str, bytes)))
                if len(rows) == limit or size > MAX_BYTES:
                    cut = True
                    break
                rows.append(row)
                if time.monotonic() > deadline:
                    raise sqlite3.OperationalError("interrupted")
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
        "rows": [[v.hex() if isinstance(v, bytes) else v for v in r] for r in rows],
        "truncated": cut,
    }
