"""Reads during an index job see committed data only, never a half-written file (IDX-06)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store


def _names(store: Store, query: str) -> set[str]:
    return {s.name for s in store.search_symbols(query)}


def test_reads_during_a_file_write_see_the_last_commit(
    py_small: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path / "data")
    index_workspace(py_small, store)
    assert "square" in _names(store, "square")
    before = store.counts()

    geometry = py_small / "pkg" / "geometry.py"
    geometry.write_text(geometry.read_text().replace("def square(", "def cube("))

    # Hold the indexer inside the transaction that rewrites geometry.py, after its old symbols are
    # deleted and its new ones inserted but before the commit.
    inside, release = threading.Event(), threading.Event()
    refresh = store._refresh_edges

    def paused(c: object) -> int:
        inside.set()
        assert release.wait(10)
        return refresh(c)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "_refresh_edges", paused)
    job = threading.Thread(target=index_workspace, args=(py_small, store))
    job.start()
    try:
        assert inside.wait(10)
        assert "square" in _names(store, "square")
        assert not _names(store, "cube")
        assert store.counts() == before
    finally:
        release.set()
        job.join(10)
    assert not job.is_alive()

    assert not _names(store, "square")
    assert "cube" in _names(store, "cube")


def test_a_snapshot_holds_across_reads(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    with store.snapshot():
        assert store.get_setting("theme") is None
        store.set_setting("theme", "paper")  # committed by the writer while the snapshot is open
        assert store.get_setting("theme") is None
        with store.snapshot():  # nested blocks share the outer snapshot
            assert store.get_setting("theme") is None
    assert store.get_setting("theme") == "paper"


def test_reads_from_many_threads(py_small: Path, tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    index_workspace(py_small, store)
    expected = store.counts()
    errors: list[BaseException] = []

    def read() -> None:
        try:
            for _ in range(50):
                assert store.counts() == expected
                assert _names(store, "circle")
        except BaseException as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for t in threads:
        t.start()
    index_workspace(py_small, store)  # a no-op pass writing alongside the readers
    for t in threads:
        t.join(10)
    assert not any(t.is_alive() for t in threads)
    assert not errors
