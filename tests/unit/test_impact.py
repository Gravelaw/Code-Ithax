"""Change detection (ADPT-03, UC-09, ADR-51 addendum): a symbol or a unified diff to changed symbols,
callers, entry points and tests to run, coverage links first."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import RemoteBackend
from codeithax.services import impact as impact_mod
from codeithax.services.core import Services
from codeithax.services.impact import parse_diff
from codeithax.store.repo import TestRow as Row

FILES = {
    "app/__init__.py": "",
    "app/api.py": (
        "from fastapi import FastAPI\nfrom app.service import handle\napp = FastAPI()\n\n"
        '@app.get("/items")\ndef items():\n    return handle()\n'
    ),
    "app/service.py": "from app.store import save\n\ndef handle():\n    return save()\n",
    "app/store.py": "def save():\n    return write()\n\ndef write():\n    return 1\n\nLIMIT = 3\n",
    "tests/test_store.py": "from app.store import save\n\ndef test_save():\n    assert save() == 1\n",
    "tests/test_api.py": "from app.api import items\n\ndef test_items():\n    assert items() == 1\n",
    "tests/test_other.py": "def test_other():\n    assert True\n",
}

DIFF = """diff --git a/app/store.py b/app/store.py
--- a/app/store.py
+++ b/app/store.py
@@ -4,2 +4,2 @@ def save():
 def write():
-    return 0
+    return 1
diff --git a/gone.py b/gone.py
--- a/gone.py
+++ /dev/null
@@ -1 +0,0 @@
-x = 1
"""


def test_parse_diff_reads_added_and_removed_lines_and_deleted_files() -> None:
    text = (
        "--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n keep\n-old\n+new\n keep\n"
        "@@ -10,2 +10,1 @@\n ctx\n-removed\n\\ No newline at end of file\n"
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,2 @@\n+a\n+b\n"
        "--- a/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    )
    assert parse_diff(text) == {"a.py": {2, 10, 11}, "new.py": {1, 2}, "old.py": {0, 1}}
    # A removed line that reads like a file header is still in its hunk; an emptied file is whole.
    assert parse_diff("--- a/x.sql\n+++ b/x.sql\n@@ -1,3 +1,2 @@\n a\n--- note\n b\n") == {"x.sql": {1, 2}}
    assert 0 in parse_diff("--- a/a.py\n+++ b/a.py\n@@ -1,2 +0,0 @@\n-a\n-b\n")["a.py"]
    # A pure deletion ("+N,0") follows line N: both lines either side are named.
    assert parse_diff("--- a/a.py\n+++ b/a.py\n@@ -3 +2,0 @@\n-    return x\n") == {"a.py": {2, 3}}


def test_removing_the_end_of_a_function_names_the_function(tmp_path: Path) -> None:
    root = tmp_path / "e"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    x = 1\n\ndef g():\n    return f()\n")
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        diff = "--- a/a.py\n+++ b/a.py\n@@ -1,5 +1,4 @@\n def f():\n     x = 1\n-    return x\n \n def g():\n"
        out = services.impact(wid, diff=diff)
        assert "py:a.py:f" in [c["id"] for c in out["changed"]]
        assert [a["id"] for a in out["affected"]] == ["py:a.py:g"]
        pure = services.impact(wid, diff="--- a/a.py\n+++ b/a.py\n@@ -3 +2,0 @@\n-    return x\n")
        assert "py:a.py:f" in [c["id"] for c in pure["changed"]]
    finally:
        services.close()


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[tuple[Services, str]]:
    root = tmp_path / "p"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    tests = {
        "pytest:tests/test_store.py::test_save": ("py:tests/test_store.py:test_save", "tests/test_store.py"),
        "pytest:tests/test_api.py::test_items": ("py:tests/test_api.py:test_items", "tests/test_api.py"),
        "pytest:tests/test_other.py::test_other": ("py:tests/test_other.py:test_other", "tests/test_other.py"),
    }
    rows = [Row(t, sid, t.split(":", 1)[1], f, 3, {}, "runnable") for t, (sid, f) in tests.items()]
    ws.store.replace_tests("pytest", "", rows)
    # test_other's last coverage run happened to reach write (say through a fixture): only coverage says so.
    ws.store.replace_coverage("pytest:tests/test_other.py::test_other", "r1", [("py:app/store.py:write", [5], 1.0)])
    ws.store.relink_tests()
    yield services, wid
    services.close()


def _short(sid: str) -> str:
    return sid.split(":", 1)[1]


def test_a_diff_gives_changed_symbols_callers_flows_and_tests_in_tiers(proj: tuple[Services, str]) -> None:
    services, wid = proj
    out = services.impact(wid, diff=DIFF)
    assert [(_short(c["id"]), c["lines"]) for c in out["changed"]] == [("app/store.py:write", [5])]
    assert out["unindexed"] == ["gone.py"]
    assert [(_short(a["id"]), a["depth"], _short(a["via"])) for a in out["affected"]] == [
        ("app/store.py:save", 1, "app/store.py:write"),
        ("app/service.py:handle", 2, "app/store.py:write"),
        ("tests/test_store.py:test_save", 2, "app/store.py:write"),
        ("app/api.py:items", 3, "app/store.py:write"),
    ]
    assert {(f["entry"]["kind"], _short(f["entry"]["id"]), f["depth"]) for f in out["flows"]} == {
        ("route", "app/api.py:items", 3),
        ("test", "tests/test_store.py:test_save", 2),
    }
    tests = [(t["id"].split("::")[1], t["reason"], t["stale"]) for t in out["tests"]]
    # Coverage first; then a static link to the changed symbol (test_save reaches write through save); then
    # a test linked only to a caller of it: test_items is linked to items, which the walk reaches at depth 3.
    assert [t[:2] for t in tests] == [("test_other", "coverage"), ("test_save", "static"), ("test_items", "reachable")]
    assert _short(out["tests"][2]["via"]) == "app/api.py:items"
    shallow = services.impact(wid, diff=DIFF, depth=1)
    assert [t["id"].split("::")[1] for t in shallow["tests"]] == ["test_other", "test_save"]


def test_a_change_reaches_the_code_that_reads_it(tmp_path: Path) -> None:
    """A constant and a function handed on by name are never called where they are used; a class is read by
    every check that names it, but that carries no change in it."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text(
        "import re\n\nPATTERNS = [re.compile('x')]\n\n\nclass Row:\n    pass\n\n\ndef mask(m):\n    return '-'\n\n\n"
        "def clean(text):\n    for p in PATTERNS:\n        text = p.sub(mask, text)\n    return text\n\n\n"
        "def show(row):\n    return isinstance(row, Row)\n\n\n"
        "def main():\n    return clean('x')\n"
    )
    (root / "c.ts").write_text("export enum Color { Red }\n\nexport function pick() {\n  return Color.Red;\n}\n")
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        reads = {(s, d) for s, d, k, _ in ws.store.edge_snapshot() if k == "reads"}
        assert ("py:a.py:show", "py:a.py:Row") in reads  # else the last check below proves nothing
        for name in ("PATTERNS", "mask"):
            out = services.impact(wid, symbol_id=f"py:a.py:{name}")
            assert [(a["id"], a["depth"]) for a in out["affected"]] == [("py:a.py:clean", 1), ("py:a.py:main", 2)]
        assert services.impact(wid, symbol_id="py:a.py:Row")["affected"] == []
        color = services.impact(wid, symbol_id="ts:c.ts:Color")["affected"]  # an enum carries its values
        assert [a["id"] for a in color] == ["ts:c.ts:pick"]
    finally:
        services.close()


def _mark(services: Services, wid: str, src: str, dst: str, state: int, confidence: int) -> None:
    with services.workspaces.get(wid).store.tx() as c:
        done = c.execute(
            "UPDATE idx.edges SET state=?, confidence=? WHERE kind=3 AND src=(SELECT id FROM idx.strs WHERE s=?) "
            "AND dst=(SELECT id FROM idx.strs WHERE s=?)",
            (state, confidence, src, dst),
        )
        assert done.rowcount == 1


def test_impact_counts_the_callers_it_left_out_and_follows_them_when_asked(proj: tuple[Services, str]) -> None:
    services, wid = proj
    save, write = "py:app/store.py:save", "py:app/store.py:write"
    assert services.impact(wid, symbol_id=save)["hidden"] == {"disputed": 0, "low_confidence": 0}
    _mark(services, wid, "py:app/service.py:handle", save, 1, 1)
    _mark(services, wid, "py:tests/test_store.py:test_save", save, 0, 1)
    out = services.impact(wid, symbol_id=save)
    assert out["affected"] == [] and out["hidden"] == {"disputed": 1, "low_confidence": 1}
    # One call up from write there is only save: its own callers are past the depth, not left out.
    assert services.call_hierarchy(wid, write, "in", depth=1)["disputed"] == 0
    assert services.call_hierarchy(wid, write, "in", depth=2)["disputed"] == 1
    assert services.impact(wid, symbol_id=write, depth=1)["hidden"] == {"disputed": 0, "low_confidence": 0}
    assert services.impact(wid, symbol_id=write, depth=2)["hidden"] == {"disputed": 1, "low_confidence": 1}
    low = services.impact(wid, symbol_id=save, min_confidence="low")
    assert [_short(a["id"]) for a in low["affected"]] == ["tests/test_store.py:test_save"]
    assert low["hidden"] == {"disputed": 1, "low_confidence": 0}
    every = services.impact(wid, symbol_id=save, min_confidence="low", include_disputed=True)
    assert "app/service.py:handle" in {_short(a["id"]) for a in every["affected"]}
    assert every["hidden"] == {"disputed": 0, "low_confidence": 0}


def test_coverage_measured_before_the_change_still_names_the_test(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    (ws.root / "app/store.py").write_text(FILES["app/store.py"].replace("return 1\n\nLIMIT", "return 2\n\nLIMIT"))
    index_workspace(ws.root, ws.store)
    out = services.impact(wid, diff=DIFF)
    first = out["tests"][0]
    assert (first["id"].split("::")[1], first["reason"], first["stale"]) == ("test_other", "coverage", True)


def test_a_symbol_and_the_limits(proj: tuple[Services, str]) -> None:
    services, wid = proj
    out = services.impact(wid, symbol_id="py:app/service.py:handle", depth=1)
    assert [_short(c["id"]) for c in out["changed"]] == ["app/service.py:handle"]
    assert [_short(a["id"]) for a in out["affected"]] == ["app/api.py:items"]
    assert [t["id"].split("::")[1] for t in out["tests"]] == ["test_items"]  # links to items
    cut = services.impact(wid, symbol_id="py:app/store.py:write", limit=1)
    assert len(cut["affected"]) == 1 and cut["truncated"] is True
    module = services.impact(wid, diff="--- a/app/store.py\n+++ b/app/store.py\n@@ -3 +3 @@\n-\n+# x\n")
    assert [_short(c["id"]) for c in module["changed"]] == ["app/store.py:<module>"]
    with pytest.raises(CodeIthaxError, match="exactly one"):
        services.impact(wid)
    with pytest.raises(CodeIthaxError, match="exactly one"):
        services.impact(wid, symbol_id="py:app/store.py:write", diff=DIFF)
    with pytest.raises(CodeIthaxError, match="diff over"):
        services.impact(wid, diff="\u00e9" * (5 * 1024 * 1024 // 2 + 1))  # bytes, not characters
    least = services.impact(wid, symbol_id="py:app/store.py:write", limit=0)  # clamped to 1
    assert len(least["affected"]) == 1 and least["truncated"] is True
    with pytest.raises(CodeIthaxError, match="no symbol"):
        services.impact(wid, symbol_id="py:app/store.py:gone")
    with pytest.raises(CodeIthaxError, match="depth"):
        services.impact(wid, symbol_id="py:app/store.py:write", depth=0)


async def test_mcp_rest_and_the_stdio_proxy_serve_impact(proj: tuple[Services, str]) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, build_mcp

    services, wid = proj
    res = await build_mcp(LocalBackend(services)).call_tool("impact", {"workspace": wid, "diff": DIFF})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["unindexed"] == ["gone.py"]
    token, port = "t" * 40, 47152
    h = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.post(f"/api/v1/ws/{wid}/impact", json={"diff": DIFF, "depth": 1}, headers=h)
        assert got.status_code == 200 and [a["name"] for a in got.json()["affected"]] == ["save"]
        assert c.post(f"/api/v1/ws/{wid}/impact", json={}, headers=h).status_code == 400
        # A disputed caller is counted, and followed only when asked, over REST and MCP alike.
        save = "py:app/store.py:save"
        _mark(services, wid, "py:app/service.py:handle", save, 1, 1)
        for asked, disputed in ((False, 1), (True, 0)):
            args = {"symbol_id": save, "depth": 1, "min_confidence": "low", "include_disputed": asked}
            rest = c.post(f"/api/v1/ws/{wid}/impact", json=args, headers=h).json()
            res = await build_mcp(LocalBackend(services)).call_tool("impact", {"workspace": wid, **args})
            sc = getattr(res, "structuredContent", None)
            for got_ in (rest, sc.get("result", sc) if sc else json.loads(res.content[0].text)):
                assert got_["hidden"]["disputed"] == disputed
                assert ("handle" in [a["name"] for a in got_["affected"]]) is asked

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("impact", workspace="w", symbol_id="", diff="d,x", depth=2)
    await backend.client.aclose()
    assert seen[0].method == "POST" and seen[0].url.path == "/api/v1/ws/w/impact"
    assert json.loads(seen[0].content) == {"symbol_id": "", "diff": "d,x", "depth": 2}


def test_an_edited_test_runs_first_and_fresh_coverage_beats_stale(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    edit = "--- a/tests/test_other.py\n+++ b/tests/test_other.py\n@@ -2 +2 @@\n-    assert 1\n+    assert True\n"
    out = services.impact(wid, diff=edit)
    assert [(t["id"].split("::")[1], t["reason"]) for t in out["tests"]] == [("test_other", "changed")]
    # test_other covered write (fresh) and save (stale, measured on other content): its row is not stale.
    other = "pytest:tests/test_other.py::test_other"
    ws.store.replace_coverage(
        other, "r2", [("py:app/store.py:write", [5], 1.0), ("py:app/store.py:save", [2], 1.0)],
        measured={"py:app/store.py:write": ws.store.file_hash("app/store.py"), "py:app/store.py:save": b"old"},
    )  # fmt: skip
    both = services.impact(
        wid,
        diff=DIFF.replace(
            "@@ -4,2 +4,2 @@ def save():\n def write():",
            "@@ -1,5 +1,5 @@\n def save():\n-    return write()\n+    return write()\n \n def write():",
        ),
    )
    first = both["tests"][0]
    assert (first["id"], first["reason"], first["stale"], first["via"]) == (
        other,
        "coverage",
        False,
        "py:app/store.py:write",
    )


def test_low_confidence_callers_only_when_asked(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    (ws.root / "tools.py").write_text("def report():\n    write()\n")  # bound by name only: low
    index_workspace(ws.root, ws.store)
    plain = services.impact(wid, symbol_id="py:app/store.py:write", depth=1)
    assert "py:tools.py:report" not in [a["id"] for a in plain["affected"]]
    low = services.impact(wid, symbol_id="py:app/store.py:write", depth=1, min_confidence="low")
    assert "py:tools.py:report" in [a["id"] for a in low["affected"]]


def test_a_deleted_file_still_indexed_changes_every_symbol_it_has(proj: tuple[Services, str]) -> None:
    services, wid = proj
    gone = "--- a/app/store.py\n+++ /dev/null\n@@ -1,7 +0,0 @@\n-def save():\n"
    out = services.impact(wid, diff=gone, depth=1)
    assert {_short(c["id"]) for c in out["changed"]} == {
        "app/store.py:<module>", "app/store.py:save", "app/store.py:write", "app/store.py:LIMIT",
    }  # fmt: skip
    assert "py:app/service.py:handle" in [a["id"] for a in out["affected"]]
    assert {t["id"].split("::")[1] for t in out["tests"]} >= {"test_other", "test_save"}
    emptied = services.impact(wid, diff="--- a/app/store.py\n+++ b/app/store.py\n@@ -1,7 +0,0 @@\n-x\n", depth=1)
    assert len(emptied["changed"]) == 4


def test_a_change_in_a_test_file_outside_a_test_runs_that_files_tests(proj: tuple[Services, str]) -> None:
    services, wid = proj
    edit = "--- a/tests/test_store.py\n+++ b/tests/test_store.py\n@@ -1 +1 @@\n-from app.store import save\n+import x\n"
    out = services.impact(wid, diff=edit)
    assert [_short(c["id"]) for c in out["changed"]] == ["tests/test_store.py:<module>"]
    assert [(t["id"].split("::")[1], t["reason"]) for t in out["tests"]] == [("test_save", "changed")]


def test_coverage_of_a_caller_names_only_its_own_test(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    # test_other's coverage ran handle, a caller of save: reachable through its own row, stale or not.
    ws.store.replace_coverage("pytest:tests/test_other.py::test_other", "r3", [("py:app/service.py:handle", [4], 1.0)])
    ws.store.relink_tests()
    out = services.impact(wid, symbol_id="py:app/store.py:save", depth=1)
    reasons = {t["id"].split("::")[1]: (t["reason"], _short(t["via"])) for t in out["tests"]}
    assert reasons["test_other"] == ("reachable", "app/service.py:handle")


def test_quoted_paths_crlf_and_form_feeds_keep_their_lines() -> None:
    quoted = '--- "a/caf\\303\\251.py"\n+++ "b/caf\\303\\251.py"\n@@ -1 +1 @@\n-a\n+b\n'
    assert parse_diff(quoted) == {"café.py": {1}}
    # A form feed inside a line is text, not a line break; CRLF line ends are stripped.
    crlf = '--- a/x.py\r\n+++ b/x.py\r\n@@ -1,3 +1,3 @@\r\n x = "a\x0cb"\r\n-y = 1\r\n+y = 2\r\n z\r\n'
    assert parse_diff(crlf) == {"x.py": {2}}


def test_a_helper_in_a_cpp_test_file_runs_that_files_tests(tmp_path: Path) -> None:
    root = tmp_path / "cx"
    root.mkdir()
    (root / "foo_test.cpp").write_text("namespace h {\nint helper() { return 1; }\n}\nTEST(Foo, Bar) {}\n")
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        test = "googletest:build/foo_test::Foo.Bar"
        ws.store.replace_tests("googletest", "", [Row(test, None, "Foo.Bar", "foo_test.cpp", 4, {}, "runnable")])
        edit = (
            "--- a/foo_test.cpp\n+++ b/foo_test.cpp\n@@ -2 +2 @@\n"
            "-int helper() { return 0; }\n+int helper() { return 1; }\n"
        )
        out = services.impact(wid, diff=edit)
        assert [c["name"] for c in out["changed"]] == ["helper"]
        assert [(t["id"], t["reason"]) for t in out["tests"]] == [(test, "changed")]
    finally:
        services.close()


def test_other_prefixes_renames_and_combined_diffs() -> None:
    # diff.mnemonicPrefix (i/ w/ c/ o/) and --no-prefix: the paths come from the "diff --git" line.
    mnemonic = "diff --git i/a.py w/a.py\n--- i/a.py\n+++ w/a.py\n@@ -2 +2 @@\n-x\n+y\n"
    assert parse_diff(mnemonic) == {"a.py": {2}}
    bare = "diff --git b/a.py b/a.py\n--- b/a.py\n+++ b/a.py\n@@ -2 +2 @@\n-x\n+y\n"
    assert parse_diff(bare) == {"a.py": {2}}  # a/ b/ pair as usual
    noprefix = "diff --git src/a.py src/a.py\n--- src/a.py\n+++ src/a.py\n@@ -2 +2 @@\n-x\n+y\n"
    assert parse_diff(noprefix) == {"src/a.py": {2}}  # --no-prefix: the path is kept whole
    top = "diff --git a.py a.py\n--- a.py\n+++ a.py\n@@ -2 +2 @@\n-x\n+y\n"
    assert parse_diff(top) == {"a.py": {2}}
    # A pure rename has no hunks: both names are named whole.
    rename = "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py\n"
    assert parse_diff(rename) == {"old.py": {0}, "new.py": {0}}
    # A combined (merge) diff is not read: the file is listed as such, not dropped.
    combined = "diff --cc m.py\nindex 1,2..3\n--- a/m.py\n+++ b/m.py\n@@@ -1,1 -1,1 +1,1 @@@\n- a\n +b\n++c\n"
    assert parse_diff(combined) == {"m.py": {-1}}


def test_a_hunk_with_overstated_counts_ends_at_the_next_file() -> None:
    text = (
        "--- a/a.py\n+++ b/a.py\n@@ -1,9 +1,9 @@\n keep\n-old\n+new\n"  # claims 9 lines, has 3
        "--- a/b.py\n+++ b/b.py\n@@ -4 +4 @@\n-p\n+q\n"
    )
    assert parse_diff(text) == {"a.py": {2}, "b.py": {4}}
    again = "--- a/a.py\n+++ b/a.py\n@@ -1,9 +1,9 @@\n-old\n+new\n@@ -7 +7 @@\n-p\n+q\n"
    assert parse_diff(again) == {"a.py": {1, 7}}
    split = "--- a/a.py\n+++ b/a.py\n@@ -1,9 +1,9 @@\n-old\n+new\ndiff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n"
    assert parse_diff(split + "@@ -2 +2 @@\n-x\n+y\n") == {"a.py": {1}, "b.py": {2}}


def test_coverage_of_removed_code_names_its_test_and_combined_files_are_listed(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    (ws.root / "app/store.py").write_text("def save():\n    return 1\n\nLIMIT = 3\n")  # write() removed
    index_workspace(ws.root, ws.store)
    diff = "--- a/app/store.py\n+++ b/app/store.py\n@@ -1,7 +1,4 @@\n def save():\n-    return write()\n+    return 1\n"
    out = services.impact(wid, diff=diff + "diff --cc m.py\n@@@ -1 -1 +1 @@@\n")
    assert out["removed"] == ["py:app/store.py:write"]
    assert out["unread"] == ["m.py"] and "m.py" not in out["unindexed"]
    first = out["tests"][0]
    assert (first["id"].split("::")[1], first["reason"], first["stale"], first["via"]) == (
        "test_other", "coverage", True, "py:app/store.py:write",
    )  # fmt: skip
    # Coverage into code removed from a file the diff does not name is not this change's.
    other = services.impact(wid, diff="--- a/app/service.py\n+++ b/app/service.py\n@@ -4 +4 @@\n-x\n+y\n")
    assert other["removed"] == [] and "test_other" not in [t["id"].split("::")[1] for t in other["tests"]]


def test_the_limit_caps_changed_symbols_and_tests(proj: tuple[Services, str]) -> None:
    services, wid = proj
    gone = "--- a/app/store.py\n+++ /dev/null\n@@ -1,7 +0,0 @@\n-def save():\n"
    out = services.impact(wid, diff=gone, depth=1, limit=2)
    assert len(out["changed"]) == 2 and len(out["tests"]) <= 2 and out["truncated"] is True
    full = services.impact(wid, diff=gone, depth=1)
    assert len(full["changed"]) == 4 and full["truncated"] is False


def test_git_headers_with_spaces_quotes_and_sql_comments() -> None:
    spaced = "diff --git a/my file.py b/my file.py\n--- a/my file.py\n+++ b/my file.py\n@@ -2 +2 @@\n-x\n+y\n"
    assert parse_diff(spaced) == {"my file.py": {2}}
    quoted = (
        'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n'
        '--- "a/caf\\303\\251.py"\n+++ "b/caf\\303\\251.py"\n@@ -1 +1 @@\n-x\n+y\n'
    )
    assert parse_diff(quoted) == {"caf\u00e9.py": {1}}
    # In a git diff every file starts with "diff --git": an SQL comment removed and added is not a header.
    sql = "diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n x\n--- c\n+++ d\n"
    sql += "@@ -9 +9 @@\n-p\n+q\n"
    assert parse_diff(sql) == {"q.sql": {2, 9}}


def test_plain_diffs_strip_only_a_and_b_and_merge_paths_are_unquoted() -> None:
    assert parse_diff("--- c/x.py\n+++ c/x.py\n@@ -1 +1 @@\n-a\n+b\n") == {"c/x.py": {1}}
    assert parse_diff("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n") == {"x.py": {1}}
    assert parse_diff('diff --cc "caf\\303\\251.py"\n@@@ -1 -1 +1 @@@\n') == {"café.py": {-1}}


def test_plain_diff_hunks_that_end_on_comment_lines_and_long_git_lines() -> None:
    # Without "diff --git", a "-- "/"++ " pair that uses up the counts exactly is the hunk's own.
    plain = "--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n x\n--- c\n+++ d\n@@ -9 +9 @@\n-p\n+q\n"
    assert parse_diff(plain) == {"q.sql": {2, 9}}
    # A hunk that claims one line too many still ends at the next file's headers.
    one_over = "--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n keep\n-old\n+new\n--- a/b.py\n+++ b/b.py\n"
    assert parse_diff(one_over + "@@ -4 +4 @@\n-p\n+q\n") == {"a.py": {2}, "b.py": {4}}
    renamed = one_over.replace("--- a/b.py\n+++ b/b.py\n", "--- a/old.py\n+++ b/new.py\n")
    assert parse_diff(renamed + "@@ -4 +4 @@\n-p\n+q\n") == {"a.py": {2}, "new.py": {4}}
    # Accepted cost: a bare-name rename after a miscounted hunk reads as that hunk's lines.
    bare = "--- x.py\n+++ x.py\n@@ -1,3 +1,3 @@\n k\n-o\n+n\n--- old.py\n+++ new.py\n@@ -4 +4 @@\n-p\n+q\n"
    assert "new.py" not in parse_diff(bare)
    stamped = "--- x.py\t2026-01-01 10:00\n+++ y.py\t2026-01-02 10:00\n"
    assert parse_diff(one_over.replace("--- a/b.py\n+++ b/b.py\n", stamped) + "@@ -4 +4 @@\n-p\n+q\n")["y.py"] == {4}
    # A "diff --git" line full of spaces is read in linear time: _has_prefix sees at most 3 characters.
    name = "a/" + " " * 400_000 + "x.py"
    seen: list[int] = []
    real = impact_mod._has_prefix
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(impact_mod, "_has_prefix", lambda n, *a: seen.append(len(n)) or real(n, *a))
        parse_diff(f"diff --git {name} b/{name[2:]}\n")
    assert seen and max(seen) <= 3
