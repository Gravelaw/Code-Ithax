from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.store import db
from codeithax.store.db import StoreError, open_workspace_db
from codeithax.store.repo import Store


def _index(root: Path, data: Path) -> Store:
    store = Store(data)
    index_workspace(root, store)
    return store


def test_search_get_and_edges(py_small: Path, tmp_path: Path) -> None:
    st = _index(py_small, tmp_path / "data")
    hits = st.search_symbols("area")
    assert hits[0].id == "py:pkg/geometry.py:Circle.area"
    sym = st.get_symbol("py:pkg/geometry.py:Circle.area")
    assert sym is not None and sym.kind == "method" and sym.parent_id == "py:pkg/geometry.py:Circle"
    callees = {e.other_id: e.confidence for e in st.edges(sym.id, "out")}
    assert callees == {"py:pkg/geometry.py:square": "medium"}
    callers = {e.other_id for e in st.edges(sym.id, "in")}
    assert callers == {"py:pkg/geometry.py:Circle.describe", "py:pkg/app.py:total_area"}
    st.close()


def test_docstring_search(py_small: Path, tmp_path: Path) -> None:
    st = _index(py_small, tmp_path / "data")
    assert next(s.id for s in st.search_symbols("circle")) == "py:pkg/geometry.py:Circle"
    assert st.search_symbols("!!!") == []
    st.close()


def _full_snapshot(root: Path, data: Path) -> set[tuple[str, str, str, str]]:
    st = _index(root, data)
    snap = st.edge_snapshot()
    st.close()
    return snap


@pytest.mark.parametrize("change", ["edit", "rename_target", "delete_file", "add_duplicate_name", "move_module"])
def test_incremental_equals_full(py_small: Path, tmp_path: Path, change: str) -> None:
    """The index after an incremental update equals a fresh index of the same files."""
    inc = Store(tmp_path / "inc")
    index_workspace(py_small, inc)

    geo = py_small / "pkg" / "geometry.py"
    if change == "edit":
        geo.write_text(geo.read_text() + "\n\ndef cube(x):\n    return x * square(x)\n")
    elif change == "rename_target":
        geo.write_text(
            geo.read_text().replace("def square", "def squared").replace("square(self.r)", "squared(self.r)")
        )
    elif change == "delete_file":
        geo.unlink()
    elif change == "move_module":
        geo.rename(py_small / "pkg" / "shapes.py")
        app = py_small / "pkg" / "app.py"
        app.write_text(app.read_text().replace("pkg.geometry", "pkg.shapes"))
    elif change == "add_duplicate_name":
        (py_small / "pkg" / "other.py").write_text("def square(v):\n    return v\n")
    else:  # pragma: no cover
        raise AssertionError(change)

    index_workspace(py_small, inc)
    assert inc.edge_snapshot() == _full_snapshot(py_small, tmp_path / "full")
    inc.close()


def test_rename_unbinds_inbound_ref(py_small: Path, tmp_path: Path) -> None:
    st = _index(py_small, tmp_path / "data")
    assert any(e.other_id.endswith(":square") for e in st.edges("py:pkg/app.py:main", "out"))
    geo = py_small / "pkg" / "geometry.py"
    geo.write_text(geo.read_text().replace("def square", "def squared").replace("square(self.r)", "squared(self.r)"))
    index_workspace(py_small, st)
    assert not any(e.other_id.endswith(":square") for e in st.edges("py:pkg/app.py:main", "out"))
    st.close()


def test_unchanged_files_are_skipped(py_small: Path, tmp_path: Path) -> None:
    st = Store(tmp_path / "data")
    first = index_workspace(py_small, st)
    second = index_workspace(py_small, st)
    assert first.changed == 3 and second.changed == 0
    st.close()


def test_integer_key_survives_reindex(py_small: Path, tmp_path: Path) -> None:
    st = _index(py_small, tmp_path / "data")
    conn = st._conn

    def sid() -> int:
        return int(conn.execute("SELECT id FROM idx.strs WHERE s='py:pkg/geometry.py:Circle.area'").fetchone()[0])

    before = sid()
    geo = py_small / "pkg" / "geometry.py"
    geo.write_text("# header\n" + geo.read_text())
    index_workspace(py_small, st)
    assert sid() == before
    st.close()


def test_index_rebuilt_on_schema_bump_state_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "data"
    st = Store(data)
    st.set_setting("theme", "dark")
    st.close()
    monkeypatch.setattr(db, "INDEX_SCHEMA_VERSION", db.INDEX_SCHEMA_VERSION + 1)
    st = Store(data)
    assert st.get_setting("theme") == "dark"
    st.close()


def test_state_migration_backs_up_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    calls: list[int] = []

    def migrate(conn: sqlite3.Connection) -> None:
        calls.append(1)
        conn.execute("CREATE TABLE extra(x)")

    old = db.STATE_SCHEMA_VERSION
    monkeypatch.setattr(db, "STATE_SCHEMA_VERSION", old + 1)
    monkeypatch.setitem(db.STATE_MIGRATIONS, db.STATE_SCHEMA_VERSION, migrate)
    open_workspace_db(data).close()
    assert calls == [1]
    assert list(data.glob(f"state.v{old}.*.bak"))


def test_state_v2_adds_the_last_result_index_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 1 store, with a run in it
        raw.execute("DROP INDEX test_runs_by_test")
        raw.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        raw.execute("INSERT INTO test_runs(run_id, test_id, status, started_at) VALUES ('r', 't', 'passed', 'x')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "test_runs_by_test" in names
    assert raw.execute("SELECT run_id, test_id, status FROM test_runs").fetchall() == [("r", "t", "passed")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v1.*.bak"))


def test_state_v3_indexes_coverage_by_symbol_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 2 store, with coverage in it
        raw.execute("DROP INDEX coverage_links_by_symbol")
        raw.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO coverage_links(test_id, symbol_id, lines, line_ratio, run_id) VALUES ('t','s',x'01',1,'r')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    plan = raw.execute("EXPLAIN QUERY PLAN SELECT test_id FROM coverage_links WHERE symbol_id='s'").fetchall()
    assert any("coverage_links_by_symbol" in str(r) for r in plan), plan  # no table scan per /tests/for
    assert raw.execute("SELECT test_id, symbol_id, run_id FROM coverage_links").fetchall() == [("t", "s", "r")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v2.*.bak"))


def test_state_v4_adds_observed_calls_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 3 store, with a run and coverage in it
        raw.execute("DROP TABLE observed_calls")
        raw.execute("UPDATE meta SET value='3' WHERE key='schema_version'")
        raw.execute("INSERT INTO test_runs(run_id, test_id, status, started_at) VALUES ('r', 't', 'passed', 'x')")
        raw.execute(
            "INSERT INTO coverage_links(test_id, symbol_id, lines, line_ratio, run_id) VALUES ('t','s',x'01',1,'r')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    cols = [r[1] for r in raw.execute("PRAGMA table_info(observed_calls)")]
    assert cols[:4] == ["caller_path", "caller_line", "caller_name", "line"] and "callee_hash" in cols
    assert raw.execute("SELECT run_id, test_id FROM test_runs").fetchall() == [("r", "t")]
    assert raw.execute("SELECT test_id, symbol_id FROM coverage_links").fetchall() == [("t", "s")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v3.*.bak"))


def test_state_v5_keeps_each_measured_tests_run(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 4 store, with one measured test
        raw.execute("DROP TABLE coverage_runs")
        raw.execute("UPDATE meta SET value='4' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO coverage_links(test_id, symbol_id, lines, line_ratio, run_id) VALUES ('t','s',x'01',1,'r1')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT test_id, run_id FROM coverage_runs").fetchall() == [("t", "r1")]
    assert raw.execute("SELECT test_id, symbol_id FROM coverage_links").fetchall() == [("t", "s")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v4.*.bak"))


def test_state_v6_adds_executable_lines_and_keeps_coverage(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 5 store, with one measured test
        raw.execute("DROP TABLE executable_lines")
        raw.execute("UPDATE meta SET value='5' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO coverage_links(test_id, symbol_id, lines, line_ratio, run_id) VALUES ('t','s',x'01',1,'r1')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT COUNT(*) FROM executable_lines").fetchone() == (0,)
    assert raw.execute("SELECT test_id, symbol_id FROM coverage_links").fetchall() == [("t", "s")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v5.*.bak"))


def test_state_v7_adds_history_commits_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 6 store, with a history row in it
        raw.execute("DROP TABLE history_commits")
        raw.execute("DROP INDEX symbol_history_by_rev")
        raw.execute("UPDATE meta SET value='6' WHERE key='schema_version'")
        raw.execute("INSERT INTO symbol_history(symbol_id, rev, change) VALUES ('s', 'r', 'added')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    cols = [r[1] for r in raw.execute("PRAGMA table_info(history_commits)")]
    assert cols == ["rev", "parent", "seq", "rev_time", "author", "message", "walked_at"]
    assert "symbol_history_by_rev" in {r[1] for r in raw.execute("PRAGMA index_list(symbol_history)")}
    assert raw.execute("SELECT symbol_id, rev, change FROM symbol_history").fetchall() == [("s", "r", "added")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v6.*.bak"))


def test_state_v8_indexes_snapshots_by_time_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 7 store, with a test result in it
        raw.execute("DROP INDEX stats_snapshots_by_time")
        raw.execute("UPDATE meta SET value='7' WHERE key='schema_version'")
        raw.execute("INSERT INTO test_runs(run_id, test_id, status, started_at) VALUES ('r', 't', 'passed', 'now')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert "stats_snapshots_by_time" in {r[1] for r in raw.execute("PRAGMA index_list(stats_snapshots)")}
    assert raw.execute("SELECT run_id, test_id, status FROM test_runs").fetchall() == [("r", "t", "passed")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v7.*.bak"))


def test_state_v9_adds_note_peers_and_keeps_every_note(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 8 store, with a note in it
        raw.execute("ALTER TABLE notes DROP COLUMN anchor_peers")
        raw.execute("UPDATE meta SET value='8' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO notes(id, body, created_at, updated_at, anchor_symbol) VALUES ('n', 'b', 't', 't', 's')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, body, anchor_symbol, anchor_peers FROM notes").fetchall() == [("n", "b", "s", None)]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v8.*.bak"))


def test_state_v10_adds_note_synced_hash_and_keeps_every_note(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 9 store, with a note in it
        raw.execute("ALTER TABLE notes DROP COLUMN synced_hash")
        raw.execute("UPDATE meta SET value='9' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO notes(id, body, created_at, updated_at, anchor_symbol, anchor_peers)"
            " VALUES ('n', 'b', 't', 't', 's', '[]')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    got = raw.execute("SELECT id, body, anchor_symbol, anchor_peers, synced_hash FROM notes").fetchall()
    assert got == [("n", "b", "s", "[]", None)]  # never written to a file: sharing writes it afresh
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v9.*.bak"))


def test_state_v11_adds_cluster_overrides_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 10 store, with a note in it
        raw.execute("DROP TABLE cluster_overrides")
        raw.execute("UPDATE meta SET value='10' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO notes(id, body, created_at, updated_at, anchor_symbol) VALUES ('n', 'b', 't', 't', 's')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, body, anchor_symbol FROM notes").fetchall() == [("n", "b", "s")]
    cols = [r[1] for r in raw.execute("PRAGMA table_info(cluster_overrides)")]
    assert cols == ["id", "subproject", "name", "pinned", "members", "updated_at"]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v10.*.bak"))


def test_state_v12_gives_bookmarks_anchor_columns_and_keeps_every_row(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 11 store, with a bookmark in it
        raw.execute("DROP TABLE bookmarks")
        raw.execute(
            "CREATE TABLE bookmarks (id TEXT PRIMARY KEY, symbol_id TEXT NOT NULL, category TEXT, comment TEXT,"
            " anchor_fingerprint TEXT, created_at TEXT NOT NULL)"
        )
        raw.execute("UPDATE meta SET value='11' WHERE key='schema_version'")
        raw.execute("INSERT INTO bookmarks VALUES ('b', 'py:pkg/a.py:f', 'todo', 'look', NULL, 't')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    got = raw.execute(
        "SELECT id, category, comment, anchor_symbol, anchor_text, anchor_state, created_at, updated_at FROM bookmarks"
    ).fetchall()
    assert got == [("b", "todo", "look", "py:pkg/a.py:f", "", "attached", "t", "t")]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v11.*.bak"))


def test_state_v13_adds_note_blocks_and_keeps_every_note(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 12 store, with a note in it
        raw.execute("ALTER TABLE notes DROP COLUMN anchor_block")
        raw.execute("UPDATE meta SET value='12' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO notes(id, body, created_at, updated_at, anchor_symbol) VALUES ('n', 'b', 't', 't', 's')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, body, anchor_symbol, anchor_block FROM notes").fetchall() == [("n", "b", "s", None)]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v12.*.bak"))


def test_state_v14_adds_error_columns_and_keeps_every_error(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 13 store, with an error and a frame in it
        raw.execute("DROP INDEX errors_by_path")
        for col in ("lang", "error_type", "causes"):
            raw.execute(f"ALTER TABLE errors DROP COLUMN {col}")
        for col in ("name", "path"):
            raw.execute(f"ALTER TABLE error_frames DROP COLUMN {col}")
        raw.execute("UPDATE meta SET value='13' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO errors(id, source, message, first_seen, last_seen) VALUES ('e', 'paste', 'm', 't', 't')"
        )
        raw.execute("INSERT INTO error_frames(error_id, idx, file, line) VALUES ('e', 0, 'a.py', 3)")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, message, lang, error_type, causes FROM errors").fetchall() == [
        ("e", "m", None, None, None)
    ]
    assert raw.execute("SELECT file, line, name, path FROM error_frames").fetchall() == [("a.py", 3, None, None)]
    assert raw.execute("SELECT 1 FROM sqlite_master WHERE name='errors_by_path'").fetchone() == (1,)
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v13.*.bak"))


def test_state_v15_adds_the_failing_test_of_an_error_and_keeps_every_error(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 14 store, with an error in it
        for col in ("test_id", "run_id"):
            raw.execute(f"ALTER TABLE errors DROP COLUMN {col}")
        raw.execute("UPDATE meta SET value='14' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO errors(id, source, message, first_seen, last_seen) VALUES ('e', 'paste', 'm', 't', 't')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, source, message, test_id, run_id FROM errors").fetchall() == [
        ("e", "paste", "m", None, None)
    ]
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v14.*.bak"))


def test_state_v16_adds_the_author_and_doc_hash_of_a_summary_and_keeps_every_summary(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 15 store, with a summary in it
        raw.execute("DROP INDEX summaries_by_target")
        for col in ("author", "doc_hash"):
            raw.execute(f"ALTER TABLE summaries DROP COLUMN {col}")
        raw.execute("UPDATE meta SET value='15' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO summaries(id, target, kind, draft, status, created_at)"
            " VALUES ('s', 'pkg', 'module', 'd', 'draft', 't')"
        )
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, target, draft, status, author, doc_hash FROM summaries").fetchall() == [
        ("s", "pkg", "d", "draft", None, None)
    ]
    assert raw.execute("SELECT 1 FROM sqlite_master WHERE name='summaries_by_target'").fetchone() == (1,)
    assert raw.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (
        str(db.STATE_SCHEMA_VERSION),
    )
    raw.close()
    assert list(data.glob("state.v15.*.bak"))


def test_state_v17_adds_the_explanation_columns_of_a_hypothesis_and_keeps_every_one(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 16 store, with an error and a hypothesis in it
        raw.execute("DROP INDEX hypotheses_by_error")
        for col in ("batch", "title", "symbol_id", "author", "route", "created_at"):
            raw.execute(f"ALTER TABLE hypotheses DROP COLUMN {col}")
        raw.execute("UPDATE meta SET value='16' WHERE key='schema_version'")
        raw.execute("INSERT INTO errors(id, source, first_seen, last_seen) VALUES ('e', 'paste', 't', 't')")
        raw.execute("INSERT INTO hypotheses(id, error_id, text) VALUES ('h', 'e', 'why')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute(
        "SELECT id, error_id, text, status, batch, title, symbol_id, author FROM hypotheses"
    ).fetchall() == [("h", "e", "why", "pending", None, None, None, None)]
    assert raw.execute("SELECT 1 FROM sqlite_master WHERE name='hypotheses_by_error'").fetchone() == (1,)
    raw.close()
    assert list(data.glob("state.v16.*.bak"))


def test_state_v18_adds_the_check_of_a_hypothesis_and_keeps_every_one(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 17 store, with an error and a hypothesis in it
        for col in ("check_case", "check_status", "checked_at"):
            raw.execute(f"ALTER TABLE hypotheses DROP COLUMN {col}")
        raw.execute("UPDATE meta SET value='17' WHERE key='schema_version'")
        raw.execute("INSERT INTO errors(id, source, first_seen, last_seen) VALUES ('e', 'paste', 't', 't')")
        raw.execute("INSERT INTO hypotheses(id, error_id, text, batch, title) VALUES ('h', 'e', 'why', 'b', 'T')")
    raw.close()
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    got = raw.execute("SELECT id, text, status, batch, title, check_case, check_status, checked_at FROM hypotheses")
    assert got.fetchall() == [("h", "why", "pending", "b", "T", None, None, None)]
    raw.close()
    assert list(data.glob("state.v17.*.bak"))


def test_state_v19_adds_call_suggestions_and_keeps_every_hypothesis(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 18 store, with an error and a hypothesis in it
        raw.execute("DROP TABLE call_suggestions")
        raw.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
        raw.execute("INSERT INTO errors(id, source, first_seen, last_seen) VALUES ('e', 'paste', 't', 't')")
        raw.execute("INSERT INTO hypotheses(id, error_id, text, batch, title) VALUES ('h', 'e', 'why', 'b', 'T')")
    raw.close()
    st = Store(data)
    st.add_call_suggestions(
        [{"id": "s", "src": "py:a.py:f", "name": "g", "line": 2, "target": "py:b.py:g", "why": "w", "batch": "b",
          "author": "local:m", "route": "local", "created_at": "t"}]
    )  # fmt: skip
    assert [r["target"] for r in st.call_suggestions("py:a.py:f")] == ["py:b.py:g"]
    st.close()
    raw = sqlite3.connect(data / "state.db")
    assert raw.execute("SELECT id, text, batch, title FROM hypotheses").fetchall() == [("h", "why", "b", "T")]
    raw.close()
    assert list(data.glob("state.v18.*.bak"))


def test_newer_state_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    monkeypatch.setattr(db, "STATE_SCHEMA_VERSION", 0)
    with pytest.raises(StoreError, match="newer"):
        open_workspace_db(data)


def test_jobs_roundtrip(tmp_path: Path) -> None:
    st = Store(tmp_path / "data")
    st.create_job("j1", "index", {"a": 1}, "agent")
    st.update_job("j1", state="done", progress=1.0, result={"ok": True})
    job = st.get_job("j1")
    assert job is not None and job.state == "done" and job.result == {"ok": True} and job.started_by == "agent"
    with pytest.raises(ValueError):
        st.update_job("j1", bogus=1)
    st.close()


def test_hash_matches_indexer(py_small: Path, tmp_path: Path) -> None:
    st = _index(py_small, tmp_path / "data")
    src = (py_small / "pkg" / "app.py").read_bytes()
    assert st.file_hash("pkg/app.py") == hashlib.blake2b(src, digest_size=16).digest()
    st.close()


def test_gitignore_respected(py_small: Path, tmp_path: Path) -> None:
    (py_small / "generated").mkdir()
    (py_small / "generated" / "big.py").write_text("def gen():\n    pass\n")
    (py_small / ".gitignore").write_text("generated/\n")
    st = _index(py_small, tmp_path / "data")
    assert "generated/big.py" not in st.indexed_paths()
    shutil.rmtree(py_small / "generated")
    st.close()


def test_state_v20_adds_concepts_and_keeps_every_bookmark(tmp_path: Path) -> None:
    data = tmp_path / "data"
    open_workspace_db(data).close()
    raw = sqlite3.connect(data / "state.db")
    with raw:  # back to a version 19 store, with a bookmark in it
        raw.execute("DROP TABLE concepts")
        raw.execute("UPDATE meta SET value='19' WHERE key='schema_version'")
        raw.execute(
            "INSERT INTO bookmarks(id, anchor_symbol, created_at, updated_at) VALUES ('b', 'py:a.py:f', 't', 't')"
        )
    raw.close()
    st = Store(data)
    row = {
        "key": "job",
        "term": "job",
        "status": "approved",
        "meaning": "Work.",
        "aliases": ["task"],
        "updated_at": "t",
    }
    st.save_concept(row)
    assert st.concepts() == st.concepts("approved") == [row] and st.concepts("hidden") == []
    st.save_concept({**row, "status": "hidden"})  # one row for each word
    assert [c["status"] for c in st.concepts()] == ["hidden"]
    assert [b["id"] for b in st.bookmarks()] == ["b"]
    st.close()
    assert list(data.glob("state.v19.*.bak"))
