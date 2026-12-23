"""The store layer: every read and write of the workspace databases goes through here."""

from __future__ import annotations

import builtins
import hashlib
import json
import re
import sqlite3
import sys
import threading
import zlib
from array import array
from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, NamedTuple

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.core.models import Confidence, EdgeKind, FileFacts, Resolver, Router, SymbolKind
from codeithax.store.db import open_reader, open_workspace_db
from codeithax.store.query import run_query
from codeithax.store.routes import served_routes, wanted_requests
from codeithax.store.test_links import wanted_links

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def words(*names: str) -> str:
    """Identifier parts for search: "HTTPServer.total_area2" -> "http server total area 2"."""
    out: dict[str, None] = {}
    for name in names:
        for part in re.split(r"[^0-9A-Za-z]+", name):
            for w in _WORD.findall(part):
                out[w.lower()] = None
    return " ".join(out)


_RARE_EDGES = {EdgeKind.TESTS: "edges_tests", EdgeKind.COVERS: "edges_covers"}  # their partial indexes


def _first(rows: list[sqlite3.Row]) -> sqlite3.Row | None:
    return rows[0] if rows else None


# refs.hidden: what a ref is while no target is bound. A receiver is what a method is called on, by an imported
# name (Reference.receiver): only the import tier binds it, and only to a variable.
RECEIVER = 2
_REQUEST = 3  # a web request (`api.GET("/users")`): its method is no name to look for in the project
_HOW = {0: None, 1: "hidden", RECEIVER: "receiver", _REQUEST: "request"}
_UNBOUND = "CASE hidden WHEN 1 THEN 'hidden' WHEN 2 THEN 'receiver' WHEN 3 THEN 'request' END"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


_CONCEPT_KINDS = (
    SymbolKind.MODULE, SymbolKind.CLASS, SymbolKind.STRUCT, SymbolKind.INTERFACE, SymbolKind.ENUM,
    SymbolKind.TYPE_ALIAS, SymbolKind.FUNCTION, SymbolKind.METHOD,
)  # fmt: skip
_EDGE_NAMES = {int(k): k.name.lower() for k in EdgeKind}
_CONFIDENCE_NAMES = {int(c): c.name.lower() for c in Confidence}
_RESOLVER_NAMES = {int(r): r.name.lower() for r in Resolver}
_SYMBOL_NAMES = {int(k): k.name.lower() for k in SymbolKind}
# A coverage row (alias ``cl``) is fresh while the file of its symbol (alias ``f``) has the content it was
# measured against: its lines are positions in that content (ADR-34 addendum 3). A row measured before
# hashes were kept (NULL) is stale.
_FRESH = "cl.file_hash = f.content_hash"
# An evidence row (alias ``ev`` of edge ``e``) is a site of its own unless it is a call seen at run time
# that confirms an edge with a site already listed at the asked confidence (``?``, ADR-35): it says that
# call ran, not that a second place calls. A run-confirmed edge whose static sites are all below the
# asked confidence still lists the confirmation.
# The code itself says so, at the confidence of the parameter: not only a test run or a stack trace that saw the
# call, nor a web request whose address is that of a route.
_NOT_CODE = f"({int(Resolver.RUNTIME)}, {int(Resolver.ROUTE)})"
_IN_CODE = f"""EXISTS (SELECT 1 FROM idx.edge_evidence o WHERE o.edge_id=e.id AND o.confidence>=?
             AND o.resolver NOT IN {_NOT_CODE})"""
_SITE = f"""(ev.resolver<>{int(Resolver.RUNTIME)} OR NOT EXISTS (SELECT 1 FROM idx.edge_evidence o
             WHERE o.edge_id=e.id AND o.resolver<>{int(Resolver.RUNTIME)} AND o.confidence>=?))"""


@dataclass(frozen=True, slots=True)
class NoteAnchor:
    """A note's anchor (NOTE-02) and its symbol in the index now."""

    id: str
    symbol: str
    fingerprint: bytes | None  # the body hash when the note was last placed
    text: str  # the symbol's text then
    state: str  # attached | moved | needs_review
    found: bool  # the index holds the symbol
    body_now: bytes | None  # its body hash now
    # the file's other symbols when it was placed, each with its fingerprint then (b"" when it had none;
    # None when not known: a stored list, from before the fingerprints were kept, gives None for each)
    peers: dict[str, bytes | None] | None
    block: dict[str, Any] | None = None  # a note on an inner block: path, text, start and end lines (ADR-49)


@dataclass(frozen=True, slots=True)
class SymbolRow:
    id: str
    kind: str
    name: str
    qualname: str
    path: str
    lang: str
    start_line: int
    end_line: int
    signature: str | None
    docstring: str | None
    parent_id: str | None
    is_test: bool
    start_col: int = 0  # 0-based byte column where the definition starts


@dataclass(frozen=True, slots=True)
class EdgeRow:
    other_id: str
    other_name: str
    other_path: str
    kind: str
    confidence: str
    resolver: str
    line: int | None
    args: str | None
    other_kind: str = ""
    other_parent: str | None = None  # the id of the class, namespace or function the other symbol is in
    disputed: bool = False  # a precise indexer looked at it and did not confirm it (IDX-07)


@dataclass(frozen=True, slots=True)
class RefRow:
    """A name used on one line, and what the index resolved it to."""

    name: str
    qualifier: str | None
    kind: str
    col: int  # 0-based byte column where the call or import starts
    target_id: str | None  # None while unresolved, or for a library name
    how: str | None  # local, import, name or precise; external for a library name
    confidence: str | None


@dataclass(frozen=True, slots=True)
class SiteRow:
    """One place that uses a symbol: the user, and the file and line of the use."""

    user_id: str
    user_name: str
    path: str
    line: int | None
    kind: str
    confidence: str
    resolver: str
    user_kind: str = ""
    lang: str = ""
    disputed: bool = False


@dataclass(frozen=True, slots=True)
class FileRow:
    """One file as the index last saw it. ``state`` is indexed, failed or skipped.

    ``error`` is the first parser error of an indexed file, or why it failed or was skipped.
    ``parse_errors`` always counts the syntax errors in the facts the index holds, which for a failed
    or skipped file are the facts from its last good index.
    """

    path: str
    lang: str
    state: str
    size: int
    mtime_ns: int
    parse_errors: int
    error: str | None
    indexed_at: str  # when the index last read the file and checked its content


@dataclass(frozen=True, slots=True)
class FileStamp:
    content_hash: bytes
    mtime_ns: int
    state: str
    size: int
    indexed_ns: int  # when the file was recorded

    # A file changed again within this long after it was read can keep its size and modification
    # time on coarse clocks, so it is read again rather than trusted (git calls these "racy").
    # indexed_ns is this machine's clock and mtime_ns the file system's; on a network file system
    # with a skewed clock the window can be too short. A changed size still forces a read.
    RACY_NS: ClassVar[int] = 2_000_000_000

    def unchanged(self, size: int, mtime_ns: int) -> bool:
        """True when the file on disk can be trusted to match what was indexed without reading it."""
        return (
            self.state == "indexed"
            and (self.size, self.mtime_ns) == (size, mtime_ns)
            and self.indexed_ns - mtime_ns >= self.RACY_NS
        )


@dataclass(frozen=True, slots=True)
class FileStatRow:
    """Line counts and symbol counts of one file, for project stats (STATS-01..03)."""

    path: str
    lang: str
    subproject: str | None
    code: int
    comment: int
    blank: int
    is_test: bool
    is_generated: bool
    kinds: dict[str, int]  # symbol kind -> count


@dataclass(frozen=True, slots=True)
class ClusterRow:
    """One stored module cluster (ADPT-01, ADR-43)."""

    id: str
    subproject: str
    name: str
    folder: str
    members: tuple[str, ...]
    input_key: str
    auto_name: str = ""  # the computed name when the user renamed the cluster, else ""
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class ClusterOverride:
    """A user's rename or pin of a module cluster, in state.db (ADR-47). ``members`` are the cluster's
    files when it was last matched: a pinned cluster keeps them, a renamed one is found again by them."""

    id: str
    subproject: str
    name: str | None
    pinned: bool
    members: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TestRow:
    """One discovered test, to store."""

    id: str
    symbol_id: str | None
    runner_id: str  # what the framework runs it by (a pytest node id)
    file: str
    line: int | None
    params: dict[str, str]
    state: str  # runnable | broken
    collect_error: str | None = None


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """What one commit did to one symbol (HIST-01, ADR-38)."""

    symbol_id: str
    rev: str
    rev_time: str
    author: str | None
    message: str | None
    change: str  # added|modified|renamed|moved|deleted
    old_symbol_id: str | None
    lines_added: int
    lines_removed: int


HISTORY_HOPS = 50  # renames and moves followed back from one symbol at most


@dataclass(frozen=True, slots=True)
class TestInfo:
    """A stored test with its last result."""

    id: str
    symbol_id: str | None
    framework: str
    runner_id: str
    file: str | None
    line: int | None
    params: dict[str, str]
    subproject: str | None
    state: str
    collect_error: str | None
    last_status: str | None
    last_duration_ms: int | None
    last_message: str | None
    last_run_at: str | None


@dataclass(frozen=True, slots=True)
class JobRow:
    id: str
    type: str
    state: str
    progress: float
    detail: str | None
    started_by: str
    created_at: str
    finished_at: str | None
    result: dict[str, Any] | None
    attempt: int


class NodeRow(NamedTuple):
    """A symbol as a graph node."""

    id: str
    name: str
    kind: str
    path: str
    parent: str | None


class LinkRow(NamedTuple):
    """An edge between two symbols by the store's integer IDs, seen from ``mine``."""

    mine: int
    other: int
    kind: str
    confidence: str
    resolver: str
    line: int | None
    disputed: bool


def _chunked[T](values: Sequence[T], size: int = 500) -> Iterator[Sequence[T]]:
    """Slices of ``values`` small enough for one ``IN (?, ...)`` list."""
    for i in range(0, len(values), size):
        yield values[i : i + size]


_CALLABLE = f"({int(SymbolKind.FUNCTION)}, {int(SymbolKind.METHOD)})"  # constants, not values
_CONTAINERS = (int(SymbolKind.NAMESPACE), int(SymbolKind.CLASS), int(SymbolKind.STRUCT))
_RUNS = f"({int(SymbolKind.FUNCTION)}, {int(SymbolKind.METHOD)}, {int(SymbolKind.TEST)})"  # code a frame runs
_FRAMES = f"({int(SymbolKind.FUNCTION)}, {int(SymbolKind.METHOD)}, {int(SymbolKind.TEST)}, {int(SymbolKind.MODULE)})"
# Symbols a name fallback may bind to: the same name in the same language (JavaScript and TypeScript are
# one, since each imports the other). A TypeScript call never lands on a Python function. A C++ function or
# method declared with no body (body_hash NULL) is passed over when a C++ function or method with the same
# qualified name and overload tag is defined. A declaration is also taken for the same function with its
# parameter types spelled another way (`std::string` and `string`) when it is the one declared overload of
# that qualified name with no definition of its tag and exactly one defined overload has no declaration of
# its tag (``_spelled``). Any other declaration counts, so a call is not bound to another overload (ADR-29).


def _tag(strs: str) -> str:
    """SQL for the overload tag (``#a1f3``) of the symbol ID in ``strs.s``, or '' when it has none. A
    symbol ID holds ``#`` only before its tag: the path and qualified name escape it (core.ids)."""
    return f"(CASE WHEN instr({strs}.s, '#') THEN substr({strs}.s, instr({strs}.s, '#')) ELSE '' END)"


def _unmatched(qual: str, body: str) -> str:
    """SQL for the distinct overload tags of C++ declarations (``body`` "IS NULL") or definitions ("IS NOT
    NULL") with the qualified name ``qual`` that have no counterpart of the same tag."""
    other = "IS NOT NULL" if body == "IS NULL" else "IS NULL"
    return f"""SELECT DISTINCT {_tag("us")} FROM idx.symbols u JOIN idx.strs us ON us.id=u.sid
                 JOIN idx.files uf ON uf.id=u.file_id
               WHERE u.qualname_sid={qual} AND u.body_hash {body} AND u.kind IN {_CALLABLE} AND uf.lang='cpp'
                 AND NOT EXISTS (SELECT 1 FROM idx.symbols v JOIN idx.strs vs ON vs.id=v.sid
                                   JOIN idx.files vf ON vf.id=v.file_id
                                 WHERE v.qualname_sid={qual} AND v.body_hash {other} AND v.kind IN {_CALLABLE}
                                   AND vf.lang='cpp' AND {_tag("vs")}={_tag("us")})"""


def _spelled(qual: str) -> str:
    """SQL: the qualified name has one declaration and one definition left unpaired by tag, taken for one
    function spelled two ways."""
    return f"""((SELECT COUNT(*) FROM ({_unmatched(qual, "IS NULL")})) = 1
                AND (SELECT COUNT(*) FROM ({_unmatched(qual, "IS NOT NULL")})) = 1)"""


# The refs nothing has answered yet, but imports: the WHERE of the index refs_open, which queries name with INDEXED BY.
_IS_OPEN = f"r.dst IS NULL AND r.how IS NULL AND r.kind<>{int(EdgeKind.IMPORTS)}"
# The symbols a name ``r`` (its ``name_sid``, and the ``lang`` of the file using it) could mean.
_SAME_LANGUAGE = f"""FROM idx.symbols s JOIN idx.files sf ON sf.id=s.file_id
                    WHERE s.name_sid=r.name_sid
                      AND (sf.lang=r.lang OR (sf.lang IN ('js', 'ts') AND r.lang IN ('js', 'ts')))
                      AND NOT (sf.lang='cpp' AND s.body_hash IS NULL
                               AND s.kind IN {_CALLABLE}
                               AND (EXISTS (SELECT 1 FROM idx.symbols d JOIN idx.files df ON df.id=d.file_id
                                            JOIN idx.strs ds ON ds.id=d.sid, idx.strs ss
                                            WHERE ss.id=s.sid
                                              AND d.name_sid=s.name_sid AND d.qualname_sid=s.qualname_sid
                                              AND d.kind IN {_CALLABLE} AND d.body_hash IS NOT NULL
                                              AND df.lang='cpp' AND {_tag("ds")}={_tag("ss")})
                                    OR {_spelled("s.qualname_sid")}))"""
# A C++ call that its own file binds to a namespace function (`helper(1)`) was picked among the overloads
# that file shows. When another file declares or defines an overload of that name the file does not show,
# the pick is a guess: its evidence is low instead of medium (ADR-29). As in the name fallback, the one
# unpaired declaration is no other overload when the one unpaired definition is in the referring file.
# ``r`` is the ref, ``t`` its target.
_UNSEEN_OVERLOAD = f"""EXISTS (
    SELECT 1 FROM idx.symbols o JOIN idx.files ofl ON ofl.id=o.file_id JOIN idx.strs os ON os.id=o.sid
    WHERE o.qualname_sid=t.qualname_sid AND o.name_sid=t.name_sid AND ofl.lang='cpp' AND o.kind IN {_CALLABLE}
      AND {_tag("os")} NOT IN (SELECT {_tag("ls")} FROM idx.symbols l JOIN idx.strs ls ON ls.id=l.sid
                               WHERE l.qualname_sid=t.qualname_sid AND l.file_id=r.file_id)
      AND NOT (o.body_hash IS NULL AND {_spelled("t.qualname_sid")}
               AND {_tag("os")} IN ({_unmatched("t.qualname_sid", "IS NULL")})
               AND EXISTS (SELECT 1 FROM idx.symbols m JOIN idx.strs ms ON ms.id=m.sid
                           WHERE m.qualname_sid=t.qualname_sid AND m.file_id=r.file_id AND m.body_hash IS NOT NULL
                             AND {_tag("ms")} IN ({_unmatched("t.qualname_sid", "IS NOT NULL")}))))"""


def _peers(stored: Any) -> dict[str, bytes | None]:
    """``anchor_peers`` as stored: a JSON object of ID -> fingerprint hex, or a list of IDs (state.db 9)."""
    if isinstance(stored, dict):
        return {str(k): bytes.fromhex(v) if isinstance(v, str) else None for k, v in stored.items()}
    return dict.fromkeys(map(str, stored))


# Type stubs: they describe code that lives elsewhere.
# languages whose calls may reach each other's names, as the name tier binds them
_LANG_FAMILY: dict[str, tuple[str, ...]] = {"js": ("js", "ts"), "ts": ("js", "ts")}
# Python's built-in names: a bare, unbound call to one (``len(x)``, ``range(3)``) is a call into Python
# itself, never a gap in the project's graph, so the unfollowed counts leave it out.
PY_BUILTINS: frozenset[str] = frozenset(n for n in dir(builtins) if not n.startswith("_"))
_STUB_FILE = "(fp.s GLOB '*.pyi' OR fp.s GLOB '*.d.ts' OR fp.s GLOB '*.d.[mc]ts')"
# A collision suffix at the end of the qualified name (`mean~2`): in a stub, an extra overload.
_OVERLOAD_SUFFIX = "(q.s GLOB '*~[0-9]' OR q.s GLOB '*~[0-9][0-9]' OR q.s GLOB '*~[0-9][0-9][0-9]')"
# an extra overload: a stub symbol with a collision suffix whose unsuffixed twin in the same file has its
# kind (a merged declaration of another kind, `interface W` + `declare var W`, is not an overload)
_FOLDED_OVERLOAD = (
    "(" + _STUB_FILE + " AND " + _OVERLOAD_SUFFIX + " AND EXISTS (SELECT 1 FROM idx.symbols o "
    "WHERE o.qualname_sid=(SELECT id FROM idx.strs WHERE s=rtrim(rtrim(q.s, '0123456789'), '~')) "
    "AND o.file_id=sy.file_id AND o.kind=sy.kind))"
)
# Search ranking ahead of the text rank (Store.search_symbols). The four ? are the query, trimmed.
_SEARCH_ORDER = (
    "CASE WHEN n.s=? OR q.s=? THEN 0 WHEN n.s=? COLLATE NOCASE OR q.s=? COLLATE NOCASE THEN 1 ELSE 2 END, "
    "(f.is_test_file OR f.is_generated OR sy.is_test OR " + _STUB_FILE + "), "
    # nested: defined inside a class or function, not a module, notebook cell or namespace
    "COALESCE((SELECT p.kind FROM idx.symbols p WHERE p.sid=sy.parent_sid) IN "
    f"({int(SymbolKind.CLASS)}, {int(SymbolKind.STRUCT)}, {int(SymbolKind.FUNCTION)}, "
    f"{int(SymbolKind.METHOD)}, {int(SymbolKind.TEST)}), 0), "
    f"sy.kind IN ({int(SymbolKind.VARIABLE)}, {int(SymbolKind.CONSTANT)}, {int(SymbolKind.IMPORT)}, "
    f"{int(SymbolKind.ATTRIBUTE)})"
)


class Store:
    """One workspace's stores. Thread-safe.

    Writes go through `tx` on the writer connection, one at a time; the indexer also reads what it has
    just written there (`_own`). Everything else (API, MCP, CLI) reads through `snapshot` on a second
    connection, so it sees committed data only, never a file the indexer has half written (IDX-06).
    """

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._closed = False
        self._conn = open_workspace_db(data_dir)
        self._lock = threading.RLock()
        self._in_tx = False
        self._reader = open_reader(data_dir)
        self._rlock = threading.RLock()
        self._rdepth = 0
        self._track_dirty_edges()
        self._str_cache: dict[str, int] = {}
        # Names of C++ functions that rewritten or removed files held, for the C++ scope tier (ADR-41).
        self._cpp_dropped: set[str] = set()
        self._cpp_quals: set[str] = set()  # C++ qualified names rewritten files held (``_settle_cpp``)

    def close(self) -> None:
        with self._rlock:
            self._closed = True
            self._reader.close()
        with self._lock:
            self._conn.close()

    def _check_open(self) -> None:
        """A request that found its workspace before it was forgotten (DELETE /ws/{ws}, ADR-71) gets the
        same answer as one after: no such workspace, never an error from a closed connection."""
        if self._closed:
            raise CodeIthaxError("not_found", "this workspace was closed")

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Reads inside the block see one commit of each file, even while an index job writes. The
        two files are snapshotted apart (each when first read, and a commit to both is not atomic in
        WAL mode), so one block should not rely on state.db and index.db agreeing.

        Blocks nest; the outermost holds the snapshot and the read lock, so keep blocks short, and
        never take the writer lock inside one or a snapshot inside a write: the two locks are only
        ever taken one at a time."""
        with self._rlock:
            self._check_open()
            outer = self._rdepth == 0
            if outer:
                self._reader.execute("BEGIN")
            self._rdepth += 1
            try:
                yield
            finally:
                self._rdepth -= 1
                if outer:
                    self._reader.execute("COMMIT")

    def _read(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        """Rows from the read connection, inside the caller's snapshot if there is one."""
        with self.snapshot():
            return self._reader.execute(sql, params).fetchall()

    def _own(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        """Rows from the writer connection: the indexer's own view, between its transactions."""
        with self._lock:
            self._check_open()
            return self._conn.execute(sql, params).fetchall()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction. A nested call joins the open one, so a batch commits once; an error
        anywhere inside rolls back the whole batch. A nested block is not a savepoint: catching its error
        inside the outer block keeps whatever it wrote before failing."""
        with self._lock:
            if self._in_tx:
                yield self._conn
                return
            self._check_open()
            self._conn.execute("BEGIN IMMEDIATE")
            self._in_tx = True
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                # Strings interned in this transaction are gone, and SQLite may reuse their ids.
                self._str_cache.clear()
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._in_tx = False

    # ------------------------------------------------------------------ strings
    def _intern(self, conn: sqlite3.Connection, s: str) -> int:
        hit = self._str_cache.get(s)
        if hit is not None:
            return hit
        conn.execute("INSERT OR IGNORE INTO idx.strs(s) VALUES (?)", (s,))
        sid = int(conn.execute("SELECT id FROM idx.strs WHERE s=?", (s,)).fetchone()[0])
        if len(self._str_cache) < 200_000:
            self._str_cache[s] = sid
        return sid

    def _sid(self, s: str) -> int | None:
        row = _first(self._own("SELECT id FROM idx.strs WHERE s=?", (s,)))
        return int(row[0]) if row else None

    # ------------------------------------------------------------------ files and facts
    def file_hash(self, path: str) -> bytes | None:
        row = _first(
            self._own("SELECT f.content_hash FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid WHERE p.s=?", (path,))
        )
        return bytes(row[0]) if row else None

    def file_stamp(self, path: str) -> FileStamp | None:
        """What the index recorded about a file when it last read it, if it has the file."""
        row = _first(
            self._own(
                """SELECT f.content_hash, f.mtime_ns, f.state, f.size, f.indexed_at FROM idx.files f
                   JOIN idx.strs p ON p.id=f.path_sid WHERE p.s=?""",
                (path,),
            )
        )
        if not row:
            return None
        indexed_ns = int(datetime.fromisoformat(row[4]).timestamp() * 1_000_000_000)
        return FileStamp(bytes(row[0]), int(row[1]), str(row[2]), int(row[3]), indexed_ns)

    def set_file_mtime(self, path: str, mtime_ns: int) -> None:
        """Record that a file was read again and its content had not changed: its modification time
        then, and ``indexed_at`` (when the index last checked the content) as now."""
        with self.tx() as c:
            c.execute(
                "UPDATE idx.files SET mtime_ns=?, indexed_at=? WHERE path_sid=(SELECT id FROM idx.strs WHERE s=?)",
                (mtime_ns, now(), path),
            )

    def mark_file(self, path: str, lang: str, state: str, error: str, size: int, mtime_ns: int) -> None:
        """Record that a file failed or was skipped, and why.

        Facts from the file's last successful index are kept, so its symbols stay visible with a
        failed or skipped status instead of vanishing. ``content_hash`` keeps describing those facts
        (edge evidence is stamped with it); a file the index never read gets the empty hash. Either
        way the file is tried again on the next index, because only an indexed file is ever skipped
        as unchanged.
        """
        if state not in {"failed", "skipped"}:
            raise ValueError(f"bad file state {state!r}")
        with self.tx() as c:
            psid = self._intern(c, path)
            if _first(c.execute("SELECT 1 FROM idx.files WHERE path_sid=? AND lang<>?", (psid, lang)).fetchall()):
                self._bump_layout(c)  # a file now read as another language: its module moves to another table
            done = c.execute(
                """UPDATE idx.files SET lang=?, state=?, error=?, size=?, mtime_ns=?, indexed_at=?
                   WHERE path_sid=?""",
                (lang, state, error, size, mtime_ns, now(), psid),
            )
            if done.rowcount == 0:
                self._bump_layout(c)
                c.execute(
                    """INSERT INTO idx.files(path_sid, lang, content_hash, size, mtime_ns, indexed_at, state, error)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (psid, lang, b"", size, mtime_ns, now(), state, error),
                )

    _FILE_SELECT = """SELECT p.s, f.lang, f.state, f.size, f.mtime_ns, f.parse_errors, f.error, f.indexed_at
               FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid"""

    @staticmethod
    def _file(r: sqlite3.Row) -> FileRow:
        return FileRow(r[0], r[1], r[2], int(r[3]), int(r[4]), int(r[5]), r[6], r[7])

    def file_rows(self) -> list[FileRow]:
        """Every file the index knows, sorted by path."""
        return [self._file(r) for r in self._read(self._FILE_SELECT + " ORDER BY p.s")]

    def file_row(self, path: str) -> FileRow | None:
        """One file the index knows, by workspace-relative path."""
        row = _first(self._read(self._FILE_SELECT + " WHERE p.s=?", (path,)))
        return self._file(row) if row else None

    def indexed_paths(self, under: Collection[str] | None = None) -> set[str]:
        """The indexed files' paths; with ``under``, only those named there or inside a folder named there,
        read through the index on strs, so a saved file does not list every file (NFR-02)."""
        if under is None:
            rows = self._own("SELECT p.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid")
            return {r[0] for r in rows}
        out: set[str] = set()
        for p in set(under):
            # A folder's files sort between "p/" and "p0" ("0" follows "/"); the strs index finds them.
            for (path,) in self._own(
                """SELECT p.s FROM idx.strs p JOIN idx.files f ON f.path_sid=p.id
                   WHERE p.s=? OR (p.s>=? AND p.s<?)""",
                (p, p + "/", p + "0"),
            ):
                out.add(path)
        return out

    def remove_file(self, path: str) -> None:
        with self.tx() as c:
            psid = self._sid(path)
            if psid is None:
                return
            row = c.execute("SELECT id FROM idx.files WHERE path_sid=?", (psid,)).fetchone()
            if row:
                self._delete_file_facts(c, int(row[0]), keep=set())
                c.execute("DELETE FROM idx.files WHERE id=?", (row[0],))
                self._bump_layout(c)
                self._refresh_edges(c)

    def _unresolve(self, c: sqlite3.Connection, where: str, params: tuple[Any, ...]) -> None:
        """Turn matching refs back into unresolved refs and drop the evidence they produced."""
        c.execute(
            f"""DELETE FROM idx.edge_evidence WHERE ref_id IN (SELECT id FROM idx.refs WHERE {where})
                AND resolver<>{int(Resolver.ROUTE)}""",  # what the name means says nothing of where the request goes
            params,
        )
        c.execute(f"UPDATE idx.refs SET dst=NULL, how={_UNBOUND} WHERE {where}", params)

    def _delete_file_facts(self, c: sqlite3.Connection, file_id: int, keep: set[int]) -> None:
        """Remove one file's symbols, refs and structural evidence.

        Symbols whose text ID survives (``keep``) keep their integer key, because the key is the
        strs id of the text ID. Refs elsewhere that pointed at symbols that are really gone go back
        to unresolved, so the next resolve pass can rebind them (incremental = full re-index).
        """
        old = [int(r[0]) for r in c.execute("SELECT sid FROM idx.symbols WHERE file_id=?", (file_id,))]
        for name, qual, kind in c.execute(
            """SELECT n.s, q.s, s.kind FROM idx.symbols s JOIN idx.strs n ON n.id=s.name_sid
               JOIN idx.strs q ON q.id=s.qualname_sid JOIN idx.files f ON f.id=s.file_id
               WHERE s.file_id=? AND f.lang='cpp'""",
            (file_id,),
        ):
            self._cpp_quals.add(qual)
            if kind in (SymbolKind.FUNCTION, SymbolKind.METHOD):
                self._cpp_dropped.add(name)
        c.executemany("DELETE FROM idx.symbols_fts WHERE rowid=?", [(s,) for s in old])
        gone = [s for s in old if s not in keep]
        for i in range(0, len(gone), 500):
            chunk = gone[i : i + 500]
            marks = ",".join("?" * len(chunk))
            self._unresolve(c, f"dst IN ({marks}) AND file_id<>?", (*chunk, file_id))
            # Precise, coverage and runtime evidence about a symbol that no longer exists is void.
            c.execute(
                "DELETE FROM idx.edge_evidence WHERE edge_id IN "
                f"(SELECT id FROM idx.edges WHERE src IN ({marks}) OR dst IN ({marks}))",
                (*chunk, *chunk),
            )
        # This file's own structural evidence and refs are rebuilt from scratch.
        c.execute(
            "DELETE FROM idx.edge_evidence WHERE file_id=? AND resolver IN (?, ?, ?)",
            (file_id, int(Resolver.NAMING), int(Resolver.TREESITTER), int(Resolver.ROUTE)),
        )
        c.execute("DELETE FROM idx.entry_points WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.routers WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.mounts WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.refs WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.imports WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.cpp_usings WHERE file_id=?", (file_id,))
        c.execute("DELETE FROM idx.symbols WHERE file_id=?", (file_id,))

    def _track_dirty_edges(self) -> None:
        """Record which edges gained or lost evidence, so a refresh touches only those (IDX-06).

        The table and triggers are TEMP: they live on this connection only and are not part of the
        index.db schema. Writes to the temp table roll back with the transaction that made them.
        """
        self._conn.executescript(
            """CREATE TEMP TABLE IF NOT EXISTS dirty_edges(edge_id INTEGER PRIMARY KEY);
            CREATE TEMP TRIGGER IF NOT EXISTS dirty_ev_ins AFTER INSERT ON idx.edge_evidence
              BEGIN INSERT OR IGNORE INTO dirty_edges VALUES (new.edge_id); END;
            CREATE TEMP TRIGGER IF NOT EXISTS dirty_ev_del AFTER DELETE ON idx.edge_evidence
              BEGIN INSERT OR IGNORE INTO dirty_edges VALUES (old.edge_id); END;
            CREATE TEMP TRIGGER IF NOT EXISTS dirty_ev_upd AFTER UPDATE ON idx.edge_evidence
              BEGIN
                INSERT OR IGNORE INTO dirty_edges VALUES (old.edge_id);
                INSERT OR IGNORE INTO dirty_edges VALUES (new.edge_id);
              END;"""
        )

    def _refresh_edges(self, c: sqlite3.Connection) -> int:
        """For edges whose evidence changed: drop those with none left, recompute effective confidence,
        resolver and site count from evidence, and make them active again (a precise indexer disputes an
        edge after this, from the evidence as it now is). Returns how many edges were looked at."""
        n = int(c.execute("SELECT COUNT(*) FROM temp.dirty_edges").fetchone()[0])
        if n == 0:
            return 0
        c.execute(
            """DELETE FROM idx.edges WHERE id IN (SELECT edge_id FROM temp.dirty_edges)
               AND NOT EXISTS (SELECT 1 FROM idx.edge_evidence ev WHERE ev.edge_id=edges.id)"""
        )
        c.execute(
            f"""UPDATE idx.edges SET
                 confidence=(SELECT MAX(confidence) FROM idx.edge_evidence ev WHERE ev.edge_id=edges.id),
                 resolver=(SELECT resolver FROM idx.edge_evidence ev WHERE ev.edge_id=edges.id
                           ORDER BY confidence DESC, resolver DESC LIMIT 1),
                 site_count=MAX(1, (SELECT COUNT(*) FROM idx.edge_evidence ev WHERE ev.edge_id=edges.id
                                    AND ev.resolver<>{int(Resolver.RUNTIME)})),
                 state=0
               WHERE id IN (SELECT edge_id FROM temp.dirty_edges)"""
        )
        c.execute("DELETE FROM temp.dirty_edges")
        return n

    def write_files(self, batch: Sequence[tuple[FileFacts, bytes, int, int]]) -> None:
        """Write several files' facts, (facts, content hash, size, mtime_ns) each, in one transaction.
        Committing once per batch instead of once per file is most of the write cost of a full index."""
        with self.tx():
            for facts, content_hash, size, mtime_ns in batch:
                self.write_file_facts(facts, content_hash, size, mtime_ns=mtime_ns)

    def write_file_facts(
        self, facts: FileFacts, content_hash: bytes, size: int, subproject: str | None = None, *, mtime_ns: int
    ) -> None:
        """Replace one file's symbols, local edges and refs in one transaction."""
        with self.tx() as c:
            psid = self._intern(c, facts.path)
            sub = self._intern(c, subproject) if subproject else None
            new_sids = {
                d.key: self._intern(c, make_id(facts.lang, facts.path, d.qualname, d.overload))
                for d in facts.definitions
            }
            old = c.execute("SELECT id, lang FROM idx.files WHERE path_sid=?", (psid,)).fetchone()
            modules = {new_sids[d.key] for d in facts.definitions if d.kind == SymbolKind.MODULE}
            if old:
                file_id = int(old[0])
                had = c.execute(
                    "SELECT sid FROM idx.symbols WHERE file_id=? AND kind=?", (file_id, int(SymbolKind.MODULE))
                ).fetchall()
                if old[1] != facts.lang or {int(r[0]) for r in had} != modules:
                    self._bump_layout(c)
                self._delete_file_facts(c, file_id, keep=set(new_sids.values()))
                c.execute(
                    """UPDATE idx.files SET lang=?, subproject_sid=?, content_hash=?, size=?, loc_code=?,
                       loc_comment=?, loc_blank=?, is_test_file=?, is_generated=?, parse_errors=?, mtime_ns=?,
                       indexed_at=?, state='indexed', error=? WHERE id=?""",
                    (
                        facts.lang,
                        sub,
                        content_hash,
                        size,
                        facts.loc_code,
                        facts.loc_comment,
                        facts.loc_blank,
                        int(facts.is_test_file),
                        int(facts.is_generated),
                        facts.parse_errors,
                        mtime_ns,
                        now(),
                        facts.parse_error,
                        file_id,
                    ),
                )
            else:
                cur = c.execute(
                    """INSERT INTO idx.files(path_sid, lang, subproject_sid, content_hash, size, loc_code,
                       loc_comment, loc_blank, is_test_file, is_generated, parse_errors, mtime_ns, indexed_at, error)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        psid,
                        facts.lang,
                        sub,
                        content_hash,
                        size,
                        facts.loc_code,
                        facts.loc_comment,
                        facts.loc_blank,
                        int(facts.is_test_file),
                        int(facts.is_generated),
                        facts.parse_errors,
                        mtime_ns,
                        now(),
                        facts.parse_error,
                    ),
                )
                file_id = int(cur.lastrowid or 0)
                self._bump_layout(c)

            new_names: set[int] = set()
            for d in facts.definitions:
                sid = new_sids[d.key]
                parent = new_sids.get(d.parent_qualname) if d.parent_qualname else None
                name_sid = self._intern(c, d.name)
                new_names.add(name_sid)
                c.execute(
                    """INSERT OR REPLACE INTO idx.symbols(sid, file_id, kind, name_sid, qualname_sid, parent_sid,
                       start_line, end_line, start_col, end_col, signature, docstring, body_hash, is_test,
                       getter, setter, least, most)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        sid,
                        file_id,
                        int(d.kind),
                        name_sid,
                        self._intern(c, d.qualname),
                        parent,
                        d.start_line,
                        d.end_line,
                        d.start_col,
                        d.end_col,
                        d.signature,
                        d.docstring,
                        d.body_hash,
                        int(d.is_test),
                        int(d.getter),
                        int(d.setter),
                        d.arity[0] if d.arity else None,
                        d.arity[1] if d.arity else None,
                    ),
                )
                c.execute(
                    """INSERT INTO idx.symbols_fts(rowid, name, qualname, signature, docstring, words)
                       VALUES (?,?,?,?,?,?)""",
                    (sid, d.name, d.qualname, d.signature or "", d.docstring or "", words(d.name)),
                )
                if parent is not None:
                    self._add_evidence(
                        c,
                        parent,
                        sid,
                        EdgeKind.CONTAINS,
                        Resolver.TREESITTER,
                        Confidence.HIGH,
                        file_id,
                        d.start_line,
                        None,
                        content_hash,
                    )

            # A new definition can make a unique-name match ambiguous: re-check those refs. (The import
            # tier re-decides every import-bound ref whose answer was read from this file, so it needs
            # nothing here; see ref_deps.)
            names = sorted(new_names)
            for i in range(0, len(names), 500):
                chunk = names[i : i + 500]
                marks = ",".join("?" * len(chunk))
                self._unresolve(c, f"how='name' AND name_sid IN ({marks})", tuple(chunk))

            ref_at: dict[tuple[int, int], int] = {}  # (line, col) -> refs.id, for entry points (ADR-51)
            named_at: dict[tuple[int, int, str], int] = {}  # and with its name, for routers (ADR-92)
            for r in facts.references:
                src = new_sids.get(r.src_qualname)
                if src is None:
                    continue
                target = new_sids.get(r.local_target) if r.local_target else None
                held = RECEIVER if r.receiver else _REQUEST if r.request else int(r.hidden)
                cur = c.execute(
                    """INSERT INTO idx.refs(file_id, src, name_sid, qualifier, kind, line, col, args, dst, how,
                       lookup, nargs, hidden)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        file_id,
                        src,
                        self._intern(c, r.name),
                        r.qualifier,
                        int(r.kind),
                        r.line,
                        r.col,
                        r.args,
                        target,
                        "local" if target is not None else _HOW[held],
                        r.lookup,
                        r.nargs,
                        held,
                    ),
                )
                if r.kind != EdgeKind.IMPORTS:  # the handler `require("./h").list` is no module
                    ref_at.setdefault((r.line, r.col), int(cur.lastrowid or 0))
                named_at.setdefault((r.line, r.col, r.name), int(cur.lastrowid or 0))
                if r.request:
                    c.execute(
                        "INSERT INTO idx.requests(ref_id, method, path) VALUES (?,?,?)", (cur.lastrowid, *r.request)
                    )
                if target is not None:
                    self._add_evidence(
                        c,
                        src,
                        target,
                        r.kind,
                        Resolver.TREESITTER,
                        Confidence.MEDIUM,
                        file_id,
                        r.line,
                        r.args,
                        content_hash,
                        ref_id=int(cur.lastrowid or 0),
                    )
            c.executemany(
                "INSERT INTO idx.imports(file_id, alias, module, name, line) VALUES (?,?,?,?,?)",
                [(file_id, i.alias, i.module, i.name, i.line) for i in facts.imports],
            )
            c.executemany(
                "INSERT INTO idx.cpp_usings(file_id, scope) VALUES (?,?)",
                [(file_id, scope) for scope in sorted(set(facts.using_scopes))],
            )

            def router(at: Router | None) -> tuple[str | None, int | None]:
                return (at, None) if at is None or isinstance(at, str) else (None, named_at.get(at))

            c.executemany(
                "INSERT INTO idx.routers(file_id, name, prefix) VALUES (?,?,?)",
                [(file_id, name, prefix) for name, prefix in facts.routers.items()],
            )
            c.executemany(
                """INSERT INTO idx.mounts(file_id, router, router_ref, parent, parent_ref, prefix, replaces)
                   VALUES (?,?,?,?,?,?,?)""",
                [(file_id, *router(m.router), *router(m.on), m.prefix, int(m.replaces)) for m in facts.mounts],
            )
            # An entry names its symbol, or the reference to its handler; one the file left out is dropped.
            entries = [
                (file_id, new_sids.get(e.target) if e.target else None, ref_at.get((e.line, e.ref_col or 0))
                 if e.ref_col is not None else None, e.kind, e.framework, e.detail, e.line,
                 e.written if e.kind == "route" else None, *router(e.router))
                for e in facts.entries
            ]  # fmt: skip
            c.executemany(
                """INSERT INTO idx.entry_points(file_id, sid, ref_id, kind, framework, detail, line,
                   written, router, router_ref) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                [e for e in entries if e[1] is not None or e[2] is not None],
            )
            self._refresh_edges(c)

    def _add_evidence(
        self,
        c: sqlite3.Connection,
        src: int,
        dst: int,
        kind: EdgeKind,
        resolver: Resolver,
        confidence: Confidence,
        file_id: int | None,
        line: int | None,
        args: str | None,
        file_hash: bytes | None,
        ref_id: int | None = None,
    ) -> None:
        c.execute(
            """INSERT INTO idx.edges(src, dst, kind, confidence, resolver) VALUES (?,?,?,?,?)
               ON CONFLICT(src, dst, kind) DO NOTHING""",
            (src, dst, int(kind), int(confidence), int(resolver)),
        )
        edge_id = c.execute(
            "SELECT id FROM idx.edges WHERE src=? AND dst=? AND kind=?", (src, dst, int(kind))
        ).fetchone()[0]
        c.execute(
            """INSERT INTO idx.edge_evidence(edge_id, resolver, confidence, file_id, line, args, file_hash, ref_id,
               recorded_at) VALUES (?,?,?,?,?,?,?,?,?)""",
            (edge_id, int(resolver), int(confidence), file_id, line, args, file_hash, ref_id, now()),
        )

    # ------------------------------------------------------------------ resolution inputs and outputs
    def import_candidates(self, changed: Collection[str] | None = None) -> list[dict[str, Any]]:
        """The refs the import tier decides: unresolved, external, import-bound and name-bound ones.

        Name-bound refs are included because a re-export added later can give them an import binding.

        Import results depend on other files (their names, re-exports, which folders are packages).
        Without ``changed`` every such ref is returned, so a full pass re-decides all of them. With
        ``changed`` (paths whose facts were rewritten, when no file was added or removed, so module
        names and packages are the same) only refs in those files and refs whose answer was read from
        one of them (``ref_deps``) are returned. Either way only changed answers are written, which
        keeps an incremental index equal to a full one.
        """
        cols = """SELECT r.id, r.file_id, r.src, f.lang, n.s AS name, r.qualifier, r.kind, r.dst, r.how, r.hidden
               FROM {refs} JOIN idx.files f ON f.id=r.file_id JOIN idx.strs n ON n.id=r.name_sid
               WHERE ((r.dst IS NULL AND (r.how IS NULL OR r.how='external'))
                     OR r.how IN ('import', 'name', 'receiver', 'request'))"""
        if changed is None:
            return [dict(r) for r in self._own(cols.format(refs="idx.refs r"))]
        # From the changed files' own refs and their dependents' (refs_file, ref_deps_file), not from every
        # ref the condition matches: a saved file must not cost a scan of the whole index (NFR-02).
        params = list(changed)
        marks = ",".join("?" * len(params))
        sql = f"""WITH ch(id) AS (SELECT f.id FROM idx.strs p JOIN idx.files f ON f.path_sid=p.id
                                WHERE p.s IN ({marks})),
                    ids(id) AS (SELECT r.id FROM ch JOIN idx.refs r ON r.file_id=ch.id
                                UNION SELECT d.ref_id FROM ch JOIN idx.ref_deps d ON d.file_id=ch.id)
            """ + cols.format(refs="ids JOIN idx.refs r ON r.id=ids.id")
        return [dict(r) for r in self._own(sql, params)]

    def cpp_scope_refs(self, files: Collection[int] | None, names: Collection[str]) -> list[dict[str, Any]]:
        """C++ calls with lookup scopes (``Reference.lookup``) for the C++ scope tier: all of them when
        ``files`` is None; else those in ``files``, those named in ``names``, and the unresolved ones."""
        sql = """SELECT r.id, r.file_id, r.src, n.s AS name, r.lookup, r.nargs, r.dst, r.how
                 FROM idx.refs r JOIN idx.strs n ON n.id=r.name_sid WHERE r.lookup IS NOT NULL"""
        if files is None:
            return [dict(r) for r in self._own(sql)]
        out: dict[int, dict[str, Any]] = {}
        for part, values in (("r.file_id", sorted(files)), ("n.s", sorted(names))):
            for i in range(0, len(values), 500):
                chunk = values[i : i + 500]
                q = f"{sql} AND {part} IN ({','.join('?' * len(chunk))})"
                out.update((r["id"], dict(r)) for r in self._own(q, chunk))
        out.update((r["id"], dict(r)) for r in self._own(sql + " AND r.dst IS NULL AND r.how IS NULL"))
        return list(out.values())

    def take_cpp_dropped_names(self) -> set[str]:
        """The names of C++ functions that files rewritten or removed since the last call held."""
        with self._lock:
            out, self._cpp_dropped = self._cpp_dropped, set()
        return out

    def cpp_includes(self) -> list[tuple[int, int]]:
        """(file, included file) for every C++ ``#include`` bound to a project file."""
        rows = self._own(
            # C++ files first, then their refs by file: a project with few C++ files reads few refs
            """SELECT r.file_id, s.file_id FROM idx.files f CROSS JOIN idx.refs r INDEXED BY refs_file
               JOIN idx.symbols s ON s.sid=r.dst
               WHERE f.lang='cpp' AND r.file_id=f.id AND r.kind=? AND r.dst IS NOT NULL""",
            (int(EdgeKind.IMPORTS),),
        )
        return [(int(a), int(b)) for a, b in rows]

    def cpp_using_scopes(self) -> dict[int, set[str]]:
        """file id -> the namespace scopes ("" for the file) where the file has a C++ ``using``."""
        out: dict[int, set[str]] = {}
        for fid, scope in self._own("SELECT file_id, scope FROM idx.cpp_usings"):
            out.setdefault(int(fid), set()).add(scope)
        return out

    def cpp_callables(
        self, quals: Collection[str]
    ) -> list[tuple[str, int, str | None, int, bool, int | None, int | None]]:
        """C++ symbols with these qualified names, other than namespaces and modules: (qualified name,
        sid, overload tag, file, whether it has a body, arguments it needs, most it takes). The tag is
        None for a symbol that is not a function or method (a class, a variable): one that stops the
        lookup."""
        out: list[tuple[str, int, str | None, int, bool, int | None, int | None]] = []
        values = sorted(quals)
        for i in range(0, len(values), 500):
            chunk = values[i : i + 500]
            out.extend(
                (
                    q,
                    int(sid),
                    (f"#{t.rsplit('#', 1)[1]}" if "#" in t else "") if call else None,
                    int(fid),
                    body,
                    least,
                    most,
                )
                for q, sid, t, fid, body, least, most, call in self._own(
                    f"""SELECT q.s, s.sid, si.s, s.file_id, s.body_hash IS NOT NULL, s.least, s.most,
                               s.kind IN {_CALLABLE}
                        FROM idx.strs q JOIN idx.symbols s ON s.qualname_sid=q.id JOIN idx.strs si ON si.id=s.sid
                        JOIN idx.files f ON f.id=s.file_id
                        WHERE q.s IN ({",".join("?" * len(chunk))}) AND f.lang='cpp' AND s.kind NOT IN (?, ?)""",
                    (*chunk, int(SymbolKind.NAMESPACE), int(SymbolKind.MODULE)),
                )
            )
        return out

    def cpp_containers(self, quals: Collection[str]) -> list[tuple[str, int, int, bool]]:
        """C++ namespaces, classes and structs with these qualified names: (qualified name, kind, file,
        whether it has a base class)."""
        out: list[tuple[str, int, int, bool]] = []
        values = sorted(quals)
        for i in range(0, len(values), 500):
            chunk = values[i : i + 500]
            out.extend(
                (q, int(kind), int(fid), bool(based))
                for q, kind, fid, based in self._own(
                    f"""SELECT q.s, s.kind, s.file_id,
                               EXISTS (SELECT 1 FROM idx.refs b WHERE b.src=s.sid AND b.kind=?)
                        FROM idx.strs q JOIN idx.symbols s ON s.qualname_sid=q.id JOIN idx.files f ON f.id=s.file_id
                        WHERE q.s IN ({",".join("?" * len(chunk))}) AND f.lang='cpp' AND s.kind IN (?, ?, ?)""",
                    (int(EdgeKind.INHERITS), *chunk, *_CONTAINERS),
                )
            )
        return out

    def cpp_callable_names(self, paths: Collection[str]) -> set[str]:
        """Names of the C++ functions and methods defined or declared in these files."""
        values = sorted(paths)
        out: set[str] = set()
        for i in range(0, len(values), 500):
            chunk = values[i : i + 500]
            out.update(
                r[0]
                for r in self._own(
                    f"""SELECT DISTINCT n.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
                        JOIN idx.symbols s ON s.file_id=f.id JOIN idx.strs n ON n.id=s.name_sid
                        WHERE p.s IN ({",".join("?" * len(chunk))}) AND f.lang='cpp' AND s.kind IN {_CALLABLE}""",
                    chunk,
                )
            )
        return out

    def file_ids(self, paths: Collection[str]) -> dict[str, int]:
        values = sorted(paths)
        out: dict[str, int] = {}
        for i in range(0, len(values), 500):
            chunk = values[i : i + 500]
            out.update(
                (p, int(fid))
                for p, fid in self._own(
                    f"""SELECT p.s, f.id FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
                        WHERE p.s IN ({",".join("?" * len(chunk))})""",
                    chunk,
                )
            )
        return out

    def facts_unresolved(self) -> bool:
        """Whether an index pass changed facts and stopped before resolving them."""
        row = _first(self._own("SELECT value FROM idx.meta WHERE key='facts_unresolved'"))
        return bool(row and row[0] == "1")

    def set_facts_unresolved(self, value: bool) -> None:
        """Set before a pass first changes facts and cleared once it has resolved them, so a pass that
        was killed in between is repaired by the next one (see ``index_workspace``)."""
        with self.tx() as c:
            if value:
                c.execute("INSERT OR REPLACE INTO idx.meta(key, value) VALUES ('facts_unresolved', '1')")
            else:
                c.execute("DELETE FROM idx.meta WHERE key='facts_unresolved'")

    def index_meta(self, key: str) -> str | None:
        """A value the indexer keeps in index.db between passes (``js_config``)."""
        row = _first(self._own("SELECT value FROM idx.meta WHERE key=?", (key,)))
        return str(row[0]) if row else None

    def set_index_meta(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO idx.meta(key, value) VALUES (?, ?)", (key, value))

    def import_bindings(self, file_ids: Collection[int] | None = None) -> dict[int, dict[str, tuple[str, str | None]]]:
        """file_id -> {alias: (module, name)}, of every file or of ``file_ids``; the last binding of an alias in
        a file wins, and the aliases are in the order of their last binding (a star import after an explicit
        one rebinds)."""
        out: dict[int, dict[str, tuple[str, str | None]]] = {}
        sql = "SELECT file_id, alias, module, name FROM idx.imports"
        groups: list[list[int]] = [[]] if file_ids is None else []
        if file_ids is not None:
            ids = sorted(set(file_ids))
            groups = [ids[i : i + 500] for i in range(0, len(ids), 500)]
        for chunk in groups:
            where = f" WHERE file_id IN ({','.join('?' * len(chunk))})" if file_ids is not None else ""
            for fid, alias, module, name in self._own(f"{sql}{where} ORDER BY file_id, line, id", chunk):
                file = out.setdefault(int(fid), {})
                file.pop(alias, None)
                file[alias] = (module, name)
        return out

    def imported_modules(self) -> dict[str, set[str]]:
        """file path -> every module it imports (``a.b`` for ``from a.b import c``), a rebound alias's
        included; a relative import's module is counted from the workspace."""
        out: dict[str, set[str]] = {}
        sql = """SELECT DISTINCT p.s, i.module FROM idx.imports i JOIN idx.files f ON f.id=i.file_id
                 JOIN idx.strs p ON p.id=f.path_sid"""
        for path, module in self._own(sql):
            out.setdefault(path, set()).add(module)
        return out

    def layout_gen(self) -> int:
        """A number that changes whenever the set of files a language's modules come from changes (a file
        added, removed, or changing language or module symbol), so a module table built from
        ``module_symbols`` can be kept until it does."""
        row = _first(self._own("SELECT value FROM idx.meta WHERE key='layout_gen'"))
        return int(row[0]) if row else 0

    @staticmethod
    def _bump_layout(c: sqlite3.Connection) -> None:
        c.execute(
            """INSERT INTO idx.meta(key, value) VALUES ('layout_gen', abs(random() % 1000000000000))
               ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1"""
        )

    def module_symbols(self, lang: str) -> list[tuple[str, int, int]]:
        """(file path, sid of its module symbol, file id) for every indexed file of a language."""
        rows = self._own(
            """SELECT p.s, sy.sid, f.id FROM idx.symbols sy JOIN idx.files f ON f.id=sy.file_id
               JOIN idx.strs p ON p.id=f.path_sid WHERE f.lang=? AND sy.kind=?""",
            (lang, int(SymbolKind.MODULE)),
        )
        return [(str(r[0]), int(r[1]), int(r[2])) for r in rows]

    def module_files(self, lang: str) -> list[tuple[str, int, int]]:
        """``module_symbols`` on the read connection, for request-time callers (no writer lock)."""
        rows = self._read(
            """SELECT p.s, sy.sid, f.id FROM idx.symbols sy JOIN idx.files f ON f.id=sy.file_id
               JOIN idx.strs p ON p.id=f.path_sid WHERE f.lang=? AND sy.kind=?""",
            (lang, int(SymbolKind.MODULE)),
        )
        return [(str(r[0]), int(r[1]), int(r[2])) for r in rows]

    def symbol_in_module(self, module_sid: int, qualname: str) -> int | None:
        """sid of a top-level-or-nested symbol by qualname in the same file as a module symbol."""
        row = _first(
            self._own(
                """SELECT sy.sid FROM idx.symbols sy JOIN idx.strs q ON q.id=sy.qualname_sid
                   WHERE sy.file_id=(SELECT file_id FROM idx.symbols WHERE sid=?) AND q.s=?""",
                (module_sid, qualname),
            )
        )
        return int(row[0]) if row else None

    def kinds_of(self, sids: Collection[int]) -> dict[int, SymbolKind]:
        """The kind of each symbol, by row id."""
        rows = self._own(
            "SELECT sid, kind FROM idx.symbols WHERE sid IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(sids)),),
        )
        return {int(r[0]): SymbolKind(r[1]) for r in rows}

    def bind_refs(
        self,
        bound: list[tuple[int, int]],
        external: list[int],
        release: list[int] | None = None,
        deps: list[tuple[int, int]] | None = None,
        decided: list[int] | None = None,
    ) -> None:
        """Apply import-tier answers: bind (medium confidence), mark external, or release to other tiers.

        External refs name an import binding whose target is not in the index (a library, or a module
        not written yet); the name fallback skips them. Refs that change answer are unbound first.
        ``deps`` are (ref id, file id) pairs: the files each decided ref's answer was read from. They
        replace the stored ones of the refs in ``decided``, or of every ref when ``decided`` is None.
        """
        with self.tx() as c:
            if decided is None:
                c.execute("DELETE FROM idx.ref_deps")
            else:
                for i in range(0, len(decided), 500):
                    chunk = decided[i : i + 500]
                    c.execute(f"DELETE FROM idx.ref_deps WHERE ref_id IN ({','.join('?' * len(chunk))})", chunk)
            c.executemany("INSERT OR IGNORE INTO idx.ref_deps(ref_id, file_id) VALUES (?,?)", deps or [])
            changed = [ref_id for ref_id, _ in bound] + list(external) + list(release or [])
            for i in range(0, len(changed), 500):
                chunk = changed[i : i + 500]
                marks = ",".join("?" * len(chunk))
                self._unresolve(c, f"id IN ({marks})", tuple(chunk))
            for ref_id, dst in bound:
                row = c.execute(
                    """SELECT r.file_id, r.src, r.kind, r.line, r.args, f.content_hash
                       FROM idx.refs r JOIN idx.files f ON f.id=r.file_id WHERE r.id=?""",
                    (ref_id,),
                ).fetchone()
                if row is None:
                    continue
                c.execute("UPDATE idx.refs SET dst=?, how='import' WHERE id=?", (dst, ref_id))
                self._add_evidence(
                    c,
                    row[1],
                    dst,
                    EdgeKind(row[2]),
                    Resolver.TREESITTER,
                    Confidence.MEDIUM,
                    row[0],
                    row[3],
                    row[4],
                    row[5],
                    ref_id=ref_id,
                )
            c.executemany("UPDATE idx.refs SET how='external' WHERE id=? AND dst IS NULL", [(i,) for i in external])
            self._refresh_edges(c)

    def precise_sites(self, path: str) -> tuple[bytes, list[tuple[int, int, int, str, EdgeKind]]] | None:
        """The content hash an indexed file's facts describe, and its calls and reads as (ref id, line,
        byte column, name, kind). None for a file that is not indexed."""
        rows = self._own(
            """SELECT f.content_hash FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
               WHERE p.s=? AND f.state='indexed'""",
            (path,),
        )
        if not rows:
            return None
        calls = self._own(
            """SELECT r.id, r.line, r.col, n.s, r.kind FROM idx.refs r JOIN idx.files f ON f.id=r.file_id
               JOIN idx.strs p ON p.id=f.path_sid JOIN idx.strs n ON n.id=r.name_sid
               WHERE p.s=? AND r.kind IN (?, ?) AND r.how IS NOT 'receiver' ORDER BY r.id""",
            (path, int(EdgeKind.CALLS), int(EdgeKind.READS)),
        )
        return bytes(rows[0][0]), [(int(r[0]), int(r[1]), int(r[2] or 0), str(r[3]), EdgeKind(r[4])) for r in calls]

    def apply_precise(
        self,
        path: str,
        content_hash: bytes,
        targets: list[tuple[int, str, int, str]],
        checked: Collection[int] = (),
        resolver: Resolver = Resolver.JEDI,
    ) -> tuple[list[int], int]:
        """Record a precise indexer's answers for calls and reads in one file: (ref id, target path, target line,
        target name), the target being the innermost symbol with that name around that line.

        Each answer becomes the ref's only evidence, JEDI at high confidence; a ref bound to another
        target is rebound, because a higher tier proves a lower one wrong (System Architecture, "Upgrade
        rules"). A call in ``checked`` (refs the indexer looked at) that it did not confirm leaves its
        low-confidence edge disputed, which edge reads leave out. Nothing is written if the file's facts no
        longer match ``content_hash``. Returns the refs it confirmed and the edges it disputed.

        ``resolver`` is the tier answering (Jedi, or SCIP, ADR-70). A ref whose evidence already comes
        from a higher tier keeps it: a lower tier never replaces a higher one's answer (it still counts
        as confirmed when it names the same target).
        """
        done: list[int] = []
        with self.tx() as c:
            f = c.execute(
                "SELECT f.id FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid WHERE p.s=? AND f.content_hash=?",
                (path, content_hash),
            ).fetchone()
            if f is None:
                return [], 0
            for ref_id, target_path, line, name in targets:
                hit = c.execute(
                    """SELECT sy.sid FROM idx.symbols sy JOIN idx.files tf ON tf.id=sy.file_id
                       JOIN idx.strs tp ON tp.id=tf.path_sid JOIN idx.strs n ON n.id=sy.name_sid
                       WHERE tp.s=? AND n.s=? AND sy.start_line<=? AND sy.end_line>=?
                       ORDER BY sy.end_line - sy.start_line LIMIT 1""",
                    (target_path, name, line, line),
                ).fetchone()
                ref = c.execute(
                    "SELECT src, dst, kind, line, args FROM idx.refs WHERE id=? AND file_id=?", (ref_id, f[0])
                ).fetchone()
                if hit is None or ref is None:
                    continue
                target = int(hit[0])
                if ref[2] == int(EdgeKind.READS):  # Jedi names a property by its setter, the last definition
                    getter = self._getter_of(c, target)
                    if getter is None:
                        continue  # a setter whose getter is not in the index: what runs is not known
                    target = getter
                above = c.execute(
                    "SELECT 1 FROM idx.edge_evidence WHERE ref_id=? AND resolver>? AND resolver<=? LIMIT 1",
                    (ref_id, int(resolver), int(Resolver.LSP)),
                ).fetchone()
                if above is not None:  # a higher static tier answered this site: it stands (ADR-70)
                    if ref[1] == target:
                        done.append(ref_id)
                    continue
                # The answer replaces what the ref had (lower-tier or earlier Jedi evidence), so a
                # confirmed call is still one site: references list one row per evidence row.
                self._unresolve(c, "id=?", (ref_id,))
                c.execute("UPDATE idx.refs SET dst=?, how='precise' WHERE id=?", (target, ref_id))
                self._add_evidence(
                    c, ref[0], target, EdgeKind(ref[2]), resolver, Confidence.HIGH, f[0], ref[3], ref[4],
                    content_hash, ref_id=ref_id,
                )  # fmt: skip
                done.append(ref_id)
            self._refresh_edges(c)  # sets every edge whose evidence changed back to active
            # An edge is disputed only when the indexer checked every site of it in this file and confirmed
            # none: a site it could not place still stands for the edge.
            looked, confirmed = set(checked), set(done)
            disputed = 0
            sites: dict[tuple[int, int], set[int]] = {}
            for ref_id, src, dst in c.execute(
                "SELECT id, src, dst FROM idx.refs WHERE file_id=? AND kind=? AND dst IS NOT NULL",
                (f[0], int(EdgeKind.CALLS)),
            ):
                sites.setdefault((int(src), int(dst)), set()).add(int(ref_id))
            for (src, dst), ids in sites.items():
                if ids <= looked and not ids & confirmed:
                    disputed += c.execute(
                        "UPDATE idx.edges SET state=1 WHERE src=? AND dst=? AND kind=? AND state=0 AND confidence=?",
                        (src, dst, int(EdgeKind.CALLS), int(Confidence.LOW)),
                    ).rowcount
        return done, disputed

    def resolve_pending(self, changed: Collection[str] | None = None) -> int:
        """Bind unresolved refs to a unique symbol with the same name (low confidence).

        Phase 1 adds import-table resolution before this; the name fallback stays as the last tier.
        A generated file's refs are not guessed: a bundle's own helpers would match project names.
        ``changed`` names the files written since the last pass (None: any file may have changed), so
        the C++ checks look only at what those files can affect.
        """
        resolved = 0
        with self.tx() as c:
            rows = c.execute(
                # A large project keeps 150,000 refs open, of a few thousand names: to builtins and libraries, and
                # to names that many symbols have (NFR-02). So the names are read first, one seek in the index
                # for each, and refs only of those that one symbol of a language has (of C++ ones any: which of
                # its declarations count is told below). Each is then looked up once per language.
                f"""WITH RECURSIVE open_names(id) AS (
                        SELECT MIN(r.name_sid) FROM idx.refs r INDEXED BY refs_open WHERE {_IS_OPEN}
                        UNION ALL SELECT (SELECT MIN(r.name_sid) FROM idx.refs r INDEXED BY refs_open
                                          WHERE {_IS_OPEN} AND r.name_sid>o.id)
                        FROM open_names o WHERE o.id IS NOT NULL),
                    open_refs AS MATERIALIZED (
                        SELECT r.id, r.name_sid, f.lang FROM open_names o CROSS JOIN idx.refs r INDEXED BY refs_open
                        CROSS JOIN idx.files f
                        WHERE {_IS_OPEN} AND r.name_sid=o.id AND f.id=r.file_id AND f.is_generated=0 AND EXISTS (
                            SELECT 1 FROM idx.symbols s JOIN idx.files sf ON sf.id=s.file_id WHERE s.name_sid=o.id
                            GROUP BY CASE sf.lang WHEN 'ts' THEN 'js' ELSE sf.lang END
                            HAVING COUNT(*)=1 OR sf.lang='cpp')),
                    names AS MATERIALIZED (
                        SELECT r.name_sid, r.lang, (SELECT MIN(s.sid) {_SAME_LANGUAGE}) AS target
                        FROM (SELECT DISTINCT name_sid, lang FROM open_refs) r
                        WHERE (SELECT COUNT(*) {_SAME_LANGUAGE}) = 1)
                    SELECT r.id, r.file_id, r.src, r.kind, r.line, r.args, f.content_hash, n.target
                    FROM names n JOIN open_refs o ON o.name_sid=n.name_sid AND o.lang=n.lang
                         JOIN idx.refs r ON r.id=o.id JOIN idx.files f ON f.id=r.file_id
                    WHERE n.target IS NOT r.src ORDER BY r.id"""
            ).fetchall()
            for ref_id, file_id, src, kind, line, args, fhash, target in rows:
                c.execute("UPDATE idx.refs SET dst=?, how='name' WHERE id=?", (target, ref_id))
                self._add_evidence(
                    c,
                    src,
                    target,
                    EdgeKind(kind),
                    Resolver.TREESITTER,
                    Confidence.LOW,
                    file_id,
                    line,
                    args,
                    fhash,
                    ref_id=ref_id,
                )
                resolved += 1
            self._settle_cpp(c, changed)
            self._link_requests(c)
            self._refresh_edges(c)
            self._link_tests(c)
            c.execute("UPDATE idx.meta SET value=CAST(value AS INTEGER)+1 WHERE key='index_gen'")
        return resolved

    def _link_requests(self, c: sqlite3.Connection) -> None:
        """Bring the ``calls`` edges from web requests to route handlers in line with the index as it is now
        (``store.routes``). Only what changed is written, so an unchanged link keeps its edge."""
        want = wanted_requests(c, served_routes(c))
        rows = c.execute(
            f"""SELECT ev.rowid, ev.ref_id, e.dst FROM idx.edge_evidence ev INDEXED BY edge_evidence_route
                CROSS JOIN idx.edges e WHERE e.id=ev.edge_id AND ev.resolver={int(Resolver.ROUTE)}
                  AND e.kind={int(EdgeKind.CALLS)}"""
        )
        have = {(int(ref_id), int(dst)): int(rowid) for rowid, ref_id, dst in rows}
        c.executemany("DELETE FROM idx.edge_evidence WHERE rowid=?", [(r,) for k, r in have.items() if k not in want])
        for ref_id, handler in sorted(want - have.keys()):
            src, file_id, line, args, fhash = c.execute(
                """SELECT r.src, r.file_id, r.line, r.args, f.content_hash FROM idx.refs r
                   JOIN idx.files f ON f.id=r.file_id WHERE r.id=?""",
                (ref_id,),
            ).fetchone()
            self._add_evidence(
                c, src, handler, EdgeKind.CALLS, Resolver.ROUTE, Confidence.MEDIUM, file_id, line, args, fhash, ref_id
            )

    def _link_tests(self, c: sqlite3.Connection) -> None:
        """Bring the ``tests`` edges in line with what the index implies now (``store.test_links``), and the
        ``covers`` edges with the stored coverage (ADR-34): only the evidence that changed is written, so
        an unchanged link keeps its edge."""
        self._sync_edges(c, EdgeKind.TESTS, wanted_links(c))
        self._sync_edges(c, EdgeKind.COVERS, self._wanted_covers(c))
        self._sync_edges(c, EdgeKind.CALLS, self._wanted_runtime(c), Resolver.RUNTIME)
        self._refresh_edges(c)

    def _sync_edges(
        self,
        c: sqlite3.Connection,
        kind: EdgeKind,
        want: set[tuple[int, int, int, int, int]],
        only: Resolver | None = None,
    ) -> None:
        """Make the evidence of ``kind`` edges (of resolver ``only``, else all of it) exactly ``want``."""
        cols = "SELECT e.src, e.dst, ev.resolver, ev.confidence, COALESCE(ev.file_id, 0)"
        # Through the partial indexes (schema_index.sql), which hold only these rows; INDEXED BY fails
        # loudly if one is missing, and its WHERE must be matched by a literal, hence the constants.
        if only is Resolver.RUNTIME:
            sql = f"""{cols} FROM idx.edge_evidence ev INDEXED BY edge_evidence_runtime CROSS JOIN idx.edges e
                      WHERE e.id=ev.edge_id AND ev.resolver={int(Resolver.RUNTIME)} AND e.kind={int(kind)}"""
        elif only is None and kind in _RARE_EDGES:
            sql = f"""{cols} FROM idx.edges e INDEXED BY {_RARE_EDGES[kind]} CROSS JOIN idx.edge_evidence ev
                      WHERE ev.edge_id=e.id AND e.kind={int(kind)}"""
        else:
            raise ValueError(f"no index for syncing {kind.name} edges of {only}")
        rows = c.cursor()
        rows.row_factory = None  # plain tuples: 100,000 in a large project
        have: set[tuple[int, int, int, int, int]] = set(rows.execute(sql))
        c.executemany(
            """DELETE FROM idx.edge_evidence WHERE edge_id=(SELECT id FROM idx.edges WHERE src=? AND dst=? AND kind=?)
               AND resolver=? AND confidence=? AND COALESCE(file_id, 0)=?""",
            [(src, dst, int(kind), resolver, conf, file_id) for src, dst, resolver, conf, file_id in have - want],
        )
        for src, dst, resolver, conf, file_id in want - have:
            self._add_evidence(c, src, dst, kind, Resolver(resolver), Confidence(conf), file_id, None, None, None)

    @staticmethod
    def _wanted_covers(c: sqlite3.Connection) -> set[tuple[int, int, int, int, int]]:
        """A ``covers`` link, high, from each discovered test to each symbol its coverage ran (ADR-34): from
        the test's own symbol, or its file's module when it has none (JavaScript tests, a test stored
        before the index had it). Rows of tests no longer discovered, of symbols the index no longer has,
        or measured before the symbol's file last changed (``_FRESH``), give nothing."""
        rows = c.execute(
            f"""SELECT COALESCE(ts.sid, tm.sid), cs.sid, tf.id
                FROM coverage_links cl JOIN tests t ON t.id=cl.test_id
                JOIN idx.strs cstr ON cstr.s=cl.symbol_id JOIN idx.symbols cs ON cs.sid=cstr.id
                JOIN idx.files f ON f.id=cs.file_id AND {_FRESH}
                JOIN idx.strs fp ON fp.s=t.file JOIN idx.files tf ON tf.path_sid=fp.id
                LEFT JOIN idx.strs tstr ON tstr.s=t.symbol_id LEFT JOIN idx.symbols ts ON ts.sid=tstr.id
                LEFT JOIN idx.symbols tm ON tm.file_id=tf.id AND tm.kind={int(SymbolKind.MODULE)}"""
        )
        return {
            (int(src), int(dst), int(Resolver.COVERAGE), int(Confidence.HIGH), int(fid))
            for src, dst, fid in rows
            if src is not None and src != dst
        }

    @staticmethod
    def _wanted_runtime(c: sqlite3.Connection) -> set[tuple[int, int, int, int, int]]:
        """A ``calls`` link, high, runtime, for each call seen during a test run (ADR-35) whose two files
        still have the content they had then: from the innermost function, method, test or module around
        the call's line to the function, method or test whose span starts at the callee's first line with
        its name. A call the index cannot place gives nothing. One query, so a pass pays once for it."""
        rows = c.execute(
            f"""SELECT caller, callee, fid FROM (
                  SELECT cs.sid AS caller, ks.sid AS callee, cf.id AS fid, ROW_NUMBER() OVER (
                    PARTITION BY oc.rowid, ks.sid ORDER BY cs.end_line - cs.start_line) AS n
                  FROM observed_calls oc
                  JOIN idx.strs cp ON cp.s=oc.caller_path JOIN idx.files cf ON cf.path_sid=cp.id
                       AND cf.content_hash=oc.caller_hash
                  JOIN idx.strs kp ON kp.s=oc.callee_path JOIN idx.files kf ON kf.path_sid=kp.id
                       AND kf.content_hash=oc.callee_hash
                  JOIN idx.symbols ks ON ks.file_id=kf.id AND ks.start_line=oc.callee_line AND ks.kind IN {_RUNS}
                  JOIN idx.strs kn ON kn.id=ks.name_sid AND kn.s=oc.callee_name
                  JOIN idx.symbols cs ON cs.file_id=cf.id AND cs.start_line<=oc.line AND cs.end_line>=oc.line
                       AND cs.kind IN {_FRAMES})
                WHERE n=1"""
        )
        return {(int(a), int(b), int(Resolver.RUNTIME), int(Confidence.HIGH), int(f)) for a, b, f in rows}

    def record_calls(
        self, run_id: str, calls: Sequence[tuple[str, int, str, int, str, int, str]], hashes: dict[str, bytes]
    ) -> int:
        """Keep the calls a test run saw (ADR-35), each with the content hash ``hashes`` gives for its two
        files as they were when it ran (None when unknown: never fresh). A call seen again takes the new
        run and hashes; rows whose files have changed since and no longer match the index are dropped.
        Returns how many rows are kept."""
        with self.tx() as c:
            c.executemany(
                """INSERT OR REPLACE INTO observed_calls(caller_path, caller_line, caller_name, line, callee_path,
                   callee_line, callee_name, caller_hash, callee_hash, run_id) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                [(*k, hashes.get(k[0]), hashes.get(k[4]), run_id) for k in calls],
            )
            c.execute(
                """DELETE FROM observed_calls WHERE run_id<>? AND NOT EXISTS (
                     SELECT 1 FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
                     WHERE p.s=observed_calls.caller_path AND f.content_hash=observed_calls.caller_hash)""",
                (run_id,),
            )
            return int(c.execute("SELECT COUNT(*) FROM observed_calls").fetchone()[0])

    def known_calls(
        self, calls: Sequence[tuple[str, int, str, int, str, int, str]], hashes: dict[str, bytes]
    ) -> set[tuple[str, int, str, int, str, int, str]]:
        """The ``calls`` already kept against the content hashes ``hashes`` gives for their two files."""
        known: set[tuple[str, int, str, int, str, int, str]] = set()
        with self.tx() as c:
            for k in dict.fromkeys(calls):
                row = c.execute(
                    """SELECT caller_hash, callee_hash FROM observed_calls WHERE caller_path=? AND caller_line=?
                       AND caller_name=? AND line=? AND callee_path=? AND callee_line=? AND callee_name=?""",
                    k,
                ).fetchone()
                if row is not None and row[0] is not None and (row[0], row[1]) == (hashes.get(k[0]), hashes.get(k[4])):
                    known.add(k)
        return known

    def walked_commits(self) -> set[str]:
        """The commits the history walker has read (ADR-38)."""
        with self.tx() as c:
            return {r[0] for r in c.execute("SELECT rev FROM history_commits")}

    def walked_count(self) -> int:
        """Commits the history walker has read; on the read connection, inside the caller's snapshot if
        there is one, so it agrees with the history rows read in it (#206 review)."""
        return int(self._read("SELECT COUNT(*) FROM history_commits")[0][0])

    def record_history(
        self,
        commits: Sequence[tuple[str, str | None, int, str, str, str]],
        changes: Sequence[tuple[str, str, str, str | None, bytes | None, int, int]],
        walked_at: str,
    ) -> None:
        """Keep walked commits (rev, parent, seq, time, author, message) and what each did to each symbol
        (symbol ID, rev, change, old ID, body hash, lines added, lines removed), in one transaction:
        a commit is never marked walked without its changes."""
        meta = {rev: (t, a, m) for rev, _, _, t, a, m in commits}
        with self.tx() as c:
            c.executemany(
                """INSERT OR REPLACE INTO symbol_history(symbol_id, rev, rev_time, author, message, change,
                   old_symbol_id, body_hash, lines_added, lines_removed) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                [(sid, rev, *meta[rev], ch, old, h, la, lr) for sid, rev, ch, old, h, la, lr in changes],
            )
            c.executemany(
                """INSERT OR REPLACE INTO history_commits(rev, parent, seq, rev_time, author, message, walked_at)
                   VALUES (?,?,?,?,?,?,?)""",
                [(*k, walked_at) for k in commits],
            )

    def commit_parent(self, rev: str) -> str | None:
        """The first parent of a walked commit; None for a root commit or one not walked."""
        row = _first(self._read("SELECT parent FROM history_commits WHERE rev=?", (rev,)))
        return str(row[0]) if row and row[0] else None

    def keep_history(self, line: Sequence[str]) -> int:
        """Forget walked commits that are no longer on HEAD's first-parent line (``line``, newest first:
        amended, rebased, reset away) and what they did, and give the rest their place on it now (it
        grows at the root when a shallow clone is deepened); the number forgotten."""
        with self.tx() as c:
            c.execute("CREATE TEMP TABLE IF NOT EXISTS history_line(rev TEXT PRIMARY KEY, seq INTEGER NOT NULL)")
            c.execute("DELETE FROM history_line")
            c.executemany(
                "INSERT OR IGNORE INTO history_line(rev, seq) VALUES (?, ?)",
                [(r, len(line) - 1 - i) for i, r in enumerate(line)],
            )
            c.execute(
                """UPDATE history_commits SET seq = (SELECT l.seq FROM history_line l WHERE l.rev = history_commits.rev)
                   WHERE rev IN (SELECT rev FROM history_line)"""
            )
            gone = [
                r[0]
                for r in c.execute("SELECT rev FROM history_commits WHERE rev NOT IN (SELECT rev FROM history_line)")
            ]
            c.executemany("DELETE FROM symbol_history WHERE rev=?", [(r,) for r in gone])
            c.executemany("DELETE FROM history_commits WHERE rev=?", [(r,) for r in gone])
            c.execute("DELETE FROM history_line")
            return len(gone)

    def recent_changes(self, commits: int) -> list[tuple[int, str, str, str | None, str, int]]:
        """Every symbol change of the newest ``commits`` walked commits on HEAD's first-parent line, newest
        first: (commit seq, symbol ID, change, old symbol ID, commit time, lines added and removed) (HIST-05)."""
        with self.snapshot():
            rows = self._reader.execute(
                """SELECT k.seq, h.symbol_id, h.change, h.old_symbol_id, h.rev_time,
                          COALESCE(h.lines_added, 0) + COALESCE(h.lines_removed, 0)
                   FROM symbol_history h
                   JOIN (SELECT rev, seq FROM history_commits ORDER BY seq DESC LIMIT ?) k ON k.rev = h.rev
                   ORDER BY k.seq DESC, h.symbol_id""",
                (commits,),
            ).fetchall()
        return [(int(r[0]), r[1], r[2], r[3], r[4], int(r[5])) for r in rows]

    def ids_named(self, names: Collection[str]) -> dict[str, list[str]]:
        """The IDs of indexed symbols with each of ``names`` as their name (imports left out), by name."""
        rows = self._read(
            """SELECT n.s, si.s FROM idx.symbols sy JOIN idx.strs n ON n.id=sy.name_sid
               JOIN idx.strs si ON si.id=sy.sid
               WHERE n.s IN (SELECT value FROM json_each(?)) AND sy.kind != ?""",
            (json.dumps(sorted(names)), int(SymbolKind.IMPORT)),
        )
        out: dict[str, list[str]] = {}
        for name, sid in rows:
            out.setdefault(name, []).append(sid)
        return out

    def symbols_by_id(self, ids: Collection[str]) -> list[SymbolRow]:
        """The indexed symbols among ``ids``; IDs no longer in the index are left out."""
        rows = self._read(
            self._SYMBOL_SELECT + " WHERE si.s IN (SELECT value FROM json_each(?))", (json.dumps(sorted(ids)),)
        )
        return [self._symbol(r) for r in rows]

    def symbol_history(self, symbol_id: str, limit: int = 200) -> list[HistoryRow]:
        """One symbol's timeline, newest first along HEAD's first-parent line: its own rows and, back past
        each rename or move, those of the ID it had before (HIST-04), up to ``HISTORY_HOPS`` such steps."""
        out: list[HistoryRow] = []
        current, before = symbol_id, None
        with self.snapshot():  # read-only: the reader, so it may run inside a caller's snapshot
            for _ in range(HISTORY_HOPS):
                rows = self._reader.execute(
                    """SELECT h.symbol_id, h.rev, h.rev_time, h.author, h.message, h.change, h.old_symbol_id,
                              COALESCE(h.lines_added, 0), COALESCE(h.lines_removed, 0), k.seq
                       FROM symbol_history h JOIN history_commits k ON k.rev = h.rev
                       WHERE h.symbol_id=? AND (? IS NULL OR k.seq < ?)
                       ORDER BY k.seq DESC LIMIT ?""",
                    (current, before, before, limit - len(out)),
                ).fetchall()
                step = None
                for r in rows:
                    out.append(HistoryRow(*r[:9]))
                    if r[5] == "added":
                        break  # older rows under this ID are another symbol's: renamed, moved or deleted before
                    if r[5] in ("renamed", "moved") and r[6]:
                        step = (r[6], r[9])
                        break
                if step is None or len(out) >= limit:
                    break
                current, before = step
        return out

    def relink_tests(self) -> None:
        """Link tests to code again, after a precise indexer confirmed or disputed calls."""
        with self.tx() as c:
            self._link_tests(c)

    def test_links(self, symbol_id: str | None = None) -> list[tuple[str, str, str, str, str]]:
        """``tests`` and ``covers`` edges as (test symbol, its file, code symbol, confidence, link type), all
        or into one symbol. The link type is ``coverage`` for a ``covers`` edge, ``naming`` for a link
        by name only, else ``static``."""
        sql = """SELECT a.s, fp.s, b.s, e.confidence, e.kind, e.resolver FROM idx.edges e
                   JOIN idx.strs a ON a.id=e.src JOIN idx.strs b ON b.id=e.dst JOIN idx.symbols s ON s.sid=e.src
                   JOIN idx.files f ON f.id=s.file_id JOIN idx.strs fp ON fp.id=f.path_sid WHERE e.kind IN (?, ?)"""
        params: list[object] = [int(EdgeKind.TESTS), int(EdgeKind.COVERS)]
        if symbol_id is not None:
            sql += " AND e.dst=(SELECT id FROM idx.strs WHERE s=?)"
            params.append(symbol_id)
        out = []
        for r in self._read(sql, params):
            how = "coverage" if r[4] == EdgeKind.COVERS else "naming" if r[5] == Resolver.NAMING else "static"
            out.append((r[0], r[1], r[2], Confidence(r[3]).name.lower(), how))
        return out

    def _settle_cpp(self, c: sqlite3.Connection, changed: Collection[str] | None = None) -> None:
        """What a C++ file cannot know alone, decided again on every pass from the index as it is, so an
        incremental index stays equal to a full one (ADR-29):

        - an out-of-line definition ``X::f`` of an ``X`` its file does not define is a method when the
          index has a C++ class ``X``, a function when it has only a namespace ``X``, else a method;
        - a call its file bound to a namespace function is low when another file holds an overload of it
          that the file does not show (``_UNSEEN_OVERLOAD``), else medium, as is a call to a method.

        With ``changed`` (the files written since the last pass) only what they can affect is decided
        again: the definitions in them and those whose ``X`` is a name they define now or did before,
        and the calls in them and those to a function whose qualified name they define now or did
        before. Both decisions read nothing else, so the result is that of a full check (ADR-41).
        """
        with self._lock:
            dropped, self._cpp_quals = self._cpp_quals, set()
        files: list[int] = []
        quals: set[str] = set()
        if changed is not None:
            files = [
                fid
                for chunk in _chunked(sorted(changed))
                for (fid,) in c.execute(
                    f"""SELECT f.id FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
                        WHERE f.lang='cpp' AND p.s IN ({",".join("?" * len(chunk))})""",
                    chunk,
                )
            ]
            quals = dropped | {
                q
                for chunk in _chunked(files)
                for (q,) in c.execute(
                    f"""SELECT DISTINCT q.s FROM idx.symbols s JOIN idx.strs q ON q.id=s.qualname_sid
                        WHERE s.file_id IN ({",".join("?" * len(chunk))})""",
                    chunk,
                )
            }
            if not quals and not files:
                return
        unseen_sql = f"""SELECT s.sid, s.kind, q.s, n.s FROM idx.symbols s JOIN idx.files f ON f.id=s.file_id
                JOIN idx.strs q ON q.id=s.qualname_sid JOIN idx.strs n ON n.id=s.name_sid
                LEFT JOIN idx.symbols p ON p.sid=s.parent_sid LEFT JOIN idx.strs pq ON pq.id=p.qualname_sid
                WHERE f.lang='cpp' AND s.kind IN {_CALLABLE} AND instr(q.s, '::')
                  AND q.s <> COALESCE(pq.s, '') || '::' || n.s"""
        if changed is None:
            unseen = c.execute(unseen_sql).fetchall()
        else:
            # The definitions of each X::... by a range of the unique index on strs.s (':' + 1 is ';').
            got = {
                tuple(row)
                for chunk in _chunked(files)
                for row in c.execute(unseen_sql + f" AND s.file_id IN ({','.join('?' * len(chunk))})", chunk)
            }
            for qual in sorted(quals):
                got.update(
                    tuple(row)
                    for row in c.execute(
                        unseen_sql + " AND q.id IN (SELECT id FROM idx.strs WHERE s >= ? AND s < ?)",
                        (qual + "::", qual + ":;"),
                    )
                )
            unseen = sorted(got)
        wanted = {q[: -len(n) - 2] for _, _, q, n in unseen if q.endswith("::" + n)}
        found: dict[str, set[int]] = {}
        for chunk in _chunked(sorted(wanted)):
            for qual, kind in c.execute(
                f"""SELECT q.s, s.kind FROM idx.strs q JOIN idx.symbols s ON s.qualname_sid=q.id
                    JOIN idx.files f ON f.id=s.file_id
                    WHERE q.s IN ({",".join("?" * len(chunk))}) AND f.lang='cpp' AND s.kind IN (?, ?, ?)""",
                (*chunk, int(SymbolKind.CLASS), int(SymbolKind.STRUCT), int(SymbolKind.NAMESPACE)),
            ):
                found.setdefault(qual, set()).add(int(kind))
        for sid, kind, q, n in unseen:
            if not q.endswith("::" + n):
                continue
            kinds = found.get(q[: -len(n) - 2], set())
            want = SymbolKind.FUNCTION if kinds == {int(SymbolKind.NAMESPACE)} else SymbolKind.METHOD
            if kind != want:
                c.execute("UPDATE idx.symbols SET kind=? WHERE sid=?", (int(want), sid))
                quals.add(q)  # a call to it may now count, or no longer count, as a namespace function's
        # A call to what is no longer a namespace function goes back to medium, as its file wrote it.
        calls_sql = f"""SELECT ev.rowid, ev.confidence,
                           CASE WHEN t.kind={int(SymbolKind.FUNCTION)} AND {_UNSEEN_OVERLOAD}
                                THEN {int(Confidence.LOW)} ELSE {int(Confidence.MEDIUM)} END
                    FROM idx.files f JOIN idx.refs r ON r.file_id=f.id JOIN idx.symbols t ON t.sid=r.dst
                    JOIN idx.edge_evidence ev ON ev.ref_id=r.id
                    WHERE f.lang='cpp' AND r.how='local' AND r.kind=? AND (t.kind=? OR ev.confidence<>?)
                      AND ev.resolver=?"""
        kinds_args = (int(EdgeKind.CALLS), int(SymbolKind.FUNCTION), int(Confidence.MEDIUM), int(Resolver.TREESITTER))
        if changed is None:
            rows = c.execute(calls_sql, kinds_args).fetchall()
        else:
            picked: dict[int, tuple[int, int, int]] = {}
            for chunk in _chunked(files):
                for row in c.execute(
                    calls_sql + f" AND r.file_id IN ({','.join('?' * len(chunk))})", (*kinds_args, *chunk)
                ):
                    picked[row[0]] = tuple(row)
            for chunk in _chunked(sorted(quals)):
                for row in c.execute(
                    calls_sql
                    + f" AND t.qualname_sid IN (SELECT id FROM idx.strs WHERE s IN ({','.join('?' * len(chunk))}))",
                    (*kinds_args, *chunk),
                ):
                    picked[row[0]] = tuple(row)
            rows = list(picked.values())
        changed_conf = [(conf, rowid) for rowid, current, conf in rows if current != conf]
        c.executemany("UPDATE idx.edge_evidence SET confidence=? WHERE rowid=?", changed_conf)

    def edge_snapshot(self) -> set[tuple[str, str, str, str]]:
        """All active edges as text tuples, for tests that compare incremental and full indexing."""
        rows = self._read("SELECT src, dst, kind, confidence FROM idx.v_edges WHERE state='active'")
        return {(r[0], r[1], r[2], r[3]) for r in rows}

    # ------------------------------------------------------------------ queries
    _SYMBOL_SELECT = """
        SELECT si.s AS id, sy.kind, n.s AS name, q.s AS qualname, fp.s AS path, f.lang, sy.start_line,
               sy.end_line, sy.signature, sy.docstring, ps.s AS parent_id, sy.is_test, sy.start_col
        FROM idx.symbols sy
        JOIN idx.strs si ON si.id=sy.sid
        JOIN idx.strs n ON n.id=sy.name_sid
        JOIN idx.strs q ON q.id=sy.qualname_sid
        JOIN idx.files f ON f.id=sy.file_id
        JOIN idx.strs fp ON fp.id=f.path_sid
        LEFT JOIN idx.strs ps ON ps.id=sy.parent_sid"""

    @staticmethod
    def _symbol(row: sqlite3.Row) -> SymbolRow:
        return SymbolRow(
            id=row["id"],
            kind=SymbolKind(row["kind"]).name.lower(),
            name=row["name"],
            qualname=row["qualname"],
            path=row["path"],
            lang=row["lang"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            signature=row["signature"],
            docstring=row["docstring"],
            parent_id=row["parent_id"],
            is_test=bool(row["is_test"]),
            start_col=row["start_col"],
        )

    def get_symbol(self, symbol_id: str) -> SymbolRow | None:
        row = _first(self._read(self._SYMBOL_SELECT + " WHERE si.s=?", (symbol_id,)))
        return self._symbol(row) if row else None

    def search_symbols(
        self,
        query: str,
        limit: int = 50,
        offset: int = 0,
        kinds: Sequence[SymbolKind] = (),
        langs: Sequence[str] = (),
    ) -> list[SymbolRow]:
        """Full-text search over names, qualified names, signatures, docstrings and identifier parts.

        Ranked so the definition a reader most likely means comes first: a name or qualified name equal
        to the query (same case, then any case), then code before tests, generated files and type stubs
        (``.pyi``, ``.d.ts``), then top-level symbols before nested ones, definitions before
        variables and constants, and last the text rank (a hit on the name above one on a part of it, above the
        signature or docstring). In a type stub, extra overloads with a collision suffix (``mean~2``,
        ``mean~3``) are left out: the first overload, which has none, stands for them all. Elsewhere a
        suffixed symbol is a second definition (an ``else`` branch, a setter) and is kept, and so is
        everything nested under one.

        ``kinds`` and ``langs`` narrow the hits; an empty sequence means no filter. The filters are
        applied before LIMIT/OFFSET, so a page is always full when enough symbols match.
        """
        terms = [t for t in "".join(ch if ch.isalnum() or ch == "_" else " " for ch in query).split() if t]
        if not terms:
            return []
        match = " ".join(f'"{t}"*' for t in terms)
        where = " WHERE symbols_fts MATCH ? AND NOT " + _FOLDED_OVERLOAD
        params: list[object] = [match]
        if kinds:
            where += f" AND sy.kind IN ({','.join('?' * len(kinds))})"
            params += [int(k) for k in kinds]
        if langs:
            where += f" AND f.lang IN ({','.join('?' * len(langs))})"
            params += list(langs)
        rows = self._read(
            self._SYMBOL_SELECT
            + " JOIN idx.symbols_fts fts ON fts.rowid=sy.sid"
            + where
            + " ORDER BY "
            + _SEARCH_ORDER
            + ", bm25(symbols_fts, 10.0, 5.0, 1.0, 1.0, 3.0) LIMIT ? OFFSET ?",
            (*params, *([query.strip()] * 4), limit, offset),
        )
        return [self._symbol(r) for r in rows]

    def find_files(self, query: str, limit: int = 20) -> list[tuple[str, str, str]]:
        """Files whose path has every word of the query in it, in any case, as (path, language, id of its
        module symbol), best first: the file or the end of the path that the query names, then a file name
        that starts with the last word, then one that has it, then a folder's; each with code before tests,
        fixtures and generated files, and shorter paths first. A last word with a slash (``orders/repo``) is
        the end of a folder and the start of a file name in it."""
        terms = query.lower().split()
        if not terms:
            return []
        rows: Sequence[sqlite3.Row] = self._read(
            f"""SELECT p.s AS path, f.lang, i.s AS id,
                       f.is_test_file OR f.is_generated OR '/' || p.s LIKE '%/fixtures/%' AS side
                FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
                JOIN idx.symbols m ON m.file_id=f.id AND m.kind={int(SymbolKind.MODULE)}
                JOIN idx.strs i ON i.id=m.sid"""
        )
        # Matched here, not in SQL: SQLite's lower() folds ASCII only, and a long text is too many terms.
        rows = [r for r in rows if all(t in r["path"].lower() for t in terms)]
        whole = "/" + query.strip().lower().lstrip("/")
        folder, slash, last = terms[-1].rpartition("/")

        def order(r: sqlite3.Row) -> tuple[int, bool, int, str]:
            path = "/" + r["path"].lower()
            parent, _, name = path.rpartition("/")
            if path.endswith(whole):
                rank = 0
            elif not parent.endswith(folder if slash else ""):
                rank = 3
            elif name.startswith(last):
                rank = 1
            else:
                rank = 2 if last in name else 3
            return rank, bool(r["side"]), len(path), r["path"]

        return [(r["path"], r["lang"], r["id"]) for r in sorted(rows, key=order)[:limit]]

    def match_word(
        self, forms: Sequence[str], prefix: bool, limit: int, side_first: bool = False
    ) -> list[tuple[SymbolRow, float, bool]]:
        """Symbols with one of these words (or, with ``prefix``, a word starting with one) in their name,
        signature or docstring, best first, as
        (symbol, text rank, side): the rank is higher for a better match and for a rarer word, and ``side``
        marks tests, generated files and type stubs, which a question about the code rarely means (ADR-82):
        they come after every other match, or before with ``side_first``."""
        forms = [w for w in forms if w and all(ch.isalnum() or ch == "_" for ch in w)]
        if not forms:
            return []
        rank = "bm25(symbols_fts, 10.0, 4.0, 0.5, 1.5, 8.0)"
        rows = self._read(
            self._SYMBOL_SELECT.replace(
                "SELECT", f"SELECT {rank} AS rank, (f.is_test_file OR f.is_generated OR {_STUB_FILE}) AS side,", 1
            )
            + " JOIN idx.symbols_fts fts ON fts.rowid=sy.sid WHERE symbols_fts MATCH ? AND NOT "
            + _FOLDED_OVERLOAD
            + f" ORDER BY side{' DESC' * side_first}, rank LIMIT ?",
            (" OR ".join(f'"{w}"' + "*" * prefix for w in forms), limit),
        )
        return [(self._symbol(r), -float(r["rank"]), bool(r["side"]) or bool(r["is_test"])) for r in rows]

    def paths_with(self, forms: Sequence[str], limit: int) -> tuple[list[str], int]:
        """Application files with facts whose path holds one of ``forms`` (any case), shortest first, and how many
        files the index holds: a rare word in a path says more (ADR-82)."""
        rows = self._read(
            f"""SELECT fp.s AS path FROM idx.files f JOIN idx.strs fp ON fp.id=f.path_sid
               WHERE EXISTS (SELECT 1 FROM json_each(?) w WHERE instr(lower(fp.s), w.value))
                 AND NOT f.is_test_file AND NOT f.is_generated AND NOT {_STUB_FILE}
                 AND f.state='indexed' ORDER BY length(fp.s), fp.s LIMIT ?""",
            (json.dumps([w.lower() for w in forms if not any(o != w and o in w for o in forms)]), limit),
        )
        total = _first(self._read("SELECT COUNT(*) AS n FROM idx.files"))
        return [r["path"] for r in rows], int(total["n"]) if total else 0

    def side_files(self, paths: Collection[str]) -> set[str]:
        """Those of ``paths`` that are test files, generated files or type stubs."""
        rows = self._read(
            f"""SELECT fp.s AS path FROM idx.files f JOIN idx.strs fp ON fp.id=f.path_sid
                WHERE fp.s IN (SELECT value FROM json_each(?))
                  AND (f.is_test_file OR f.is_generated OR {_STUB_FILE})""",
            (json.dumps(sorted(paths)),),
        )
        return {r["path"] for r in rows}

    def used_by_counts(self, symbol_ids: Collection[str], reads: bool = False) -> dict[str, int]:
        """How many symbols call or extend each of these (undisputed edges): a hub is used by many. With
        ``reads``, also those that hand it on by name or read it."""
        out: dict[str, int] = {}
        ids = list(symbol_ids)
        kinds = (int(EdgeKind.CALLS), int(EdgeKind.INHERITS), *((int(EdgeKind.READS),) if reads else ()))
        for i in range(0, len(ids), 500):  # stay under SQLite's bound-parameter limit
            chunk = ids[i : i + 500]
            rows = self._read(
                f"""SELECT s.s AS id, COUNT(DISTINCT e.src) AS n FROM idx.strs s JOIN idx.edges e ON e.dst=s.id
                    WHERE s.s IN ({",".join("?" * len(chunk))}) AND e.state=0
                      AND e.kind IN ({",".join("?" * len(kinds))}) GROUP BY s.s""",
                (*chunk, *kinds),
            )
            out.update({r["id"]: int(r["n"]) for r in rows})
        return out

    def symbols_named(self, name: str, lang: str) -> list[SymbolRow]:
        """Every symbol of one language with exactly this name, in any file (no ranking, no page)."""
        rows = self._read(self._SYMBOL_SELECT + " WHERE n.s=? AND f.lang=?", (name, lang))
        return [self._symbol(r) for r in rows]

    def symbols_called(self, name: str) -> list[SymbolRow]:
        """Every symbol with exactly this name, in any language."""
        return [self._symbol(r) for r in self._read(self._SYMBOL_SELECT + " WHERE n.s=?", (name,))]

    def symbols_around(self, path: str, line: int) -> list[SymbolRow]:
        """Symbols of a file whose span holds ``line``, outermost first."""
        rows = self._read(
            self._SYMBOL_SELECT + " WHERE fp.s=? AND sy.start_line<=? AND sy.end_line>=? ORDER BY sy.start_line, "
            "sy.end_line DESC",
            (path, line, line),
        )
        return [self._symbol(r) for r in rows]

    def refs_on_line(self, path: str, line: int) -> list[RefRow]:
        """Names used on one line of a file, with what each resolved to: for the name of a web request that is no
        symbol of the project (`api.GET`), the handler of its route."""
        rows = self._read(
            f"""SELECT n.s AS name, r.qualifier, r.kind, r.col, ds.s AS target,
                      IIF(r.dst IS NULL AND e.dst IS NOT NULL, 'route', r.how) AS how,
                      (SELECT MAX(ev.confidence) FROM idx.edge_evidence ev WHERE ev.ref_id=r.id) AS confidence
               FROM idx.refs r JOIN idx.files f ON f.id=r.file_id JOIN idx.strs p ON p.id=f.path_sid
               JOIN idx.strs n ON n.id=r.name_sid
               LEFT JOIN idx.edge_evidence q ON q.ref_id=r.id AND q.resolver={int(Resolver.ROUTE)}
               LEFT JOIN idx.edges e ON e.id=q.edge_id LEFT JOIN idx.strs ds ON ds.id=COALESCE(r.dst, e.dst)
               WHERE p.s=? AND r.line=? AND r.how IS NOT 'receiver' ORDER BY r.col""",
            (path, line),
        )
        return [
            RefRow(
                r["name"],
                r["qualifier"],
                EdgeKind(r["kind"]).name.lower(),
                int(r["col"] or 0),
                r["target"],
                r["how"],
                Confidence(r["confidence"]).name.lower() if r["confidence"] else None,
            )
            for r in rows
        ]

    def references(
        self,
        symbol_id: str,
        limit: int,
        offset: int,
        min_confidence: Confidence = Confidence.LOW,
        kinds: Sequence[EdgeKind] = (),
        user_kinds: Sequence[SymbolKind] = (),
        langs: Sequence[str] = (),
        include_disputed: bool = False,
        users: tuple[Sequence[str], bool] | None = None,
    ) -> tuple[int, list[SiteRow]]:
        """Every place that uses a symbol (calls, imports, inherits; not containment), by file and
        line, at ``min_confidence`` or above, and how many there are in all. ``kinds`` (edge kinds),
        ``user_kinds`` (the kind of the using symbol) and ``langs`` (the language of the file the use
        is in) narrow them when given, before paging. ``users`` is (symbol ids, exclude): keep only uses
        from those symbols, or with exclude leave them out. Uses on disputed edges are left out unless
        ``include_disputed``."""
        target = "e.dst=(SELECT id FROM idx.strs WHERE s=?) AND e.kind<>? AND e.state<=? AND ev.confidence>=?"
        target += f" AND {_SITE}"
        params: tuple[Any, ...] = (symbol_id, int(EdgeKind.CONTAINS), int(include_disputed), int(min_confidence))
        params += (int(min_confidence),)
        if kinds:
            target += f" AND e.kind IN ({','.join('?' * len(kinds))})"
            params += tuple(int(k) for k in kinds)
        if user_kinds:
            target += f" AND u.kind IN ({','.join('?' * len(user_kinds))})"
            params += tuple(int(k) for k in user_kinds)
        if langs:
            target += f" AND f.lang IN ({','.join('?' * len(langs))})"
            params += tuple(langs)
        if users is not None:
            ids, exclude = users
            target += f" AND e.src {'NOT IN' if exclude else 'IN'} (SELECT id FROM idx.strs WHERE s IN "
            target += "(SELECT value FROM json_each(?)))"
            params += (json.dumps(list(ids)),)
        with self.snapshot():
            total = int(
                self._read(
                    "SELECT COUNT(*) FROM idx.edges e JOIN idx.edge_evidence ev ON ev.edge_id=e.id "
                    "JOIN idx.symbols u ON u.sid=e.src "
                    f"JOIN idx.files f ON f.id=ev.file_id WHERE {target}",
                    params,
                )[0][0]
            )
            rows = self._read(
                f"""SELECT us.s AS user_id, un.s AS user_name, fp.s AS path, ev.line, e.kind, ev.confidence,
                           ev.resolver, u.kind AS user_kind, f.lang, e.state
                    FROM idx.edges e
                    JOIN idx.edge_evidence ev ON ev.edge_id=e.id
                    JOIN idx.strs us ON us.id=e.src
                    JOIN idx.symbols u ON u.sid=e.src
                    JOIN idx.strs un ON un.id=u.name_sid
                    JOIN idx.files f ON f.id=ev.file_id
                    JOIN idx.strs fp ON fp.id=f.path_sid
                    WHERE {target}
                    ORDER BY fp.s, ev.line LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            )
        return total, [
            SiteRow(
                r["user_id"],
                r["user_name"],
                r["path"],
                r["line"],
                EdgeKind(r["kind"]).name.lower(),
                Confidence(r["confidence"]).name.lower(),
                Resolver(r["resolver"]).name.lower(),
                SymbolKind(r["user_kind"]).name.lower(),
                r["lang"],
                bool(r["state"]),
            )
            for r in rows
        ]

    def children(self, symbol_id: str) -> list[SymbolRow]:
        rows = self._read(self._SYMBOL_SELECT + " WHERE ps.s=? ORDER BY sy.start_line", (symbol_id,))
        return [self._symbol(r) for r in rows]

    def has_files_under(self, folder: str) -> bool:
        """Whether the index holds a file inside ``folder``; read through the index on strs (see
        ``indexed_paths``), never a scan."""
        row = _first(
            self._read(
                """SELECT 1 FROM idx.strs p JOIN idx.files f ON f.path_sid = p.id
                   WHERE p.s >= ? AND p.s < ? LIMIT 1""",
                (folder + "/", folder + "0"),
            )
        )
        return row is not None

    def places_to_start(self, limit: int = 3) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Where the project's own code starts, and what most of it stands on (ADR-89). First the files with a
        main, command or route, each with its first entry point and how many of that kind it has: those that
        import most of the project's files first, so the application comes before a small script. Then the
        other files that most import. Tests, generated files and sample projects (``fixtures``) count on
        neither side, nor does what only they register."""
        own = "{0}.is_test_file = 0 AND {0}.is_generated = 0 AND '/' || {1}.s NOT LIKE '%/fixtures/%'"
        uses = f"""uses AS MATERIALIZED (
            SELECT DISTINCT sf.id AS src, df.id AS dst FROM idx.edges e
            JOIN idx.symbols ss ON ss.sid = e.src JOIN idx.files sf ON sf.id = ss.file_id
            JOIN idx.strs sp ON sp.id = sf.path_sid
            JOIN idx.symbols ds ON ds.sid = e.dst JOIN idx.files df ON df.id = ds.file_id
            JOIN idx.strs dp ON dp.id = df.path_sid
            WHERE e.kind = {int(EdgeKind.IMPORTS)} AND e.state = 0 AND sf.id <> df.id
                  AND {own.format("sf", "sp")} AND {own.format("df", "dp")})"""
        starts = self._read(
            f"""WITH {uses}, starts AS MATERIALIZED (
                    SELECT f.id AS file, fp.s AS path, e.entry_kind AS kind,
                           COALESCE(NULLIF(e.detail, ''), n.s) AS name,
                           COUNT(*) OVER (PARTITION BY f.id, e.entry_kind) AS many,
                           ROW_NUMBER() OVER (PARTITION BY f.id
                                              ORDER BY {self._ENTRY_ORDER}, e.decl_line, si.s) AS nth
                    {self._ENTRY_FROM} WHERE e.entry_kind <> 'test' AND {own.format("f", "fp")}
                          AND {own.format("df", "dp")})
                SELECT path, kind, name, many FROM starts WHERE nth = 1
                ORDER BY (SELECT COUNT(*) FROM uses WHERE src = file) DESC, many DESC, path LIMIT ?""",
            (limit,),
        )
        used = self._read(
            f"""WITH {uses} SELECT p.s, COUNT(*) AS many FROM uses JOIN idx.files f ON f.id = uses.dst
                JOIN idx.strs p ON p.id = f.path_sid WHERE p.s NOT IN (SELECT value FROM json_each(?))
                GROUP BY f.id HAVING many > 1 ORDER BY many DESC, p.s LIMIT ?""",
            (json.dumps([r[0] for r in starts]), limit),
        )
        return (
            [{"path": path, "kind": kind, "name": name, "count": int(n)} for path, kind, name, n in starts],
            [{"path": path, "count": int(n)} for path, n in used],
        )

    def file_symbols(self, path: str) -> list[SymbolRow]:
        rows = self._read(
            self._SYMBOL_SELECT + " WHERE fp.s=? AND sy.parent_sid IS NULL ORDER BY sy.start_line", (path,)
        )
        return [self._symbol(r) for r in rows]

    def symbols_in_file(self, path: str) -> list[SymbolRow]:
        """Every symbol of one file, nested ones too, by line."""
        rows = self._read(self._SYMBOL_SELECT + " WHERE fp.s=? ORDER BY sy.start_line, si.s", (path,))
        return [self._symbol(r) for r in rows]

    def body_hashes_in_file(self, path: str) -> dict[str, bytes | None]:
        """Each symbol of one file -> its fingerprint (None when it has no body hash)."""
        rows = self._read(
            """SELECT si.s, sy.body_hash FROM idx.symbols sy JOIN idx.strs si ON si.id=sy.sid
               JOIN idx.files f ON f.id=sy.file_id JOIN idx.strs fp ON fp.id=f.path_sid WHERE fp.s=?""",
            (path,),
        )
        return {str(r[0]): bytes(r[1]) if r[1] is not None else None for r in rows}

    def body_hash(self, symbol_id: str) -> bytes | None:
        """A symbol's fingerprint: the hash of its text without whitespace and comments."""
        row = _first(
            self._read(
                "SELECT y.body_hash FROM idx.symbols y JOIN idx.strs s ON s.id = y.sid WHERE s.s=?", (symbol_id,)
            )
        )
        return bytes(row[0]) if row and row[0] is not None else None

    def edges(
        self,
        symbol_id: str,
        direction: str,
        kinds: Iterable[EdgeKind] = (EdgeKind.CALLS,),
        min_confidence: Confidence = Confidence.LOW,
        include_disputed: bool = False,
    ) -> list[EdgeRow]:
        """A symbol's edges of these kinds, one way, at ``min_confidence`` or above, by first line;
        disputed ones only with ``include_disputed``."""
        mine, other = ("src", "dst") if direction == "out" else ("dst", "src")
        kind_list = [int(k) for k in kinds]
        marks = ",".join("?" * len(kind_list))
        rows = self._read(
            f"""SELECT os.s AS other_id, n.s AS other_name, fp.s AS other_path, sy.kind AS other_kind,
                       pp.s AS other_parent, e.kind, e.confidence, e.resolver, e.state,
                       (SELECT ev.line FROM idx.edge_evidence ev WHERE ev.edge_id=e.id
                        ORDER BY ev.line LIMIT 1) AS line,
                       (SELECT ev.args FROM idx.edge_evidence ev WHERE ev.edge_id=e.id
                        ORDER BY ev.line LIMIT 1) AS args
                FROM idx.edges e
                JOIN idx.strs os ON os.id=e.{other}
                JOIN idx.symbols sy ON sy.sid=e.{other}
                JOIN idx.strs n ON n.id=sy.name_sid
                JOIN idx.files f ON f.id=sy.file_id
                JOIN idx.strs fp ON fp.id=f.path_sid
                LEFT JOIN idx.strs pp ON pp.id=sy.parent_sid
                WHERE e.{mine}=(SELECT id FROM idx.strs WHERE s=?) AND e.kind IN ({marks}) AND e.state<=?
                  AND e.confidence>=?
                ORDER BY line""",
            (symbol_id, *kind_list, int(include_disputed), int(min_confidence)),
        )
        return [
            EdgeRow(
                r["other_id"],
                r["other_name"],
                r["other_path"],
                EdgeKind(r["kind"]).name.lower(),
                Confidence(r["confidence"]).name.lower(),
                Resolver(r["resolver"]).name.lower(),
                r["line"],
                r["args"],
                SymbolKind(r["other_kind"]).name.lower(),
                r["other_parent"],
                bool(r["state"]),
            )
            for r in rows
        ]

    def reads_at(self, symbol_id: str, line: int) -> list[str]:
        """The symbols (variables, attributes) that a symbol reads at one line, by the evidence of its
        ``reads`` edges that are not disputed (TRACE-05)."""
        return [
            str(r[0])
            for r in self._read(
                """SELECT DISTINCT d.s FROM idx.strs s JOIN idx.edges e ON e.src = s.id
                   JOIN idx.edge_evidence ev ON ev.edge_id = e.id JOIN idx.strs d ON d.id = e.dst
                   JOIN idx.symbols sy ON sy.sid = e.dst
                   WHERE s.s = ? AND e.kind = ? AND e.state = 0 AND ev.line = ? ORDER BY d.s""",
                (symbol_id, int(EdgeKind.READS), line),
            )
        ]

    def edges_of(
        self,
        symbol_ids: Sequence[str],
        direction: str,
        kinds: Iterable[EdgeKind],
        min_confidence: Confidence,
        include_disputed: bool = False,
    ) -> list[tuple[str, EdgeRow]]:
        """Edges of many symbols in one query, as (symbol id, edge) pairs, at ``min_confidence`` or above:
        a breadth-first walk asks once per hop instead of once per node."""
        if not symbol_ids:
            return []
        mine, other = ("src", "dst") if direction == "out" else ("dst", "src")
        kind_list = [int(k) for k in kinds]
        rows: list[sqlite3.Row] = []
        for i in range(0, len(symbol_ids), 500):  # stay under SQLite's bound-parameter limit
            chunk = symbol_ids[i : i + 500]
            rows += self._read(
                f"""SELECT ms.s AS mine_id, os.s AS other_id, n.s AS other_name, fp.s AS other_path,
                           sy.kind AS other_kind, pp.s AS other_parent, e.kind, e.confidence, e.resolver,
                           e.state, (SELECT MIN(ev.line) FROM idx.edge_evidence ev WHERE ev.edge_id=e.id) AS line
                    FROM idx.strs ms
                    JOIN idx.edges e ON e.{mine}=ms.id
                    JOIN idx.strs os ON os.id=e.{other}
                    JOIN idx.symbols sy ON sy.sid=e.{other}
                    JOIN idx.strs n ON n.id=sy.name_sid
                    JOIN idx.files f ON f.id=sy.file_id
                    JOIN idx.strs fp ON fp.id=f.path_sid
                    LEFT JOIN idx.strs pp ON pp.id=sy.parent_sid
                    WHERE ms.s IN ({",".join("?" * len(chunk))}) AND e.kind IN ({",".join("?" * len(kind_list))})
                      AND e.state<=? AND e.confidence>=?
                    ORDER BY ms.s, line""",
                (*chunk, *kind_list, int(include_disputed), int(min_confidence)),
            )
        # A walk near the node cap reads tens of thousands of rows: plain lookups, not enum calls, name
        # the codes (NFR-03).
        return [
            (
                mine_id,
                EdgeRow(
                    other_id,
                    other_name,
                    other_path,
                    _EDGE_NAMES[kind],
                    _CONFIDENCE_NAMES[confidence],
                    _RESOLVER_NAMES[resolver],
                    line,
                    None,
                    _SYMBOL_NAMES[other_kind],
                    other_parent,
                    state == 1,
                ),
            )
            for (
                mine_id,
                other_id,
                other_name,
                other_path,
                other_kind,
                other_parent,
                kind,
                confidence,
                resolver,
                state,
                line,
            ) in map(tuple, rows)
        ]

    def symbol_nodes(self, sids: Iterable[int]) -> dict[int, NodeRow]:
        """The indexed symbols among ``sids`` (the store's integer IDs), for a graph's nodes."""
        out: dict[int, NodeRow] = {}
        for chunk in _chunked(list(sids)):
            for sid, sym_id, name, kind, path, parent in self._read(
                f"""SELECT sy.sid, si.s, n.s, sy.kind, fp.s, pp.s
                    FROM idx.symbols sy JOIN idx.strs si ON si.id=sy.sid JOIN idx.strs n ON n.id=sy.name_sid
                    JOIN idx.files f ON f.id=sy.file_id JOIN idx.strs fp ON fp.id=f.path_sid
                    LEFT JOIN idx.strs pp ON pp.id=sy.parent_sid
                    WHERE sy.sid IN ({",".join("?" * len(chunk))})""",
                tuple(chunk),
            ):
                out[int(sid)] = NodeRow(sym_id, name, _SYMBOL_NAMES[kind], path, parent)
        return out

    def symbol_sid(self, symbol_id: str) -> int | None:
        """The store's integer ID of an indexed symbol, for ``edges_near`` and ``symbol_nodes``."""
        row = _first(
            self._read("SELECT sy.sid FROM idx.symbols sy JOIN idx.strs s ON s.id=sy.sid WHERE s.s=?", (symbol_id,))
        )
        return int(row[0]) if row else None

    def edges_near(
        self,
        sids: Sequence[int],
        direction: str,
        kinds: Iterable[EdgeKind],
        min_confidence: Confidence,
        include_disputed: bool = False,
        within: Collection[int] | None = None,
    ) -> tuple[list[LinkRow], set[int]]:
        """Edges of many symbols by integer ID, by symbol and line, for a walk that reads far more edges
        than it keeps (NFR-03): the callers of 2,000 functions of a real project have 50,000. No names are
        read (``symbol_nodes`` has them), and with ``within`` only edges whose other end is in it are
        returned, with the other ends left out."""
        mine, other = ("src", "dst") if direction == "out" else ("dst", "src")
        kind_list = [int(k) for k in kinds]
        found: list[sqlite3.Row] = []
        left: set[int] = set()
        for chunk in _chunked(sids):
            found += self._read(
                f"""SELECT e.id, e.{mine}, e.{other}, e.kind, e.confidence, e.resolver, e.state FROM idx.edges e
                    WHERE e.{mine} IN ({",".join("?" * len(chunk))}) AND e.kind IN ({",".join("?" * len(kind_list))})
                      AND e.state<=? AND e.confidence>=?""",
                (*chunk, *kind_list, int(include_disputed), int(min_confidence)),
            )
        if within is not None:
            left = {r[2] for r in found}.difference(within)
            found = [r for r in found if r[2] not in left]
        lines: dict[int, int | None] = {}
        for ids in _chunked([r[0] for r in found]):
            lines.update(
                (int(r[0]), r[1])
                for r in self._read(
                    f"""SELECT edge_id, MIN(line) FROM idx.edge_evidence
                        WHERE edge_id IN ({",".join("?" * len(ids))}) GROUP BY edge_id""",
                    tuple(ids),
                )
            )
        rank = {sid: i for i, sid in enumerate(sids)}
        links = [
            LinkRow(src, dst, _EDGE_NAMES[k], _CONFIDENCE_NAMES[c], _RESOLVER_NAMES[r], lines.get(e), state == 1)
            for e, src, dst, k, c, r, state in found
        ]
        links.sort(key=lambda x: (rank[x.mine], x.line or 0, x.other))
        return links, left

    def file_links(
        self,
        kinds: Sequence[EdgeKind],
        min_confidence: Confidence,
        include_disputed: bool = False,
        from_modules: bool = False,
        in_code: bool = False,
    ) -> list[tuple[str, str, str, int, int]]:
        """Edges between symbols in different files, counted per (source file, target file, kind), with
        how many of them are disputed (none unless ``include_disputed``). ``from_modules`` keeps only edges
        whose source is a module symbol: imports a file makes when it loads, not those inside a function.
        ``in_code`` leaves out calls that only a run showed, and web requests."""
        marks = ",".join("?" * len(kinds))
        rows = self._read(
            f"""SELECT sp.s, dp.s, e.kind, COUNT(*), SUM(e.state)
                FROM idx.edges e
                JOIN idx.symbols s ON s.sid=e.src JOIN idx.files sf ON sf.id=s.file_id
                JOIN idx.strs sp ON sp.id=sf.path_sid
                JOIN idx.symbols d ON d.sid=e.dst JOIN idx.files df ON df.id=d.file_id
                JOIN idx.strs dp ON dp.id=df.path_sid
                WHERE e.state<=? AND e.kind IN ({marks}) AND e.confidence>=? AND sf.id<>df.id
                  AND (? = 0 OR s.kind = {int(SymbolKind.MODULE)}) AND (? = 0 OR {_IN_CODE})
                GROUP BY sp.s, dp.s, e.kind""",
            (
                int(include_disputed),
                *[int(k) for k in kinds],
                int(min_confidence),
                int(from_modules),
                int(in_code),
                int(min_confidence),
            ),
        )
        return [(str(r[0]), str(r[1]), EdgeKind(r[2]).name.lower(), int(r[3]), int(r[4])) for r in rows]

    def first_link(self, source: str, target: str, kinds: Sequence[EdgeKind], least: Confidence) -> dict[str, Any]:
        """The first line of the file ``source`` that uses the file ``target`` in its code, and the symbol it is in."""
        marks = ",".join("?" * len(kinds))
        rows = self._read(
            f"""SELECT si.s, MIN(ev.line) FROM idx.files sf JOIN idx.symbols s ON s.file_id=sf.id
                JOIN idx.edges e ON e.src=s.sid AND e.state=0 AND e.kind IN ({marks})
                JOIN idx.symbols d ON d.sid=e.dst JOIN idx.files df ON df.id=d.file_id
                JOIN idx.edge_evidence ev ON ev.edge_id=e.id AND ev.file_id=sf.id
                  AND ev.confidence>=? AND ev.resolver NOT IN {_NOT_CODE}
                JOIN idx.strs si ON si.id=s.sid
                WHERE sf.path_sid=(SELECT id FROM idx.strs WHERE s=?)
                  AND df.path_sid=(SELECT id FROM idx.strs WHERE s=?)""",
            (*[int(k) for k in kinds], int(least), source, target),
        )
        return {"symbol_id": rows[0][0], "line": rows[0][1]}  # SQLite takes the symbol from the row of the minimum

    def file_subprojects(self) -> dict[str, str]:
        """Path -> the sub-project of every file with facts ('' when it is in none)."""
        rows = self._read(
            """SELECT p.s, COALESCE(sp.s, '') FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
               LEFT JOIN idx.strs sp ON sp.id=f.subproject_sid WHERE length(f.content_hash) > 0"""
        )
        return {str(r[0]): str(r[1]) for r in rows}

    def concept_names(self) -> list[tuple[str, str, str, str, bool]]:
        """(ID, name, kind, path, whether it has a docstring) of the application's modules, types and
        functions: not tests, generated files or stubs, whose names say little of what the code is about."""
        rows = self._read(
            f"""SELECT si.s, n.s, sy.kind, fp.s, sy.docstring IS NOT NULL AND sy.docstring<>''
                FROM idx.symbols sy JOIN idx.files f ON f.id=sy.file_id JOIN idx.strs si ON si.id=sy.sid
                JOIN idx.strs n ON n.id=sy.name_sid JOIN idx.strs fp ON fp.id=f.path_sid
                WHERE sy.kind IN ({",".join(str(int(k)) for k in _CONCEPT_KINDS)}) AND NOT sy.is_test
                  AND NOT f.is_test_file AND NOT f.is_generated AND NOT {_STUB_FILE}"""
        )
        return [(r[0], r[1], SymbolKind(r[2]).name.lower(), r[3], bool(r[4])) for r in rows]

    def clusters(self) -> list[ClusterRow]:
        """Every stored module cluster (ADR-43), by sub-project and id."""
        return [
            ClusterRow(str(r[0]), str(r[1]), str(r[2]), str(r[3]), tuple(json.loads(r[4])), str(r[5]))
            for r in self._read(
                "SELECT id, subproject, name, folder, members, input_key FROM idx.clusters ORDER BY subproject, id"
            )
        ]

    def replace_clusters(self, subproject: str, rows: Sequence[ClusterRow]) -> None:
        """Set the clusters of one sub-project ('' for files in none), dropping the ones it had."""
        with self.tx() as c:
            c.execute("DELETE FROM idx.clusters WHERE subproject=?", (subproject,))
            c.executemany(
                "INSERT INTO idx.clusters(id, subproject, name, folder, members, input_key) VALUES (?,?,?,?,?,?)",
                [(r.id, subproject, r.name, r.folder, json.dumps(list(r.members)), r.input_key) for r in rows],
            )

    def drop_clusters_except(self, subprojects: Collection[str]) -> None:
        """Remove the clusters of sub-projects that no longer have files."""
        with self.tx() as c:
            keep = sorted(subprojects)
            c.execute(f"DELETE FROM idx.clusters WHERE subproject NOT IN ({','.join('?' * len(keep))})", keep)

    def cluster_overrides(self) -> list[ClusterOverride]:
        """Every rename and pin of a module cluster (ADR-47), by id."""
        return [
            ClusterOverride(
                str(r[0]), str(r[1]), None if r[2] is None else str(r[2]), bool(r[3]), tuple(json.loads(r[4]))
            )
            for r in self._read("SELECT id, subproject, name, pinned, members FROM cluster_overrides ORDER BY id")
        ]

    def put_cluster_override(self, row: ClusterOverride, replaces: str | None = None) -> None:
        """Store a rename or pin (under ``replaces``' id when it moved to another cluster); one with
        neither a name nor a pin is removed."""
        with self.tx() as c:
            c.execute("DELETE FROM cluster_overrides WHERE id IN (?, ?)", (row.id, replaces or row.id))
            if row.name is not None or row.pinned:
                c.execute(
                    "INSERT INTO cluster_overrides(id, subproject, name, pinned, members, updated_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (row.id, row.subproject, row.name, int(row.pinned), json.dumps(list(row.members)), now()),
                )

    def symbol_counts(self) -> dict[str, int]:
        """Path -> number of symbols in the file (its module symbol included)."""
        rows = self._read(
            """SELECT p.s, COUNT(sy.sid) FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
               LEFT JOIN idx.symbols sy ON sy.file_id=f.id GROUP BY f.id"""
        )
        return {str(r[0]): int(r[1]) for r in rows}

    def aside_files(self) -> set[str]:
        """The paths of tests, generated files and sample projects (under a ``fixtures`` folder)."""
        rows = self._read(
            """SELECT p.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid
               WHERE f.is_test_file OR f.is_generated OR '/' || p.s LIKE '%/fixtures/%'"""
        )
        return {str(r[0]) for r in rows}

    def counts(self) -> dict[str, int]:
        row = self._read(
            """SELECT (SELECT COUNT(*) FROM idx.files) AS files, (SELECT COUNT(*) FROM idx.symbols) AS symbols,
                      (SELECT COUNT(*) FROM idx.edges) AS edges, (SELECT COUNT(*) FROM idx.refs) AS refs,
                      (SELECT COUNT(*) FROM idx.refs WHERE dst IS NULL AND how IS NOT 'receiver') AS unresolved"""
        )[0]
        return {k: int(v) for k, v in dict(row).items()}

    def index_overview(self) -> dict[str, Any]:
        """When the index last read a file, and how many indexed files each language has (WS-01). A ``.c``
        file is read by the C++ adapter and stored as ``cpp`` (ADR-74); it counts here as ``c``."""
        langs = self._read(
            """SELECT CASE WHEN f.lang = 'cpp' AND substr(p.s, -2) = '.c' THEN 'c' ELSE f.lang END AS shown,
                      COUNT(*) FROM idx.files f JOIN idx.strs p ON p.id = f.path_sid
               WHERE f.state = 'indexed' GROUP BY shown ORDER BY COUNT(*) DESC, shown"""
        )
        row = _first(self._read("SELECT MAX(indexed_at) FROM idx.files"))
        return {
            "indexed_at": str(row[0]) if row and row[0] is not None else None,
            "languages": [{"lang": str(r[0]), "files": int(r[1])} for r in langs],
        }

    def has_evidence(self, resolver: Resolver, lang: str = "", until: str | None = None) -> bool:
        """Whether any edge holds evidence from this resolver (a SCIP index was applied, ADR-70), read in a file
        of ``lang`` and recorded at ``until`` or before when they are given."""
        # Asked per file through edge_evidence_file (file_id, resolver), a lookup per file and never a scan
        # of every piece of evidence: precise evidence always names the file it was read in.
        found = self._read(
            """SELECT 1 FROM idx.files f WHERE (? = '' OR f.lang = ?) AND EXISTS (
                 SELECT 1 FROM idx.edge_evidence e WHERE e.file_id=f.id AND e.resolver=?
                 AND (? IS NULL OR e.recorded_at <= ?)) LIMIT 1""",
            (lang, lang, int(resolver), until, until),
        )
        return _first(found) is not None

    def newest_job(self, job_type: str) -> JobRow | None:
        """The job of ``job_type`` created last, whatever its state."""
        rows = self._read("SELECT * FROM jobs WHERE type=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (job_type,))
        return self._job(rows[0]) if rows else None

    def last_job(self, job_type: str, state: str = "done") -> JobRow | None:
        rows = self._read(
            "SELECT * FROM jobs WHERE type=? AND state=? ORDER BY finished_at DESC LIMIT 1", (job_type, state)
        )
        return self._job(rows[0]) if rows else None

    def file_stats(self) -> list[FileStatRow]:
        """Line and symbol counts of every file the index holds facts for (not one that failed before
        it was ever read), sorted by path. Read inside ``snapshot()`` so the two queries see the same index."""
        kinds: dict[int, dict[str, int]] = {}
        for r in self._read("SELECT file_id, kind, COUNT(*) FROM idx.symbols GROUP BY file_id, kind"):
            kinds.setdefault(int(r[0]), {})[SymbolKind(r[1]).name.lower()] = int(r[2])
        rows = self._read(
            """SELECT f.id, p.s, f.lang, sp.s, f.loc_code, f.loc_comment, f.loc_blank, f.is_test_file, f.is_generated
               FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid LEFT JOIN idx.strs sp ON sp.id=f.subproject_sid
               WHERE length(f.content_hash) > 0 ORDER BY p.s"""
        )
        return [
            FileStatRow(r[1], r[2], r[3], int(r[4]), int(r[5]), int(r[6]), bool(r[7]), bool(r[8]), kinds.get(r[0], {}))
            for r in rows
        ]

    def largest_symbols(
        self, kinds: Iterable[SymbolKind], prefix: str, include_tests: bool, include_generated: bool, limit: int
    ) -> list[SymbolRow]:
        """The symbols of the given kinds that span the most lines, in files under ``prefix`` (a
        folder or file path; empty for all). Test code and generated files are left out unless asked."""
        codes = [int(k) for k in kinds]
        rows = self._read(
            self._SYMBOL_SELECT
            + f""" WHERE sy.kind IN ({",".join("?" * len(codes))})
                   AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')
                   AND (? OR f.is_test_file = 0) AND (? OR f.is_generated = 0)
                   ORDER BY sy.end_line - sy.start_line DESC, si.s LIMIT ?""",
            (*codes, prefix, prefix, prefix, prefix, include_tests, include_generated, limit),
        )
        return [self._symbol(r) for r in rows]

    _UNDER = "(? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')"  # a folder or file; '' = all
    _CLASSY = (SymbolKind.CLASS, SymbolKind.STRUCT, SymbolKind.INTERFACE, SymbolKind.ENUM, SymbolKind.NAMESPACE)

    def outline_symbols(self, prefix: str, limit: int) -> list[SymbolRow]:
        """The symbols of application code under ``prefix`` (no test files, no generated files, no tests)
        that a summary's outline lists: top-level ones and those directly inside a top-level class, struct,
        interface, enum or namespace, by path and line, at most ``limit`` (ADR-73). A file's top-level
        symbols are those in its module symbol, or in none where a language has no module symbol."""
        classy, module = ",".join(str(int(k)) for k in self._CLASSY), int(SymbolKind.MODULE)
        rows = self._read(
            self._SYMBOL_SELECT
            + f""" LEFT JOIN idx.symbols pa ON pa.sid = sy.parent_sid
                   LEFT JOIN idx.symbols gp ON gp.sid = pa.parent_sid
                   WHERE sy.kind NOT IN ({int(SymbolKind.MODULE)}, {int(SymbolKind.IMPORT)}, {int(SymbolKind.BLOCK)})
                   AND sy.is_test = 0 AND f.is_test_file = 0 AND f.is_generated = 0
                   AND (sy.parent_sid IS NULL OR pa.kind = {module}
                        OR (pa.kind IN ({classy}) AND (pa.parent_sid IS NULL OR gp.kind = {module})))
                   AND {self._UNDER}
                   ORDER BY fp.s, sy.start_line, si.s LIMIT ?""",
            (prefix, prefix, prefix, prefix, limit),
        )
        return [self._symbol(r) for r in rows]

    def most_used(self, prefix: str, limit: int) -> list[tuple[str, int]]:
        """(symbol id, uses) for the symbols of application code under ``prefix`` that application code in
        other files uses most: active calls, reads, imports, references and bases, highest first (ADR-73)."""
        kinds = (EdgeKind.CALLS, EdgeKind.READS, EdgeKind.IMPORTS, EdgeKind.REFERENCES, EdgeKind.INHERITS)
        rows = self._read(
            f"""SELECT si.s, COUNT(*) AS uses FROM idx.edges e
                JOIN idx.symbols d ON d.sid = e.dst JOIN idx.files f ON f.id = d.file_id
                JOIN idx.strs fp ON fp.id = f.path_sid JOIN idx.strs si ON si.id = d.sid
                JOIN idx.symbols s ON s.sid = e.src JOIN idx.files sf ON sf.id = s.file_id
                WHERE e.state = 0 AND e.kind IN ({",".join(str(int(k)) for k in kinds)})
                  AND s.file_id <> d.file_id AND sf.is_test_file = 0 AND s.is_test = 0
                  AND d.kind NOT IN ({int(SymbolKind.MODULE)}, {int(SymbolKind.IMPORT)})
                  AND f.is_test_file = 0 AND f.is_generated = 0 AND {self._UNDER}
                GROUP BY d.sid ORDER BY uses DESC, si.s LIMIT ?""",
            (prefix, prefix, prefix, prefix, limit),
        )
        return [(str(r[0]), int(r[1])) for r in rows]

    def body_hashes_under(self, prefix: str) -> list[tuple[str, bytes | None]]:
        """(symbol id, body hash) of every symbol of application code under ``prefix``, by id: what a
        summary of it describes, for its staleness (DOC-05, ADR-73)."""
        rows = self._read(
            f"""SELECT si.s, sy.body_hash FROM idx.symbols sy JOIN idx.strs si ON si.id = sy.sid
                JOIN idx.files f ON f.id = sy.file_id JOIN idx.strs fp ON fp.id = f.path_sid
                WHERE f.is_test_file = 0 AND f.is_generated = 0 AND sy.is_test = 0 AND {self._UNDER}
                ORDER BY si.s""",
            (prefix, prefix, prefix, prefix),
        )
        return [(str(r[0]), bytes(r[1]) if r[1] is not None else None) for r in rows]

    def code_functions(self, prefix: str) -> list[SymbolRow]:
        """The functions and methods of application code in files under ``prefix`` (a folder or file path;
        empty for all), by path and line: no tests, no test files, no generated files, and no C++
        declaration without a body (its definition is the function), for coverage gaps (TEST-07)."""
        rows = self._read(
            self._SYMBOL_SELECT
            + f""" WHERE sy.kind IN {_CALLABLE} AND sy.is_test = 0 AND f.is_test_file = 0 AND f.is_generated = 0
                   AND NOT (f.lang = 'cpp' AND sy.body_hash IS NULL)
                   AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')
                   ORDER BY fp.s, sy.start_line, si.s""",
            (prefix, prefix, prefix, prefix),
        )
        return [self._symbol(r) for r in rows]

    def unused_functions(self, prefix: str) -> list[SymbolRow]:
        """The functions and methods of application code under ``prefix`` (as ``code_functions``) that
        nothing in the project uses: no active edge other than ``contains`` reaches them, they override
        nothing (an ``overrides`` edge, or a member of the same name in a class theirs inherits from, at
        any depth: a call through the base may run them), no unresolved reference has their name
        (``x.run()`` or ``call(x.run)`` on a value of unknown type may be theirs), and for C++ no other
        symbol of the same qualified name (its declaration) is reached either (STATS-07, ADR-44). By path
        and line."""
        rows = self._read(
            self._SYMBOL_SELECT
            + f""" WHERE sy.kind IN {_CALLABLE} AND sy.is_test = 0 AND f.is_test_file = 0 AND f.is_generated = 0
                   AND NOT (f.lang = 'cpp' AND sy.body_hash IS NULL)
                   AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')
                   AND NOT EXISTS (SELECT 1 FROM idx.edges e
                                   WHERE e.dst = sy.sid AND e.kind <> {int(EdgeKind.CONTAINS)} AND e.state = 0)
                   AND NOT EXISTS (SELECT 1 FROM idx.edges e
                                   WHERE e.src = sy.sid AND e.kind = {int(EdgeKind.OVERRIDES)})
                   AND NOT (sy.parent_sid IS NOT NULL AND EXISTS (
                       WITH RECURSIVE base(sid) AS (
                           SELECT e.dst FROM idx.edges e
                           WHERE e.src = sy.parent_sid AND e.kind = {int(EdgeKind.INHERITS)} AND e.state = 0
                           UNION
                           SELECT e.dst FROM base CROSS JOIN idx.edges e ON e.src = base.sid
                           WHERE e.kind = {int(EdgeKind.INHERITS)} AND e.state = 0)
                       SELECT 1 FROM base CROSS JOIN idx.symbols m INDEXED BY symbols_parent
                       ON m.parent_sid = base.sid WHERE m.name_sid = sy.name_sid))
                   AND NOT EXISTS (SELECT 1 FROM idx.refs r WHERE r.name_sid = sy.name_sid AND r.dst IS NULL
                                   AND r.how IS NOT 'receiver'
                                   AND (r.how IS NOT 'hidden' OR r.qualifier IS NOT NULL))
                   AND NOT (f.lang = 'cpp' AND EXISTS (
                       SELECT 1 FROM idx.symbols o JOIN idx.edges e ON e.dst = o.sid
                       WHERE o.qualname_sid = sy.qualname_sid AND o.sid <> sy.sid
                         AND e.kind <> {int(EdgeKind.CONTAINS)} AND e.state = 0))
                   ORDER BY fp.s, sy.start_line, si.s""",
            (prefix, prefix, prefix, prefix),
        )
        return [self._symbol(r) for r in rows]

    def unindexed_paths(self) -> list[str]:
        """The files that could not be read or are too large: nothing (new) is known of what they use."""
        rows = self._read(
            """SELECT p.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid WHERE f.state<>'indexed' ORDER BY p.s"""
        )
        return [str(r[0]) for r in rows]

    def unreadable_files(self, prefix: str) -> list[tuple[str, str, int]]:
        """(path, state, parse errors) of the files under ``prefix`` that failed to index or parsed with
        errors, by path (STATS-07)."""
        rows = self._read(
            """SELECT fp.s, f.state, f.parse_errors FROM idx.files f JOIN idx.strs fp ON fp.id = f.path_sid
               WHERE (f.state = 'failed' OR f.parse_errors > 0)
                 AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')
               ORDER BY fp.s""",
            (prefix, prefix, prefix, prefix),
        )
        return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]

    # ------------------------------------------------------------------ jobs (state.db)
    def create_job(self, job_id: str, job_type: str, params: dict[str, Any], started_by: str, attempt: int = 1) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO jobs(id, type, state, params, created_at, started_by, attempt) VALUES (?,?,?,?,?,?,?)",
                (job_id, job_type, "queued", json.dumps(params), now(), started_by, attempt),
            )

    def job_params(self, job_id: str) -> dict[str, Any] | None:
        """What a job was started with, kept for a retry (ADR-62); None when there is no such job. Not on
        ``JobRow``: job reads stay as they were, so a block run's inputs are not shown to every reader."""
        row = _first(self._read("SELECT params FROM jobs WHERE id=?", (job_id,)))
        if row is None:
            return None
        params = json.loads(row["params"] or "{}")
        return params if isinstance(params, dict) else {}

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"state", "progress", "detail", "started_at", "finished_at", "result", "attempt"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"unknown job fields {bad}")
        if "result" in fields and fields["result"] is not None:
            fields["result"] = json.dumps(fields["result"])
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))

    def get_job(self, job_id: str) -> JobRow | None:
        row = _first(self._read("SELECT * FROM jobs WHERE id=?", (job_id,)))
        return self._job(row) if row else None

    @staticmethod
    def _job(row: sqlite3.Row) -> JobRow:
        return JobRow(
            row["id"],
            row["type"],
            row["state"],
            row["progress"],
            row["detail"],
            row["started_by"],
            row["created_at"],
            row["finished_at"],
            json.loads(row["result"]) if row["result"] else None,
            row["attempt"],
        )

    def fail_interrupted_jobs(self) -> int:
        """Mark jobs left queued or running by a server that stopped as failed. Returns how many."""
        with self.tx() as c:
            cur = c.execute(
                "UPDATE jobs SET state='failed', finished_at=?, result=? WHERE state IN ('queued', 'running')",
                (now(), json.dumps({"error": "the server stopped before the job finished", "cause": "interrupted"})),
            )
            return int(cur.rowcount)

    def list_jobs(self, limit: int = 50) -> list[JobRow]:
        return [self._job(r) for r in self._read("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]

    def checkpoint(self) -> None:
        """Fold the WAL back into the database files so they don't grow without limit."""
        with self._lock:
            self._conn.execute("PRAGMA idx.wal_checkpoint(TRUNCATE)")
            self._conn.execute("PRAGMA main.wal_checkpoint(TRUNCATE)")

    # ------------------------------------------------------------------ tests (state.db)
    def replace_tests(self, framework: str, subproject: str, rows: Sequence[TestRow]) -> None:
        """Replace what one framework discovered in one sub-project (TEST-01). Run history is kept.

        A row's ``symbol_id`` is kept only when the index has that symbol; the index is read in the same
        write transaction, so the link matches the index as it is now.
        """
        with self.tx() as c:
            c.execute("DELETE FROM tests WHERE framework=? AND subproject=?", (framework, subproject))
            known = {
                str(r[0])
                for r in c.execute(
                    "SELECT si.s FROM idx.symbols sy JOIN idx.strs si ON si.id=sy.sid WHERE si.s IN "
                    "(SELECT value FROM json_each(?))",
                    (json.dumps(sorted({r.symbol_id for r in rows if r.symbol_id})),),
                )
            }
            c.executemany(
                "INSERT OR REPLACE INTO tests(id, symbol_id, framework, runner_id, file, line, params, subproject,"
                " state, collect_error) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        r.id,
                        r.symbol_id if r.symbol_id in known else None,
                        framework,
                        r.runner_id,
                        r.file,
                        r.line,
                        json.dumps(r.params),
                        subproject,
                        r.state,
                        r.collect_error,
                    )
                    for r in rows
                ],
            )

    def record_test_result(
        self, run_id: str, test_id: str, status: str, duration_ms: int, message: str | None, stack: str | None,
        started_at: str, code_rev: str | None = None,
    ) -> None:  # fmt: skip
        """One test's result in one run (TEST-05), with the code it ran on (``code_rev``, ADR-40). A later
        report for the same test and run wins (a teardown error after the call passed)."""
        with self.tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO test_runs(run_id, test_id, status, duration_ms, message, stack, started_at,"
                " code_rev) VALUES (?,?,?,?,?,?,?,?)",
                (
                    run_id, test_id, status, duration_ms, message, stack.encode("utf-8") if stack else None,
                    started_at, code_rev,
                ),
            )  # fmt: skip

    def code_rev(self) -> str:
        """What code the index holds now, for telling runs on the same code apart (ADR-40): a digest of every
        indexed file's path and content hash. Files changed on disk but not indexed yet are not in it."""
        digest = hashlib.sha256()
        for path, content_hash in self._read(
            "SELECT p.s, f.content_hash FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid ORDER BY p.s"
        ):
            digest.update(path.encode("utf-8") + b"\0" + bytes(content_hash or b"") + b"\n")
        return digest.hexdigest()[:32]

    def has_snapshot(self, rev: str, scope: str = "workspace", key: str = "") -> bool:
        return bool(
            self._read("SELECT 1 FROM stats_snapshots WHERE rev=? AND scope=? AND scope_key=?", (rev, scope, key))
        )

    def snapshot_revs(self, scope: str = "workspace", key: str = "") -> set[str]:
        """The commits with a stats snapshot in this scope."""
        rows = self._read("SELECT rev FROM stats_snapshots WHERE scope=? AND scope_key=?", (scope, key))
        return {str(r[0]) for r in rows}

    def first_snapshot_at(self) -> str | None:
        """When the index first took a snapshot; None before that."""
        rows = self._read("SELECT MIN(taken_at) FROM stats_snapshots WHERE scope='workspace' AND scope_key=''")
        return None if rows[0][0] is None else str(rows[0][0])

    def put_snapshot(self, rev: str, taken_at: str, metrics: dict[str, Any], scope: str = "workspace",
                     key: str = "") -> None:  # fmt: skip
        """Store the stats of one commit (STATS-08, ADR-42). A later snapshot of the same commit replaces its
        metrics and keeps the time the commit was first seen, so the trend stays in the order commits came."""
        blob = zlib.compress(json.dumps(metrics, sort_keys=True).encode("utf-8"))
        with self.tx() as c:
            c.execute(
                """INSERT INTO stats_snapshots(rev, taken_at, scope, scope_key, metrics) VALUES (?,?,?,?,?)
                   ON CONFLICT(rev, scope, scope_key) DO UPDATE SET metrics=excluded.metrics""",
                (rev, taken_at, scope, key, blob),
            )

    def snapshots(self, limit: int, scope: str = "workspace", key: str = "") -> list[tuple[str, str, dict[str, Any]]]:
        """The newest ``limit`` stats snapshots, oldest first: (commit, taken at, metrics)."""
        rows = self._read(
            """SELECT rev, taken_at, metrics FROM stats_snapshots WHERE scope=? AND scope_key=?
               ORDER BY taken_at DESC LIMIT ?""",
            (scope, key, limit),
        )
        return [(r[0], r[1], json.loads(zlib.decompress(r[2]))) for r in reversed(rows)]

    def past_snapshots(self, limit: int) -> list[tuple[str, str, dict[str, Any]]]:
        """The newest ``limit`` snapshots counted from the git history, oldest first, in the order of HEAD's
        line as the last history read left it: commit times tie and jump. One no longer on it is left out."""
        rows = self._read(
            """SELECT s.rev, s.taken_at, s.metrics FROM stats_snapshots s JOIN history_commits h ON h.rev=s.rev
               WHERE s.scope='history' AND s.scope_key='' ORDER BY h.seq DESC LIMIT ?""",
            (limit,),
        )
        return [(r[0], r[1], json.loads(zlib.decompress(r[2]))) for r in reversed(rows)]

    def past_uncounted(self) -> bool:
        """Whether commits read from the git history are older than the index's first snapshot, and none of them
        is counted: they were read before a history read counted them for the trend."""
        rows = self._read(
            """WITH own AS (SELECT rev, taken_at FROM stats_snapshots WHERE scope='workspace' AND scope_key='')
               SELECT NOT EXISTS (SELECT 1 FROM stats_snapshots WHERE scope='history')
                      AND EXISTS (SELECT 1 FROM history_commits h
                                  WHERE h.rev_time < (SELECT MIN(taken_at) FROM own) AND h.seq < IFNULL(
                                    (SELECT MIN(o.seq) FROM history_commits o JOIN own ON own.rev=o.rev), h.seq + 1))"""
        )
        return bool(rows[0][0])

    def test_history(self, test_id: str, limit: int) -> list[tuple[str, str, int | None, str | None, str, str | None]]:
        """One test's runs, newest first (TEST-06): (run id, status, duration, message, started at, code rev)."""
        rows = self._read(
            """SELECT run_id, status, duration_ms, message, started_at, code_rev FROM test_runs
               WHERE test_id=? ORDER BY rowid DESC LIMIT ?""",
            (test_id, limit),
        )
        return [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]

    # The last result is the last one written: rowids only grow, and INSERT OR REPLACE gives a new one.
    def symbol_spans(self, paths: Collection[str]) -> dict[str, list[tuple[str, int, int]]]:
        """Every symbol of the given files, modules included, as (id, start line, end line), by path."""
        rows = self._read(
            """SELECT fp.s, si.s, sy.start_line, sy.end_line FROM idx.symbols sy
               JOIN idx.strs si ON si.id=sy.sid JOIN idx.files f ON f.id=sy.file_id
               JOIN idx.strs fp ON fp.id=f.path_sid WHERE fp.s IN (SELECT value FROM json_each(?))""",
            (json.dumps(sorted(paths)),),
        )
        out: dict[str, list[tuple[str, int, int]]] = {}
        for r in rows:
            out.setdefault(r[0], []).append((r[1], r[2], r[3]))
        return out

    def record_executable(self, run_id: str, lines: dict[str, list[int]], hashes: dict[str, bytes]) -> None:
        """Store the statement lines of each file a coverage run measured (ADR-39), each with the content
        hash of the file as the run saw it (none when unknown: stale from the start)."""
        with self.tx() as c:
            c.executemany(
                "INSERT OR REPLACE INTO executable_lines(path, lines, file_hash, run_id) VALUES (?,?,?,?)",
                [(path, pack_lines(ls), hashes.get(path), run_id) for path, ls in sorted(lines.items())],
            )

    def unreached(self, prefix: str) -> list[tuple[str, list[int], list[int]]]:
        """(path, statement lines, lines a test reached) for each application file under ``prefix`` whose
        statement lines are fresh, by path (TEST-07, ADR-39). Reached lines are the fresh coverage of
        every discovered test in the file's symbols; test and generated files are left out."""
        rows = self._read(
            """SELECT el.path, el.lines, f.id FROM executable_lines el
               JOIN idx.strs fp ON fp.s=el.path JOIN idx.files f ON f.path_sid=fp.id
               WHERE el.file_hash = f.content_hash AND f.is_test_file = 0 AND f.is_generated = 0
                 AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')
               ORDER BY el.path""",
            (prefix, prefix, prefix, prefix),
        )
        reached: dict[int, set[int]] = {}
        for file_id, blob in self._read(
            f"""SELECT sy.file_id, cl.lines FROM coverage_links cl JOIN tests t ON t.id=cl.test_id
                JOIN idx.strs si ON si.s=cl.symbol_id
                JOIN idx.symbols sy ON sy.sid=si.id JOIN idx.files f ON f.id=sy.file_id
                JOIN idx.strs fp ON fp.id=f.path_sid
                WHERE {_FRESH} AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')""",
            (prefix, prefix, prefix, prefix),
        ):
            reached.setdefault(file_id, set()).update(unpack_lines(blob))
        return [(path, unpack_lines(packed), sorted(reached.get(fid, ()))) for path, packed, fid in rows]

    def replace_coverage(
        self,
        test_id: str,
        run_id: str,
        links: Sequence[tuple[str, list[int], float]],
        measured: dict[str, bytes | None] | None = None,
    ) -> None:
        """Replace one test's coverage (TEST-03, ADR-34): the lines it ran in each symbol, and the share of
        the symbol's lines that is, each with the content hash the index has for the symbol's file. The
        lines are positions in that content: once the file changes they are stale (``_FRESH``). With
        ``measured`` (symbol id -> hash of the file content the run saw), a row whose file the run saw
        with other content than the index has gets no hash: it is stale from the start."""
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO coverage_runs(test_id, run_id) VALUES (?, ?)", (test_id, run_id))
            c.execute("DELETE FROM coverage_links WHERE test_id=?", (test_id,))
            c.executemany(
                """INSERT INTO coverage_links(test_id, symbol_id, lines, line_ratio, run_id, file_hash)
                   VALUES (?,?,?,?,?, (SELECT f.content_hash FROM idx.strs si JOIN idx.symbols sy ON sy.sid=si.id
                                       JOIN idx.files f ON f.id=sy.file_id WHERE si.s=?
                                       AND (? OR f.content_hash=?)))""",
                [
                    (test_id, sid, pack_lines(lines), ratio, run_id, sid, measured is None, (measured or {}).get(sid))
                    for sid, lines, ratio in links
                ],
            )

    def coverage_pairs(
        self, symbol_id: str | None = None, test_id: str | None = None, test_ids: Collection[str] | None = None
    ) -> list[tuple[str, str]]:
        """(test id, symbol id) for each stored coverage row of a discovered test and an indexed symbol whose
        file has not changed since (``_FRESH``), all or for one symbol or one test: coverage is per test,
        never widened to its file."""
        sql = f"""SELECT cl.test_id, cl.symbol_id FROM coverage_links cl JOIN tests t ON t.id=cl.test_id
                  JOIN idx.strs s ON s.s=cl.symbol_id JOIN idx.symbols sy ON sy.sid=s.id
                  JOIN idx.files f ON f.id=sy.file_id WHERE {_FRESH}"""
        params: list[str] = []
        if symbol_id is not None:
            sql += " AND cl.symbol_id=?"
            params.append(symbol_id)
        if test_id is not None:
            sql += " AND cl.test_id=?"
            params.append(test_id)
        if test_ids is None:
            return [(r[0], r[1]) for r in self._read(sql, params)]
        out: list[tuple[str, str]] = []  # one query per chunk of tests (a page of the Tests table)
        for chunk in _chunked(sorted(set(test_ids))):
            marks = ",".join("?" * len(chunk))
            out += [(r[0], r[1]) for r in self._read(f"{sql} AND cl.test_id IN ({marks})", [*params, *chunk])]
        return out

    def coverage_tests(self, symbol_ids: Collection[str]) -> list[tuple[str, str, bool]]:
        """(test id, symbol id, stale) for each stored coverage row of a discovered test into one of
        ``symbol_ids``, stale ones included: a change to a file makes its coverage stale (``_FRESH``), yet
        the tests that ran the code before the change are the ones to run after it (ADR-51 addendum)."""
        out: list[tuple[str, str, bool]] = []
        for part in _chunked(sorted(set(symbol_ids))):
            out += [
                (str(r[0]), str(r[1]), not r[2])
                for r in self._read(
                    f"""SELECT cl.test_id, cl.symbol_id, sy.sid IS NOT NULL AND {_FRESH}
                        FROM coverage_links cl JOIN tests t ON t.id = cl.test_id
                        LEFT JOIN idx.strs s ON s.s = cl.symbol_id LEFT JOIN idx.symbols sy ON sy.sid = s.id
                        LEFT JOIN idx.files f ON f.id = sy.file_id
                        WHERE cl.symbol_id IN ({",".join("?" * len(part))}) ORDER BY cl.test_id, cl.symbol_id""",
                    part,
                )
            ]
        return out

    def removed_coverage(self) -> list[tuple[str, str, bool]]:
        """(test id, symbol id, True) for each stored coverage row of a discovered test into a symbol the
        index no longer has: code since removed (ADR-51 addendum)."""
        return [
            (str(r[0]), str(r[1]), True)
            for r in self._read(
                """SELECT cl.test_id, cl.symbol_id FROM coverage_links cl JOIN tests t ON t.id = cl.test_id
                   WHERE NOT EXISTS (SELECT 1 FROM idx.strs s JOIN idx.symbols sy ON sy.sid = s.id
                                     WHERE s.s = cl.symbol_id) ORDER BY cl.test_id, cl.symbol_id"""
            )
        ]

    def coverage_run(self, test_id: str) -> str | None:
        """The run that last measured a test's coverage, also when it covered nothing; None if none did."""
        rows = self._read("SELECT run_id FROM coverage_runs WHERE test_id=?", (test_id,))
        return str(rows[0][0]) if rows else None

    def coverage_of(self, test_id: str) -> list[tuple[str, list[int], float, str, bool]]:
        """One test's coverage as (symbol id, lines, line ratio, run id, stale), by symbol id. A row is stale
        when the symbol's file changed since it was measured, or the index no longer has the symbol."""
        rows = self._read(
            f"""SELECT cl.symbol_id, cl.lines, cl.line_ratio, cl.run_id, f.id IS NOT NULL AND {_FRESH}
                FROM coverage_links cl LEFT JOIN idx.strs s ON s.s=cl.symbol_id
                LEFT JOIN idx.symbols sy ON sy.sid=s.id LEFT JOIN idx.files f ON f.id=sy.file_id
                WHERE cl.test_id=? ORDER BY cl.symbol_id""",
            (test_id,),
        )
        return [(r[0], unpack_lines(r[1]), float(r[2]), r[3], not r[4]) for r in rows]

    _LAST_RUN = "(SELECT {col} FROM test_runs r WHERE r.test_id=t.id ORDER BY r.rowid DESC LIMIT 1)"

    # A test is flaky when it both passed and failed (or errored) on the same code (TEST-06, ADR-40).
    # One pass over the run history (an uncorrelated IN list), not a self-join per test.
    _FLAKY = """t.id IN (SELECT test_id FROM test_runs WHERE code_rev IS NOT NULL GROUP BY test_id, code_rev
                HAVING SUM(status='passed') > 0 AND SUM(status IN ('failed','error')) > 0)"""

    def test_counts(self, prefix: str = "") -> list[tuple[str, str, str | None, bool, str, int]]:
        """The discovered tests in files under ``prefix`` (a folder or file path; empty for all), counted as
        (framework, state, last result or None for never ran, flaky, file, count), for test stats
        (STATS-04, STATS-05). A test with no file counts only when ``prefix`` is empty, with file ''."""
        status = self._LAST_RUN.format(col="status")
        rows = self._read(
            f"""SELECT t.framework, t.state, {status} AS last, {self._FLAKY} AS flaky, COALESCE(t.file, '') AS file,
                       COUNT(*) AS n FROM tests t
                WHERE ? = '' OR t.file = ? OR substr(t.file, 1, length(?) + 1) = ? || '/'
                GROUP BY 1, 2, 3, 4, 5""",
            (prefix, prefix, prefix, prefix),
        )
        return [(r[0], r[1], r[2], bool(r[3]), r[4], int(r[5])) for r in rows]

    def tests(
        self, framework: str | None = None, ids: Sequence[str] = (), last: str | None = None, limit: int = 1000,
        offset: int = 0,
    ) -> tuple[list[TestInfo], int]:  # fmt: skip
        """Discovered tests with their last result, and how many match. ``last`` filters on that result:
        passed, failed, skipped, error, or ``none`` for tests that never ran."""
        where, params = ["1=1"], []
        if framework:
            where.append("t.framework=?")
            params.append(framework)
        if ids:
            where.append("t.id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(list(ids)))
        status = self._LAST_RUN.format(col="status")
        if last == "none":
            where.append(f"{status} IS NULL")
        elif last == "flaky":
            where.append(self._FLAKY)
        elif last:
            where.append(f"{status}=?")
            params.append(last)
        cond = " AND ".join(where)
        with self.snapshot():
            total = int(self._read(f"SELECT COUNT(*) FROM tests t WHERE {cond}", params)[0][0])
            rows = self._read(
                f"""SELECT t.*, {status} AS last_status, {self._LAST_RUN.format(col="r.duration_ms")} AS last_ms,
                      {self._LAST_RUN.format(col="r.message")} AS last_message,
                      {self._LAST_RUN.format(col="r.started_at")} AS last_at
                    FROM tests t WHERE {cond} ORDER BY t.file, t.line, t.id LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            )
        return [
            TestInfo(
                r["id"],
                r["symbol_id"],
                r["framework"],
                r["runner_id"],
                r["file"],
                r["line"],
                json.loads(r["params"] or "{}"),
                r["subproject"],
                r["state"],
                r["collect_error"],
                r["last_status"],
                r["last_ms"],
                r["last_message"],
                r["last_at"],
            )
            for r in rows
        ], total

    # ------------------------------------------------------------------ settings (state.db)
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = _first(self._read("SELECT value FROM settings WHERE key=?", (key,)))
        return str(row[0]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # ------------------------------------------------------------------ agent approvals (state.db, ADR-37)
    def approval(self, approval_id: str) -> dict[str, Any] | None:
        row = _first(self._read("SELECT * FROM approvals WHERE id=?", (approval_id,)))
        return dict(row) if row else None

    def pending_approvals(self, client: str, tool: str) -> list[dict[str, Any]]:
        """Requests from ``client`` for ``tool`` still waiting for an answer, newest first. Read on the
        writer, so a caller inside ``tx`` sees its own view."""
        rows = self._own(
            "SELECT * FROM approvals WHERE client=? AND tool=? AND state='pending' ORDER BY created_at DESC",
            (client, tool),
        )
        return [dict(r) for r in rows]

    def approvals(self, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if state:
            rows = self._read("SELECT * FROM approvals WHERE state=? ORDER BY created_at DESC LIMIT ?", (state, limit))
        else:
            rows = self._read("SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def add_approval(self, approval_id: str, client: str, tool: str, arguments: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO approvals(id, client, tool, arguments, state, created_at) VALUES (?,?,?,?,'pending',?)",
                (approval_id, client, tool, arguments, now()),
            )

    def decide_approval(self, approval_id: str, from_states: tuple[str, ...], state: str, by: str) -> bool:
        """Move an approval from one of ``from_states`` to ``state``; False when it was in none of them
        (so two deciders, or a decision and a use, cannot both win)."""
        marks = ",".join("?" * len(from_states))
        with self.tx() as c:
            cur = c.execute(
                f"UPDATE approvals SET state=?, decided_at=?, decided_by=? WHERE id=? AND state IN ({marks})",
                (state, now(), by, approval_id, *from_states),
            )
            return cur.rowcount == 1

    def use_approval(self, approval_id: str) -> bool:
        """An allowed approval is good for one call: using it expires it and keeps who allowed it."""
        with self.tx() as c:
            cur = c.execute("UPDATE approvals SET state='expired' WHERE id=? AND state='allowed'", (approval_id,))
            return cur.rowcount == 1

    def restore_approval(self, approval_id: str) -> None:
        """Undo ``use_approval`` when the call it allowed did not start."""
        with self.tx() as c:
            c.execute(
                "UPDATE approvals SET state='allowed' WHERE id=? AND state='expired' AND decided_by='user'",
                (approval_id,),
            )

    def expire_approvals(self, before: str) -> None:
        """Requests created before ``before`` (an ISO time) that are unanswered, or allowed and unused,
        expire."""
        with self.tx() as c:
            c.execute(
                "UPDATE approvals SET state='expired', decided_at=?, decided_by='timeout' "
                "WHERE state IN ('pending','allowed') AND created_at < ?",
                (now(), before),
            )

    def log_agent_activity(self, client: str, tool: str, arguments: str, outcome: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO agent_activity(client, tool, arguments, outcome, at) VALUES (?,?,?,?,?)",
                (client, tool, arguments, outcome, now()),
            )

    # ------------------------------------------------------------------ notes (state.db, NOTE-01 to NOTE-03)
    _NOTE_COLS = (
        "id, body, tags, status, visibility, author, author_kind, created_at, updated_at, "
        "anchor_symbol, anchor_fingerprint, anchor_text, anchor_state, anchor_peers, synced_hash, anchor_block"
    )
    _NOTE_JSON = frozenset({"tags", "anchor_peers", "anchor_block"})

    @staticmethod
    def _note(row: sqlite3.Row) -> dict[str, Any]:
        note = dict(row)
        note["tags"] = json.loads(note["tags"])
        note["anchor_peers"] = json.loads(note["anchor_peers"]) if note["anchor_peers"] is not None else None
        note["anchor_block"] = json.loads(note["anchor_block"]) if note["anchor_block"] is not None else None
        note["anchor_fingerprint"] = note["anchor_fingerprint"] or None
        return note

    def add_note(self, note: dict[str, Any]) -> None:
        """Store a new note; ``note`` holds every column of ``_NOTE_COLS``, tags as a list."""
        cols = [c.strip() for c in self._NOTE_COLS.split(",")]
        with self.tx() as c:
            c.execute(
                f"INSERT INTO notes({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [json.dumps(note[k]) if k in self._NOTE_JSON and note[k] is not None else note[k] for k in cols],
            )

    def put_note(self, note: dict[str, Any]) -> None:
        """Store a note read from a shared file, adding it or replacing every column of the one there."""
        cols = [c.strip() for c in self._NOTE_COLS.split(",")]
        sets = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "id")
        with self.tx() as c:
            c.execute(
                f"INSERT INTO notes({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                f"ON CONFLICT(id) DO UPDATE SET {sets}",
                [json.dumps(note[k]) if k in self._NOTE_JSON and note[k] is not None else note[k] for k in cols],
            )

    def get_note(self, note_id: str) -> dict[str, Any] | None:
        row = _first(self._read(f"SELECT {self._NOTE_COLS} FROM notes WHERE id=?", (note_id,)))
        return self._note(row) if row else None

    _NOTE_UPDATABLE = frozenset(
        {"body", "tags", "status", "updated_at", "anchor_symbol", "anchor_fingerprint", "anchor_text"}
        | {"anchor_state", "anchor_peers", "synced_hash", "anchor_block"}
    )

    def update_note(self, note_id: str, fields: dict[str, Any]) -> bool:
        """Change the given columns (body, tags, status, anchor_*) of one note; False when there is none."""
        if bad := set(fields) - self._NOTE_UPDATABLE:
            raise ValueError(f"cannot update {sorted(bad)}")
        sets = ", ".join(f"{k}=?" for k in fields)
        values = [
            json.dumps(v) if k in self._NOTE_JSON and v is not None else v for k, v in fields.items()
        ]  # None is NULL
        with self.tx() as c:
            return c.execute(f"UPDATE notes SET {sets} WHERE id=?", (*values, note_id)).rowcount > 0

    def delete_note(self, note_id: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM notes WHERE id=?", (note_id,)).rowcount > 0

    def notes(
        self, symbol: str = "", status: str = "", state: str = "", author: str = "", tag: str = ""
    ) -> list[dict[str, Any]]:
        """Notes, newest first, narrowed by each filter that is not empty (NOTE-06)."""
        rows = self._read(
            f"""SELECT {self._NOTE_COLS} FROM notes
                WHERE (?='' OR anchor_symbol=?) AND (?='' OR status=?) AND (?='' OR anchor_state=?)
                  AND (?='' OR author=?) AND (?='' OR EXISTS (SELECT 1 FROM json_each(tags) WHERE value=?))
                ORDER BY created_at DESC, rowid DESC""",
            (symbol, symbol, status, status, state, state, author, author, tag, tag),
        )
        return [self._note(r) for r in rows]

    # ------------------------------------------------------------------ bookmarks (state.db, ADPT-08)
    _BOOKMARK_COLS = (
        "id, category, comment, created_at, updated_at, "
        "anchor_symbol, anchor_fingerprint, anchor_text, anchor_state, anchor_peers"
    )

    @staticmethod
    def _bookmark(row: sqlite3.Row) -> dict[str, Any]:
        mark = dict(row)
        mark["anchor_peers"] = json.loads(mark["anchor_peers"]) if mark["anchor_peers"] is not None else None
        mark["anchor_fingerprint"] = mark["anchor_fingerprint"] or None
        return mark

    def add_bookmark(self, mark: dict[str, Any]) -> None:
        """Store a new bookmark; ``mark`` holds every column of ``_BOOKMARK_COLS``."""
        cols = [c.strip() for c in self._BOOKMARK_COLS.split(",")]
        with self.tx() as c:
            c.execute(
                f"INSERT INTO bookmarks({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [json.dumps(mark[k]) if k == "anchor_peers" and mark[k] is not None else mark[k] for k in cols],
            )

    def get_bookmark(self, mark_id: str) -> dict[str, Any] | None:
        row = _first(self._read(f"SELECT {self._BOOKMARK_COLS} FROM bookmarks WHERE id=?", (mark_id,)))
        return self._bookmark(row) if row else None

    def update_bookmark(self, mark_id: str, fields: dict[str, Any]) -> bool:
        """Change a bookmark's category, comment, updated_at or anchor columns; False when there is none."""
        if bad := set(fields) - self._ANCHOR_COLS - {"category", "comment", "updated_at"}:
            raise ValueError(f"cannot update {sorted(bad)}")
        sets = ", ".join(f"{k}=?" for k in fields)
        values = [json.dumps(v) if k == "anchor_peers" and v is not None else v for k, v in fields.items()]
        with self.tx() as c:
            return c.execute(f"UPDATE bookmarks SET {sets} WHERE id=?", (*values, mark_id)).rowcount > 0

    def concepts(self, status: str = "") -> list[dict[str, Any]]:
        """The user's decisions on the project's words (ADR-83), by key."""
        rows = self._read(
            """SELECT key, term, status, meaning, aliases, updated_at FROM concepts
               WHERE ?='' OR status=? ORDER BY key""",
            (status, status),
        )
        return [{**dict(r), "aliases": json.loads(r["aliases"])} for r in rows]

    def save_concept(self, concept: dict[str, Any]) -> None:
        with self.tx() as c:
            c.execute(
                """INSERT OR REPLACE INTO concepts(key, term, status, meaning, aliases, updated_at)
                   VALUES (:key, :term, :status, :meaning, :aliases, :updated_at)""",
                {**concept, "aliases": json.dumps(concept["aliases"])},
            )

    def move_concepts(self, keys: dict[str, str]) -> None:
        """Give decisions other keys, all at once: a new key can be the old one of another decision."""
        with self.tx() as c:
            held = [dict(r) for r in c.execute("SELECT * FROM concepts") if r["key"] in keys]
            c.executemany("DELETE FROM concepts WHERE key=?", [(r["key"],) for r in held])
            c.executemany(
                """INSERT INTO concepts(key, term, status, meaning, aliases, updated_at)
                   VALUES (:key, :term, :status, :meaning, :aliases, :updated_at)""",
                [{**r, "key": keys[r["key"]]} for r in held],
            )

    def delete_concept(self, key: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM concepts WHERE key=?", (key,)).rowcount > 0

    def delete_bookmark(self, mark_id: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM bookmarks WHERE id=?", (mark_id,)).rowcount > 0

    def bookmarks(self, symbol: str = "", category: str = "", state: str = "") -> list[dict[str, Any]]:
        """Bookmarks, newest first, narrowed by each filter that is not empty."""
        rows = self._read(
            f"""SELECT {self._BOOKMARK_COLS} FROM bookmarks
                WHERE (?='' OR anchor_symbol=?) AND (?='' OR category=?) AND (?='' OR anchor_state=?)
                ORDER BY created_at DESC, rowid DESC""",
            (symbol, symbol, category, category, state, state),
        )
        return [self._bookmark(r) for r in rows]

    # ------------------------------------------------------------------ block cases (state.db, RUN-02)
    def add_block_case(self, case_id: str, symbol_id: str, name: str, inputs: dict[str, Any], at: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO block_cases(id, symbol_id, name, inputs, created_at) VALUES (?,?,?,?,?)",
                (case_id, symbol_id, name, json.dumps(inputs), at),
            )

    def block_cases(self, symbol_id: str = "", case_id: str = "") -> list[dict[str, Any]]:
        """Saved inputs of blocks, oldest first, narrowed to one symbol or one case when given."""
        rows = self._read(
            """SELECT id, symbol_id, name, inputs, created_at FROM block_cases
               WHERE (?='' OR symbol_id=?) AND (?='' OR id=?) ORDER BY created_at, rowid""",
            (symbol_id, symbol_id, case_id, case_id),
        )
        return [{**dict(r), "inputs": json.loads(r["inputs"])} for r in rows]

    def delete_block_case(self, case_id: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM block_cases WHERE id=?", (case_id,)).rowcount > 0

    # ------------------------------------------------------------------ node styles (state.db, ADPT-07)
    def node_styles(self) -> list[dict[str, Any]]:
        """Every custom label, colour and tooltip, by symbol ID."""
        rows = self._read("SELECT symbol_id, label, color, tooltip FROM node_styles ORDER BY symbol_id")
        return [dict(r) for r in rows]

    def get_node_style(self, symbol_id: str) -> dict[str, Any] | None:
        row = _first(
            self._read("SELECT symbol_id, label, color, tooltip FROM node_styles WHERE symbol_id=?", (symbol_id,))
        )
        return dict(row) if row else None

    def put_node_style(self, symbol_id: str, label: str | None, color: str | None, tooltip: str | None) -> None:
        with self.tx() as c:
            c.execute(
                """INSERT INTO node_styles(symbol_id, label, color, tooltip) VALUES (?,?,?,?)
                   ON CONFLICT(symbol_id) DO UPDATE SET label=excluded.label, color=excluded.color,
                   tooltip=excluded.tooltip""",
                (symbol_id, label, color, tooltip),
            )

    def delete_node_style(self, symbol_id: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM node_styles WHERE symbol_id=?", (symbol_id,)).rowcount > 0

    # ------------------------------------------------------------------ traced errors (state.db, TRACE-02/03/10)
    _ERROR_COLS = (
        "id, source, lang, error_type, message, causes, path_fingerprint, first_seen, last_seen, count, test_id, "
        "run_id, (SELECT status FROM test_runs r WHERE r.test_id=errors.test_id ORDER BY r.rowid DESC LIMIT 1) "
        "AS test_status"
    )
    _FRAME_COLS = ("idx", "file", "line", "name", "path", "symbol_id", "is_library")

    def record_error(self, err: dict[str, Any], raw_trace: str, frames: Sequence[dict[str, Any]]) -> tuple[str, bool]:
        """Store a traced error, or count it as a repeat of the one with the same ``path_fingerprint``
        (TRACE-10): a repeat takes the new message, trace, frames and failing test (``test_id`` and
        ``run_id``, None for a pasted trace) and keeps its id and first_seen.
        Returns (error id, repeated)."""
        causes = json.dumps(err["causes"])
        with self.tx() as c:
            row = c.execute(
                "SELECT id FROM errors WHERE path_fingerprint=? ORDER BY first_seen LIMIT 1", (err["path_fingerprint"],)
            ).fetchone()
            if row is not None:
                error_id, repeated = str(row[0]), True
                c.execute(
                    """UPDATE errors SET source=?, lang=?, error_type=?, message=?, causes=?, raw_trace=?,
                       last_seen=?, count=count+1, test_id=?, run_id=? WHERE id=?""",
                    (err["source"], err["lang"], err["error_type"], err["message"], causes,
                     raw_trace.encode(), err["last_seen"], err.get("test_id"), err.get("run_id"), error_id),
                )  # fmt: skip
                c.execute("DELETE FROM error_frames WHERE error_id=?", (error_id,))
            else:
                error_id, repeated = str(err["id"]), False
                c.execute(
                    """INSERT INTO errors(id, source, lang, error_type, message, causes, raw_trace, path_fingerprint,
                       first_seen, last_seen, count, test_id, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (error_id, err["source"], err["lang"], err["error_type"], err["message"], causes,
                     raw_trace.encode(), err["path_fingerprint"], err["last_seen"], err["last_seen"],
                     err.get("test_id"), err.get("run_id")),
                )  # fmt: skip
            cols = ", ".join(self._FRAME_COLS)
            c.executemany(
                f"INSERT INTO error_frames(error_id, {cols}) VALUES (?{',?' * len(self._FRAME_COLS)})",
                [(error_id, *(f[k] for k in self._FRAME_COLS)) for f in frames],
            )
        return error_id, repeated

    def _error(self, row: sqlite3.Row) -> dict[str, Any]:
        err = dict(row)
        err["causes"] = json.loads(err["causes"]) if err["causes"] else []
        return err

    def get_error(self, error_id: str) -> dict[str, Any] | None:
        """One traced error with its raw trace and frames (outermost first)."""
        with self.snapshot():
            row = _first(self._read(f"SELECT {self._ERROR_COLS}, raw_trace FROM errors WHERE id=?", (error_id,)))
            if row is None:
                return None
            frames = self._read(
                f"SELECT {', '.join(self._FRAME_COLS)} FROM error_frames WHERE error_id=? ORDER BY idx", (error_id,)
            )
        err = self._error(row)
        err["raw_trace"] = bytes(err["raw_trace"] or b"").decode(errors="replace")
        err["frames"] = [{**dict(f), "is_library": bool(f["is_library"])} for f in frames]
        return err

    def errors(self, limit: int, offset: int, test_id: str = "") -> tuple[int, list[dict[str, Any]]]:
        """Traced errors, last seen first, and how many there are, without traces or frames; ``test_id`` keeps
        to the ones its latest run raised, not an earlier failure's."""
        # An error is kept once per path with the test that raised it last, so of the cases of one parametrized
        # test that fail alike, only the last has it.
        where = """?='' OR (test_id=? AND run_id=(
                   SELECT run_id FROM test_runs WHERE test_id=? ORDER BY rowid DESC LIMIT 1))"""
        of = (test_id, test_id, test_id)
        with self.snapshot():
            total = int(self._read(f"SELECT COUNT(*) FROM errors WHERE {where}", of)[0][0])
            rows = self._read(
                f"SELECT {self._ERROR_COLS} FROM errors WHERE {where} "
                "ORDER BY last_seen DESC, rowid DESC LIMIT ? OFFSET ?",
                (*of, limit, offset),
            )
        return total, [self._error(r) for r in rows]

    def delete_error(self, error_id: str) -> bool:
        with self.tx() as c:
            return c.execute("DELETE FROM errors WHERE id=?", (error_id,)).rowcount > 0

    _ANCHORED = frozenset({"notes", "bookmarks"})  # tables with the anchor columns (ADR-45, ADR-48)
    _ANCHOR_COLS = frozenset({"anchor_symbol", "anchor_fingerprint", "anchor_text", "anchor_state", "anchor_peers"})
    _BLOCKS: ClassVar[dict[str, str]] = {
        "notes": "n.anchor_block",
        "bookmarks": "NULL",
    }  # notes on inner blocks (ADR-49)

    def set_anchor(self, table: str, row_id: str, fields: dict[str, Any], if_symbol: str) -> bool:
        """Change the anchor columns of one note or bookmark, only while it is still on ``if_symbol``
        (a person may have moved it meanwhile); False when it is not."""
        cols = self._ANCHOR_COLS | ({"anchor_block"} if table == "notes" else set())
        if table not in self._ANCHORED or set(fields) - cols:
            raise ValueError(f"cannot set {table} anchor fields")
        sets = ", ".join(f"{k}=?" for k in fields)
        values = [
            json.dumps(v) if k in ("anchor_peers", "anchor_block") and v is not None else v for k, v in fields.items()
        ]
        with self.tx() as c:
            sql = f"UPDATE {table} SET {sets} WHERE id=? AND anchor_symbol=?"
            return c.execute(sql, (*values, row_id, if_symbol)).rowcount > 0

    def note_anchors(self, table: str = "notes") -> list[NoteAnchor]:
        """Every note's (or bookmark's) anchor with its symbol's body hash now (None when the index has no
        such symbol or the symbol has no body hash; ``found`` tells them apart), for re-anchoring (NOTE-02)."""
        if table not in self._ANCHORED:
            raise ValueError(f"{table} has no anchors")
        rows = self._own(
            f"""SELECT n.id, n.anchor_symbol, n.anchor_fingerprint, n.anchor_text, n.anchor_state,
                      y.sid IS NOT NULL, y.body_hash, n.anchor_peers, {self._BLOCKS[table]}
               FROM {table} n LEFT JOIN idx.strs s ON s.s = n.anchor_symbol
               LEFT JOIN idx.symbols y ON y.sid = s.id
               WHERE n.anchor_symbol IS NOT NULL"""
        )
        return [
            NoteAnchor(
                str(r[0]),
                str(r[1]),
                bytes(r[2]) if r[2] else None,
                r[3] or "",
                str(r[4]),
                bool(r[5]),
                bytes(r[6]) if r[6] is not None else None,
                _peers(json.loads(r[7])) if r[7] is not None else None,
                json.loads(r[8]) if r[8] is not None else None,
            )
            for r in rows
        ]

    def symbols_with_body(self, hashes: Iterable[bytes]) -> dict[bytes, list[str]]:
        """Body hash -> the IDs of the symbols with that body (a fingerprint match, NOTE-02)."""
        wanted = list(set(hashes))
        found: dict[bytes, list[str]] = {}
        for i in range(0, len(wanted), 500):
            part = wanted[i : i + 500]
            for r in self._own(
                f"""SELECT y.body_hash, s.s FROM idx.symbols y JOIN idx.strs s ON s.id = y.sid
                    WHERE y.body_hash IN ({",".join("?" * len(part))}) ORDER BY s.s""",
                part,
            ):
                found.setdefault(bytes(r[0]), []).append(str(r[1]))
        return found

    def query(self, sql: str, limit: int = 100, seconds: float = 2.0) -> dict[str, Any]:
        """One read-only SELECT over the documented views of index.db (query_graph, ``store.query``)."""
        return run_query(self.data_dir / "index.db", sql, limit, seconds)

    # -- entry points and flows (ADPT-02, ADR-51) ----------------------------------------------------------

    # Every entry point: those files declare (the symbol, or the one their handler reference is bound to)
    # and every test function or method. `set_defaults(run=LIMIT)` hands argparse a constant: no command.
    _ENTRIES = f"""SELECT COALESCE(ep.sid, r.dst) AS sid, ep.kind AS entry_kind, ep.framework, ep.detail,
                          ep.file_id AS decl_file, ep.line AS decl_line
                   FROM idx.entry_points ep LEFT JOIN idx.refs r ON r.id = ep.ref_id
                   UNION ALL
                   SELECT sy.sid, 'test', '', '', sy.file_id, sy.start_line FROM idx.symbols sy
                   WHERE sy.is_test = 1 AND sy.kind IN {_RUNS}"""
    _ENTRY_FROM = f"""FROM ({_ENTRIES}) e JOIN idx.symbols sy ON sy.sid = e.sid
                      AND (e.framework <> 'argparse' OR sy.kind IN {_CALLABLE} OR sy.kind = {int(SymbolKind.CLASS)})
                      JOIN idx.strs si ON si.id = sy.sid JOIN idx.strs n ON n.id = sy.name_sid
                      JOIN idx.files f ON f.id = sy.file_id JOIN idx.strs fp ON fp.id = f.path_sid
                      JOIN idx.files df ON df.id = e.decl_file JOIN idx.strs dp ON dp.id = df.path_sid"""
    _ENTRY_ORDER = "CASE e.entry_kind WHEN 'main' THEN 0 WHEN 'cli' THEN 1 WHEN 'route' THEN 2 ELSE 3 END"
    _ENTRY_COLUMNS = """SELECT si.s, n.s, fp.s, sy.kind, sy.start_line, e.entry_kind, e.framework, e.detail, dp.s,
                               e.decl_line"""

    @staticmethod
    def _entry(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r[0],
            "name": r[1],
            "path": r[2],
            "symbol_kind": _SYMBOL_NAMES[r[3]],
            "line": r[4],
            "kind": r[5],
            "framework": r[6],
            "detail": r[7],
            "declared_at": {"path": r[8], "line": r[9]},
        }

    def entry_points(
        self, kind: str = "", prefix: str = "", limit: int = 100, offset: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """Entry points of one kind (main, cli, route, test; empty for all) whose symbol is in a file under
        ``prefix``, the project's own first (mains, CLI commands, then routes), next those that only test
        files declare, those of test fixtures (files under a ``fixtures`` folder: sample projects the tests index)
        and last the tests, by path and line; and how
        many there are of each kind. An entry whose handler reference is not bound to a symbol is left
        out."""
        where = """ WHERE (? = '' OR e.entry_kind = ?)
                      AND (? = '' OR fp.s = ? OR substr(fp.s, 1, length(?) + 1) = ? || '/')"""
        params = (kind, kind, prefix, prefix, prefix, prefix)
        counts = {
            str(k): int(n)
            for k, n in self._read(
                "SELECT e.entry_kind, COUNT(*) " + self._ENTRY_FROM + where + " GROUP BY e.entry_kind", params
            )
        }
        # The project's own entry points before those that only its tests, then its sample projects, declare.
        side = """e.entry_kind = 'test', CASE WHEN fp.s LIKE 'fixtures/%' OR fp.s LIKE '%/fixtures/%' THEN 2
                  WHEN f.is_test_file OR df.is_test_file THEN 1 ELSE 0 END"""
        rows = self._read(
            f"""{self._ENTRY_COLUMNS} {self._ENTRY_FROM} {where}
                ORDER BY {side}, {self._ENTRY_ORDER}, fp.s, sy.start_line, si.s, dp.s, e.decl_line LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return [self._entry(r) for r in rows], counts

    def disputed_calls(self, symbol_ids: Collection[str], direction: str) -> dict[str, int]:
        """Symbol ID -> how many symbols call it (``in``) or it calls (``out``) only by a disputed edge
        (IDX-07), which reads leave out by default; a symbol with none is not listed. An empty list beside
        such a count is not "nothing calls it"."""
        if not symbol_ids:
            return {}
        mine = "src" if direction == "out" else "dst"
        rows = self._read(
            f"""SELECT ms.s, COUNT(*) FROM idx.strs ms JOIN idx.edges e ON e.{mine}=ms.id
                WHERE ms.s IN (SELECT value FROM json_each(?)) AND e.kind=? AND e.state=1
                GROUP BY ms.id""",
            (json.dumps(sorted(symbol_ids)), int(EdgeKind.CALLS)),
        )
        return {str(s): int(n) for s, n in rows}

    def unfollowed_calls(self, symbol_ids: Collection[str]) -> tuple[int, int]:
        """Calls the index could not follow, for a graph that would otherwise read as complete:
        ``(calls_in, calls_out)``. ``calls_in`` counts unbound calls anywhere in the symbols' languages
        whose name is one of theirs (some of them may call these symbols); ``calls_out`` counts the
        unbound calls the symbols make. A call to a library, or through a local binding, is not counted:
        it was followed as far as the project goes; nor is a bare Python call to a built-in (``len(x)``)."""
        if not symbol_ids:
            return 0, 0
        mine = list(
            self._read(
                "SELECT sy.sid, sy.name_sid, f.lang FROM idx.symbols sy JOIN idx.strs si ON si.id=sy.sid "
                "JOIN idx.files f ON f.id=sy.file_id WHERE si.s IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(symbol_ids)),),
            )
        )
        if not mine:
            return 0, 0
        langs: dict[int, set[str]] = {}  # name -> the languages whose unbound calls may reach it
        for _sid, name, lang in mine:
            langs.setdefault(int(name), set()).update(_LANG_FAMILY.get(str(lang), (str(lang),)))
        unbound = "r.kind=? AND r.dst IS NULL AND r.how IS NULL"
        # a bare call in Python to a built-in name went to Python, not to an unknown part of the project
        builtin = (
            "NOT (f.lang='py' AND r.qualifier IS NULL AND r.name_sid IN "
            "(SELECT id FROM idx.strs WHERE s IN (SELECT value FROM json_each(?))))"
        )
        names = json.dumps(sorted(PY_BUILTINS))
        # both counts start from the symbols' own index entries, so their cost follows the names and
        # symbols asked about, not the number of unresolved refs in the whole index
        calls_in = sum(
            int(n)
            for name, lang, n in self._read(
                f"""SELECT r.name_sid, f.lang, COUNT(*) FROM idx.refs r INDEXED BY refs_name
                    JOIN idx.files f ON f.id=r.file_id
                    WHERE r.name_sid IN (SELECT value FROM json_each(?)) AND {unbound}
                      AND f.is_generated=0 AND {builtin}
                    GROUP BY r.name_sid, f.lang""",
                (json.dumps(sorted(langs)), int(EdgeKind.CALLS), names),
            )
            if str(lang) in langs.get(int(name), ())
        )
        row = _first(
            self._read(
                f"""SELECT COUNT(*) FROM idx.refs r INDEXED BY refs_src JOIN idx.files f ON f.id=r.file_id
                    WHERE r.src IN (SELECT value FROM json_each(?)) AND {unbound} AND {builtin}""",
                (json.dumps(sorted({int(m[0]) for m in mine})), int(EdgeKind.CALLS), names),
            )
        )
        return calls_in, (int(row[0]) if row else 0)

    def entries_of(self, symbol_ids: Collection[str]) -> dict[str, list[dict[str, Any]]]:
        """Symbol ID -> the entry points it is, for those of ``symbol_ids`` that are any."""
        found: dict[str, list[dict[str, Any]]] = {}
        for part in _chunked(sorted(set(symbol_ids))):
            for r in self._read(
                f"""{self._ENTRY_COLUMNS} {self._ENTRY_FROM} WHERE si.s IN ({",".join("?" * len(part))})
                    ORDER BY si.s, dp.s, e.decl_line""",
                part,
            ):
                found.setdefault(str(r[0]), []).append(self._entry(r))
        return found

    def _getter_of(self, c: sqlite3.Connection, sid: int) -> int | None:
        """The getter a property's setter or deleter belongs to: in its class, else in the nearest class that
        inherits to it (``@Base.size.setter``). Any other symbol is its own answer."""
        found = c.execute(
            f"""WITH RECURSIVE own(sid, up) AS (
                    SELECT parent_sid, 0 FROM idx.symbols WHERE sid=:sid AND setter=1
                    UNION
                    SELECT e.dst, own.up + 1 FROM own CROSS JOIN idx.edges e ON e.src = own.sid
                    WHERE e.kind = {int(EdgeKind.INHERITS)} AND e.state = 0 AND own.up < 20)
                SELECT g.sid FROM own CROSS JOIN idx.symbols g INDEXED BY symbols_parent ON g.parent_sid = own.sid
                WHERE g.getter = 1 AND g.name_sid = (SELECT name_sid FROM idx.symbols WHERE sid=:sid)
                ORDER BY own.up LIMIT 1""",
            {"sid": sid},
        ).fetchone()
        if found is not None:
            return int(found[0])
        setter = c.execute("SELECT 1 FROM idx.symbols WHERE sid=? AND setter=1", (sid,)).fetchone()
        return sid if setter is None else None

    def getters(self, symbol_ids: Collection[str]) -> set[str]:
        """Those of ``symbol_ids`` that are properties: code that runs where it is read (ADR-87)."""
        return {
            str(r[0])
            for part in _chunked(sorted(set(symbol_ids)))
            for r in self._read(
                f"""SELECT s.s FROM idx.symbols sy JOIN idx.strs s ON s.id = sy.sid
                    WHERE sy.getter = 1 AND s.s IN ({",".join("?" * len(part))})""",
                tuple(part),
            )
        }

    def covered(self, symbol_ids: Collection[str]) -> set[str]:
        """Those of ``symbol_ids`` that a test's fresh coverage ran: a ``covers`` edge reaches them (ADR-34)."""
        found: set[str] = set()
        for part in _chunked(sorted(set(symbol_ids))):
            found.update(
                str(r[0])
                for r in self._read(
                    f"""SELECT s.s FROM idx.strs s WHERE s.s IN ({",".join("?" * len(part))}) AND EXISTS (
                          SELECT 1 FROM idx.edges e WHERE e.dst = s.id AND e.kind = ? AND e.state = 0)""",
                    (*part, int(EdgeKind.COVERS)),
                )
            )
        return found

    def observed_calls(self, caller_ids: Collection[str]) -> set[tuple[str, str]]:
        """(caller, callee) call edges from ``caller_ids`` that a test run saw happen (runtime evidence,
        ADR-35)."""
        found: set[tuple[str, str]] = set()
        for part in _chunked(sorted(set(caller_ids))):
            found.update(
                (str(r[0]), str(r[1]))
                for r in self._read(
                    f"""SELECT a.s, b.s FROM idx.strs a JOIN idx.edges e ON e.src = a.id AND e.kind = ?
                        JOIN idx.strs b ON b.id = e.dst
                        WHERE a.s IN ({",".join("?" * len(part))}) AND EXISTS (
                          SELECT 1 FROM idx.edge_evidence ev WHERE ev.edge_id = e.id AND ev.resolver = ?)""",
                    (int(EdgeKind.CALLS), *part, int(Resolver.RUNTIME)),
                )
            )
        return found

    # ------------------------------------------------------------------ summaries (DOC-02, -03, -05; ADR-73)
    _SUMMARY_COLS = "id, target, kind, draft, status, source_hash, route, author, doc_hash, created_at, decided_at"

    def add_summary(self, row: dict[str, Any]) -> None:
        """Store a new summary draft; ``row`` holds every column of ``_SUMMARY_COLS``."""
        cols = [c.strip() for c in self._SUMMARY_COLS.split(",")]
        with self.tx() as c:
            c.execute(
                f"INSERT INTO summaries({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row[k] for k in cols],
            )

    def get_summary(self, summary_id: str) -> dict[str, Any] | None:
        row = _first(self._read(f"SELECT {self._SUMMARY_COLS} FROM summaries WHERE id=?", (summary_id,)))
        return dict(row) if row else None

    def summaries(self, target: str | None = None, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        """Summaries, newest first, of one target (a folder; '' for the project) or of all (None), and of
        one status when ``status`` is not empty."""
        rows = self._read(
            f"""SELECT {self._SUMMARY_COLS} FROM summaries
                WHERE (? IS NULL OR target = ?) AND (? = '' OR status = ?)
                ORDER BY created_at DESC, rowid DESC LIMIT ?""",
            (target, target, status, status, limit),
        )
        return [dict(r) for r in rows]

    def decide_summary(self, summary_id: str, status: str, decided_at: str, draft: str | None = None) -> bool:
        """Mark a draft accepted or discarded (with the text the user accepted, when given); False when it
        is no longer a draft, so two answers never both count."""
        with self.tx() as c:
            cur = c.execute(
                "UPDATE summaries SET status=?, decided_at=?, draft=COALESCE(?, draft) WHERE id=? AND status='draft'",
                (status, decided_at, draft, summary_id),
            )
            return cur.rowcount == 1

    _HYPOTHESIS_COLS = (
        "id, error_id, batch, title, text, check_spec, symbol_id, status, author, route, created_at, check_case,"
        " check_status, check_job_id, checked_at"
    )

    def add_hypotheses(self, rows: list[dict[str, Any]]) -> bool:
        """Store one explanation's hypotheses; each row holds the columns of ``_HYPOTHESIS_COLS`` up to
        ``check_case``. False,
        and nothing stored, when their error was deleted meanwhile."""
        cols = [c.strip() for c in self._HYPOTHESIS_COLS.split(",")][:12]  # the check's run is not set yet
        with self.tx() as c:
            if rows and c.execute("SELECT 1 FROM errors WHERE id=?", (rows[0]["error_id"],)).fetchone() is None:
                return False
            c.executemany(
                f"INSERT INTO hypotheses({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [[r[k] for k in cols] for r in rows],
            )
        return True

    def get_hypothesis(self, hypothesis_id: str) -> dict[str, Any] | None:
        row = _first(self._read(f"SELECT {self._HYPOTHESIS_COLS} FROM hypotheses WHERE id=?", (hypothesis_id,)))
        return dict(row) if row else None

    def set_hypothesis_check(
        self, hypothesis_id: str, status: str, check_status: str, job_id: str, started_at: str
    ) -> bool:
        """Record the verdict of a check that started at ``started_at`` (ADR-77): ``check_status``,
        ``check_job_id`` and ``checked_at`` always describe the run that decided ``status``. False when a
        check that started later has already decided, or the hypothesis was deleted with its error."""
        with self.tx() as c:
            cur = c.execute(
                """UPDATE hypotheses SET status=?, check_status=?, check_job_id=?, checked_at=?
                   WHERE id=? AND (checked_at IS NULL OR checked_at < ?)""",
                (status, check_status, job_id, started_at, hypothesis_id, started_at),
            )
            return cur.rowcount == 1

    def weak_calls(self, symbol_id: str) -> list[dict[str, Any]]:
        """The calls a symbol makes that the index bound only by a bare name, with no other evidence raising
        the edge above low confidence (a trace or precise indexer may have), or could not bind at all, in
        source order: name, qualifier, line, args, the bound target ID (None when unbound)
        and its confidence. Calls to a library or through a local binding are not among them (TRACE-09)."""
        rows = self._read(
            """SELECT n.s AS name, r.qualifier, r.line, r.args, ds.s AS target, r.how,
                      (SELECT e.confidence FROM idx.edges e WHERE e.src=r.src AND e.dst=r.dst AND e.kind=r.kind)
                        AS confidence
               FROM idx.refs r INDEXED BY refs_src JOIN idx.strs n ON n.id=r.name_sid
               LEFT JOIN idx.strs ds ON ds.id=r.dst
               WHERE r.src=(SELECT id FROM idx.strs WHERE s=?) AND r.kind=? ORDER BY r.line, r.col""",
            (symbol_id, int(EdgeKind.CALLS)),
        )
        return [
            {"name": r["name"], "qualifier": r["qualifier"], "line": r["line"], "args": r["args"],
             "target": r["target"], "confidence": "low" if r["target"] else None}
            for r in rows
            if (r["target"] is None and r["how"] is None)
            or (r["target"] is not None and r["confidence"] == int(Confidence.LOW))
        ]  # fmt: skip

    def callables_named(self, name: str, lang: str) -> list[SymbolRow]:
        """Functions, methods and classes with exactly this name in ``lang`` or a language its calls reach
        (JavaScript and TypeScript call each other), stubs and tests left out."""
        langs = _LANG_FAMILY.get(lang, (lang,))
        kinds = (SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS, SymbolKind.STRUCT)
        rows = self._read(
            self._SYMBOL_SELECT
            + f""" WHERE n.s=? AND f.lang IN ({",".join("?" * len(langs))})
                   AND sy.kind IN ({",".join("?" * len(kinds))}) AND NOT {_STUB_FILE}
                   ORDER BY fp.s, sy.start_line""",
            (name, *langs, *(int(k) for k in kinds)),
        )
        return [s for s in (self._symbol(r) for r in rows) if not s.is_test]

    _CALL_SUGGESTION_COLS = "id, src, name, line, target, why, batch, author, route, created_at"

    def add_call_suggestions(self, rows: list[dict[str, Any]]) -> None:
        """Store one answer's suggested call targets (ADR-78); they never touch an edge."""
        cols = [c.strip() for c in self._CALL_SUGGESTION_COLS.split(",")]
        with self.tx() as c:
            c.executemany(
                f"INSERT INTO call_suggestions({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [[r[k] for k in cols] for r in rows],
            )

    def call_suggestions(self, symbol_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """A symbol's suggested call targets, newest answer first, then in source order."""
        rows = self._read(
            f"""SELECT {self._CALL_SUGGESTION_COLS} FROM call_suggestions WHERE src=?
                ORDER BY created_at DESC, batch DESC, line, rowid LIMIT ?""",
            (symbol_id, limit),
        )
        return [dict(r) for r in rows]

    def hypotheses(self, error_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """An error's hypotheses, newest explanation first, each in the order the model gave them."""
        rows = self._read(
            f"""SELECT {self._HYPOTHESIS_COLS} FROM hypotheses WHERE error_id=?
                ORDER BY created_at DESC, batch DESC, rowid LIMIT ?""",
            (error_id, limit),
        )
        return [dict(r) for r in rows]


def pack_lines(lines: Iterable[int]) -> bytes:
    """Sorted line numbers as little-endian unsigned 32-bit integers (ADR-34)."""
    a = array("I", sorted(set(lines)))
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def unpack_lines(blob: bytes) -> list[int]:
    a = array("I")
    a.frombytes(blob)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tolist()
