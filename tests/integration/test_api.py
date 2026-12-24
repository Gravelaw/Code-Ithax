from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from codeithax.api.app import create_app
from codeithax.core.editor_config import save_command
from codeithax.mcp.lean import pack, unpack
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services

PORT = 47123
TOKEN = "t" * 40
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c


def _open_and_index(client: TestClient, services: Services, root: Path) -> str:
    ws = client.post("/api/v1/ws", json={"root": str(root)}).json()
    job = client.post(f"/api/v1/ws/{ws['id']}/index").json()["job_id"]
    services.jobs.wait(job, timeout=30)
    assert client.get(f"/api/v1/ws/{ws['id']}/jobs/{job}").json()["state"] == "done"
    return str(ws["id"])


def test_token_required(services: Services) -> None:
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        assert c.get("/api/v1/hello").status_code == 401
        assert c.get("/api/v1/hello", headers={"Authorization": "Bearer wrong"}).status_code == 401
        r = c.get("/api/v1/hello", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200 and r.json()["api_version"] == "1.0"


def test_launch_moves_token_into_cookie(services: Services) -> None:
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE, follow_redirects=False) as c:
        r = c.get(f"/launch?token={TOKEN}")
        assert r.status_code == 303 and "httponly" in r.headers["set-cookie"].lower()
        assert c.get("/api/v1/hello").status_code == 200  # cookie now carries the token


@pytest.mark.parametrize(
    ("next_page", "location"),
    [
        ("/explorer?symbol=py%3Apkg%2Fm.py%3Af", "/explorer?symbol=py%3Apkg%2Fm.py%3Af"),
        ("/impact?symbol=x", "/impact?symbol=x"),
        ("//evil.example/x", "/"),
        ("/\\evil.example", "/"),
        ("/a\\b", "/"),
        ("https://evil.example", "/"),
        ("/x\r\nSet-Cookie: a=b", "/"),
    ],
)
def test_launch_opens_only_a_page_of_this_server(services: Services, next_page: str, location: str) -> None:
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE, follow_redirects=False) as c:
        r = c.get("/launch", params={"token": TOKEN, "next": next_page})
        assert r.status_code == 303 and r.headers["location"] == location
        assert c.get("/launch", params={"token": "wrong", "next": "/tests"}).status_code == 401


@pytest.mark.parametrize("host", ["evil.example", f"127.0.0.1:{PORT + 1}", "127.0.0.1.nip.io"])
def test_bad_host_rejected(client: TestClient, host: str) -> None:
    assert client.get("/api/v1/hello", headers={"Host": host}).status_code == 403


def test_foreign_origin_rejected(client: TestClient) -> None:
    assert client.get("/api/v1/hello", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/v1/hello", headers={"Origin": f"http://localhost:{PORT}"}).status_code == 200


@pytest.mark.parametrize("origin", ["https://evil.example", "null", f"http://127.0.0.1:{PORT + 1}", "http://localhost"])
def test_a_foreign_origin_cannot_change_anything(client: TestClient, origin: str) -> None:
    """POST, PUT and DELETE are refused like GET for any origin but our own, `null` (a sandboxed frame or a
    file page) and another port of 127.0.0.1 included (security review, 2026-12)."""
    for method, path in (("POST", "/api/v1/ws"), ("PUT", "/api/v1/ws/w/notes/n"), ("DELETE", "/api/v1/ws/w")):
        r = client.request(method, path, headers={"Origin": origin}, json={"root": "/"})
        assert r.status_code == 403 and r.json()["code"] == "forbidden_origin", (method, origin)


def test_no_page_may_frame_ours(services: Services, tmp_path: Path) -> None:
    """Every response says it may not be framed: a page on another port of 127.0.0.1 is same-site for the
    cookie and could otherwise frame the UI and lure clicks onto an approval (security review, 2026-12)."""
    (tmp_path / "index.html").write_text("<div id=root></div>", "utf-8")
    with TestClient(create_app(services, TOKEN, PORT, webui=tmp_path), base_url=BASE, follow_redirects=False) as c:
        responses = [
            c.get("/"),
            c.get(f"/launch?token={TOKEN}"),
            c.get("/api/v1/hello"),
            c.get("/", headers={"Host": "evil"}),
        ]
        responses.append(c.get("/", headers={"Authorization": f"Bearer {TOKEN}"}))
    assert [r.status_code for r in responses] == [401, 303, 200, 403, 200]
    for r in responses:
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-security-policy"] == "frame-ancestors 'none'"


def test_search_symbol_and_edges(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    hits = client.get(f"/api/v1/ws/{wid}/symbols", params={"q": "area"}).json()["items"]
    assert hits[0]["id"] == "py:pkg/geometry.py:Circle.area"
    sym = client.get(f"/api/v1/ws/{wid}/symbol", params={"id": "py:pkg/geometry.py:Circle.area"}).json()
    assert {c["other_id"] for c in sym["callers"]} == {
        "py:pkg/geometry.py:Circle.describe",
        "py:pkg/app.py:total_area",
    }
    edges = client.get(
        f"/api/v1/ws/{wid}/symbol/edges",
        params={"id": "py:pkg/geometry.py:Circle", "dir": "out", "kinds": "contains"},
    ).json()
    assert len(edges["items"]) == 3
    classes = client.get(f"/api/v1/ws/{wid}/symbols", params={"q": "circle", "kind": "class", "lang": "py"}).json()
    assert [i["id"] for i in classes["items"]] == ["py:pkg/geometry.py:Circle"]
    both = client.get(f"/api/v1/ws/{wid}/symbols", params={"q": "r", "kind": "function,method"}).json()
    assert {i["kind"] for i in both["items"]} == {"function", "method"}
    files = client.get(f"/api/v1/ws/{wid}/files/search", params={"q": "geom", "limit": 1}).json()
    assert files == {"items": [{"path": "pkg/geometry.py", "lang": "py", "symbol_id": "py:pkg/geometry.py:<module>"}]}
    repeated = client.get(f"/api/v1/ws/{wid}/symbols", params=[("q", "r"), ("kind", "function"), ("kind", "method")])
    assert repeated.json()["kind"] == ["function", "method"] and repeated.json()["items"] == both["items"]
    r = client.get(f"/api/v1/ws/{wid}/symbols", params={"q": "circle", "kind": "nope"})
    assert r.status_code == 400 and r.json()["code"] == "bad_request"
    outline = client.get(f"/api/v1/ws/{wid}/outline", params={"path": "pkg/geometry.py"}).json()
    assert [i["name"] for i in outline["items"]] == ["geometry"]


def test_the_outline_nests_every_symbol_of_the_file(client: TestClient, services: Services, py_small: Path) -> None:
    """An editor draws a lens over methods too (VSC-02), so classes carry their methods."""
    wid = _open_and_index(client, services, py_small)
    outline = client.get(f"/api/v1/ws/{wid}/outline", params={"path": "pkg/geometry.py"}).json()

    def names(items: list[dict[str, Any]], depth: int = 0) -> list[tuple[int, str]]:
        return [x for i in items for x in [(depth, i["name"]), *names(i["children"], depth + 1)]]

    assert names(outline["items"])[:7] == [
        (0, "geometry"),
        (1, "PI"),
        (1, "square"),
        (1, "Circle"),
        (2, "__init__"),
        (2, "area"),
        (2, "describe"),
    ]


def test_source_and_typed_schema(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    out = client.get(f"/api/v1/ws/{wid}/source", params={"path": "pkg/geometry.py", "start": 1, "end": 1}).json()
    assert out == {
        "path": "pkg/geometry.py",
        "lang": "py",
        "start_line": 1,
        "end_line": 1,
        "total_lines": out["total_lines"],
        "lines": ['"""Shapes."""'],
        "stale": False,
    }
    r = client.get(f"/api/v1/ws/{wid}/source", params={"path": "../x.py"})
    assert r.status_code == 400 and r.json()["code"] == "bad_request"
    # Every route the UI reads has a named response schema, so the generated client is typed.
    schema = client.get("/openapi.json").json()
    names = set(schema["components"]["schemas"])
    assert {"WorkspaceOut", "SymbolSearchOut", "SymbolDetailOut", "EdgesOut", "FileStatusOut", "SourceOut"} <= names
    search = schema["paths"]["/api/v1/ws/{ws}/symbols"]["get"]["responses"]["200"]["content"]["application/json"]
    assert search["schema"]["$ref"].endswith("/SymbolSearchOut")


def test_definition_and_references(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    out = client.get(f"/api/v1/ws/{wid}/definition", params={"path": "pkg/app.py", "line": 10, "column": 12}).json()
    assert out["match"] == "reference" and out["symbol"]["id"] == "py:pkg/geometry.py:square"
    assert out["confidence"] == "medium" and out["kind"] == "calls"
    refs = client.get(f"/api/v1/ws/{wid}/references", params={"id": "py:pkg/geometry.py:square", "limit": 2}).json()
    assert refs["total"] == 3 and len(refs["items"]) == 2 and refs["items"][0]["path"] == "pkg/app.py"
    area = {"id": "py:pkg/geometry.py:Circle.area", "min_confidence": "medium"}
    sites = client.get(f"/api/v1/ws/{wid}/references", params=area).json()["items"]
    assert all(i["confidence"] != "low" for i in sites)
    sq = {"id": "py:pkg/geometry.py:square", "kinds": "imports"}
    assert client.get(f"/api/v1/ws/{wid}/references", params=sq).json()["total"] == 1
    assert client.get(f"/api/v1/ws/{wid}/references", params={**sq, "kinds": "nope"}).status_code == 400
    by_user = {"id": "py:pkg/geometry.py:square", "symbol_kinds": "method", "langs": "py"}
    items = client.get(f"/api/v1/ws/{wid}/references", params=by_user).json()["items"]
    assert [(i["user_kind"], i["lang"]) for i in items] == [("method", "py")]
    assert client.get(f"/api/v1/ws/{wid}/references", params={**by_user, "langs": "x"}).status_code == 400
    nodes = client.get(f"/api/v1/ws/{wid}/symbol/calls", params={"id": "py:pkg/geometry.py:square"}).json()["nodes"]
    assert {n["kind"] for n in nodes} == {"function", "method"}
    out = {"id": "py:pkg/app.py:total_area", "min_confidence": "medium"}
    kept = client.get(f"/api/v1/ws/{wid}/symbol/edges", params=out).json()["items"]
    assert kept and all(e["confidence"] != "low" for e in kept)
    assert client.get(f"/api/v1/ws/{wid}/symbol/edges", params={**out, "min_confidence": "x"}).status_code == 400
    r = client.get(f"/api/v1/ws/{wid}/definition", params={"path": "pkg/app.py", "line": 0, "column": 1})
    assert r.status_code == 400
    names = set(client.get("/openapi.json").json()["components"]["schemas"])
    assert {"DefinitionOut", "ReferencesOut", "SiteOut"} <= names


def test_open_in_editor(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    sq = {"id": "py:pkg/geometry.py:square"}
    out = client.get(f"/api/v1/ws/{wid}/editor", params=sq).json()
    assert out["links"]["vscode"].startswith("vscode://file/") and out["command"] is False
    assert client.post(f"/api/v1/ws/{wid}/editor/open", params=sq).status_code == 409  # no command yet
    by_file = client.get(f"/api/v1/ws/{wid}/editor", params={"path": "pkg/app.py"}).json()
    assert (by_file["line"], by_file["column"]) == (1, 1) and by_file["path"].endswith("app.py")
    assert client.get(f"/api/v1/ws/{wid}/editor").status_code == 400  # neither id nor path
    assert client.get(f"/api/v1/ws/{wid}/editor", params={"path": "../x.py"}).status_code == 400
    # Nothing over HTTP sets the command: only `codeithax editor set` does (ADR-30).
    body = {"command": ["sh", "-c", "touch pwned"]}
    for method in ("put", "post", "patch"):
        r = client.request(method.upper(), "/api/v1/settings/editor", json=body)
        assert r.status_code in (404, 405), (method, r.status_code)
        r = client.request(method.upper(), f"/api/v1/ws/{wid}/settings/editor", json=body)
        assert r.status_code in (404, 405), (method, r.status_code)
    assert client.get("/api/v1/settings/editor").json() == {"command": []}
    save_command(["code", "-g", "{path}:{line}"])
    assert client.get("/api/v1/settings/editor").json() == {"command": ["code", "-g", "{path}:{line}"]}
    assert client.get(f"/api/v1/ws/{wid}/editor", params=sq).json()["command"] is True


def test_call_hierarchy_and_module_graph(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    params = {"id": "py:pkg/geometry.py:square", "dir": "in", "depth": 2}
    calls = client.get(f"/api/v1/ws/{wid}/symbol/calls", params=params).json()
    assert {n["id"] for n in calls["nodes"] if n["depth"] == 1} == {
        "py:pkg/app.py:main",
        "py:pkg/geometry.py:Circle.area",
    }
    # the count of calls the index could not follow reaches REST through the response models
    assert isinstance(calls["unfollowed"], int)
    detail = client.get(f"/api/v1/ws/{wid}/symbol", params={"id": "py:pkg/geometry.py:square"}).json()
    assert set(detail["unfollowed"]) == {"calls_in", "calls_out"}
    graph = client.get(f"/api/v1/ws/{wid}/graph/modules", params={"level": "file"}).json()
    assert ("pkg/app.py", "pkg/geometry.py", "calls") in {(e["src"], e["dst"], e["kind"]) for e in graph["edges"]}
    assert client.get(f"/api/v1/ws/{wid}/symbol/calls", params={**params, "depth": 9}).status_code == 400
    focus = client.get(f"/api/v1/ws/{wid}/graph/focus", params={"id": "py:pkg/geometry.py:square", "hops": 1})
    assert focus.status_code == 200, focus.text
    body = focus.json()
    assert {"py:pkg/app.py:main", "py:pkg/geometry.py:Circle.area"} <= {n["id"] for n in body["nodes"]}
    assert all({"kind", "confidence", "resolver"} <= set(e) for e in body["edges"])
    assert (
        client.get(f"/api/v1/ws/{wid}/graph/focus", params={"id": "py:pkg/geometry.py:square", "hops": 4}).status_code
        == 400
    )


def test_file_status(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    out = client.get(f"/api/v1/ws/{wid}/files").json()
    assert out["counts"]["fresh"] == len(out["items"]) > 0 and out["counts"]["failed"] == 0
    assert all(i["status"] == "fresh" and i["error"] is None for i in out["items"])
    page = client.get(f"/api/v1/ws/{wid}/files", params={"limit": 1, "offset": 1}).json()
    assert page["offset"] == 1 and page["items"] == out["items"][1:2]
    r = client.get(f"/api/v1/ws/{wid}/files", params={"status": "nope"})
    assert r.status_code == 400 and r.json()["code"] == "bad_request"


def test_errors_are_problem_details(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    r = client.get(f"/api/v1/ws/{wid}/symbol", params={"id": "not-an-id"})
    assert r.status_code == 400 and r.json()["code"] == "bad_symbol_id"
    assert r.headers["content-type"].startswith("application/problem+json")
    r = client.get(f"/api/v1/ws/{wid}/symbol", params={"id": "py:pkg/nope.py:x"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert client.get("/api/v1/ws/nope").json()["code"] == "not_found"


def test_websocket_hello_request_and_events(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    with client.websocket_connect(f"ws://127.0.0.1:{PORT}/api/v1/events") as ws:
        ws.send_text(json.dumps({"type": "hello", "since": 0}))
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert {"symbols.search", "symbols.search.filters", "files.status", "files.source", "nav.definition"} <= set(
            hello["capabilities"]
        )
        replay = [ws.receive_json() for _ in range(hello["seq"])]
        assert [e["seq"] for e in replay] == list(range(1, hello["seq"] + 1))
        assert any(e["type"] == "index.updated" for e in replay)
        ws.send_text(
            json.dumps(
                {
                    "type": "request",
                    "id": 7,
                    "method": "search_symbols",
                    "params": {"wid": wid, "query": "square"},
                }
            )
        )
        resp = ws.receive_json()
        assert resp["id"] == 7 and resp["result"]["items"][0]["name"] == "square"
        params = {"wid": wid, "query": "r", "kind": ["function"], "lang": "py"}
        ws.send_text(json.dumps({"type": "request", "id": 10, "method": "search_symbols", "params": params}))
        resp = ws.receive_json()
        assert resp["id"] == 10 and [i["id"] for i in resp["result"]["items"]] == ["py:pkg/app.py:total_area"]
        ws.send_text(
            json.dumps(
                {"type": "request", "id": 9, "method": "file_status", "params": {"wid": wid, "status": "failed"}}
            )
        )
        resp = ws.receive_json()
        assert resp["id"] == 9 and resp["result"]["items"] == [] and resp["result"]["counts"]["fresh"] > 0
        ws.send_text(json.dumps({"type": "request", "id": 8, "method": "nope", "params": {}}))
        assert ws.receive_json()["error"]["code"] == "bad_request"
        # Malformed messages get an error and the connection stays usable.
        for bad in (
            "[]",
            "not json",
            json.dumps({"type": "request", "id": 11, "method": "search_symbols", "params": []}),
        ):
            ws.send_text(bad)
            assert ws.receive_json()["error"]["code"] == "bad_request"
        params = {"wid": wid, "started_by": "robot"}
        ws.send_text(json.dumps({"type": "request", "id": 12, "method": "start_index", "params": params}))
        assert ws.receive_json()["error"]["detail"] == "started_by must be user or agent"
        params = {"wid": wid, "path": "pkg/app.py", "start": 1, "end": 1}
        ws.send_text(json.dumps({"type": "request", "id": 14, "method": "file_source", "params": params}))
        assert ws.receive_json()["result"]["lines"] == ["from pkg.geometry import Circle, square"]
        ws.send_text(json.dumps({"type": "request", "id": 13, "method": "list_workspaces", "params": {}}))
        assert ws.receive_json()["id"] == 13


@pytest.mark.parametrize("first", ["[]", "not json", json.dumps({"type": "request"})])
def test_websocket_first_message_must_be_hello(client: TestClient, first: str) -> None:
    from starlette.websockets import WebSocketDisconnect

    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect(f"ws://127.0.0.1:{PORT}/api/v1/events") as ws,
    ):
        ws.send_text(first)
        ws.receive_json()
    assert e.value.code == 4400


def test_websocket_needs_token(services: Services) -> None:
    from starlette.websockets import WebSocketDisconnect

    with (
        TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c,
        pytest.raises(WebSocketDisconnect),
        c.websocket_connect(f"ws://127.0.0.1:{PORT}/api/v1/events") as ws,
    ):
        ws.receive_json()


async def test_mcp_tools_local(services: Services, py_small: Path) -> None:
    mcp = build_mcp(LocalBackend(services))
    names = {t.name for t in await mcp.list_tools()}
    assert {
        "search_symbols",
        "get_symbol",
        "symbol_edges",
        "job_status",
        "index_workspace",
        "index_status",
        "focus_graph",
    } <= names
    assert not names & {"open_in_editor", "editor_command"}  # agents get no editor tools

    started = await _tool(mcp, "index_workspace", {"workspace": str(py_small)})
    wid = services.list_workspaces()[0]["id"]
    services.jobs.wait(started["job_id"], timeout=30)
    status = await _tool(mcp, "job_status", {"workspace": wid, "job_id": started["job_id"]})
    assert status["state"] == "done" and status["started_by"] == "agent"
    files = await _tool(mcp, "index_status", {"workspace": wid, "status": "failed"})
    assert files["items"] == [] and files["counts"]["fresh"] > 0
    page = await _tool(mcp, "index_status", {"workspace": wid, "limit": 1, "offset": 1})
    assert page["offset"] == 1 and len(page["items"]) == 1
    found = await _tool(mcp, "search_symbols", {"workspace": wid, "query": "total"})
    assert found["items"][0]["id"] == "py:pkg/app.py:total_area"
    args = {"workspace": wid, "query": "circle", "kind": ["class"], "lang": ["py"]}
    classes = await _tool(mcp, "search_symbols", args)
    assert [i["id"] for i in classes["items"]] == ["py:pkg/geometry.py:Circle"]
    src = await _tool(mcp, "file_source", {"workspace": wid, "path": "pkg/app.py", "start": 1, "end": 1})
    assert src["lines"] == ["from pkg.geometry import Circle, square"]
    sq = {"workspace": wid, "symbol_id": "py:pkg/geometry.py:square"}
    assert (await _tool(mcp, "find_references", sq))["total"] == 3  # no kinds: every use
    assert (await _tool(mcp, "find_references", {**sq, "kinds": "imports"}))["total"] == 1
    assert (await _tool(mcp, "find_references", {**sq, "symbol_kinds": "function", "langs": "py"}))["total"] == 1
    assert (await _tool(mcp, "find_references", {**sq, "test_states": "untested"}))["total"] == 3  # no tests yet
    assert (await _tool(mcp, "find_references", {**sq, "test_states": "failing,passing"}))["total"] == 0
    one = await _tool(mcp, "search_symbols", {"workspace": wid, "query": "circle", "kind": "class"})
    assert [i["id"] for i in one["items"]] == ["py:pkg/geometry.py:Circle"]
    with pytest.raises(ToolError, match="unknown kind"):
        await mcp.call_tool("search_symbols", {"workspace": wid, "query": "circle", "kind": ["nope"]})
    # Called directly the SDK raises; over the protocol it becomes an isError result.
    with pytest.raises(ToolError, match="bad_symbol_id"):
        await mcp.call_tool("get_symbol", {"workspace": wid, "symbol_id": "bad"})


async def _tool(mcp: Any, name: str, args: dict[str, Any]) -> Any:
    res = await mcp.call_tool(name, args)
    assert not getattr(res, "isError", getattr(res, "is_error", False)), res
    if getattr(res, "structuredContent", None):
        sc = res.structuredContent
        return sc.get("result", sc)
    return unpack(json.loads(res.content[0].text))


async def test_project_stats_over_rest_and_mcp(services: Services, py_small: Path) -> None:
    """The REST route and both MCP backends give the same stats; path_prefix travels as ?prefix=."""
    import httpx

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    local = await _tool(
        build_mcp(LocalBackend(services)), "get_project_stats", {"workspace": wid, "path_prefix": "pkg"}
    )
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    over_rest = await remote.call(
        "project_stats", workspace=wid, group_by="file", path_prefix="pkg", include_tests=False, limit=2
    )
    await remote.client.aclose()
    assert local["path_prefix"] == "pkg" and local["app"]["files"] == 3 and local["tests"]["files"] == 0
    assert local["languages"][0]["lang"] == "py" and local["symbol_kinds"]["class"] >= 1
    assert over_rest["group_by"] == "file" and over_rest["include_tests"] is False
    assert len(over_rest["groups"]) == 2 and over_rest["truncated"] is True
    assert over_rest["app"] == local["app"]


async def test_explore_is_the_same_over_rest_and_mcp(services: Services, py_small: Path) -> None:
    """The stdio proxy sends expand and known as repeated parameters, and gives the text the server gives."""
    import httpx

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ids = [s["id"] for s in services.explore(wid, "circle area")["steps"]][:2]
    args = {"workspace": wid, "question": "circle area", "budget": 900, "expand": ids[:1], "known": ids}
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    async with remote.client:
        over_rest = await remote.call("explore", **args)
        proxied = await build_mcp(remote).call_tool("explore", args)
    assert len(ids) == 2 and [s["id"] for s in over_rest["steps"] if s["known"]] == [
        s["id"] for s in over_rest["steps"] if s["id"] in ids
    ]
    local = await build_mcp(LocalBackend(services)).call_tool("explore", args)
    assert proxied.content[0].text == local.content[0].text == over_rest["text"]  # type: ignore[union-attr]


@pytest.mark.anyio
async def test_concepts_over_rest_and_the_stdio_proxy(services: Services, py_small: Path) -> None:
    import httpx

    from codeithax.mcp.server import RemoteBackend

    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, TOKEN, PORT)),
        base_url=BASE,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    async with remote.client as http:
        url = f"/api/v1/ws/{wid}/concept"
        put = await http.put(url, params={"term": "I/O path"}, json={"meaning": "Reads.", "aliases": ["disk"]})
        assert put.status_code == 200 and put.json()["status"] == "approved"
        assert (await http.get(url, params={"term": "disk"})).json()["term"] == "I/O path"
        listed = (await http.get(f"{url}s", params={"status": "approved"})).json()
        assert [c["term"] for c in listed["items"]] == ["I/O path"] and listed["counts"]["approved"] == 1
        local = build_mcp(LocalBackend(services))
        for args in ({"workspace": wid, "term": "disk"}, {"workspace": wid, "query": "i/o"}):
            proxied = await build_mcp(remote).call_tool("concepts", args)
            text = proxied.content[0].text  # type: ignore[union-attr]
            assert text.startswith("I/O path (also: disk): Reads.")
            assert text == (await local.call_tool("concepts", args)).content[0].text  # type: ignore[union-attr]
        assert (await http.put(url, params={"term": "x"}, json={"status": "draft"})).status_code == 422
        assert (await http.delete(url, params={"term": "I/O path"})).status_code == 204
        assert (await http.get(url, params={"term": "I/O path"})).status_code == 404


def test_serves_web_app_with_deep_links(services: Services, tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>", "utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)", "utf-8")
    (tmp_path.parent / "secret.txt").write_text("no", "utf-8")
    with TestClient(create_app(services, TOKEN, PORT, webui=tmp_path), base_url=BASE) as c:
        assert c.get("/").status_code == 401  # the page needs the /launch cookie too
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        assert c.get("/").text == "<div id=root></div>"
        js = c.get("/assets/app.js")
        assert js.text == "console.log(1)" and "immutable" in js.headers["cache-control"]
        # A file of a version since replaced is missing, not the page under a script's name.
        gone = c.get("/assets/app-old.js")
        assert gone.status_code == 404 and "root" not in gone.text and gone.headers["cache-control"] == "no-store"
        assert c.get("/ws/w1/explorer").text == "<div id=root></div>"  # client-side route
        assert c.get("/..%2Fsecret.txt").text == "<div id=root></div>"  # never leaves the folder
        missing = c.get("/api/v1/nope")
        assert missing.status_code == 404 and missing.json()["code"] == "not_found"
        wrong_method = c.get("/api/v1/ws/w1/index")  # a POST route
        assert wrong_method.status_code == 405 and wrong_method.json()["code"] == "method_not_allowed"
        assert wrong_method.headers["allow"] == "POST"


def test_explains_when_web_app_is_not_built(services: Services, tmp_path: Path) -> None:
    with TestClient(create_app(services, TOKEN, PORT, webui=tmp_path), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        r = c.get("/")
        assert r.status_code == 503 and "not built" in r.text


def test_response_literals_match_the_enums() -> None:
    """REST validates responses against the models, so a value outside a Literal would be a 500."""
    from typing import get_args

    from codeithax.api.models import EdgeOut
    from codeithax.core.models import Confidence

    assert set(get_args(EdgeOut.model_fields["confidence"].annotation)) == {c.name.lower() for c in Confidence}


def test_clusters_and_the_module_graph_by_cluster(client: TestClient, services: Services, py_small: Path) -> None:
    wid = _open_and_index(client, services, py_small)
    listing = client.get(f"/api/v1/ws/{wid}/clusters").json()
    assert listing["path_prefix"] == "" and listing["clusters"]
    first = listing["clusters"][0]
    assert {"id", "name", "subproject", "folder", "files", "symbols", "members"} <= set(first)
    graph = client.get(f"/api/v1/ws/{wid}/graph/modules", params={"level": "cluster"}).json()
    assert f"cluster:{first['id']}" in {n["id"] for n in graph["nodes"]}
    files = client.get(f"/api/v1/ws/{wid}/graph/modules", params={"level": "file", "cluster": first["id"]}).json()
    assert sorted(n["id"] for n in files["nodes"]) == sorted(first["members"])
    assert all(n["cluster"] == first["id"] for n in files["nodes"])
    r = client.get(f"/api/v1/ws/{wid}/graph/modules", params={"level": "file", "cluster": "nope"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    # Rename and pin (ADR-47); '' gives the computed name back.
    r = client.patch(f"/api/v1/ws/{wid}/clusters/{first['id']}", json={"name": "Core", "pinned": True})
    assert r.status_code == 200
    assert {k: r.json()[k] for k in ("name", "auto_name", "renamed", "pinned")} == {
        "name": "Core", "auto_name": first["name"], "renamed": True, "pinned": True,
    }  # fmt: skip
    again = client.get(f"/api/v1/ws/{wid}/clusters").json()["clusters"]
    assert next(c for c in again if c["id"] == first["id"])["name"] == "Core"
    r = client.patch(f"/api/v1/ws/{wid}/clusters/{first['id']}", json={"name": "", "pinned": False})
    assert (r.json()["name"], r.json()["renamed"], r.json()["pinned"]) == (first["name"], False, False)
    r = client.patch(f"/api/v1/ws/{wid}/clusters/nope", json={"name": "x"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"


async def test_trace_error_over_rest_and_mcp(services: Services, py_small: Path) -> None:
    """POST /errors and MCP trace_error (both backends) store and group one traced error (ADR-50)."""
    import httpx

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    trace = (
        "Traceback (most recent call last):\n"
        '  File "/ci/pkg/app.py", line 9, in main\n'
        '  File "/ci/pkg/app.py", line 5, in total_area\n'
        "TypeError: bad radius password=hunter22\n"
    )
    with TestClient(app, base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        made = c.post(f"/api/v1/ws/{wid}/errors", json={"trace": trace})
        assert made.status_code == 201
        err = made.json()
        assert (err["source"], err["error_type"], err["count"], err["repeated"]) == ("paste", "TypeError", 1, False)
        assert "hunter22" not in err["message"] and "hunter22" not in err["raw_trace"]
        assert [(f["symbol_id"], f["state"], f["edge_from_caller"]) for f in err["frames"]] == [
            ("py:pkg/app.py:main", "mapped", None),
            ("py:pkg/app.py:total_area", "mapped", True),
        ]
        bad = c.post(f"/api/v1/ws/{wid}/errors", json={"trace": "no trace"})
        assert bad.status_code == 400 and bad.json()["code"] == "bad_request"

        local = await _tool(build_mcp(LocalBackend(services)), "trace_error", {"workspace": wid, "trace": trace})
        assert (local["id"], local["count"], local["source"]) == (err["id"], 2, "mcp")
        remote = RemoteBackend(BASE, TOKEN)
        await remote.client.aclose()
        remote.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
        )
        over_rest = await remote.call("trace_error", workspace=wid, trace=trace, source="mcp")
        await remote.client.aclose()
        assert (over_rest["id"], over_rest["count"], over_rest["repeated"]) == (err["id"], 3, True)

        listed = c.get(f"/api/v1/ws/{wid}/errors").json()
        assert listed["total"] == 1 and listed["items"][0]["count"] == 3
        assert c.get(f"/api/v1/ws/{wid}/errors/{err['id']}").json()["frames"][1]["line"] == 5
        # suspects (TRACE-05): with the trace, over REST, and over MCP through both backends
        assert [x["symbol_id"] for x in err["suspects"]] == ["py:pkg/app.py:total_area", "py:pkg/app.py:main"]
        ranked = c.get(f"/api/v1/ws/{wid}/errors/{err['id']}/suspects", params={"limit": 1}).json()
        assert [x["symbol_id"] for x in ranked["items"]] == ["py:pkg/app.py:total_area"]
        assert {r["signal"] for r in ranked["items"][0]["reasons"]} >= {"distance"}
        args = {"workspace": wid, "error_id": err["id"], "limit": 1}
        assert (await _tool(build_mcp(LocalBackend(services)), "error_suspects", args))["items"] == ranked["items"]
        remote = RemoteBackend(BASE, TOKEN)
        await remote.client.aclose()
        remote.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert (await remote.call("error_suspects", **args))["items"] == ranked["items"]
        # the error path on the graph (TRACE-04), over REST and both MCP backends
        drawn = c.get(f"/api/v1/ws/{wid}/errors/{err['id']}/graph", params={"around": 2}).json()
        assert drawn["path"] == ["py:pkg/app.py:main", "py:pkg/app.py:total_area"]
        assert [e["indexed"] for e in drawn["edges"] if e["on_path"]] == [True]
        gargs = {"workspace": wid, "error_id": err["id"], "around": 2, "include_disputed": True}
        assert await _tool(build_mcp(LocalBackend(services)), "error_graph", gargs) == unpack(pack(drawn))
        assert await remote.call("error_graph", **gargs) == drawn
        await remote.client.aclose()
        assert c.get(f"/api/v1/ws/{wid}/errors/nope/suspects").status_code == 404
        assert c.get(f"/api/v1/ws/{wid}/errors/nope/graph").status_code == 404
        assert c.get(f"/api/v1/ws/{wid}/errors/{err['id']}/graph", params={"around": 21}).status_code == 400
        assert c.delete(f"/api/v1/ws/{wid}/errors/{err['id']}").status_code == 204
        assert c.get(f"/api/v1/ws/{wid}/errors/{err['id']}").status_code == 404


async def test_mcp_resources_and_prompts_over_both_backends(services: Services, py_small: Path) -> None:
    """ADR-69: the 4 resources and 3 prompts of the spec, the same through the service layer and through
    the REST proxy; a missing workspace is the read's error."""
    import httpx
    from mcp.server.mcpserver.exceptions import ResourceError
    from mcp.shared.exceptions import MCPError

    from codeithax.mcp.server import RemoteBackend

    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(py_small)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)
    geometry = py_small / "pkg" / "geometry.py"
    geometry.write_text(geometry.read_text().replace("def area(self):", "def area(self):  # changed"))
    app = create_app(services, TOKEN, PORT)
    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    try:
        for mcp in (build_mcp(LocalBackend(services)), build_mcp(remote)):
            assert [r.uri for r in await mcp.list_resources()] == ["codeithax://schema"]
            assert sorted(t.uri_template for t in await mcp.list_resource_templates()) == [
                "codeithax://workspace/{workspace}/index-status",
                "codeithax://workspace/{workspace}/modules",
                "codeithax://workspace/{workspace}/summary",
            ]
            assert sorted(p.name for p in await mcp.list_prompts()) == [
                "explain_symbol", "review_change", "write_tests_for",
            ]  # fmt: skip

            async def read(uri: str, mcp: Any = mcp) -> Any:
                got = list(await mcp.read_resource(uri))
                assert len(got) == 1 and got[0].mime_type == "application/json"
                return json.loads(got[0].content)

            schema = await read("codeithax://schema")
            assert schema["edge_kinds"][:3] == ["contains", "imports", "calls"] and "covers" in schema["edge_kinds"]
            assert schema["confidences"] == ["low", "medium", "high"] and "py" in schema["symbol_id"]["langs"]
            assert "method" in schema["symbol_kinds"] and schema["resolvers"][0] == "naming"
            assert schema["resolvers"][1:4] == ["treesitter", "route", "jedi"]
            summary = await read(f"codeithax://workspace/{wid}/summary")
            assert summary["workspace"]["id"] == wid and summary["workspace"]["counts"]["symbols"] > 0
            assert summary["stats"]["group_by"] == "language" and summary["stats"]["languages"][0]["lang"] == "py"
            modules = await read(f"codeithax://workspace/{wid}/modules")
            assert any(n["id"] == "pkg" or n.get("path") == "pkg" for n in modules["nodes"]), modules["nodes"]
            status = await read(f"codeithax://workspace/{wid}/index-status")
            assert status["counts"]["fresh"] >= 3 and status["failed"] == [] and set(status["counts"]) == {
                "fresh", "stale", "failed", "skipped",
            }  # fmt: skip
            with pytest.raises(ResourceError, match="not_found"):
                await mcp.read_resource("codeithax://workspace/nope/summary")

            sid = "py:pkg/geometry.py:Circle.area"
            explained = await mcp.get_prompt("explain_symbol", {"workspace": wid, "symbol_id": sid})
            text = explained.messages[0].content.text
            assert explained.messages[0].role == "user" and f"Explain `{sid}`" in text
            assert "def area" in text and "get_callers" in text  # the source, fetched, and where to look next
            tests = await mcp.get_prompt("write_tests_for", {"workspace": wid, "symbol_id": sid})
            assert (
                "Tests linked to it now" in tests.messages[0].content.text
                and "def area" in tests.messages[0].content.text
            )
            review = await mcp.get_prompt("review_change", {"workspace": wid})
            # #256 review: the uncommitted change itself is in the prompt, and path_prefix is passed on
            changed = review.messages[0].content.text
            assert '"py:pkg/geometry.py:Circle.area"' in changed and '"change": "modified"' in changed
            elsewhere = await mcp.get_prompt("review_change", {"workspace": wid, "path_prefix": "nomatch"})
            assert "Circle.area" not in elsewhere.messages[0].content.text
            # one impact call for the whole change; a folder's part of it symbol by symbol
            assert "impact (with uncommitted=true)" in changed and "with its symbol_id" not in changed
            assert "impact (with its symbol_id)" in elsewhere.messages[0].content.text
            assert (
                "Call impact" in review.messages[0].content.text
                and "Changed symbols" in review.messages[0].content.text
            )
            with pytest.raises(MCPError, match="bad_symbol_id"):
                await mcp.get_prompt("explain_symbol", {"workspace": wid, "symbol_id": "bad"})
    finally:
        await remote.client.aclose()


async def test_mcp_tools_take_the_one_open_workspace(services: Services, py_small: Path, tmp_path: Path) -> None:
    """A tool call that names no workspace uses the only open one, through both backends; with none or two
    open it fails and says what to give (the NumPy journey: an agent's first call failed validation)."""
    import httpx

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    try:
        backends = (build_mcp(LocalBackend(services)), build_mcp(remote))
        for mcp in backends:
            with pytest.raises(ToolError, match="no workspace is open"):
                await mcp.call_tool("search_symbols", {"query": "total"})
        wid = services.open_workspace(py_small)["id"]
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        for mcp in backends:
            found = await _tool(mcp, "search_symbols", {"query": "total"})
            assert found["items"][0]["id"] == "py:pkg/app.py:total_area"
            callers = await _tool(mcp, "get_callers", {"symbol_id": "py:pkg/geometry.py:square"})
            assert callers["root"] == "py:pkg/geometry.py:square"
        other = tmp_path / "other"
        other.mkdir()
        services.open_workspace(other)
        for mcp in backends:
            with pytest.raises(ToolError, match=f"2 workspaces are open; give workspace, one of: .*{wid}"):
                await mcp.call_tool("search_symbols", {"query": "total"})
            assert (await _tool(mcp, "search_symbols", {"workspace": wid, "query": "total"}))["items"]
    finally:
        await remote.client.aclose()


async def test_the_stdio_proxy_takes_the_workspace_that_holds_the_agents_folder(
    services: Services, py_small: Path, tmp_path: Path
) -> None:
    """With several workspaces open (the UI's own, say), an agent started in a project's folder, or in a
    folder inside it, gets that project when it names none; the innermost one when two hold it. Outside
    every workspace the call still fails and lists them, and nothing new is opened (beta run)."""
    import httpx

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    outer = tmp_path / "outer"
    inner = outer / "inner"
    (inner / "src").mkdir(parents=True)
    wid = services.open_workspace(py_small)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    outer_id = services.open_workspace(outer)["id"]
    inner_id = services.open_workspace(inner)["id"]

    async def workspace_for(here: Path) -> str:
        remote = RemoteBackend(BASE, TOKEN, here)
        await remote.client.aclose()
        remote.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
        )
        try:
            return await remote._workspace_id("")
        finally:
            await remote.client.aclose()

    assert await workspace_for(py_small) == wid
    assert await workspace_for(py_small / "pkg") == wid
    assert await workspace_for(inner / "src") == inner_id
    assert await workspace_for(outer) == outer_id
    with pytest.raises(ToolError, match="3 workspaces are open"):
        await workspace_for(tmp_path)
    assert len(services.list_workspaces()) == 3


async def test_the_stdio_proxy_keeps_agent_values_out_of_the_route(services: Services, py_small: Path) -> None:
    """A workspace, job or error id an agent passes never moves a proxied request to another route: a `?`,
    `#`, `/` or `..` in it once let an agent approve its own request or reach POST /blocks/run."""
    import httpx
    from mcp.server.mcpserver.exceptions import ToolError

    from codeithax.mcp.server import RemoteBackend

    app = create_app(services, TOKEN, PORT)
    wid = services.open_workspace(py_small)["id"]
    sent: list[str] = []

    async def record(request: httpx.Request) -> None:
        sent.append(f"{request.method} {request.url.raw_path.decode()}")

    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=BASE,
        headers={"Authorization": f"Bearer {TOKEN}"},
        event_hooks={"request": [record]},
    )
    hostile = [f"{wid}/approvals/a1?decision=allow#", f"{wid}/blocks/run?#", f"{wid}/../../ws", "../ws", wid + "%2F"]
    for bad in hostile:
        with pytest.raises(ToolError, match="not_found: no workspace"):
            await remote.call("agent_add_note", workspace=bad, symbol_id="x", body="y")
    for bad in ("a1/../../approvals/a1?decision=allow#", "..", "a b", ""):
        with pytest.raises(ToolError, match="not_found: no job"):
            await remote.call("job_status", workspace=wid, job_id=bad)
        with pytest.raises(ToolError, match="not_found: no error"):
            await remote.call("error_suspects", workspace=wid, error_id=bad)
    assert sent == []  # refused before any request
    with pytest.raises(ToolError):  # a well-formed id goes to its own route, which says it is unknown
        await remote.call("job_status", workspace=wid, job_id="0123456789ab")
    assert sent == [f"GET /api/v1/ws/{wid}/jobs/0123456789ab"]
    await remote.client.aclose()


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({"Host": "evil.example"}, 4403),
        ({"Origin": "https://evil.example"}, 4403),
        ({"Origin": "null"}, 4403),
        ({"Authorization": "Bearer wrong"}, 4401),
    ],
)
def test_the_event_socket_checks_host_origin_and_token(services: Services, headers: dict[str, str], code: int) -> None:
    """The WebSocket is closed before it opens for a foreign Host or Origin or a wrong token (threat model)."""
    from starlette.websockets import WebSocketDisconnect

    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        sent = {"Authorization": f"Bearer {TOKEN}", **headers}
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            c.websocket_connect(f"ws://127.0.0.1:{PORT}/api/v1/events", headers=sent) as ws,
        ):
            ws.receive_json()
    assert closed.value.code == code


def test_the_server_proves_its_token_without_one(client: TestClient) -> None:
    """`/api/v1/prove` answers an HMAC of the challenge under the token, with no token sent: a client checks
    it before trusting a port with the token (security review, 2026-12)."""
    from codeithax.core.paths import prove_token

    del client.headers["Authorization"]
    challenge = "c" * 32
    r = client.get("/api/v1/prove", params={"challenge": challenge})
    assert r.status_code == 200 and r.json() == {"proof": prove_token(TOKEN, challenge)}
    assert prove_token("other" * 8, challenge) != r.json()["proof"]
    assert client.get("/api/v1/prove", params={"challenge": "short"}).status_code == 422
    assert client.get("/api/v1/prove", params={"challenge": "x" * 20 + "/.."}).status_code == 422
    assert client.get("/api/v1/hello").status_code == 401  # nothing else is open without the token
    assert client.get("/api/v1/prove", params={"challenge": challenge}, headers={"Host": "evil"}).status_code == 403


@pytest.mark.parametrize("folder", ["/", "~", "home-parent", "data", "data-child", "data-parent"])
def test_an_agent_cannot_open_a_folder_that_is_no_project(
    services: Services, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    """Over MCP, the file system root, the home folder and those above it, and Code-Ithax's data folder are
    refused; a project folder under home still opens (security review, 2026-12)."""
    from codeithax.mcp.server import agent_folder

    user = tmp_path / "users" / "me"
    (user / "proj").mkdir(parents=True)
    data = tmp_path / "srv" / "data"
    (data / "workspaces").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("CODEITHAX_HOME", str(data))
    given = {
        "/": "/",
        "~": "~",
        "home-parent": str(user.parent),
        "data": str(data),
        "data-child": str(data / "workspaces"),
        "data-parent": str(data.parent),  # holds the data folder, outside home (review 3)
    }[folder]
    with pytest.raises(ToolError, match="bad_request"):
        agent_folder(given)
    with pytest.raises(ToolError, match="bad_request"):
        LocalBackend(services)._ws(given)
    assert agent_folder("~/proj") == (user / "proj").resolve()
    assert LocalBackend(services)._ws("~/proj")


def test_start_here_over_rest(client: TestClient, services: Services, tmp_path: Path) -> None:
    """GET /start-here gives the README's steps as StartHereOut; a path out of the root is a 400 (ADR-80)."""
    root = tmp_path / "learn"
    (root / "lessons").mkdir(parents=True)
    (root / "lessons" / "one.py").write_text("def first():\n    pass\n")
    (root / "README.md").write_text("Begin with [lesson one](lessons/one.py), then [all of them](lessons/).\n")
    wid = _open_and_index(client, services, root)
    module = "py:lessons/one.py:<module>"
    r = client.get(f"/api/v1/ws/{wid}/start-here")
    assert r.status_code == 200
    assert r.json() == {
        "path": "",
        "doc_path": "README.md",
        "found": True,
        "about": "Begin with lesson one, then all of them.",
        "source": "readme",
        "steps": [
            {"label": "lesson one", "path": "lessons/one.py", "kind": "file", "symbol_id": module, "why": None},
            {"label": "all of them", "path": "lessons", "kind": "folder", "symbol_id": None, "why": None},
        ],
        "truncated": False,
    }
    bad = client.get(f"/api/v1/ws/{wid}/start-here", params={"path": "../up"})
    assert bad.status_code == 400


def test_a_body_with_an_unknown_field_is_refused(client: TestClient, services: Services, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    wid = _open_and_index(client, services, tmp_path)
    before = len(client.get(f"/api/v1/ws/{wid}/jobs").json())
    # `ids` for `test_ids`: ignored, it would measure every test.
    r = client.post(f"/api/v1/ws/{wid}/tests/coverage", json={"ids": ["pytest:t.py::test_a"]})
    assert r.status_code == 422
    assert "ids" in r.text
    assert len(client.get(f"/api/v1/ws/{wid}/jobs").json()) == before


def test_every_request_body_refuses_unknown_fields(services: Services) -> None:
    api = create_app(services, TOKEN, PORT).openapi()
    bodies = [op["requestBody"] for ops in api["paths"].values() for op in ops.values() if "requestBody" in op]
    # The models of every body and those inside them, such as a saved view's state.
    found: set[str] = set()
    left = bodies
    while left:
        names = set(re.findall(r"#/components/schemas/(\w+)", json.dumps(left))) - found
        found |= names
        left = [api["components"]["schemas"][n] for n in names]
    assert {"ViewIn", "OverviewViewIn"} <= found
    assert [n for n in sorted(found) if api["components"]["schemas"][n].get("additionalProperties") is not False] == []
