"""Call hierarchies, the focus graph and the module graph, for agents and the graph views (G6, VIEW-01,
VIEW-02)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.mcp.lean import pack
from codeithax.mcp.server import RemoteBackend
from codeithax.services.core import Services
from codeithax.services.overlays import Overlay
from codeithax.store.repo import TestRow as Row

FILES = {
    "app/__init__.py": "",
    "app/main.py": "from app.service import handle\n\ndef main():\n    handle()\n",
    "app/service.py": (
        "from lib.store import save\n\ndef handle():\n    check()\n    save()\n\ndef check():\n    handle()\n"
    ),
    "lib/__init__.py": "",
    "lib/store.py": "def save():\n    write_rows()\n\ndef write_rows():\n    pass\n",
    "tools/report.py": "def report():\n    write_rows()\n",  # bound by name only: low confidence
}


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


def _ids(out: dict[str, object]) -> dict[str, int]:
    return {n["id"].split(":", 2)[2]: n["depth"] for n in out["nodes"]}  # type: ignore[attr-defined, index]


def test_callees_by_depth(graph: tuple[Services, str]) -> None:
    services, wid = graph
    one = services.call_hierarchy(wid, "py:app/main.py:main", "out", depth=1)
    assert _ids(one) == {"main": 0, "handle": 1}
    three = services.call_hierarchy(wid, "py:app/main.py:main", "out", depth=3)
    assert _ids(three) == {"main": 0, "handle": 1, "check": 2, "save": 2, "write_rows": 3}
    # check() calls handle() back: the cycle is an edge to a node already listed, not a new node.
    pairs = {(e["src"].split(":")[-1], e["dst"].split(":")[-1]) for e in three["edges"]}
    assert ("check", "handle") in pairs and three["truncated"] is False


def test_callers_with_a_confidence_floor(graph: tuple[Services, str]) -> None:
    services, wid = graph
    every = services.call_hierarchy(wid, "py:lib/store.py:write_rows", "in", depth=2)
    assert _ids(every) == {"write_rows": 0, "save": 1, "report": 1, "handle": 2}
    sure = services.call_hierarchy(wid, "py:lib/store.py:write_rows", "in", depth=2, min_confidence="medium")
    assert "report" not in _ids(sure)
    assert {e["confidence"] for e in every["edges"]} >= {"low"}


def test_call_hierarchy_limit_and_errors(graph: tuple[Services, str]) -> None:
    services, wid = graph
    capped = services.call_hierarchy(wid, "py:app/main.py:main", "out", depth=5, limit=2)
    assert len(capped["nodes"]) == 2 and capped["truncated"] is True
    nodes = {n["id"] for n in capped["nodes"]}
    assert all(e["src"] in nodes and e["dst"] in nodes for e in capped["edges"])
    for kwargs in [{"depth": 0}, {"depth": 6}, {"direction": "up"}, {"min_confidence": "sure"}]:
        with pytest.raises(CodeIthaxError) as e:
            services.call_hierarchy(wid, "py:app/main.py:main", **kwargs)  # type: ignore[arg-type]
        assert e.value.code == "bad_request", kwargs
    with pytest.raises(CodeIthaxError) as e:
        services.call_hierarchy(wid, "py:app/main.py:nope")
    assert e.value.code == "not_found"


def _hops(out: dict[str, object]) -> dict[str, int]:
    return {n["id"].split(":", 2)[2]: n["hop"] for n in out["nodes"]}  # type: ignore[attr-defined, index]


def test_focus_walks_both_ways(graph: tuple[Services, str]) -> None:
    services, wid = graph
    calls = services.focus_graph(wid, "py:app/service.py:handle", hops=1, kinds="calls")
    # Callers (main, check) and callees (check, save) in one walk; check is both and is listed once.
    assert _hops(calls) == {"handle": 0, "main": 1, "check": 1, "save": 1}
    assert {(e["src"].split(":")[-1], e["dst"].split(":")[-1]) for e in calls["edges"]} == {
        ("main", "handle"),
        ("handle", "check"),
        ("check", "handle"),
        ("handle", "save"),
    }
    two = services.focus_graph(wid, "py:app/service.py:handle", hops=2, kinds="calls")
    assert _hops(two)["write_rows"] == 2 and "report" not in _hops(two)  # report is 3 hops away
    node = next(n for n in two["nodes"] if n["id"] == "py:lib/store.py:write_rows")
    assert node["kind"] == "function" and node["path"] == "lib/store.py" and node["name"] == "write_rows"
    # With every kind, the import of handle in app/main.py reaches that module as well.
    every = services.focus_graph(wid, "py:app/service.py:handle", hops=1)
    assert {"imports", "calls"} <= {e["kind"] for e in every["edges"]}
    assert set(_hops(calls)) < set(_hops(every))


def test_focus_confidence_limit_and_errors(graph: tuple[Services, str]) -> None:
    services, wid = graph
    every = services.focus_graph(wid, "py:lib/store.py:write_rows", hops=1, kinds="calls")
    assert _hops(every) == {"write_rows": 0, "save": 1, "report": 1}
    sure = services.focus_graph(wid, "py:lib/store.py:write_rows", hops=1, kinds="calls", min_confidence="medium")
    assert _hops(sure) == {"write_rows": 0, "save": 1}
    capped = services.focus_graph(wid, "py:app/service.py:handle", hops=3, limit=2)
    assert len(capped["nodes"]) == 2 and capped["truncated"] is True
    nodes = {n["id"] for n in capped["nodes"]}
    assert all(e["src"] in nodes and e["dst"] in nodes for e in capped["edges"])
    for kwargs in [{"hops": 0}, {"hops": 4}, {"kinds": "calls,nope"}, {"min_confidence": "sure"}]:
        with pytest.raises(CodeIthaxError) as e:
            services.focus_graph(wid, "py:app/main.py:main", **kwargs)  # type: ignore[arg-type]
        assert e.value.code == "bad_request", kwargs
    with pytest.raises(CodeIthaxError) as e:
        services.focus_graph(wid, "py:app/main.py:nope")
    assert e.value.code == "not_found"


def test_module_graph_by_folder(graph: tuple[Services, str]) -> None:
    services, wid = graph
    out = services.module_graph(wid)
    assert [n["id"] for n in out["nodes"]] == ["app", "lib", "tools"]
    links = {(e["src"], e["dst"], e["kind"]): e["count"] for e in out["edges"]}
    assert links[("app", "lib", "calls")] == 1  # handle -> save
    assert links[("app", "lib", "imports")] == 1
    assert links[("tools", "lib", "calls")] == 1
    assert not any(e["src"] == e["dst"] for e in out["edges"])  # calls inside a folder are not links
    # Only sure links: the name-bound call from tools/ drops out.
    sure = services.module_graph(wid, min_confidence="medium")
    assert ("tools", "lib", "calls") not in {(e["src"], e["dst"], e["kind"]) for e in sure["edges"]}


def test_module_graph_says_what_is_not_the_projects_own_code(graph: tuple[Services, str]) -> None:
    services, wid = graph
    root = services.workspaces.get(wid).root
    for rel, text in {
        "tests/test_save.py": "def test_save():\n    pass\n",
        "tests/fixtures/shop/cart.py": "def total():\n    return 1\n",
        "app/test_main.py": "def test_main():\n    pass\n",
        "gen/api_pb2.py": "# Generated by the protocol buffer compiler.  DO NOT EDIT!\nDESCRIPTOR = 1\n",
        "samples/fixtures/blog.py": "def post():\n    return 1\n",  # not a test by its path
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    index_workspace(root, services.workspaces.get(wid).store)

    def aside(level: str) -> list[str]:
        nodes = services.module_graph(wid, level=level)["nodes"]
        assert all(n.get("aside", True) is True for n in nodes)  # left out, not False
        return [n["id"] for n in nodes if "aside" in n]

    # app/ holds a test beside its code, so the folder is still the project's own.
    assert aside("folder") == ["gen", "samples/fixtures", "tests", "tests/fixtures/shop"]
    assert aside("file") == [
        "app/test_main.py",
        "gen/api_pb2.py",
        "samples/fixtures/blog.py",
        "tests/fixtures/shop/cart.py",
        "tests/test_save.py",
    ]

    # Over REST, which the stdio MCP proxy reads, it is null elsewhere, so a packed answer has no such column.
    token, port = "t" * 40, 47136
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        url, auth = f"/api/v1/ws/{wid}/graph/modules", {"Authorization": f"Bearer {token}"}
        nodes = c.get(url, headers=auth).json()["nodes"]
        assert {n["id"] for n in nodes if n["aside"] is not None} == set(aside("folder"))
        own = c.get(url, params={"prefix": "lib/", "level": "file"}, headers=auth).json()["nodes"]
    assert own and "aside" not in json.dumps(pack(own * 3))


def test_module_graph_by_file_under_a_prefix(graph: tuple[Services, str]) -> None:
    services, wid = graph
    out = services.module_graph(wid, path_prefix="app/", level="file")
    assert [n["id"] for n in out["nodes"]] == ["app/__init__.py", "app/main.py", "app/service.py"]
    service = next(n for n in out["nodes"] if n["id"] == "app/service.py")
    assert service["external_out"] == 2  # the import of and the call to lib/store.py
    assert {(e["src"], e["dst"]) for e in out["edges"]} == {("app/main.py", "app/service.py")}
    capped = services.module_graph(wid, level="file", limit=2)
    assert len(capped["nodes"]) == 2 and capped["truncated"] is True
    with pytest.raises(CodeIthaxError):
        services.module_graph(wid, level="module")


async def test_remote_backend_routes() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("call_hierarchy", workspace="w", symbol_id="py:a.py:f", direction="in", depth=2)
    await backend.call("module_graph", workspace="w", path_prefix="src", level="file")
    await backend.call("focus_graph", workspace="w", symbol_id="py:a.py:f", hops=2, kinds="calls")
    await backend.client.aclose()
    assert seen[0].path == "/api/v1/ws/w/symbol/calls" and seen[0].params["dir"] == "in"
    assert seen[1].path == "/api/v1/ws/w/graph/modules" and seen[1].params["prefix"] == "src"
    assert seen[2].path == "/api/v1/ws/w/graph/focus" and seen[2].params["id"] == "py:a.py:f"
    assert seen[2].params["kinds"] == "calls"


def test_an_overlay_marks_nodes_over_the_whole_project(graph: tuple[Services, str]) -> None:
    services, wid = graph
    root = services.workspaces.get(wid).root
    # app/service.py -> lib/store.py -> lib/back.py -> app/service.py is a cycle through both folders;
    # tools/late.py imports a file that imports it back inside a function, which is not one (ADR-44).
    (root / "lib/store.py").write_text(
        "import lib.back\n\n\ndef save():\n    write_rows()\n\n\ndef write_rows():\n    pass\n"
    )
    (root / "lib/back.py").write_text("import app.service\n\n\ndef lonely():\n    pass\n")
    (root / "tools/late.py").write_text("import tools.report\n")
    (root / "tools/report.py").write_text("def report():\n    import tools.late\n    write_rows()\n")
    (root / "test_store.py").write_text("from lib.store import save\n\n\ndef test_save():\n    save()\n")
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)

    def marks(out: dict[str, object]) -> dict[str, tuple[int, int]]:
        return {m["id"]: (m["marked"], m["total"]) for m in out["overlay"]["marks"]}  # type: ignore[index]

    assert services.module_graph(wid)["overlay"] is None
    ring = ["app/service.py", "lib/back.py", "lib/store.py"]
    out = services.module_graph(wid, overlay="cycles")
    assert marks(out) == {".": (0, 1), "app": (1, 3), "lib": (2, 3), "tools": (0, 2)}
    assert out["overlay"]["links"] == [{"src": "app", "dst": "lib"}, {"src": "lib", "dst": "app"}]
    assert out["overlay"]["cycles"] == [{"files": ring, "nodes": ["app", "lib"]}]
    # Under a folder the cycle that leaves it still counts, with only the links between files shown.
    inside = services.module_graph(wid, path_prefix="lib", level="file", overlay="cycles")
    assert marks(inside) == {"lib/__init__.py": (0, 1), "lib/back.py": (1, 1), "lib/store.py": (1, 1)}
    assert inside["overlay"]["links"] == [{"src": "lib/store.py", "dst": "lib/back.py"}]
    assert inside["overlay"]["cycles"] == [{"files": ring, "nodes": ring[1:]}]
    assert services.module_graph(wid, path_prefix="tools", overlay="cycles")["overlay"]["cycles"] == []

    # lonely and report are used by nothing; main is an entry point. Files with no function have no mark.
    unused = services.module_graph(wid, level="file", overlay="unused")
    assert marks(unused) == {
        "app/main.py": (0, 1),
        "app/service.py": (0, 2),
        "lib/back.py": (1, 1),
        "lib/store.py": (0, 2),
        "tools/report.py": (1, 1),
    }
    # No test was looked for yet: every function is without one.
    assert marks(services.module_graph(wid, path_prefix="lib", overlay="untested")) == {"lib": (3, 3)}
    # A discovered test of save() takes it and write_rows, which it calls, off the list; lonely stays, as
    # Tests' gaps say (TEST-07).
    row = Row(
        "pytest:test_store.py::test_save", "py:test_store.py:test_save", "test_save", "test_store.py", 4, {}, "runnable"
    )
    ws.store.replace_tests("pytest", "", [row])
    ws.store.relink_tests()
    untested = marks(services.module_graph(wid, path_prefix="lib", level="file", overlay="untested"))
    assert untested == {"lib/back.py": (1, 1), "lib/store.py": (0, 2)}
    assert [i["qualname"] for i in services.coverage_gaps(wid, "lib")["items"]] == ["lonely"]
    # Clusters roll up the files in them.
    by_cluster = services.module_graph(wid, level="cluster", overlay="unused")
    assert sum(m["marked"] for m in by_cluster["overlay"]["marks"]) == 2
    for wrong in ("", "cycle"):
        with pytest.raises(CodeIthaxError):
            services.module_graph(wid, overlay=wrong)
    # The route passes the overlay on, and refuses one it does not know.
    token, port, url = "t" * 40, 47126, f"/api/v1/ws/{wid}/graph/modules"
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        assert c.get(url).json()["overlay"] is None
        for kind in ("cycles", "unused", "untested"):
            sent = c.get(url, params={"overlay": kind}).json()["overlay"]
            assert sent["kind"] == kind and sent == services.module_graph(wid, overlay=kind)["overlay"]
        assert c.get(url, params={"overlay": "galaxy"}).status_code == 400


def test_every_cycle_with_a_marked_file_is_sent() -> None:
    """However many there are: a list cut short would say "none" about a file that its box marks."""
    groups = [[f"g{i}/a.py", f"g{i}/b.py"] for i in range(150)]
    files = [f for g in groups for f in g]
    out = Overlay("cycles", dict.fromkeys(files, 1), dict.fromkeys(files, 1), groups).on(set(files), lambda f: f)
    assert {n for c in out["cycles"] for n in c["nodes"]} == {m["id"] for m in out["marks"] if m["marked"]}
