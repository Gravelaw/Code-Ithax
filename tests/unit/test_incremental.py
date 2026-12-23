"""Incremental indexing costs what changed, not the size of the index (IDX-06, NFR-01)."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.models import EdgeKind
from codeithax.index import indexer
from codeithax.index.indexer import default_adapters, index_workspace
from codeithax.store import repo
from codeithax.store.repo import Store
from codeithax.store.test_links import wanted_links


def _project(root: Path, n: int) -> Path:
    """n modules, each importing and calling two earlier ones, as in scripts/bench_index.py."""
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    for i in range(n):
        a, b = max(i - 1, 0), max(i - 7, 0)
        body = [f"from pkg.m{a} import f{a}_0", f"from pkg import m{b}", ""]
        for j in range(3):
            body += [f"def f{i}_{j}(x):", f"    return f{a}_0(x) + m{b}.f{b}_1(x) + {j}", ""]
        (pkg / f"m{i}.py").write_text("\n".join(body))
    return root


def _age(root: Path, seconds: int = 10) -> None:
    """Move every file's modification time into the past, so none counts as racy."""
    for f in root.rglob("*.py"):
        st = f.stat()
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns - seconds * 1_000_000_000))


def test_one_changed_file_refreshes_only_its_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", 60)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    total = store.counts()["edges"]
    assert total > 300

    refreshed: list[int] = []
    original = Store._refresh_edges

    def spy(self: Store, c: object) -> int:
        n = original(self, c)  # type: ignore[arg-type]
        refreshed.append(n)
        return n

    monkeypatch.setattr(Store, "_refresh_edges", spy)
    target = root / "pkg" / "m30.py"
    target.write_text(target.read_text().replace("+ 0", "+ 100"))
    index_workspace(root, store)
    # The changed file's own edges, and edges of files that call into it, not the whole table.
    assert 0 < sum(refreshed) < total // 5
    assert store.counts()["edges"] == total
    store.close()


def test_one_changed_file_re_decides_only_the_imports_it_can_affect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "p", 60)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    everything = len(store.import_candidates())
    decided: list[int] = []
    original = Store.import_candidates

    def spy(self: Store, changed: object = None) -> list[dict[str, object]]:
        rows = original(self, changed)  # type: ignore[arg-type]
        decided.append(len(rows))
        return rows

    monkeypatch.setattr(Store, "import_candidates", spy)
    target = root / "pkg" / "m30.py"
    target.write_text(target.read_text().replace("+ 0", "+ 100"))
    index_workspace(root, store)
    # m30's own refs, and refs in m31 and m37, which import from it; not the 60 modules' refs.
    assert 0 < decided[0] < everything // 5
    (root / "pkg" / "m60.py").write_text("def f60_0(x):\n    return x\n")
    index_workspace(root, store)
    assert decided[1] == everything  # a new file can change module names: every ref again
    store.close()


def test_a_parse_pool_gives_the_same_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Files parsed in pool processes and written in batches give the index one process gives."""
    root = _project(tmp_path / "p", 30)
    (root / "pkg" / "broken.py").write_text("def broken(:\n    pass\n")
    cell = {"cell_type": "code", "id": "c1", "metadata": {}, "outputs": [], "source": "def nb_f():\n    return 1\n"}
    (root / "pkg" / "eda.ipynb").write_text(json.dumps({"nbformat": 4, "nbformat_minor": 5, "cells": [cell]}))
    alone = Store(tmp_path / "alone")
    index_workspace(root, alone, adapters=default_adapters())  # given adapters: never a pool
    monkeypatch.setattr(indexer, "POOL_AFTER", 2)
    monkeypatch.setattr(indexer, "WRITE_BATCH", 7)
    started: list[int] = []

    class Pool(indexer.ProcessPoolExecutor):
        def __init__(self, workers: int, **kw: Any) -> None:
            started.append(workers)
            super().__init__(workers, **kw)

    monkeypatch.setattr(indexer, "ProcessPoolExecutor", Pool)
    pooled = Store(tmp_path / "pooled")
    report = index_workspace(root, pooled)
    assert len(started) == (1 if (os.cpu_count() or 1) > 1 else 0)
    assert report.changed == 33 and report.failed == 0  # a notebook too: pool workers know each adapter
    assert pooled.edge_snapshot() == alone.edge_snapshot() and pooled.counts() == alone.counts()
    assert pooled.file_row("pkg/broken.py").parse_errors > 0  # type: ignore[union-attr]
    alone.close()
    pooled.close()


def test_a_broken_parse_pool_falls_back_to_this_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from concurrent.futures import Future
    from concurrent.futures.process import BrokenProcessPool

    class Broken:
        """A pool whose worker died: its first file fails, and it then refuses new files."""

        def __init__(self, workers: int, **kw: Any) -> None:
            self.submitted = 0

        def submit(self, *args: Any) -> Future[Any]:
            self.submitted += 1
            if self.submitted > 1:
                raise BrokenProcessPool("refused")
            died: Future[Any] = Future()
            died.set_exception(BrokenProcessPool("died"))
            return died

        def shutdown(self, **kw: Any) -> None:
            pass

    root = _project(tmp_path / "p", 12)
    monkeypatch.setattr(indexer, "POOL_AFTER", 2)
    monkeypatch.setattr(indexer.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(indexer, "ProcessPoolExecutor", Broken)
    store = Store(tmp_path / "data")
    report = index_workspace(root, store)
    assert report.changed == 13 and report.failed == 0 and store.counts()["files"] == 13
    store.close()


def test_dirty_edges_roll_back_with_the_transaction(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", 5)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    pending = "SELECT COUNT(*) FROM temp.dirty_edges"
    assert store._conn.execute(pending).fetchone()[0] == 0
    with pytest.raises(RuntimeError), store.tx() as c:
        c.execute("DELETE FROM idx.edge_evidence")
        assert c.execute(pending).fetchone()[0] > 0
        raise RuntimeError("roll back")
    assert store._conn.execute(pending).fetchone()[0] == 0
    assert store.counts()["edges"] > 0
    store.close()


def _set_mtimes(root: Path, ns: int) -> None:
    for f in root.rglob("*.py"):
        os.utime(f, ns=(ns, ns))


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    reads: list[str] = []
    original = Path.read_bytes

    def counting(self: Path) -> bytes:
        reads.append(self.name)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    return reads


def test_unchanged_files_are_not_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", 8)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    reads = _count_reads(monkeypatch)
    # Modified "now", i.e. at or after the index read them: too close to trust, so all are read.
    _set_mtimes(root, time.time_ns())
    index_workspace(root, store)
    assert len(reads) == 9
    _age(root)
    reads.clear()
    index_workspace(root, store)  # mtimes changed: read once more, content unchanged
    assert len(reads) == 9
    reads.clear()
    index_workspace(root, store)  # nothing changed since: nothing read
    assert reads == []
    target = root / "pkg" / "m3.py"
    target.write_text(target.read_text() + "\n\ndef extra():\n    return 1\n")
    index_workspace(root, store)
    assert reads == ["m3.py"]
    assert store.search_symbols("extra")[0].id == "py:pkg/m3.py:extra"
    store.close()


def test_a_racy_file_is_trusted_once_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file read within the racy window, then found unchanged later, takes the shortcut after that."""
    root = _project(tmp_path / "p", 3)
    store = Store(tmp_path / "data")
    _set_mtimes(root, time.time_ns())
    index_workspace(root, store)  # read right after it was written: racy
    reads = _count_reads(monkeypatch)
    later = datetime.now(UTC) + timedelta(seconds=10)
    monkeypatch.setattr(repo, "now", lambda: later.isoformat(timespec="milliseconds"))
    index_workspace(root, store)  # same size and mtime, but racy: read, unchanged, checked "later"
    assert len(reads) == 4
    reads.clear()
    index_workspace(root, store)
    assert reads == []
    store.close()


def test_a_saved_file_reads_only_the_imports_it_reaches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", 60)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    asked: list[object] = []
    original = Store.import_bindings

    def spy(self: Store, file_ids: object = None) -> dict[int, dict[str, tuple[str, str | None]]]:
        asked.append(None if file_ids is None else sorted(file_ids))  # type: ignore[call-overload]
        return original(self, file_ids)  # type: ignore[arg-type]

    monkeypatch.setattr(Store, "import_bindings", spy)
    target = root / "pkg" / "m30.py"
    target.write_text(target.read_text() + "\n\ndef f30_9(x):\n    return f29_0(x)\n")
    index_workspace(root, store, paths=["pkg/m30.py"])
    # file by file, and only m30, the files whose refs depend on it, and the modules their imports go
    # through: never every file's bindings
    assert asked and None not in asked and 0 < len(asked) < 15
    assert store.edge_snapshot() == _fresh(root, tmp_path / "full")
    store.close()


def _fresh(root: Path, data: Path) -> set[tuple[str, str, str, str]]:
    full = Store(data)
    index_workspace(root, full)
    snap = full.edge_snapshot()
    full.close()
    return snap


def test_the_module_table_is_kept_until_the_file_layout_changes(tmp_path: Path) -> None:
    from codeithax.index.resolver import module_index

    root = _project(tmp_path / "p", 10)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    table, gen = module_index(store, ("py",)), store.layout_gen()
    target = root / "pkg" / "m5.py"
    target.write_text(target.read_text() + "\n\ndef extra(x):\n    return x\n")
    index_workspace(root, store, paths=["pkg/m5.py"])
    assert store.layout_gen() == gen and module_index(store, ("py",)) is table  # same files, same modules
    (root / "pkg" / "m10.py").write_text("def f10_0(x):\n    return x\n")
    index_workspace(root, store)
    assert store.layout_gen() != gen  # a new file: a new table, which knows it
    assert module_index(store, ("py",)).find("pkg.m10") is not None
    gen = store.layout_gen()
    (root / "pkg" / "m10.py").unlink()
    index_workspace(root, store)
    assert store.layout_gen() != gen and module_index(store, ("py",)).find("pkg.m10") is None
    gen = store.layout_gen()
    store.mark_file("pkg/m9.py", "py", "failed", "unreadable", 1, 1)  # same language: same module
    assert store.layout_gen() == gen
    store.mark_file("pkg/m9.py", "js", "failed", "read as another language", 1, 1)
    assert store.layout_gen() != gen
    store.close()


def test_indexed_paths_under_a_file_or_folder(tmp_path: Path) -> None:
    root = tmp_path / "p"
    for rel in ("pkg/a.py", "pkg/sub/b.py", "pkg2/c.py", "pkg.py", "pkg-x/d.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("X = 1\n")
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    assert store.indexed_paths(["pkg"]) == {"pkg/a.py", "pkg/sub/b.py"}  # not pkg2/, pkg.py or pkg-x/
    assert store.indexed_paths(["pkg/a.py", "pkg2"]) == {"pkg/a.py", "pkg2/c.py"}
    assert store.indexed_paths(["nothing"]) == set()
    assert store.indexed_paths() == {"pkg/a.py", "pkg/sub/b.py", "pkg2/c.py", "pkg.py", "pkg-x/d.py"}
    store.close()


def test_link_sync_reads_only_its_own_rows(tmp_path: Path) -> None:
    from codeithax.core.models import Resolver

    store = Store(tmp_path / "data")
    index_workspace(_project(tmp_path / "p", 3), store)
    with store.tx() as c:
        plans = []
        for kind, only in ((EdgeKind.TESTS, None), (EdgeKind.COVERS, None), (EdgeKind.CALLS, Resolver.RUNTIME)):
            store._sync_edges(c, kind, set(), only)  # runs: each query's partial index exists
        with pytest.raises(ValueError):
            store._sync_edges(c, EdgeKind.CALLS, set())  # every call edge: no index, refused
        for name in ("edges_tests", "edges_covers", "edge_evidence_runtime"):
            plans.append(c.execute("SELECT sql FROM idx.sqlite_master WHERE name=?", (name,)).fetchone()[0])
    assert all("WHERE" in p for p in plans)  # partial: they hold only those rows
    store.close()


def test_a_save_leaves_unchanged_test_links_alone(tmp_path: Path) -> None:
    """A large project has 100,000 of them: writing them all again on each pass takes seconds (NFR-02)."""
    root = _project(tmp_path / "p", 3)
    (root / "test_m.py").write_text("from pkg.m2 import f2_0\n\n\ndef test_f():\n    assert f2_0(1)\n")
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    sql = """SELECT ev.rowid, e.src, e.dst, ev.confidence FROM idx.edge_evidence ev JOIN idx.edges e ON e.id=ev.edge_id
             WHERE e.kind=9 ORDER BY 1"""
    with store.tx() as c:
        before = [tuple(r) for r in c.execute(sql)]
        want = wanted_links(c)
        writes = c.total_changes
        store._sync_edges(c, EdgeKind.TESTS, want)
        assert c.total_changes == writes
        gone = min(want)
        store._sync_edges(c, EdgeKind.TESTS, want - {gone})
        after = [tuple(r) for r in c.execute(sql)]
    assert len(before) >= 3  # f2_0, and the two it calls
    assert [r for r in before if (r[1], r[2]) != gone[:2]] == after  # that one alone went
    store.close()


def test_an_open_name_waits_for_the_one_symbol_of_its_language(tmp_path: Path) -> None:
    """Only names that one symbol of a language has are looked up; JavaScript and TypeScript count as one."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "use.py").write_text("def go(x):\n    x.solve()\n    x.shared()\n")
    (root / "use.js").write_text("function run(x) {\n  x.shared();\n  x.twice();\n}\n")
    (root / "a.py").write_text("class A:\n    def shared(self): ...\n    def solve(self): ...\n")
    (root / "a.js").write_text("class B {\n  shared() {}\n  twice() {}\n}\n")
    (root / "b.ts").write_text("class C {\n  twice() {}\n}\n")
    store = Store(tmp_path / "data")

    def found() -> set[tuple[str, str]]:
        rows = store._read("SELECT src, dst FROM idx.v_edges WHERE kind='calls'")
        return {(r[0], r[1]) for r in rows}

    index_workspace(root, store)
    py = {("py:use.py:go", "py:a.py:A.solve"), ("py:use.py:go", "py:a.py:A.shared")}
    assert found() == py | {("js:use.js:run", "js:a.js:B.shared")}  # `twice` has two
    _age(root)
    (root / "b.ts").write_text("class C {}\n")
    (root / "c.py").write_text("class D:\n    def solve(self): ...\n")
    index_workspace(root, store)
    assert ("js:use.js:run", "js:a.js:B.twice") in found()  # one is left
    assert ("py:use.py:go", "py:a.py:A.solve") not in found()  # two have it now
    store.close()
