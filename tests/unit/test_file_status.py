"""Index status per file (IDX-09): fresh, stale, failed or skipped, with the parser error."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import FileFacts
from codeithax.index import indexer
from codeithax.index.indexer import index_workspace
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.services.core import Services


def _project(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return root


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _index(services: Services, wid: str) -> None:
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)


def _status(services: Services, wid: str) -> dict[str, dict[str, object]]:
    return {i["path"]: i for i in services.file_status(wid)["items"]}


def _bump_mtime(f: Path) -> None:
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def test_fresh_then_stale_then_fresh(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {"a.py": "def f():\n    pass\n", "b.py": "x = 1\n"})
    wid = services.open_workspace(root)["id"]
    _index(services, wid)
    out = services.file_status(wid)
    assert out["counts"] == {"fresh": 2, "stale": 0, "failed": 0, "skipped": 0}
    assert {i["status"] for i in out["items"]} == {"fresh"}

    (root / "a.py").write_text("def f():\n    return 2\n")
    _bump_mtime(root / "a.py")
    (root / "b.py").unlink()
    st = _status(services, wid)
    assert st["a.py"]["status"] == "stale" and st["b.py"]["status"] == "stale"

    _index(services, wid)
    st = _status(services, wid)
    assert list(st) == ["a.py"] and st["a.py"]["status"] == "fresh"


def test_touched_but_unchanged_file_is_fresh_again_without_reparsing(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {"a.py": "def f():\n    pass\n"})
    wid = services.open_workspace(root)["id"]
    _index(services, wid)
    _bump_mtime(root / "a.py")
    assert _status(services, wid)["a.py"]["status"] == "stale"
    ws = services.workspaces.get(wid)
    report = index_workspace(ws.root, ws.store)
    assert report.changed == 0
    assert _status(services, wid)["a.py"]["status"] == "fresh"


def test_syntax_error_is_reported_and_the_rest_is_indexed(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {"bad.py": "def ok():\n    pass\n\nprint(1\ny = 2\n"})
    wid = services.open_workspace(root)["id"]
    _index(services, wid)
    item = _status(services, wid)["bad.py"]
    assert item["status"] == "fresh" and item["parse_errors"] == 1
    assert item["error"] == "syntax error near line 4, column 6"
    assert services.get_symbol(wid, "py:bad.py:ok")["name"] == "ok"

    (root / "bad.py").write_text("def ok():\n    pass\n")
    _index(services, wid)
    item = _status(services, wid)["bad.py"]
    assert item["parse_errors"] == 0 and item["error"] is None


class _Breaks(PythonAdapter):
    """Raises on files whose text says BOOM, otherwise behaves like the Python adapter."""

    def extract(self, path: str, src: bytes) -> FileFacts:
        if b"BOOM" in src:
            raise RuntimeError("cannot cope")
        return super().extract(path, src)


def test_adapter_failure_keeps_last_facts_and_recovers(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {"a.py": "def f():\n    pass\n"})
    wid = services.open_workspace(root)["id"]
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store, adapters=[_Breaks()])

    (root / "a.py").write_text("def f():\n    pass\n# BOOM\n")
    report = index_workspace(ws.root, ws.store, adapters=[_Breaks()])
    assert report.failed == 1
    item = _status(services, wid)["a.py"]
    assert item["status"] == "failed"
    assert item["error"] == "the py adapter failed: RuntimeError: cannot cope"
    assert services.get_symbol(wid, "py:a.py:f")["name"] == "f"  # last good facts stay visible
    assert services.file_status(wid, status="failed")["items"][0]["path"] == "a.py"

    # A failed file is tried again on every index, and stays failed while its content does not change.
    assert index_workspace(ws.root, ws.store, adapters=[_Breaks()]).failed == 1
    assert _status(services, wid)["a.py"]["status"] == "failed"
    (root / "a.py").write_text("def g():\n    pass\n")
    index_workspace(ws.root, ws.store, adapters=[_Breaks()])
    item = _status(services, wid)["a.py"]
    assert item["status"] == "fresh" and item["error"] is None


def test_large_file_is_skipped_until_it_shrinks(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {"big.py": "x = 1\n" + "#" * indexer.MAX_FILE_BYTES + "\n"})
    wid = services.open_workspace(root)["id"]
    _index(services, wid)
    item = _status(services, wid)["big.py"]
    assert item["status"] == "skipped" and item["error"] == "larger than 2 MB"

    (root / "big.py").write_text("x = 1\n")
    _index(services, wid)
    assert _status(services, wid)["big.py"]["status"] == "fresh"

    # Grows past the limit, then goes back to the exact content indexed before: indexed again.
    (root / "big.py").write_text("x = 1\n" + "#" * indexer.MAX_FILE_BYTES + "\n")
    _index(services, wid)
    assert _status(services, wid)["big.py"]["status"] == "skipped"
    (root / "big.py").write_text("x = 1\n")
    _index(services, wid)
    assert _status(services, wid)["big.py"]["status"] == "fresh"


def test_unreadable_file_fails_and_is_retried(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "p", {"a.py": "x = 1\n"})
    wid = services.open_workspace(root)["id"]
    real = Path.read_bytes

    def deny(self: Path) -> bytes:
        if self.name == "a.py":
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", deny)
    _index(services, wid)
    item = _status(services, wid)["a.py"]
    assert item["status"] == "failed" and item["error"] == "cannot read the file: Permission denied"

    monkeypatch.setattr(Path, "read_bytes", real)
    _index(services, wid)
    assert _status(services, wid)["a.py"]["status"] == "fresh"


def test_status_filter_paging_and_bad_status(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path / "p", {f"m{i}.py": "x = 1\n" for i in range(5)})
    wid = services.open_workspace(root)["id"]
    _index(services, wid)
    page = services.file_status(wid, status="fresh", limit=2, offset=2)
    assert [i["path"] for i in page["items"]] == ["m2.py", "m3.py"] and page["counts"]["fresh"] == 5
    assert services.file_status(wid, status="stale")["items"] == []
    assert services.file_status(wid, offset=-3)["offset"] == 0
    with pytest.raises(CodeIthaxError, match="status must be one of"):
        services.file_status(wid, status="broken")


@pytest.mark.parametrize(
    ("src", "message"),
    [
        (b"def f(:\n    pass\n", "missing ')' near line 1, column 7"),
        (b"import os\nprint(1\ny = 2\n", "syntax error near line 2, column 6"),
        (b"def ok():\n    return 1\n", None),
    ],
)
def test_first_parse_error_message(src: bytes, message: str | None) -> None:
    assert PythonAdapter().extract("m.py", src).parse_error == message
