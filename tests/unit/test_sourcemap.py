"""Source maps for frames in compiled JavaScript (TRACE-02, ADR-50 addendum 4)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.ids import make_id
from codeithax.errors import node, sourcemap
from codeithax.services import errors
from codeithax.services.core import Services

_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _vlq(n: int) -> str:
    v, out = (-n << 1) | 1 if n < 0 else n << 1, ""
    while True:
        digit, v = v & 31, v >> 5
        out += _B64[digit | (32 if v else 0)]
        if not v:
            return out


def _mappings(lines: list[list[tuple[int, int, int, int]]]) -> str:
    """Encode (generated column, source, original line, original column) per generated line, 0-based."""
    src = oline = ocol = 0
    groups = []
    for segs in lines:
        col, parts = 0, []
        for c, s, ol, oc in segs:
            parts.append("".join(_vlq(x) for x in (c - col, s - src, ol - oline, oc - ocol)))
            col, src, oline, ocol = c, s, ol, oc
        groups.append(",".join(parts))
    return ";".join(groups)


def _map(sources: list[str], lines: list[list[tuple[int, int, int, int]]], **extra: object) -> str:
    return json.dumps({"version": 3, "sources": sources, "names": [], "mappings": _mappings(lines), **extra})


def test_maps_decode_relative_fields_and_find_the_segment_at_a_column() -> None:
    lines: list[list[tuple[int, int, int, int]]] = [[], [(0, 0, 9, 4), (12, 1, 2, 0)], [(3, 0, 1, 0)]]
    m = sourcemap.read(_map(["a.ts", "b.ts"], lines, sourceRoot="src"))
    assert m.sources == ["src/a.ts", "src/b.ts"]
    assert m.find(2, 1) == ("src/a.ts", 10, 5)
    assert m.find(2, 12) == ("src/a.ts", 10, 5) and m.find(2, 13) == ("src/b.ts", 3, 1)
    assert m.find(3, 0) == ("src/a.ts", 2, 1)  # a negative original line delta, no column: first segment
    assert m.find(3, 2) is None  # before the line's first segment
    assert m.find(1, 1) is None and m.find(9, 1) is None
    for bad in (
        '{"version": 2}',
        '{"version": 3, "sections": []}',
        "nope",
        '{"version": 3, "sources": [], "mappings": "!"}',
    ):
        with pytest.raises(sourcemap.MapError):
            sourcemap.read(bad)
    assert sourcemap.url_of("x\n//# sourceMappingURL=a.map\n//# sourceMappingURL=b.js.map\n") == "b.js.map"
    data = base64.b64encode(b'{"version":3}').decode()
    assert sourcemap.inline(f"data:application/json;charset=utf-8;base64,{data}") == '{"version":3}'
    assert sourcemap.inline("calc.js.map") is None


CALC_TS = """\
export function price(n: number): number {
  return n / rate();
}

export function total(items: number[]): number {
  return price(items[0]);
}
"""

CALC_JS = """\
"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
function price(n) { return n / rate(); }
function total(items) { return price(items[0]); }
"""
# dist/calc.js lines 3 and 4 come from src/calc.ts lines 1-2 and 5-6 (0-based below).
LINES = [[], [], [(0, 0, 0, 0), (20, 0, 1, 2)], [(0, 0, 4, 0), (22, 0, 5, 2)]]


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _stack(root: Path, js: str) -> str:
    return (
        "TypeError: rate is not a function\n"
        f"    at price ({root / 'dist' / js}:3:25)\n"
        f"    at total ({root / 'dist' / js}:4:30)\n"
        f"    at Object.<anonymous> ({root / 'main.js'}:1:1)\n"
    )


def test_frames_in_compiled_javascript_map_to_their_sources(tmp_path: Path, services: Services) -> None:
    root = (tmp_path / "proj").resolve()
    (root / "src").mkdir(parents=True)
    (root / "dist").mkdir()
    (root / "src" / "calc.ts").write_text(CALC_TS)
    (root / "main.js").write_text("require('./dist/calc');\n")
    smap = _map(["../src/calc.ts"], LINES)
    (root / "dist" / "calc.js").write_text(CALC_JS + "//# sourceMappingURL=calc.js.map\n")
    (root / "dist" / "calc.js.map").write_text(smap)
    inline = base64.b64encode(smap.encode()).decode()
    (root / "dist" / "inline.js").write_text(CALC_JS + f"//# sourceMappingURL=data:application/json;base64,{inline}\n")
    (tmp_path / "outside.map").write_text(smap)
    (root / "dist" / "escape.js").write_text(CALC_JS + "//# sourceMappingURL=../../outside.map\n")
    (root / "dist" / "packed.js").write_text(CALC_JS + "//# sourceMappingURL=packed.js.map\n")
    (root / "dist" / "packed.js.map").write_text(_map(["webpack://app/./src/calc.ts"], LINES))
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    price, total = make_id("ts", "src/calc.ts", "price"), make_id("ts", "src/calc.ts", "total")
    assert node.parse(_stack(root, "calc.js")) is not None

    for js, error in (("calc.js", "TypeError"), ("inline.js", "RangeError")):
        err = services.trace_error(wid, _stack(root, js).replace("TypeError", error))
        got = [(f["path"], f["line"], f["symbol_id"]) for f in err["frames"]]
        assert got[1:] == [("src/calc.ts", 6, total), ("src/calc.ts", 2, price)], js
    # A map outside the workspace is never read, and a source with a URL scheme stays compiled.
    for js, error in (("escape.js", "EvalError"), ("packed.js", "URIError")):
        err = services.trace_error(wid, _stack(root, js).replace("TypeError", error))
        assert [(f["file"], f["line"]) for f in err["frames"][1:]] == [
            (str(root / "dist" / js), 4), (str(root / "dist" / js), 3)
        ], js  # fmt: skip


def test_long_inline_maps_links_out_of_the_workspace_and_one_read_per_run(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = (tmp_path / "proj").resolve()
    (root / "src").mkdir(parents=True)
    (root / "dist").mkdir()
    (root / "src" / "calc.ts").write_text(CALC_TS)
    (root / "main.js").write_text("require('./dist/calc');\n")
    # an inline map whose comment starts more than 200 KB before the end (sourcesContent makes it long)
    big = _map(["../src/calc.ts"], LINES, sourcesContent=["x" * 300_000])
    payload = base64.b64encode(big.encode()).decode()
    (root / "dist" / "big.js").write_text(CALC_JS + f"//# sourceMappingURL=data:application/json;base64,{payload}\n")
    # a map, and a compiled file, that are links inside the workspace to files outside it
    (tmp_path / "out.map").write_text(_map(["../src/calc.ts"], LINES))
    (tmp_path / "out.js").write_text(CALC_JS + "//# sourceMappingURL=out.js.map\n")
    (tmp_path / "out.js.map").write_text(_map(["../src/calc.ts"], LINES))
    (root / "dist" / "linked.js").write_text(CALC_JS + "//# sourceMappingURL=linked.js.map\n")
    try:
        (root / "dist" / "linked.js.map").symlink_to(tmp_path / "out.map")
        (root / "dist" / "out.js").symlink_to(tmp_path / "out.js")
    except OSError:
        pytest.skip("symbolic links are not available here")
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    price = make_id("ts", "src/calc.ts", "price")

    err = services.trace_error(wid, _stack(root, "big.js"))
    assert [(f["path"], f["line"]) for f in err["frames"][1:]] == [("src/calc.ts", 6), ("src/calc.ts", 2)]
    assert err["frames"][2]["symbol_id"] == price
    for js, error in (("linked.js", "EvalError"), ("out.js", "URIError")):
        got = services.trace_error(wid, _stack(root, js).replace("TypeError", error))
        assert [f["line"] for f in got["frames"][1:]] == [4, 3], js  # left compiled: nothing outside is read

    # the failures of one test run read each map once
    reads: list[Path] = []
    real = errors._map_of
    monkeypatch.setattr(errors, "_map_of", lambda r, js: reads.append(js) or real(r, js))
    stack = _stack(root, "big.js").split("\n", 1)[1]
    stored = errors.capture_failures(ws, "run1", [("t1", "TypeError: a", stack), ("t2", "RangeError: b", stack)])
    assert len(stored) == 2 and sorted(reads) == [root / "dist" / "big.js", root / "main.js"]
