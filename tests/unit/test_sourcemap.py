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
        '{"version": 3, "sections": {}}',
        "nope",
        '{"version": 3, "sources": [], "mappings": "!"}',
    ):
        with pytest.raises(sourcemap.MapError):
            sourcemap.read(bad)
    assert sourcemap.url_of("x\n//# sourceMappingURL=a.map\n//# sourceMappingURL=b.js.map\n") == "b.js.map"
    data = base64.b64encode(b'{"version":3}').decode()
    assert sourcemap.inline(f"data:application/json;charset=utf-8;base64,{data}") == '{"version":3}'
    assert sourcemap.inline("calc.js.map") is None


def test_index_maps_place_each_section_at_its_offset() -> None:
    first = json.loads(_map(["a.ts"], [[(0, 0, 0, 0)], [(0, 0, 1, 0)]], sourceRoot="src"))
    second = json.loads(_map(["b.ts"], [[(0, 0, 0, 0)], [(0, 0, 2, 0)]]))
    index = {
        "version": 3,
        "sections": [
            {"offset": {"line": 0, "column": 0}, "map": first},
            {"offset": {"line": 1, "column": 10}, "map": second},  # starts on the first section's last line
        ],
    }
    m = sourcemap.read(json.dumps(index))
    assert m.sources == ["src/a.ts", "b.ts"]
    assert m.starts == [(0, 0), (1, 10)]  # #215 review: the offsets to bisect are built once, at read
    assert m.find(1, 1) == ("src/a.ts", 1, 1)
    assert m.find(2, 5) == ("src/a.ts", 2, 1)  # before the second section's column
    assert m.find(2, 11) == ("b.ts", 1, 1)  # its first line is shifted by the offset's column
    assert m.find(3, 1) == ("b.ts", 3, 1)  # its later lines are not
    assert sourcemap.read('{"version": 3, "sections": []}').find(1, 1) is None
    # #215 review: a position in a section, before that section's first segment on the shared line, is
    # not mapped through the previous section's segments
    late = json.loads(_map(["c.ts"], [[(10, 0, 4, 0)]]))
    two = {
        "version": 3,
        "sections": [
            {"offset": {"line": 0, "column": 0}, "map": first},
            {"offset": {"line": 0, "column": 20}, "map": late},
        ],
    }
    m2 = sourcemap.read(json.dumps(two))
    assert m2.find(1, 5) == ("src/a.ts", 1, 1)
    assert m2.find(1, 25) is None  # column 24 is 4 into c.ts's section, before its segment at 10
    assert m2.find(1, 31) == ("c.ts", 5, 1)
    assert m2.find(2, 1) is None  # after the last section's offset, its map has no second line
    # #215 review: a huge offset costs nothing (memory follows the text, not the offsets)
    far = {"version": 3, "sections": [{"offset": {"line": 10**12, "column": 0}, "map": first}]}
    m3 = sourcemap.read(json.dumps(far))
    assert m3.find(10**12 + 1, 1) == ("src/a.ts", 1, 1) and m3.find(1, 1) is None
    url = {"offset": {"line": 0, "column": 0}, "url": "a.js.map"}
    nested = {"offset": {"line": 0, "column": 0}, "map": index}
    backwards = [index["sections"][1], index["sections"][0]]
    for bad in ([url], [nested], backwards, [{"offset": {"line": -1, "column": 0}, "map": first}]):
        with pytest.raises(sourcemap.MapError):
            sourcemap.read(json.dumps({"version": 3, "sections": bad}))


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

    def index_map(source: str) -> str:  # #215 review: one section, its sources placed like a plain map's
        section = {"offset": {"line": 0, "column": 0}, "map": json.loads(_map([source], LINES))}
        return json.dumps({"version": 3, "sections": [section]})

    (root / "dist" / "sections.js").write_text(CALC_JS + "//# sourceMappingURL=sections.js.map\n")
    (root / "dist" / "sections.js.map").write_text(index_map("../src/calc.ts"))
    (root / "dist" / "packedsec.js").write_text(CALC_JS + "//# sourceMappingURL=packedsec.js.map\n")
    (root / "dist" / "packedsec.js.map").write_text(index_map("webpack://app/./src/calc.ts"))
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    price, total = make_id("ts", "src/calc.ts", "price"), make_id("ts", "src/calc.ts", "total")
    assert node.parse(_stack(root, "calc.js")) is not None

    for js, error in (("calc.js", "TypeError"), ("inline.js", "RangeError"), ("sections.js", "SyntaxError")):
        err = services.trace_error(wid, _stack(root, js).replace("TypeError", error))
        got = [(f["path"], f["line"], f["symbol_id"]) for f in err["frames"]]
        assert got[1:] == [("src/calc.ts", 6, total), ("src/calc.ts", 2, price)], js
    # A map outside the workspace is never read, and a source with a URL scheme stays compiled.
    for js, error in (("escape.js", "EvalError"), ("packed.js", "URIError"), ("packedsec.js", "Error")):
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


def test_a_long_last_line_is_searched_alone_and_the_cap_counts_decoded_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    (root / "a.js.map").write_text(_map(["a.ts"], LINES))
    # an earlier line names a map, the long last line names none: no map (#204 minor)
    (root / "a.js").write_text(CALC_JS + "//# sourceMappingURL=a.js.map\n" + "// " + "x" * 250_000 + "\n")
    assert sourcemap.url_of((root / "a.js").read_text(), whole=True) is None
    assert errors._map_of(root, root / "a.js") is None
    # an inline map whose Base64 is longer than MAX_MAP and the tail, though the map itself is within MAX_MAP
    big = _map(["a.ts"], LINES, sourcesContent=["x" * 30_000])
    payload = base64.b64encode(big.encode()).decode()
    (root / "b.js").write_text(CALC_JS + f"//# sourceMappingURL=data:application/json;base64,{payload}\n")
    monkeypatch.setattr(errors, "_TAIL", 1_000)
    monkeypatch.setattr(sourcemap, "MAX_MAP", len(big))
    assert len(payload) > sourcemap.MAX_MAP + errors._TAIL
    found = errors._map_of(root, root / "b.js")
    assert found is not None and found.find(3, 25) == (str(root / "a.ts"), 2, 3)
    monkeypatch.setattr(sourcemap, "MAX_MAP", len(big) - 1)  # the decoded map is over: refused
    assert errors._map_of(root, root / "b.js") is None


def test_maps_are_read_outside_the_index_lock_and_only_for_frames_kept(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    root = (tmp_path / "proj").resolve()
    (root / "dist").mkdir(parents=True)
    for n in range(6):
        (root / "dist" / f"f{n}.js").write_text(CALC_JS)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    reads: list[tuple[str, bool]] = []

    def lock_free() -> bool:  # whether another thread could take the index lock now
        got: list[bool] = []
        t = threading.Thread(target=lambda: got.append(ws.index_lock.acquire(blocking=False)))
        t.start()
        t.join()
        if got[0]:
            ws.index_lock.release()
        return got[0]

    monkeypatch.setattr(errors, "_map_of", lambda r, js: reads.append((js.name, lock_free())) and None)
    monkeypatch.setattr(errors, "MAX_FRAMES", 4)
    stack = "".join(f"    at f{n} ({root / 'dist' / f'f{n}.js'}:3:25)\n" for n in range(6))
    errors.capture_failures(ws, "run1", [("t1", "TypeError: a", stack)])
    assert sorted(reads) == [("f0.js", True), ("f1.js", True), ("f4.js", True), ("f5.js", True)]
    reads.clear()
    services.trace_error(wid, "TypeError: b\n" + stack)
    assert sorted(reads) == [("f0.js", True), ("f1.js", True), ("f4.js", True), ("f5.js", True)]
