"""Incremental indexing costs what changed, not the size of the index (IDX-06, NFR-01)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store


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


def test_unchanged_files_are_not_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(tmp_path / "p", 8)
    store = Store(tmp_path / "data")
    index_workspace(root, store)

    reads: list[str] = []
    original = Path.read_bytes

    def counting(self: Path) -> bytes:
        reads.append(self.name)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    # Just written and just indexed: the modification time is too close to trust, so all are read.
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
