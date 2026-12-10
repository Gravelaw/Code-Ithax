"""Source text for the inspector's Code tab and for agents (NAV-02)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.services.core import Services


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _ws(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    return wid


def test_whole_file_and_a_span(services: Services, py_small: Path) -> None:
    wid = _ws(services, py_small)
    text = (py_small / "pkg" / "geometry.py").read_text().splitlines()
    whole = services.file_source(wid, "pkg/geometry.py")
    assert whole["lines"] == text and whole["total_lines"] == len(text)
    assert (whole["start_line"], whole["end_line"], whole["lang"], whole["stale"]) == (1, len(text), "py", False)
    area = services.get_symbol(wid, "py:pkg/geometry.py:Circle.area")
    span = services.file_source(wid, "pkg/geometry.py", area["start_line"], area["end_line"])
    assert span["lines"][0].strip() == "def area(self):"
    assert span["lines"] == text[area["start_line"] - 1 : area["end_line"]]
    # An end beyond the file is clamped; a start beyond it gives no lines.
    tail = services.file_source(wid, "pkg/geometry.py", len(text), len(text) + 50)
    assert tail["lines"] == text[-1:] and tail["end_line"] == len(text)
    assert services.file_source(wid, "pkg/geometry.py", len(text) + 5)["lines"] == []


def test_stale_when_changed_on_disk(services: Services, py_small: Path) -> None:
    wid = _ws(services, py_small)
    f = py_small / "pkg" / "app.py"
    f.write_text(f.read_text() + "\n# edited\n")
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    out = services.file_source(wid, "pkg/app.py")
    assert out["stale"] and out["lines"][-1] == "# edited"


@pytest.mark.parametrize(
    ("path", "params", "code"),
    [
        ("../outside.py", {}, "bad_request"),
        ("/etc/passwd", {}, "bad_request"),
        ("pkg/../pkg/app.py", {}, "bad_request"),
        ("C:/x.py", {}, "bad_request"),
        ("pkg\\app.py", {}, "bad_request"),
        ("", {}, "bad_request"),
        ("pyproject.toml", {}, "not_found"),  # exists, but not an indexed file
        ("pkg/nope.py", {}, "not_found"),
        ("pkg/app.py", {"start": 0}, "bad_request"),
        ("pkg/app.py", {"start": 5, "end": 4}, "bad_request"),
    ],
)
def test_bad_requests(services: Services, py_small: Path, path: str, params: dict[str, Any], code: str) -> None:
    wid = _ws(services, py_small)
    with pytest.raises(CodeIthaxError) as e:
        services.file_source(wid, path, **params)
    assert e.value.code == code


def test_size_cap(services: Services, tmp_path: Path) -> None:
    root = tmp_path / "big"
    root.mkdir()
    (root / "gen.py").write_text("".join(f"x{i} = {i}\n" for i in range(6000)))
    wid = _ws(services, root)
    with pytest.raises(CodeIthaxError, match="at most 5000 lines"):
        services.file_source(wid, "gen.py")
    assert len(services.file_source(wid, "gen.py", 1, 5000)["lines"]) == 5000


def test_lines_match_the_indexer_line_numbers(services: Services, tmp_path: Path) -> None:
    root = tmp_path / "ff"
    root.mkdir()
    # A form feed, U+2028 and a CRLF ending: only "\n" ends a line for the indexer.
    (root / "m.py").write_bytes("# page one\f\u2028still line 1\r\n\ndef target():\n    return 1\n".encode())
    wid = _ws(services, root)
    sym = next(s for s in services.search_symbols(wid, "target")["items"] if s["name"] == "target")
    out = services.file_source(wid, "m.py", sym["start_line"], sym["end_line"])
    assert out["lines"] == ["def target():", "    return 1"]
    assert out["total_lines"] == 4
    assert services.file_source(wid, "m.py", 1, 1)["lines"] == ["# page one\f\u2028still line 1"]


def test_a_colon_in_a_folder_name_is_allowed(services: Services, tmp_path: Path) -> None:
    root = tmp_path / "colon"
    try:
        (root / "v1:2").mkdir(parents=True)
        (root / "v1:2" / "m.py").write_text("X = 1\n")
    except OSError:
        pytest.skip("this file system does not allow ':' in names")
    wid = _ws(services, root)
    assert services.file_source(wid, "v1:2/m.py")["lines"] == ["X = 1"]


def test_byte_cap_and_file_size_cap(services: Services, tmp_path: Path) -> None:
    root = tmp_path / "wide"
    root.mkdir()
    (root / "w.py").write_text("".join(f"x{i} = '{'a' * 300}'\n" for i in range(4000)))  # about 1.2 MB
    wid = _ws(services, root)
    with pytest.raises(CodeIthaxError, match="kB at a time"):
        services.file_source(wid, "w.py")
    assert len(services.file_source(wid, "w.py", 1, 100)["lines"]) == 100
    (root / "w.py").write_text("y = 1\n" * 800_000)  # grew past 4 MB after it was indexed
    with pytest.raises(CodeIthaxError, match="too large"):
        services.file_source(wid, "w.py", 1, 1)


def test_symlink_out_of_the_root_is_refused(services: Services, tmp_path: Path) -> None:
    outside = tmp_path / "secret.py"
    outside.write_text("TOKEN = 'x'\n")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("A = 1\n")
    wid = _ws(services, root)
    (root / "a.py").unlink()
    try:
        (root / "a.py").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not available")
    with pytest.raises(CodeIthaxError, match="outside the workspace"):
        services.file_source(wid, "a.py")
