"""On-demand language-server lookups (ADR-72): the stdio client, placing a symbol's call and read sites,
and upgrading or disputing its edges with the server's answers. A small fake server stands in for
pyright, typescript-language-server and clangd; it answers ``textDocument/definition`` from a table."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.index.indexer import index_workspace
from codeithax.index.upgrade import upgrade_with_lsp, upgrade_with_pyright
from codeithax.precise import lsp
from codeithax.store.repo import Store

FAKE = r"""
import json, sys, threading
table = json.load(open(sys.argv[1]))
log = open(sys.argv[2], "a")
out = sys.stdout.buffer

loaded = set()  # files the fake project has loaded
write = threading.Lock()

def send(msg):
    body = json.dumps(msg).encode()
    with write:
        out.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        out.flush()

while True:
    length = 0
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        if line in (b"\r\n", b"\n"):
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    msg = json.loads(sys.stdin.buffer.read(length))
    method = msg.get("method")
    log.write((method or "reply:" + json.dumps(msg.get("result"), separators=(",", ":"))) + "\n")
    log.flush()
    if method == "textDocument/didOpen":  # the project loads a little later, as real servers do
        def load(u=msg["params"]["textDocument"]["uri"]):
            loaded.add(u)
            params = {"uri": u, "diagnostics": []}
            send({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": params})
        threading.Timer(0.3, load).start()
    elif method == "initialize":
        send({"jsonrpc": "2.0", "id": "s1", "method": "workspace/configuration", "params": {"items": [{}, {}]}})
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {}}})
    elif method == "textDocument/definition":
        p = msg["params"]
        key = f'{p["textDocument"]["uri"].rsplit("/", 1)[-1]}:{p["position"]["line"]}:{p["position"]["character"]}'
        got = table.get(key) if p["textDocument"]["uri"] in loaded else None  # before loading: no answer
        if got == "error":
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": "boom"}})
        else:
            send({"jsonrpc": "2.0", "id": msg["id"], "result": got})
    elif method == "shutdown":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
    elif method == "exit":
        sys.exit(0)
"""

A = "def helper():\n    return 1\n\n\ndef gone():\n    return 2\n\nLIMIT = 3\n"
# helper() and gone() bind to a.py by name only (no import): low-confidence guesses
B = "def run():\n    x = helper()\n    gone()\n    return x\n\n\ndef other():\n    helper()\n"
GO = "py:b.py:run"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "data")
    yield st
    st.close()


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text(A)
    (root / "b.py").write_text(B)
    return root


def _server(tmp_path: Path, table: dict[str, object]) -> tuple[list[str], Path]:
    script, data, log = tmp_path / "fake_lsp.py", tmp_path / "table.json", tmp_path / "lsp.log"
    script.write_text(FAKE)
    data.write_text(json.dumps(table))
    return [sys.executable, str(script), str(data), str(log)], log


def _loc(root: Path, path: str, line: int, char: int) -> dict[str, object]:
    pos = {"line": line, "character": char}
    return {"uri": lsp.uri(root / path), "range": {"start": pos, "end": pos}}


def _edges(store: Store) -> dict[tuple[str, str], tuple[str, str, str]]:
    rows = store._read("SELECT src, dst, confidence, resolver, state FROM idx.v_edges WHERE kind='calls'")
    return {(r[0], r[1]): (r[2], r[3], r[4]) for r in rows}


def test_answers_upgrade_a_symbols_calls_and_dispute_what_goes_outside(tmp_path: Path, store: Store) -> None:
    root = _root(tmp_path)
    index_workspace(root, store)
    assert _edges(store)[(GO, "py:a.py:helper")] == ("low", "treesitter", "active")
    table = {
        "b.py:1:8": _loc(root, "a.py", 0, 4),  # helper() -> def helper
        "b.py:2:4": {"uri": "file:///usr/lib/python3/elsewhere.py", "range": {"start": {"line": 0, "character": 0}}},
        "b.py:7:4": _loc(root, "a.py", 0, 4),  # other's call: not asked, it is another symbol
    }
    argv, log = _server(tmp_path, table)
    client = lsp.LspClient(argv, root)
    try:
        symbol = store.get_symbol(GO)
        assert symbol is not None
        rep = upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
    finally:
        client.close()
    assert (rep.sites, rep.looked, rep.confirmed, rep.disputed) == (2, 2, 1, 1)
    edges = _edges(store)
    assert edges[(GO, "py:a.py:helper")] == ("high", "lsp", "active")
    assert edges[(GO, "py:a.py:gone")] == ("low", "treesitter", "disputed")  # the server put it outside
    assert edges[("py:b.py:other", "py:a.py:helper")] == ("low", "treesitter", "active")  # not looked at
    methods = log.read_text().split()
    assert methods[:4] == ["initialize", "reply:[null,null]", "initialized", "textDocument/didOpen"]
    assert methods.count("textDocument/definition") == 2 and methods[-2:] == ["shutdown", "exit"]


def test_no_answer_or_a_file_changed_since_records_nothing(tmp_path: Path, store: Store) -> None:
    root = _root(tmp_path)
    index_workspace(root, store)
    argv, _ = _server(tmp_path, {
        "b.py:1:8": _loc(root, "a.py", 1, 4),  # lands on `return`: no symbol the index holds (an import, say)
        "b.py:2:4": _loc(root, "node_modules/x/index.py", 0, 0),  # a project file that is not indexed
    })  # fmt: skip
    client = lsp.LspClient(argv, root)
    try:
        symbol = store.get_symbol(GO)
        assert symbol is not None
        rep = upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
        assert (rep.looked, rep.confirmed, rep.disputed) == (0, 0, 0)
        assert _edges(store)[(GO, "py:a.py:gone")] == ("low", "treesitter", "active")
        assert _edges(store)[(GO, "py:a.py:helper")] == ("low", "treesitter", "active")
        (root / "b.py").write_text(B + "# edited\n")
        changed = upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
        assert changed.changed and changed.sites == 0
    finally:
        client.close()


def test_the_client_reports_errors_and_a_closed_server(tmp_path: Path) -> None:
    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {"b.py:0:0": "error"})
    client = lsp.LspClient(argv, root)
    client.open(root / "b.py", B)
    with pytest.raises(lsp.LspError, match="boom"):
        client.definition(root / "b.py", 0, 0)
    assert client.definition(root / "b.py", 5, 0) == []  # null: no answer
    client.close()
    assert not client.alive
    with pytest.raises(lsp.LspError):
        client.definition(root / "b.py", 0, 0)


def test_positions_and_uris() -> None:
    assert lsp.utf16("é𝄞x".encode(), len("é𝄞".encode())) == 3  # 1 unit + a surrogate pair
    here = Path(__file__).resolve()
    assert lsp.path_of(lsp.uri(here)) == here
    assert lsp.path_of("untitled:x") is None
    assert [lsp.lang_of(p) for p in ("a.py", "b.tsx", "c.HPP", "d.rs")] == ["py", "ts", "cpp", None]


def test_a_missing_server_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(lsp.LspMissing, match="basedpyright-langserver or pyright-langserver"):
        lsp.find_server(tmp_path, "py")
    bin_ = tmp_path / "node_modules" / ".bin"
    bin_.mkdir(parents=True)
    exe = bin_ / ("clangd.exe" if sys.platform == "win32" else "clangd")
    exe.write_text("")
    exe.chmod(0o755)
    assert Path(lsp.find_server(tmp_path, "cpp")[0]).parent == bin_  # the project's own first


def test_the_pool_keeps_one_server_and_closes_idle_dead_and_closed_ones(tmp_path: Path) -> None:
    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {})
    started: list[lsp.LspClient] = []

    def start(_argv: list[str], where: Path) -> lsp.LspClient:
        started.append(lsp.LspClient(argv, where))
        return started[-1]

    pool = lsp.LspPool(start)
    pool_find = lsp.find_server
    lsp.find_server = lambda _root, _lang: argv  # type: ignore[assignment]
    try:
        with pool.lease("w", root, "py") as first:
            pass
        with pool.lease("w", root, "py") as again:
            assert again is first  # kept for the next lookup
        first.close()  # died
        with pool.lease("w", root, "py") as fresh:
            assert fresh is not first and fresh.alive
        fresh.too_big = lambda: True  # type: ignore[method-assign]  # past the memory cap
        with pool.lease("w", root, "py") as bigger:
            assert bigger is not fresh and bigger.alive
        assert not fresh.alive
        pool.close_idle(time.monotonic() + 1)
        assert not bigger.alive
        with pool.lease("w", root, "py") as other:
            pass
        pool.close_workspace("w")
        assert not other.alive and len(started) == 4
    finally:
        lsp.find_server = pool_find  # type: ignore[assignment]
        pool.close_all()


def test_the_lsp_job_needs_trust_and_a_symbol_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.services.core import Services

    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {"b.py:1:8": _loc(root, "a.py", 0, 4)})
    s = Services(workers=1)
    try:
        wid = s.open_workspace(root)["id"]
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=30)
        with pytest.raises(CodeIthaxError) as e:
            s.start_lsp(wid, GO)
        assert e.value.code == "untrusted_workspace"
        set_trusted(root, True)
        with pytest.raises(CodeIthaxError) as missing:
            s.start_lsp(wid, "py:b.py:nope")
        assert missing.value.code == "not_found"
        monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
        job = s.start_lsp(wid, GO)["job_id"]
        s.jobs.wait(job, timeout=30)
        got = s.job_status(wid, job)
        assert got["state"] == "failed" and got["result"]["cause"] == "environment"
        assert "pyright-langserver was not found" in got["result"]["error"]
        monkeypatch.setattr(lsp, "find_server", lambda _root, _lang: argv)
        job = s.start_lsp(wid, GO)["job_id"]
        s.jobs.wait(job, timeout=30)
        got = s.job_status(wid, job)
        assert got["state"] == "done" and got["result"]["confirmed"] == 1, got
        assert got["result"]["server"] == Path(sys.executable).name
        assert _edges(s.workspaces.get(wid).store)[(GO, "py:a.py:helper")] == ("high", "lsp", "active")
        [(first, _)] = s.lsp._clients.values()
        set_trusted(root, False)  # withdrawn: the running server is closed
        with pytest.raises(CodeIthaxError):
            s.start_lsp(wid, GO)
        assert not first.alive and not s.lsp._clients
        set_trusted(root, True)
        job = s.start_lsp(wid, GO)["job_id"]
        s.jobs.wait(job, timeout=30)
        [(second, _)] = s.lsp._clients.values()
        assert second.alive
        s.forget_workspace(wid)  # closes its server
        assert not second.alive and not s.lsp._clients
    finally:
        s.close()


@pytest.mark.skipif(
    not os.environ.get("CODEITHAX_E2E_LSP_BIN"),
    reason="set CODEITHAX_E2E_LSP_BIN to a folder with pyright-langserver, typescript-language-server (and clangd)",
)
def test_real_servers_confirm_calls_across_files(tmp_path: Path, store: Store) -> None:
    """With npm pyright and typescript-language-server (TypeScript 5: TypeScript 7 has no tsserver)."""
    bin_ = Path(os.environ["CODEITHAX_E2E_LSP_BIN"])
    root = tmp_path / "p"
    root.mkdir()
    (root / "c.py").write_text("def gone():\n    return 3\n")
    (root / "b.py").write_text("from c import gone\n\n\ndef run():\n    gone()\n    return len([])\n")
    (root / "x.ts").write_text(
        "import { f } from './y'\nexport function g() { return f() + h() }\nfunction h() { return 1 }\n"
    )
    (root / "y.ts").write_text("export function f() { return 2 }\n")
    index_workspace(root, store)
    for sid, argv in (
        ("py:b.py:run", [str(bin_ / "pyright-langserver"), "--stdio"]),
        ("ts:x.ts:g", [str(bin_ / "typescript-language-server"), "--stdio"]),
    ):
        client = lsp.LspClient(argv, root)
        try:
            symbol = store.get_symbol(sid)
            assert symbol is not None
            upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
        finally:
            client.close()
    edges = _edges(store)
    assert edges[("py:b.py:run", "py:c.py:gone")][:2] == ("high", "lsp")
    assert edges[("ts:x.ts:g", "ts:y.ts:f")][:2] == ("high", "lsp")  # through the import, once loaded
    assert edges[("ts:x.ts:g", "ts:x.ts:h")][:2] == ("high", "lsp")
    if (bin_ / "clangd").exists():  # C and C++: answers on header declarations keep the definitions
        cpp = _cpp(tmp_path)
        cstore = Store(tmp_path / "cdata")
        try:
            index_workspace(cpp, cstore)
            client = lsp.LspClient([str(bin_ / "clangd"), "--background-index=false", "--log=error"], cpp)
            try:
                symbol = cstore.get_symbol(_run_id(cstore))
                assert symbol is not None
                upgrade_with_lsp(cpp, cstore, threading.Lock(), client, symbol)
            finally:
                client.close()
            got = {dst.split("#")[0]: v[:2] for (src, dst), v in _edges(cstore).items() if src == symbol.id}
            assert got == {"cpp:geo.cpp:area": ("high", "lsp"), "cpp:geo.cpp:Shape::size": ("high", "lsp")}
        finally:
            cstore.close()


def test_a_site_is_placed_on_its_whole_name_after_a_member_access() -> None:
    def at(text: str, col: int, name: str, read: bool = False) -> int | None:
        return lsp.place(text.encode(), lsp.Site(1, 1, col, name, read))

    assert at("    logger.log('x')", 4, "log") == 11  # not inside `logger`
    assert at("    x.x()", 4, "x") == 6  # the method, not the receiver
    assert at("    a->run(); run()", 4, "run") == 7
    assert at("    helper()", 4, "helper") == 4
    assert at("    helpers()", 4, "helper") is None
    assert at("    y = old_helper()", 4, "helper") is None
    assert at("    self.items[0].add(1)", 4, "add") == 18  # a receiver chain with brackets
    assert at("f(a.f)", 0, "f") == 0  # the argument's attribute is not the call
    assert at("save(self.save)", 0, "save") == 0
    assert at("    return print(x, x.x)", 17, "x", read=True) == 17  # a read starts at its own name
    assert at("    return o.x", 11, "x", read=True) is None  # not at its name: not asked


def test_two_sites_on_one_name_are_asked_about_once(tmp_path: Path) -> None:
    root = _root(tmp_path)
    argv, log = _server(tmp_path, {"b.py:1:8": _loc(root, "a.py", 0, 4)})
    client = lsp.LspClient(argv, root)
    try:
        sites = [lsp.Site(1, 2, 8, "helper"), lsp.Site(2, 2, 8, "helper", read=True)]  # a call and a read
        found, checked = lsp.answers(client, root, "b.py", B.encode(), sites, lambda _p: True)
    finally:
        client.close()
    assert found == [(1, "a.py", 1, "helper")] and checked == {1}
    assert log.read_text().split().count("textDocument/definition") == 1


def test_a_read_is_confirmed_on_its_own_name(tmp_path: Path, store: Store) -> None:
    root = _root(tmp_path)
    (root / "c.py").write_text("from a import LIMIT\n\n\ndef use(o):\n    return print(LIMIT, o.LIMIT)\n")
    index_workspace(root, store)
    # Only the read's own position has an answer: one asked about at `o.LIMIT` would get none.
    argv, _ = _server(tmp_path, {"c.py:4:17": _loc(root, "a.py", 7, 0)})
    client = lsp.LspClient(argv, root)
    try:
        symbol = store.get_symbol("py:c.py:use")
        assert symbol is not None
        rep = upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
    finally:
        client.close()
    assert (rep.confirmed_reads, rep.confirmed) == (1, 0), rep
    rows = store._read("SELECT dst, confidence, resolver FROM idx.v_edges WHERE kind='reads' AND src='py:c.py:use'")
    assert [tuple(r) for r in rows] == [("py:a.py:LIMIT", "high", "lsp")]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_definition_through_a_link_out_of_the_workspace_is_not_looked_at(tmp_path: Path) -> None:
    root = _root(tmp_path)
    outside = tmp_path / "shared"
    outside.mkdir()
    (outside / "lib.py").write_text("def helper():\n    return 0\n")
    (root / "lib").symlink_to(outside)
    linked = {"uri": (root.resolve() / "lib" / "lib.py").as_uri(), "range": {"start": {"line": 0, "character": 4}}}
    argv, _ = _server(tmp_path, {"b.py:1:8": linked})  # the server names the path through the link
    client = lsp.LspClient(argv, root)
    try:
        found, checked = lsp.answers(client, root, "b.py", B.encode(), [lsp.Site(1, 2, 8, "helper")], lambda _p: True)
    finally:
        client.close()
    assert found == [] and checked == set()


def test_a_malformed_message_is_skipped(tmp_path: Path) -> None:
    root = _root(tmp_path)
    script = tmp_path / "odd.py"
    script.write_text(FAKE.replace(
        'send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {}}})',
        'send([1, 2]); send({"jsonrpc": "2.0", "method": "x", "params": 3}); '
        'send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {}}})',
    ))  # fmt: skip
    _, log = _server(tmp_path, {})
    client = lsp.LspClient([sys.executable, str(script), str(tmp_path / "table.json"), str(log)], root)
    try:
        assert client.alive and client.definition(root / "b.py", 0, 0) == []  # the reader still reads
    finally:
        client.close()


def _variant(tmp_path: Path, name: str, old: str, new: str) -> list[str]:
    """The fake server with one line of it changed."""
    assert old in FAKE
    script = tmp_path / name
    script.write_text(FAKE.replace(old, new))
    _server(tmp_path, {})
    return [sys.executable, str(script), str(tmp_path / "table.json"), str(tmp_path / "lsp.log")]


def test_a_reader_that_stops_leaves_no_deaf_server_in_the_pool(tmp_path: Path) -> None:
    root = _root(tmp_path)
    garbled = _variant(  # a frame that is not JSON once a file is opened
        tmp_path, "garbled.py", "        threading.Timer(0.3, load).start()",
        "        out.write(b'Content-Length: 3\\r\\n\\r\\n{x}'); out.flush()",
    )  # fmt: skip
    started: list[lsp.LspClient] = []

    def start(_argv: list[str], where: Path) -> lsp.LspClient:
        started.append(lsp.LspClient(garbled, where))
        return started[-1]

    pool = lsp.LspPool(start)
    saved = lsp.find_server
    lsp.find_server = lambda _root, _lang: garbled  # type: ignore[assignment]
    try:
        with pool.lease("w", root, "py") as first:
            first.open(root / "b.py", B, ready_s=2)
            deadline = time.monotonic() + 5
            while first.alive and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not first.alive and first._proc.poll() is None  # running, but nothing is read
        with pool.lease("w", root, "py") as second:
            assert second is not first
        assert first._proc.poll() is not None  # the deaf one was closed
    finally:
        lsp.find_server = saved  # type: ignore[assignment]
        pool.close_all()


def test_readiness_is_seen_however_the_server_spells_the_uri(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "sub").mkdir()
    argv = _variant(  # the diagnostics name the file through `sub/..` and a percent-encoded letter
        tmp_path, "spelled.py", "            params = {\"uri\": u, \"diagnostics\": []}",
        "            params = {\"uri\": u.replace(\"/b.py\", \"/sub/../%62.py\"), \"diagnostics\": []}",
    )  # fmt: skip
    client = lsp.LspClient(argv, root)
    try:
        begun = time.monotonic()
        client.open(root / "b.py", B, ready_s=10)
        assert time.monotonic() - begun < 5  # seen, not waited out
    finally:
        client.close()


def test_calls_that_start_alike_are_not_asked_about(tmp_path: Path) -> None:
    root = _root(tmp_path)
    argv, log = _server(tmp_path, {})
    client = lsp.LspClient(argv, root)
    try:
        sites = [lsp.Site(1, 2, 8, "helper"), lsp.Site(2, 2, 8, "helper")]  # `a.get(k).get(j)`: both start at `a`
        found, checked = lsp.answers(client, root, "b.py", B.encode(), sites, lambda _p: True)
    finally:
        client.close()
    assert found == [] and checked == set()
    assert "textDocument/definition" not in log.read_text().split()


def test_constructor_and_optional_calls_are_placed() -> None:
    def at(text: str, col: int, name: str) -> int | None:
        return lsp.place(text.encode(), lsp.Site(1, 1, col, name))

    assert at("  return new Shape(1)", 9, "Shape") == 13
    assert at("  return new geo.Shape(1)", 9, "Shape") == 17
    assert at("  a?.run()", 2, "run") == 5
    assert at("  new_shape(Shape)", 2, "Shape") is None  # `new` only as the keyword


def test_servers_of_a_workspace_no_longer_wanted_are_closed(tmp_path: Path) -> None:
    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {})
    wanted = {"w": True}
    pool = lsp.LspPool(lambda _a, where: lsp.LspClient(argv, where), keep=lambda wid: wanted.get(wid, False))
    saved = lsp.find_server
    lsp.find_server = lambda _root, _lang: argv  # type: ignore[assignment]
    try:
        with pool.lease("w", root, "py") as client:
            pass
        pool.close_unwanted()
        assert client.alive
        wanted["w"] = False  # trust withdrawn from the CLI
        pool.close_unwanted()
        assert not client.alive
    finally:
        lsp.find_server = saved  # type: ignore[assignment]
        pool.close_all()


def test_the_server_pool_keeps_only_trusted_open_workspaces(tmp_path: Path) -> None:
    from codeithax.services.core import Services

    root = _root(tmp_path)
    s = Services(workers=1)
    try:
        wid = s.open_workspace(root)["id"]
        assert not s._may_run_servers(wid)
        set_trusted(root, True)
        assert s._may_run_servers(wid)
        s.forget_workspace(wid)
        assert not s._may_run_servers(wid)  # closed
    finally:
        s.close()


GEO_H = "int area(int w, int h);\nstruct Shape { int size() const; };\n"
GEO_CPP = '#include "geo.h"\nint area(int w, int h) { return w * h; }\nint Shape::size() const { return 1; }\n'
MAIN_CPP = '#include "geo.h"\nint run() {\n    Shape s;\n    return area(2, 3) + s.size();\n}\n'


def _cpp(tmp_path: Path) -> Path:
    root = tmp_path / "c"
    root.mkdir()
    for name, text in (("geo.h", GEO_H), ("geo.cpp", GEO_CPP), ("main.cpp", MAIN_CPP)):
        (root / name).write_text(text)
    commands = [{"directory": str(root), "file": str(root / f), "command": f"c++ -std=c++17 -c {f}"}
                for f in ("geo.cpp", "main.cpp")]  # fmt: skip
    (root / "compile_commands.json").write_text(json.dumps(commands))
    return root


def _run_id(store: Store) -> str:
    return next(s.id for s in store.symbols_named("run", "cpp"))


def test_a_header_declaration_confirms_the_definition_a_call_is_bound_to(tmp_path: Path, store: Store) -> None:
    root = _cpp(tmp_path)
    index_workspace(root, store)
    run = _run_id(store)
    area = next(s.id for s in store.symbols_named("area", "cpp") if s.path == "geo.cpp")
    assert _edges(store)[(run, area)][0] == "medium"
    # clangd with no project index answers with the header's declaration
    argv, _ = _server(tmp_path, {"main.cpp:3:11": _loc(root, "geo.h", 0, 4)})
    client = lsp.LspClient(argv, root)
    try:
        symbol = store.get_symbol(run)
        assert symbol is not None
        rep = upgrade_with_lsp(root, store, threading.Lock(), client, symbol)
    finally:
        client.close()
    assert rep.confirmed == 1
    edges = _edges(store)
    assert edges[(run, area)] == ("high", "lsp", "active")  # kept on the definition in geo.cpp
    assert not any(dst.startswith("cpp:geo.h:area") for src, dst in edges if src == run)


def test_a_run_over_the_project_asks_about_every_file(tmp_path: Path, store: Store) -> None:
    """ADR-93: every file's calls and reads, a server that fails on one file, and files let go of again."""
    root = _root(tmp_path)
    (root / "c.py").write_text("from a import gone\n\n\ndef last():\n    gone()\n")
    (root / "d.py").write_text("X = 1\n")
    index_workspace(root, store)
    (root / "c.py").write_text("changed = 1\n")  # not yet indexed again
    argv, log = _server(tmp_path, {
        "b.py:1:8": _loc(root, "a.py", 0, 4), "b.py:7:4": _loc(root, "a.py", 0, 4),
        "b.py:2:4": {"uri": (tmp_path / "lib.py").as_uri(), "range": {"start": {"line": 0, "character": 4}}},
    })  # fmt: skip
    client = lsp.LspClient(argv, root)
    steps: list[float] = []
    try:
        rep = upgrade_with_pyright(
            root, store, threading.Lock(), lambda: nullcontext(client), lambda p, _: steps.append(p)
        )
        assert not client._opened  # none is held after its turn
        assert (rep.confirmed, rep.disputed, rep.skipped, rep.cancelled) == (2, 1, 1, False), rep
        assert rep.server == Path(sys.executable).name and rep.looked == 3 and rep.calls >= 3 and steps
        edges = _edges(store)
        assert edges[(GO, "py:a.py:helper")] == edges[("py:b.py:other", "py:a.py:helper")] == ("high", "lsp", "active")
        assert edges[(GO, "py:a.py:gone")][2] == "disputed"  # it is a library's
        stopped = upgrade_with_pyright(
            root, store, threading.Lock(), lambda: nullcontext(client), cancelled=lambda: True
        )
        assert stopped.cancelled and stopped.files == 0
    finally:
        client.close()
    assert "textDocument/didClose" in log.read_text()  # has no reply: the server has read it once it ended


@pytest.mark.parametrize(
    ("fails", "raises", "asked"),
    [
        ({"a", "c"}, False, 6),  # not in a row: b was answered in between
        ({"c", "e", "f"}, True, 6),  # d has nothing to ask, so it does not break the row
        ({"a", "b", "c", "e", "f"}, True, 3),  # it does not try every file of a server that never works
    ],
)
def test_a_run_goes_on_after_a_file_the_server_fails_on(
    fails: set[str], raises: bool, asked: int, tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    for name in ("c", "e", "f"):
        (root / f"{name}.py").write_text("def f():\n    len([])\n")
    (root / "d.py").write_text("X = 1\n")
    index_workspace(root, store)
    argv, _ = _server(tmp_path, {"b.py:1:8": _loc(root, "a.py", 0, 4)})
    client = lsp.LspClient(argv, root)
    turns = iter("abcdef")
    seen: list[str] = []
    linked: list[int] = []
    monkeypatch.setattr(store, "relink_tests", lambda: linked.append(1))

    @contextmanager
    def lease() -> Iterator[lsp.LspClient]:
        seen.append(next(turns))
        if seen[-1] in fails:
            raise lsp.LspError("boom")
        yield client

    try:
        if raises:
            with pytest.raises(lsp.LspError, match="boom"):
                upgrade_with_pyright(root, store, threading.Lock(), lease)
        else:
            rep = upgrade_with_pyright(root, store, threading.Lock(), lease)
            assert (rep.skipped, rep.confirmed) == (2, 1)
        assert len(seen) == asked
        assert bool(linked) == ("b" not in fails)  # what was confirmed before a failure counts for the tests
    finally:
        client.close()


def test_a_file_whose_question_fails_is_closed_too(tmp_path: Path, store: Store) -> None:
    root = _root(tmp_path)
    (root / "c.py").write_text("from a import helper\n\n\ndef last():\n    helper()\n")
    index_workspace(root, store)
    argv, log = _server(tmp_path, {"b.py:1:8": "error", "c.py:4:4": _loc(root, "a.py", 0, 4)})
    client = lsp.LspClient(argv, root)
    try:
        rep = upgrade_with_pyright(root, store, threading.Lock(), lambda: nullcontext(client))
        assert (rep.skipped, rep.confirmed) == (1, 1), rep
        assert not client._opened
    finally:
        client.close()
    asked = log.read_text()  # after the end: didClose has no reply to wait for
    assert asked.count("textDocument/didOpen") == asked.count("textDocument/didClose") == 2


def test_a_server_that_fails_on_the_only_files_is_an_error(tmp_path: Path, store: Store) -> None:
    root = _root(tmp_path)  # two files: fewer than the failures in a row that end a run
    (root / "c.py").write_text("X = 1\n")  # and one with nothing to ask
    index_workspace(root, store)

    def lease() -> nullcontext[lsp.LspClient]:
        if next(turns) == "c":
            return nullcontext(client)
        raise lsp.LspError("boom")

    turns = iter("abc")
    argv, _ = _server(tmp_path, {})
    client = lsp.LspClient(argv, root)
    try:
        with pytest.raises(lsp.LspError, match="boom"):
            upgrade_with_pyright(root, store, threading.Lock(), lease)
    finally:
        client.close()


def test_a_run_stops_when_trust_is_withdrawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.index import upgrade
    from codeithax.services.core import Services

    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {})
    monkeypatch.setattr(lsp, "find_server", lambda _root, _lang: argv)
    ask = upgrade._ask_file
    asked: list[str] = []

    def withdraw(*args: object) -> upgrade.LspReport:
        asked.append(str(args[4]))
        set_trusted(root, False)
        return ask(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(upgrade, "_ask_file", withdraw)
    s = Services(workers=1)
    try:
        wid = str(s.open_workspace(root)["id"])
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=30)
        set_trusted(root, True)
        job = s.start_pyright(wid)["job_id"]
        s.jobs.wait(job, timeout=30)
        got = s.job_status(wid, job)
        assert (got["state"], got["result"]["cause"]) == ("failed", "untrusted"), got
        assert asked == ["a.py"] and not s.lsp._clients  # no other file, and its server is closed
    finally:
        s.close()


def test_the_pyright_job_needs_trust_and_a_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.services.core import Services

    root = _root(tmp_path)
    argv, _ = _server(tmp_path, {"b.py:1:8": _loc(root, "a.py", 0, 4)})
    s = Services(workers=1)
    try:
        wid = str(s.open_workspace(root)["id"])
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=30)
        with pytest.raises(CodeIthaxError) as e:
            s.start_pyright(wid)
        assert e.value.code == "untrusted_workspace"
        with pytest.raises(CodeIthaxError):
            s.start_pyright(wid, "nobody")
        set_trusted(root, True)
        monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
        failed = s.start_pyright(wid)["job_id"]
        s.jobs.wait(failed, timeout=30)
        got = s.job_status(wid, failed)
        assert got["state"] == "failed" and got["result"]["cause"] == "environment"
        assert "basedpyright-langserver or pyright-langserver was not found" in got["result"]["error"]
        assert s.workspace(wid)["precise"]["pyright_at"] is None
        monkeypatch.setattr(lsp, "find_server", lambda _root, _lang: argv)
        job = s.retry_job(wid, failed)["job_id"]
        s.jobs.wait(job, timeout=30)
        got = s.job_status(wid, job)
        assert got["state"] == "done" and got["result"]["confirmed"] == 1, got
        assert s.workspace(wid)["precise"]["pyright_at"] == got["finished_at"]
        with s.workspaces.get(wid).store.tx() as c:  # as after a rebuild and then one symbol's own check
            c.execute("UPDATE idx.edge_evidence SET recorded_at='9999'")
        assert s.workspace(wid)["precise"]["pyright_at"] is None
        with s.workspaces.get(wid).store.tx() as c:
            c.execute("UPDATE idx.edge_evidence SET recorded_at='2000'")
        assert s.workspace(wid)["precise"]["pyright_at"] == got["finished_at"]
        with s.workspaces.get(wid).store.tx() as c:  # clangd's answers for another language are not Pyright's
            c.execute("UPDATE idx.files SET lang='cpp'")
        assert s.workspace(wid)["precise"]["pyright_at"] is None
    finally:
        s.close()


def test_the_projects_own_environment_is_looked_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its own pyright comes before a basedpyright on PATH, which would be the first choice of two in one place."""
    monkeypatch.setenv("PATH", str(tmp_path / "path"))
    windows = sys.platform == "win32"
    bin_ = tmp_path / ".venv" / ("Scripts" if windows else "bin")
    for folder, name in ((tmp_path / "path", "basedpyright-langserver"), (bin_, "pyright-langserver")):
        folder.mkdir(parents=True)
        exe = folder / (f"{name}.exe" if windows else name)
        exe.write_text("")
        exe.chmod(0o755)
    assert Path(lsp.find_server(tmp_path, "py")[0]).parent == bin_
    assert Path(lsp.find_server(tmp_path / "other", "py")[0]).parent == tmp_path / "path"
