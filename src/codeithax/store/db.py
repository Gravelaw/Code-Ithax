"""Opening, creating and migrating the two workspace stores (ADR-13).

Only modules in ``codeithax.store`` run SQL (Build Plan, "Repository layout").
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from codeithax.core.models import CODE_TABLES

INDEX_SCHEMA_VERSION = 8
# 2: imports table (Python import resolution); 3: files.mtime_ns, files.error;
# 4: files.content_hash is the hash of the facts held, even for failed and skipped files; imports.id
# 5: no table change. Since #16 the Python adapter extracts definitions and calls inside
#    except/elif/else/finally/case clauses; an older index lacks them for every file that has not
#    changed since, because unchanged files are never parsed again. Since #21 edges are recomputed
#    only where their evidence changes, so an older index would also keep any edge it got wrong.
# 6: symbols_fts gains a `words` column (identifier parts, so `area` finds total_area); no regular
#    table changes. The IMPORTS reference of `import a.b` now names the whole dotted module, so it binds
#    the submodule a.b, not a name `b` in a/__init__.py; unchanged files must be extracted again.
# 7: no table change. files.loc_* now come from the parse tree (docstrings are comment lines, lines
#    inside other strings are code), and files.is_test_file and files.is_generated are filled in.
# 8: ref_deps table (which files each import-tier answer was read from).
STATE_SCHEMA_VERSION = 1
MIN_SQLITE = (3, 43, 0)  # FTS5 contentless_delete

# Ordered migrations for state.db: version -> function. Version 1 is the base schema.
StateMigration = Callable[[sqlite3.Connection], None]
STATE_MIGRATIONS: dict[int, StateMigration] = {}


class StoreError(RuntimeError):
    pass


def _check_sqlite() -> None:
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        need = ".".join(map(str, MIN_SQLITE))
        raise StoreError(f"SQLite {need} or newer is needed; this Python has {sqlite3.sqlite_version}")


def _read_sql(name: str) -> str:
    return resources.files("codeithax.store").joinpath(name).read_text(encoding="utf-8")


def _configure(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")


def _meta_version(conn: sqlite3.Connection, schema: str = "main") -> int | None:
    try:
        row = conn.execute(f"SELECT value FROM {schema}.meta WHERE key='schema_version'").fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row else None


def _create_index(path: Path) -> None:
    """Create a fresh index.db. The index is disposable, so a version mismatch means rebuild."""
    for suffix in ("", "-wal", "-shm"):
        p = path.with_name(path.name + suffix)
        if p.exists():
            p.unlink()
    conn = sqlite3.connect(path)
    try:
        _configure(conn)
        conn.executescript(_read_sql("schema_index.sql"))
        for domain, enum in CODE_TABLES.items():
            conn.executemany(
                "INSERT OR REPLACE INTO codes(domain, code, name) VALUES (?, ?, ?)",
                [(domain, int(m), m.name.lower()) for m in enum],
            )
        conn.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)", (str(INDEX_SCHEMA_VERSION),))
        conn.execute("INSERT INTO meta(key, value) VALUES ('index_gen', '0')")
        conn.commit()
    finally:
        conn.close()


def backup_state(path: Path, from_version: int) -> Path:
    """Copy state.db before a migration. Notes are never lost (NFR-07)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.stem}.v{from_version}.{stamp}.bak")
    src = sqlite3.connect(path)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


def _prepare_state(path: Path) -> None:
    new = not path.exists()
    conn = sqlite3.connect(path)
    try:
        _configure(conn)
        if new:
            conn.executescript(_read_sql("schema_state.sql"))
            conn.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)", (str(STATE_SCHEMA_VERSION),))
            conn.commit()
            return
        version = _meta_version(conn)
        if version is None:
            raise StoreError(f"{path} is not a Code-Ithax state store")
        if version > STATE_SCHEMA_VERSION:
            raise StoreError(
                f"{path} was written by a newer Code-Ithax (schema {version}); upgrade Code-Ithax to open it"
            )
        if version < STATE_SCHEMA_VERSION:
            conn.close()
            backup_state(path, version)
            conn = sqlite3.connect(path)
            _configure(conn)
            for v in range(version + 1, STATE_SCHEMA_VERSION + 1):
                with conn:
                    STATE_MIGRATIONS[v](conn)
                    conn.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(v),))
    finally:
        conn.close()


def open_workspace_db(data_dir: Path) -> sqlite3.Connection:
    """Open state.db with index.db attached as ``idx``. Creates or migrates both as needed."""
    _check_sqlite()
    data_dir.mkdir(parents=True, exist_ok=True)
    index_path = data_dir / "index.db"
    state_path = data_dir / "state.db"

    rebuild = True
    if index_path.exists():
        probe = sqlite3.connect(index_path)
        try:
            rebuild = _meta_version(probe) != INDEX_SCHEMA_VERSION
        finally:
            probe.close()
    if rebuild:
        _create_index(index_path)
    _prepare_state(state_path)

    conn = sqlite3.connect(state_path, check_same_thread=False, isolation_level=None)
    _configure(conn)
    conn.execute("ATTACH DATABASE ? AS idx", (str(index_path),))
    conn.execute("PRAGMA idx.journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


def open_reader(data_dir: Path) -> sqlite3.Connection:
    """A second, read-only connection to a workspace opened with `open_workspace_db`.

    Both files are in WAL mode, so a read transaction here sees the last committed state and never a
    write in progress on the writer connection.
    """
    conn = sqlite3.connect(data_dir / "state.db", check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("ATTACH DATABASE ? AS idx", (str(data_dir / "index.db"),))
    conn.execute("PRAGMA query_only=ON")
    conn.row_factory = sqlite3.Row
    return conn


def sqlite_capabilities() -> dict[str, object]:
    """For `codeithax doctor`: SQLite version and whether FTS5 with contentless delete works."""
    try:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x, content='', contentless_delete=1)")
        conn.close()
        fts5 = True
    except sqlite3.Error:
        fts5 = False
    return {"version": sqlite3.sqlite_version, "version_ok": sqlite3.sqlite_version_info >= MIN_SQLITE, "fts5": fts5}


def rebuild_index(data_dir: Path) -> None:
    """Delete and recreate index.db. state.db is untouched. Close any `Store` on this folder first:
    it holds index.db open on two connections."""
    _create_index(data_dir / "index.db")


def copy_tree_backup(data_dir: Path, dest: Path) -> None:
    shutil.copytree(data_dir, dest, dirs_exist_ok=False)
