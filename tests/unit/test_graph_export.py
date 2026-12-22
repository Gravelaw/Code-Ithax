"""Graph export (WS-03, ADR-67): the focus and module graphs as JSON, GraphML, DOT and Mermaid."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import networkx as nx
import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core.errors import CodeIthaxError
from codeithax.graph import export
from codeithax.index.indexer import index_workspace
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp
from codeithax.services.core import Services

FILES = {
    "app/__init__.py": "",
    "app/main.py": "from app.service import handle\n\ndef main():\n    handle()\n",
    "app/service.py": "def handle():\n    check()\n\ndef check():\n    handle()\n",
}
MAIN = "py:app/main.py:main"
DOT_STRING = r'"(?:[^"\\\n]|\\.)*"'


@pytest.fixture
def graph(tmp_path: Path) -> Iterator[tuple[Services, str]]:
    root = tmp_path / "p"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    yield services, wid
    services.close()


def test_every_format_holds_the_focus_graph(graph: tuple[Services, str]) -> None:
    services, wid = graph
    focus = services.focus_graph(wid, MAIN, 2)
    ids = {n["id"] for n in focus["nodes"]}
    pairs = {(e["src"], e["dst"]) for e in focus["edges"]}
    assert "py:app/service.py:check" in ids and (MAIN, "py:app/service.py:handle") in pairs

    out = services.export_graph(wid, "focus", "json", MAIN)
    assert (out["filename"], out["media_type"], out["nodes"], out["truncated"]) == (
        "main.json", "application/json", len(ids), False
    )  # fmt: skip
    back = json.loads(out["text"])
    assert {n["id"] for n in back["nodes"]} == ids and back["root"] == MAIN

    g = nx.read_graphml(io.BytesIO(services.export_graph(wid, "focus", "graphml", MAIN)["text"].encode()))
    assert set(g.nodes) == ids and set(g.edges()) == pairs
    assert g.nodes["py:app/main.py:<module>"]["label"] == "app/main.py"
    assert g.nodes[MAIN]["label"] == "main" and g.nodes[MAIN]["kind"] == "function" and g.nodes[MAIN]["hop"] == 0

    dot = services.export_graph(wid, "focus", "dot", MAIN)["text"]
    assert dot.startswith("digraph codeithax {") and dot.endswith("}\n")
    assert {(a, b) for a, b in re.findall(rf"({DOT_STRING}) -> ({DOT_STRING})", dot)} == {
        (f'"{a}"', f'"{b}"') for a, b in pairs
    }

    mermaid = services.export_graph(wid, "focus", "mermaid", MAIN)["text"]
    names = dict(re.findall(r'^  (n\d+)\["([^"]*)"\]$', mermaid, re.M))
    assert sorted(names.values()) == sorted(export._mermaid_text(export._label(n)) for n in focus["nodes"])
    arrows = re.findall(r'^  (n\d+) -->\|"[^"]*"\| (n\d+)$', mermaid, re.M)
    assert len(arrows) == len(pairs)


def test_the_module_graph_and_refusals(graph: tuple[Services, str]) -> None:
    services, wid = graph
    out = services.export_graph(wid, "modules", "dot", path_prefix="app", level="file")
    assert out["filename"] == "app.dot" and out["media_type"] == "text/vnd.graphviz"
    assert '  "app/main.py" -> "app/service.py" [label="calls"];' in out["text"].splitlines()
    assert '  "app/main.py" [label="app/main.py"];' in out["text"].splitlines()
    assert services.export_graph(wid, "modules", "mermaid")["filename"] == "modules.mmd"
    for args, detail in (
        (("focus", "svg", MAIN), "format must be"),
        (("tree", "json", MAIN), "view must be"),
        (("focus", "json", ""), "needs a symbol id"),
    ):
        with pytest.raises(CodeIthaxError, match=detail) as e:
            services.export_graph(wid, *args)
        assert e.value.code == "bad_request"
    with pytest.raises(CodeIthaxError) as missing:
        services.export_graph(wid, "focus", "json", "py:app/main.py:nope")
    assert missing.value.code == "not_found"


NASTY = 'a"b\\\n<script>]|`#{x}'


def _hand_built(truncated: bool = True) -> dict[str, Any]:
    return {
        "root": "x",
        "truncated": truncated,
        "nodes": [
            {"id": "py:b.py:z", "name": NASTY, "kind": "function", "path": "b.py", "parent": None, "hop": 1},
            {"id": 'py:a.py:"q"', "name": "q", "kind": "class", "path": "a.py", "parent": None, "hop": 0},
        ],
        "edges": [
            {"src": 'py:a.py:"q"', "dst": "py:b.py:z", "kind": "calls", "confidence": "low", "disputed": True},
            {"src": "py:b.py:z", "dst": "py:gone.py:w", "kind": "calls", "confidence": "low", "disputed": False},
        ],
    }


def test_names_from_the_code_cannot_break_out_of_any_format() -> None:
    g = _hand_built()
    dot = export.to_dot(g)
    for line in dot.splitlines()[3:-1]:  # every node and edge line is quoted strings and attributes only
        assert re.fullmatch(
            rf"  (// .*|{DOT_STRING}( -> {DOT_STRING})? \[label={DOT_STRING}(, style=dashed)?\];)", line
        )
    assert "style=dashed" in dot and "// truncated" in dot and "gone" not in dot

    mermaid = export.to_mermaid(g)
    for label in re.findall(r'"([^"]*)"', mermaid):
        assert not set(label) & set('"<>|[]{}`\n\\'), label
    assert "#34;" in mermaid and "-.->" in mermaid and "%% truncated" in mermaid and "gone" not in mermaid

    back = nx.read_graphml(io.BytesIO(export.to_graphml(g).encode()))
    assert back.nodes["py:b.py:z"]["label"] == NASTY and back.graph["truncated"] is True
    assert list(back.edges(data="disputed")) == [('py:a.py:"q"', "py:b.py:z", True)]

    assert [e["dst"] for e in json.loads(export.to_json(g))["edges"]] == ["py:b.py:z"]


def test_graphml_holds_file_names_with_control_characters() -> None:
    g = {"truncated": False, "nodes": [{"id": "d/a\x01b.py", "files": 1}, {"id": "d/c.py", "files": 1}],
         "edges": [{"src": "d/a\x01b.py", "dst": "d/c.py", "kind": "imports", "count": 2}]}  # fmt: skip
    back = nx.read_graphml(io.BytesIO(export.to_graphml(g).encode()))
    assert set(back.nodes) == {"d/a\ufffdb.py", "d/c.py"} and back.nodes["d/c.py"]["label"] == "d/c.py"
    assert list(back.edges(data="count")) == [("d/a\ufffdb.py", "d/c.py", 2)]


def test_the_same_graph_gives_the_same_text_whatever_the_order() -> None:
    a, b = _hand_built(), _hand_built()
    b["nodes"].reverse()
    b["edges"].reverse()
    for fmt in export.FORMATS:
        assert export.export(a, fmt) == export.export(b, fmt), fmt


async def test_rest_and_mcp(graph: tuple[Services, str]) -> None:
    services, wid = graph
    with TestClient(create_app(services, "t" * 40, 47123), base_url="http://127.0.0.1:47123") as c:
        c.headers["Authorization"] = "Bearer " + "t" * 40
        r = c.get(f"/api/v1/ws/{wid}/graph/export", params={"id": MAIN, "format": "graphml", "hops": 1})
        assert r.status_code == 200 and r.json()["filename"] == "main.graphml" and r.json()["nodes"] == 2
        r = c.get(f"/api/v1/ws/{wid}/graph/export", params={"view": "modules", "format": "pdf"})
        assert r.status_code == 400 and r.json()["code"] == "bad_request"

    res = await build_mcp(LocalBackend(services)).call_tool(
        "export_graph", {"workspace": wid, "symbol_id": MAIN, "hops": 1}
    )
    assert not getattr(res, "isError", getattr(res, "is_error", False)), res
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["format"] == "mermaid" and out["text"].startswith("flowchart LR\n") and out["edges"] == 1


async def test_remote_backend_route() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("export_graph", workspace="w", view="modules", fmt="dot", path_prefix="src", limit=None)
    await backend.client.aclose()
    assert seen[0].path == "/api/v1/ws/w/graph/export"
    assert dict(seen[0].params) == {"view": "modules", "format": "dot", "prefix": "src"}
