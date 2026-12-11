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
from codeithax.mcp.server import RemoteBackend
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
    assert parse_diff(text) == {"a.py": {2, 11}, "new.py": {1, 2}, "old.py": {0}}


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
    with pytest.raises(CodeIthaxError, match="not both"):
        services.impact(wid)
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
    out = sc.get("result", sc) if sc else json.loads(res.content[0].text)
    assert out["unindexed"] == ["gone.py"]
    token, port = "t" * 40, 47152
    h = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.post(f"/api/v1/ws/{wid}/impact", json={"diff": DIFF, "depth": 1}, headers=h)
        assert got.status_code == 200 and [a["name"] for a in got.json()["affected"]] == ["save"]
        assert c.post(f"/api/v1/ws/{wid}/impact", json={}, headers=h).status_code == 400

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
