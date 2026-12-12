"""SCIP tier (ADR-70): reading index.scip, placing call and read sites on its occurrences, and
upgrading or disputing edges with its answers."""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.index.upgrade import upgrade_calls, upgrade_with_scip
from codeithax.precise import scip_index
from codeithax.precise.scip_index import Definitions, ScipError, Site, read_index, resolve
from codeithax.precise.scip_run import ScipRun, command, glob_literal
from codeithax.store.repo import Store

# -- a protobuf writer for test indexes (wire format: varint keys, length-delimited messages) --------


def _varint(n: int) -> bytes:
    n &= 0xFFFFFFFFFFFFFFFF
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _f(number: int, value: int | bytes | str) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    raw = value.encode() if isinstance(value, str) else value
    return _varint(number << 3 | 2) + _varint(len(raw)) + raw


def occ(line: int, start: int, end: int, symbol: str, roles: int = 8, typed: bool = True) -> bytes:
    """An Occurrence message: a SingleLineRange (8), or the legacy packed range (1)."""
    rng = (
        _f(8, _f(1, line) + _f(2, start) + _f(3, end))
        if typed
        else _f(1, b"".join(_varint(x) for x in (line, start, end)))
    )
    return rng + _f(2, symbol) + _f(3, roles)


def doc(path: str, *occs: bytes, encoding: int | None = None) -> bytes:
    """An Index.documents entry (2) holding a Document: path (1), occurrences (2), encoding (6)."""
    body = _f(1, path) + b"".join(_f(2, o) for o in occs)
    if encoding is not None:
        body += _f(6, encoding)
    return _f(2, body)


def index(*docs: bytes) -> bytes:
    metadata = _f(1, _f(2, _f(1, "scip-test")) + _f(3, "file:///p"))
    unknown = _varint(9 << 3 | 1) + b"\x00" * 8 + _varint(10 << 3 | 5) + b"\x00" * 4  # fixed64, fixed32
    return metadata + unknown + b"".join(docs)


PKG = "scip-python python codeithax-workspace 0 "
MAKE, ENGINE, START = PKG + "`a`/make().", PKG + "`a`/Engine#", PKG + "`a`/Engine#start()."
STR_START = "scip-python python python-stdlib 3.11 builtins/str#start()."

ENGINE_SRC = "class Engine:\n    def start(self):\n        pass\n\n\ndef make():\n    return Engine()\n"
USER = "from a import make\n\n\ndef go():\n    e = make()\n    e.start()\n"
GO = "py:b.py:go"


def _a_doc() -> bytes:
    return doc(
        "a.py",
        occ(0, 6, 12, ENGINE, roles=1),
        occ(1, 8, 13, START, roles=1),
        occ(5, 4, 8, MAKE, roles=1),
        occ(6, 11, 17, ENGINE),
    )


def _b_doc(start_symbol: str) -> bytes:
    return doc("b.py", occ(0, 14, 18, MAKE, roles=2 | 8), occ(4, 8, 12, MAKE), occ(5, 6, 11, start_symbol))


# -- the reader ----------------------------------------------------------------------------------------


def test_the_reader_takes_typed_and_legacy_ranges_and_skips_unknown_fields() -> None:
    data = index(
        doc("src/x.py", occ(3, 4, 9, MAKE, roles=1), occ(7, 2, 5, "local 0", typed=False), encoding=1),
        doc("src\\y.py", occ(0, 0, 1, ENGINE)),
        doc("src/x.py", occ(9, 0, 3, START)),  # one document split over two entries is joined
        doc("", occ(1, 1, 2, START)),  # no path: left out
    )
    docs = read_index(data)
    assert [(d.path, d.encoding, len(d.occurrences)) for d in docs] == [("src/x.py", 1, 3), ("src/y.py", 0, 1)]
    first, legacy, joined = docs[0].occurrences
    assert (first.line, first.start, first.end_line, first.end, first.symbol, first.definition) == (
        3,
        4,
        3,
        9,
        MAKE,
        True,
    )
    assert (legacy.line, legacy.start, legacy.end, legacy.symbol, legacy.definition) == (7, 2, 5, "local 0", False)
    assert joined.symbol == START
    multi = _f(2, _f(1, "m.py") + _f(2, _f(9, _f(1, 2) + _f(2, 3) + _f(3, 4) + _f(4, 1)) + _f(2, "s.") + _f(3, 1)))
    (m,) = read_index(multi)
    assert (m.occurrences[0].line, m.occurrences[0].end_line) == (2, 4)
    with pytest.raises(ScipError):
        read_index(_f(2, b"\x0a\x05ab"))  # a path longer than its message
    with pytest.raises(ScipError):
        read_index(b"\x08\xff")  # a varint cut short


def test_characters_are_counted_in_the_documents_encoding() -> None:
    line = "s = 'é😀'; f()".encode()
    f_utf16 = len("s = 'é😀'; ".encode("utf-16-le")) // 2
    assert scip_index.column(line, f_utf16, 2) == line.index(b"f()")
    assert scip_index.column(line, f_utf16, 0) == line.index(b"f()")  # unspecified: UTF-16, as LSP
    assert scip_index.column(line, len("s = 'é😀'; "), 3) == line.index(b"f()")
    assert scip_index.column(line, line.index(b"f()"), 1) == line.index(b"f()")
    assert scip_index.column(line, 999, 2) == len(line)


# -- placing sites ---------------------------------------------------------------------------------------


def _defs(docs: list[scip_index.Document], files: dict[str, str]) -> Definitions:
    return Definitions(docs, lambda p: files[p].encode() if p in files else None)


def test_sites_are_placed_on_the_first_occurrence_of_their_name() -> None:
    files = {"a.py": ENGINE_SRC, "c.py": "x = obj.\\\n    start()\nmake(); make()\nlen(x)\nv = local\nz.start()\n"}
    docs = read_index(
        index(
            _a_doc(),
            doc(
                "c.py",
                occ(1, 4, 9, START),  # the name on the next line: placed by looking ahead
                occ(2, 0, 4, MAKE),
                occ(2, 8, 12, MAKE),
                occ(3, 0, 3, "scip-python python python-stdlib 3.11 builtins/len()."),
                occ(4, 4, 9, "local 2"),
                occ(5, 2, 7, "scip-python python other 1.0 `o`/Z#start()."),  # from another package
            ),
        )
    )
    c = docs[1]
    sites = [
        Site(1, 1, 4, "start"),
        Site(2, 3, 0, "make"),
        Site(3, 3, 8, "make"),
        Site(4, 4, 0, "len"),
        Site(5, 5, 4, "local", read=True),
        Site(6, 6, 0, "start"),
        Site(7, 1, 0, "nothere"),
    ]
    answers, checked = resolve(c, files["c.py"].encode(), sites, _defs(docs, files))
    assert sorted((a.ref_id, a.path, a.line, a.name) for a in answers) == [
        (1, "a.py", 2, "start"),
        (2, "a.py", 6, "make"),
        (3, "a.py", 6, "make"),
    ]
    # len and z.start are from outside the project, local a local: looked at, nowhere in it
    assert checked == {1, 2, 3, 4, 5, 6}
    # a same-name occurrence on a later line that does not continue the site's expression is not it
    later = {"a.py": ENGINE_SRC, "d.py": "obj = make\nmake()\n"}
    d = read_index(index(_a_doc(), doc("d.py", occ(1, 0, 4, MAKE))))[1]
    assert resolve(d, later["d.py"].encode(), [Site(10, 1, 6, "make")], _defs(docs, later)) == ([], set())
    # a chain that resumes after a closing bracket, arguments in between
    chain = {"a.py": ENGINE_SRC, "f.py": "q(\n    x,\n).make()\n"}
    f = read_index(index(_a_doc(), doc("f.py", occ(2, 2, 6, MAKE))))[1]
    assert resolve(f, chain["f.py"].encode(), [Site(12, 1, 0, "make")], _defs(docs, chain))[0] == [
        scip_index.Answer(12, "a.py", 6, "make")
    ]
    # a symbol of the project's own package that the index does not define (a file the indexer left
    # out) was not looked at: the site stays unanswered and unchecked
    own = {"a.py": ENGINE_SRC, "e.py": "z.start()\n"}
    e = read_index(index(_a_doc(), doc("e.py", occ(0, 2, 7, START + "x"))))[1]
    assert resolve(e, own["e.py"].encode(), [Site(11, 1, 0, "start")], _defs(docs, own)) == ([], set())
    # two sites on one occurrence cannot be told apart: neither counts
    both = [Site(8, 3, 0, "make"), Site(9, 3, 0, "make")]
    assert resolve(c, files["c.py"].encode(), both, _defs(docs, files)) == ([], set())


def test_a_call_names_a_function_or_type_and_a_read_also_a_term() -> None:
    files = {"a.py": "LIMIT = 3\n", "u.py": "LIMIT()\nn = LIMIT\n"}
    term = PKG + "`a`/LIMIT."
    docs = read_index(
        index(doc("a.py", occ(0, 0, 5, term, roles=1)), doc("u.py", occ(0, 0, 5, term), occ(1, 4, 9, term)))
    )
    answers, checked = resolve(
        docs[1], files["u.py"].encode(), [Site(1, 1, 0, "LIMIT"), Site(2, 2, 4, "LIMIT", read=True)], _defs(docs, files)
    )
    assert [(a.ref_id, a.name) for a in answers] == [(2, "LIMIT")] and checked == {2}
    # a project symbol whose file cannot be read now is no answer, and not looked at either
    gone = _defs(docs, {"u.py": files["u.py"]})
    assert resolve(docs[1], files["u.py"].encode(), [Site(2, 2, 4, "LIMIT", read=True)], gone) == ([], set())


# -- the upgrade -----------------------------------------------------------------------------------------


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        st = (root / rel).stat()
        os.utime(root / rel, ns=(st.st_atime_ns, st.st_mtime_ns - 10_000_000_000))
    return root


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "data")
    yield st
    st.close()


def _edges(store: Store) -> set[tuple[str, str, str, str, str]]:
    rows = store._read("SELECT src, dst, confidence, resolver, state FROM idx.v_edges WHERE kind='calls'")
    return {(r[0], r[1], r[2], r[3], r[4]) for r in rows if r[0] == GO}


def test_scip_answers_upgrade_and_dispute_edges(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE_SRC, "b.py": USER, "web/x.ts": "export const x = 1\n"})
    index_workspace(root, store)
    assert (GO, "py:a.py:Engine.start", "low", "treesitter", "active") in _edges(store)
    asked: list[str] = []

    def run(lang: str) -> ScipRun:
        asked.append(lang)
        if lang == "ts":
            return ScipRun(lang, None, "scip-typescript was not found", missing=True)
        return ScipRun(lang, index(_a_doc(), _b_doc(START)))

    rep = upgrade_with_scip(root, store, threading.Lock(), run)
    assert asked == ["py", "ts"] and rep.langs == ["py"] and rep.missing == ["ts"]
    assert (rep.files, rep.confirmed, rep.disputed) == (2, 3, 0)  # go -> make, go -> Engine.start, make -> Engine
    assert _edges(store) == {
        (GO, "py:a.py:make", "high", "scip", "active"),
        (GO, "py:a.py:Engine.start", "high", "scip", "active"),
    }
    # Jedi answers later for the same sites: a lower tier never replaces the SCIP evidence
    jedi = upgrade_calls(root, store, threading.Lock())
    assert jedi.confirmed >= 2 and {e[3] for e in _edges(store)} == {"scip"}


def test_a_call_scip_places_outside_the_project_disputes_a_guess(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE_SRC, "b.py": USER})
    index_workspace(root, store)
    rep = upgrade_with_scip(
        root, store, threading.Lock(), lambda lang: ScipRun(lang, index(_a_doc(), _b_doc(STR_START)))
    )
    assert (rep.confirmed, rep.disputed) == (2, 1)
    assert (GO, "py:a.py:Engine.start", "low", "treesitter", "disputed") in _edges(store)


def test_files_changed_since_and_unreadable_indexes_are_left_alone(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE_SRC, "b.py": USER})
    index_workspace(root, store)

    def run(lang: str) -> ScipRun:
        (root / "b.py").write_text(USER + "# edited while the indexer ran\n")
        return ScipRun(lang, index(_a_doc(), _b_doc(START)))

    rep = upgrade_with_scip(root, store, threading.Lock(), run)
    assert rep.skipped == 1 and rep.files == 1  # a.py only
    assert (GO, "py:a.py:Engine.start", "low", "treesitter", "active") in _edges(store)
    bad = upgrade_with_scip(root, store, threading.Lock(), lambda lang: ScipRun(lang, b"\x12\x09ab"))
    assert bad.langs == [] and "could not be read" in bad.errors["py"]
    stopped = upgrade_with_scip(root, store, threading.Lock(), lambda lang: ScipRun(lang, None, stopped=True))
    assert stopped.cancelled and stopped.files == 0
    failed = upgrade_with_scip(root, store, threading.Lock(), lambda lang: ScipRun(lang, None, "exit 1: boom"))
    assert failed.errors == {"py": "exit 1: boom"} and failed.missing == []
    elsewhere = doc("src/a.py", occ(0, 6, 12, ENGINE, roles=1))  # paths relative to another folder
    lost = upgrade_with_scip(root, store, threading.Lock(), lambda lang: ScipRun(lang, index(elsewhere)))
    assert lost.langs == [] and lost.files == 0 and "match no indexed file" in lost.errors["py"]


def test_the_indexer_commands(tmp_path: Path) -> None:
    ws, run = tmp_path / "ws", tmp_path / "run"
    ws.mkdir()
    run.mkdir()
    out = run / "o.scip"
    py = command(ws, "py", "scip-python", out)
    assert py[:2] == ["scip-python", "index"] and py[-2:] == ["--output", str(out)] and "--project-name" in py
    env = Path(py[py.index("--environment") + 1])
    assert env.read_text() == "[]"  # no pip asked for the installed packages
    ts = command(ws, "ts", "scip-typescript", out)  # no root tsconfig: our own, beside the output
    assert ts[-1] == str(out.parent) and "--infer-tsconfig" not in ts
    config = json.loads((out.parent / "tsconfig.json").read_text())
    assert config["compilerOptions"]["allowJs"] and config["include"] == [f"{ws.resolve().as_posix()}/**/*"]
    assert not (ws / "tsconfig.json").exists()  # nothing written into the workspace
    (ws / "tsconfig.json").write_text("{}")
    assert command(ws, "ts", "scip-typescript", out)[-1] == "--no-progress-bar"  # the project's own
    assert glob_literal("/a*b/c?[d]{e}") == "/a[*]b/c[?][[]d][{]e}"


# -- the job ---------------------------------------------------------------------------------------------


def test_the_scip_job_needs_trust_and_names_a_missing_indexer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.core.errors import CodeIthaxError
    from codeithax.core.trust import set_trusted
    from codeithax.services.core import Services

    root = _write(tmp_path / "p", {"a.py": ENGINE_SRC, "b.py": USER})
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))  # no indexer anywhere
    s = Services(workers=1)
    try:
        wid = s.open_workspace(root)["id"]
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=30)
        with pytest.raises(CodeIthaxError) as e:
            s.start_scip(wid)
        assert e.value.code == "untrusted_workspace"
        set_trusted(root, True)
        with pytest.raises(CodeIthaxError) as bad:
            s.start_scip(wid, ["rust"])
        assert bad.value.code == "bad_request"
        job = s.start_scip(wid)["job_id"]
        s.jobs.wait(job, timeout=30)
        got = s.job_status(wid, job)
        assert got["state"] == "failed" and "scip-python was not found" in got["result"]["error"], got
        assert got["result"]["cause"] == "environment"
    finally:
        s.close()


@pytest.mark.skipif(
    not os.environ.get("CODEITHAX_E2E_SCIP_BIN"), reason="set CODEITHAX_E2E_SCIP_BIN to a folder with scip-python"
)
def test_scip_python_end_to_end(tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the real scip-python (npm @sourcegraph/scip-python): go -> Engine.start, guessed by name,
    is confirmed by SCIP."""
    from codeithax.precise.scip_run import run_indexer

    root = _write(
        tmp_path / "p",
        {
            "a.py": ENGINE_SRC,
            "b.py": USER.replace("e = make()", "e: Engine = make()").replace(
                "from a import make", "from a import Engine, make"
            ),
        },
    )
    bin_dir = os.environ["CODEITHAX_E2E_SCIP_BIN"]
    node = shutil.which("node")
    monkeypatch.setenv("PATH", os.pathsep.join([bin_dir, str(Path(node).parent) if node else ""]))
    index_workspace(root, store)
    rep = upgrade_with_scip(root, store, threading.Lock(), lambda lang: run_indexer(root, lang), langs=["py"])
    assert rep.langs == ["py"], rep.errors
    assert (GO, "py:a.py:Engine.start", "high", "scip", "active") in _edges(store)


@pytest.mark.skipif(
    not os.environ.get("CODEITHAX_E2E_SCIP_BIN"), reason="set CODEITHAX_E2E_SCIP_BIN to a folder with scip-typescript"
)
def test_scip_typescript_end_to_end(tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the real scip-typescript (npm @sourcegraph/scip-typescript), in a folder with no tsconfig:
    a method called on a later line is confirmed, JavaScript is read too, and nothing is written into
    the workspace."""
    from codeithax.precise.scip_run import run_indexer

    a = "export class Engine {\n  start(): void {}\n}\n\nexport function make(): Engine {\n  return new Engine();\n}\n"
    b = "import { make } from './a';\n\nexport function go(): void {\n  const e = make();\n  e\n    .start();\n}\n"
    c = "import { make } from './a';\nexport function run() { make().start(); }\n"
    root = _write(tmp_path / "p", {"a.ts": a, "b.ts": b, "c.mjs": c})
    node = shutil.which("node")
    monkeypatch.setenv(
        "PATH", os.pathsep.join([os.environ["CODEITHAX_E2E_SCIP_BIN"], str(Path(node).parent) if node else ""])
    )
    index_workspace(root, store)
    rep = upgrade_with_scip(root, store, threading.Lock(), lambda lang: run_indexer(root, lang), langs=["ts"])
    assert rep.langs == ["ts"] and rep.files == 3, rep
    rows = {tuple(r) for r in store._read("SELECT src, dst, resolver FROM idx.v_edges WHERE kind='calls'")}
    assert {("ts:b.ts:go", "ts:a.ts:Engine.start", "scip"), ("js:c.mjs:run", "ts:a.ts:make", "scip")} <= rows
    assert sorted(p.name for p in root.iterdir()) == ["a.ts", "b.ts", "c.mjs"]
