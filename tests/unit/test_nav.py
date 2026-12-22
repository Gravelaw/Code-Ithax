"""Go to definition and find references, for code views and agents (NAV-02)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.mcp.server import RemoteBackend
from codeithax.services.core import Services

SQUARE = "py:pkg/geometry.py:square"


@pytest.fixture
def nav(py_small: Path) -> Iterator[tuple[Services, str, Path]]:
    services = Services(workers=1)
    wid = str(services.open_workspace(py_small)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    yield services, wid, py_small
    services.close()


def _at(nav: tuple[Services, str, Path], path: str, line: int, token: str, offset: int = 0) -> dict[str, Any]:
    """go_to_definition with the cursor ``offset`` characters into ``token`` on ``line``."""
    services, wid, root = nav
    text = (root / path).read_text().splitlines()[line - 1]
    return services.go_to_definition(wid, path, line, text.index(token) + 1 + offset)


@pytest.mark.parametrize(
    ("path", "line", "token", "match", "target", "kind", "confidence"),
    [
        ("pkg/app.py", 10, "square", "reference", SQUARE, "calls", "medium"),  # through the import
        ("pkg/app.py", 1, "square", "reference", SQUARE, "imports", "medium"),
        ("pkg/app.py", 5, "Circle", "reference", "py:pkg/geometry.py:Circle", "calls", "medium"),
        ("pkg/app.py", 5, "area", "reference", "py:pkg/geometry.py:Circle.area", "calls", "low"),  # by name
        ("pkg/geometry.py", 17, "square", "reference", SQUARE, "calls", "medium"),  # same file
        ("pkg/app.py", 4, "total_area", "definition", "py:pkg/app.py:total_area", None, None),
        ("pkg/app.py", 5, "radii", "enclosing", "py:pkg/app.py:total_area", None, None),  # not a reference
    ],
)
def test_go_to_definition(
    nav: tuple[Services, str, Path],
    path: str,
    line: int,
    token: str,
    match: str,
    target: str,
    kind: str | None,
    confidence: str | None,
) -> None:
    for offset in (0, len(token) // 2, len(token)):  # start, middle and just after the name
        out = _at(nav, path, line, token, offset)
        assert (out["match"], out["symbol"]["id"], out.get("kind"), out.get("confidence")) == (
            match,
            target,
            kind,
            confidence,
        )
        assert out["name"] == token


def test_go_to_definition_of_a_library_name(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "m.py").write_text("import os.path\n\ndef run():\n    os.path.join('a')\n")
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        out = services.go_to_definition(wid, "m.py", 4, 13)  # on "join"
        assert (out["match"], out["symbol"], out["how"]) == ("reference", None, "external")
    finally:
        services.close()


def test_go_to_definition_bad_requests(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    for args, code in [
        (("pkg/app.py", 0, 1), "bad_request"),
        (("pkg/app.py", 1, 0), "bad_request"),
        (("pkg/app.py", 999, 1), "bad_request"),
        (("../x.py", 1, 1), "bad_request"),
        (("pkg/nope.py", 1, 1), "not_found"),
    ]:
        with pytest.raises(CodeIthaxError) as e:
            services.go_to_definition(wid, *args)
        assert e.value.code == code, args


def test_find_references(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    out = services.find_references(wid, SQUARE)
    sites = [(i["path"], i["line"], i["kind"], i["user_id"]) for i in out["items"]]
    assert sites == [
        ("pkg/app.py", 1, "imports", "py:pkg/app.py:<module>"),
        ("pkg/app.py", 10, "calls", "py:pkg/app.py:main"),
        ("pkg/geometry.py", 17, "calls", "py:pkg/geometry.py:Circle.area"),
    ]
    assert out["total"] == 3
    page = services.find_references(wid, SQUARE, limit=1, offset=1)
    assert page["total"] == 3 and [i["line"] for i in page["items"]] == [10]
    # Containment is structure, not a use: a class's methods do not reference it.
    assert services.find_references(wid, "py:pkg/geometry.py:Circle.describe")["total"] == 0
    with pytest.raises(CodeIthaxError) as e:
        services.find_references(wid, "py:pkg/geometry.py:nope")
    assert e.value.code == "not_found"


def test_references_and_edges_filtered_by_confidence(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    area, total = "py:pkg/geometry.py:Circle.area", "py:pkg/app.py:total_area"
    low = services.find_references(wid, area)
    assert ("pkg/app.py", 5, "low") in {(i["path"], i["line"], i["confidence"]) for i in low["items"]}
    sure = services.find_references(wid, area, min_confidence="medium")
    assert all(i["confidence"] != "low" for i in sure["items"])
    assert sure["total"] == len(sure["items"]) == low["total"] - 1  # total counts only what passes
    callees = {(e["other_id"], e["confidence"]) for e in services.symbol_edges(wid, total, "out")["items"]}
    assert (area, "low") in callees and ("py:pkg/geometry.py:Circle", "medium") in callees
    kept = services.symbol_edges(wid, total, "out", min_confidence="medium")["items"]
    assert {(e["other_id"], e["confidence"]) for e in kept} == {c for c in callees if c[1] != "low"}
    assert services.symbol_edges(wid, total, "out", min_confidence="high")["items"] == []
    calls = services.find_references(wid, SQUARE, kinds="calls", limit=1)
    assert calls["total"] == 2 and [i["kind"] for i in calls["items"]] == ["calls"]  # pages after the filter
    both = services.find_references(wid, SQUARE, kinds="calls, imports")
    assert both["total"] == services.find_references(wid, SQUARE)["total"] == 3
    assert services.find_references(wid, SQUARE, kinds="inherits")["total"] == 0
    for call in (
        lambda: services.find_references(wid, area, min_confidence="sure"),
        lambda: services.symbol_edges(wid, total, min_confidence="sure"),
        lambda: services.find_references(wid, SQUARE, kinds="callz"),
        lambda: services.find_references(wid, SQUARE, kinds="calls,contains"),
    ):
        with pytest.raises(CodeIthaxError) as e:
            call()
        assert e.value.code == "bad_request"


def test_references_filtered_by_user_kind_and_language(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    every = services.find_references(wid, SQUARE)["items"]
    assert {(i["user_id"], i["user_kind"], i["lang"]) for i in every} == {
        ("py:pkg/app.py:<module>", "module", "py"),  # the import
        ("py:pkg/app.py:main", "function", "py"),
        ("py:pkg/geometry.py:Circle.area", "method", "py"),
    }
    page = services.find_references(wid, SQUARE, symbol_kinds="function,method", limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1  # filtered before paging
    methods = services.find_references(wid, SQUARE, symbol_kinds="method")["items"]
    assert [i["user_id"] for i in methods] == ["py:pkg/geometry.py:Circle.area"]
    assert services.find_references(wid, SQUARE, symbol_kinds="function", kinds="imports")["total"] == 0
    assert services.find_references(wid, SQUARE, langs="python")["total"] == 3  # alias of py
    assert services.find_references(wid, SQUARE, langs="ts,js")["total"] == 0
    for bad in ({"symbol_kinds": "funktion"}, {"langs": "cobol"}):
        with pytest.raises(CodeIthaxError) as e:
            services.find_references(wid, SQUARE, **bad)
        assert e.value.code == "bad_request"


def test_edges_and_call_nodes_carry_the_other_symbols_kind(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    callees = services.symbol_edges(wid, "py:pkg/app.py:total_area", "out")["items"]
    assert ("py:pkg/geometry.py:Circle", "class") in {(e["other_id"], e["other_kind"]) for e in callees}
    callers = services.get_symbol(wid, SQUARE)["callers"]
    # Every kind of relation but contains (beta run: only calls were listed, so the inspector's other
    # Relations groups and the Explorer's Reads and Covered by were always empty).
    assert {(e["other_id"], e["other_kind"], e["kind"]) for e in callers} == {
        ("py:pkg/app.py:main", "function", "calls"),
        ("py:pkg/geometry.py:Circle.area", "method", "calls"),
        ("py:pkg/app.py:<module>", "module", "imports"),
    }
    module = services.get_symbol(wid, "py:pkg/app.py:<module>")
    kinds = {e["kind"] for e in module["callees"]}
    assert "imports" in kinds and "contains" not in kinds and module["children"]  # children stand for contains
    nodes = services.call_hierarchy(wid, SQUARE, "in", 2)["nodes"]
    kinds = {n["id"]: n["kind"] for n in nodes}
    assert kinds[SQUARE] == "function" and kinds["py:pkg/geometry.py:Circle.area"] == "method"
    assert kinds["py:pkg/app.py:<module>"] == "module"


def test_focus_nodes_and_edges_name_their_parent(nav: tuple[Services, str, Path]) -> None:
    services, wid, _ = nav
    nodes = {n["id"]: n["parent"] for n in services.focus_graph(wid, SQUARE, hops=2)["nodes"]}
    assert nodes[SQUARE] == "py:pkg/geometry.py:<module>"  # the focus itself
    assert nodes["py:pkg/geometry.py:Circle.area"] == "py:pkg/geometry.py:Circle"  # a method: its class
    assert nodes["py:pkg/app.py:<module>"] is None  # a module is top level
    callers = services.symbol_edges(wid, SQUARE, "in")["items"]
    assert {(e["other_id"], e["other_parent"]) for e in callers} == {
        ("py:pkg/app.py:main", "py:pkg/app.py:<module>"),
        ("py:pkg/geometry.py:Circle.area", "py:pkg/geometry.py:Circle"),
    }


async def test_remote_backend_routes() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("go_to_definition", workspace="w1", path="a.py", line=3, column=7)
    sure = {"min_confidence": "high", "kinds": "calls"}
    await backend.call("find_references", workspace="w1", symbol_id=SQUARE, limit=5, offset=0, **sure)
    await backend.client.aclose()
    assert seen[0].path == "/api/v1/ws/w1/definition" and seen[0].params["column"] == "7"
    assert seen[1].path == "/api/v1/ws/w1/references" and seen[1].params["id"] == SQUARE
    assert seen[1].params["min_confidence"] == "high" and seen[1].params["kinds"] == "calls"


def test_a_focus_graph_past_its_limit_keeps_the_first_callers_and_every_edge_among_them(tmp_path: Path) -> None:
    # 1,200 callers of one function, each also calling the next one: more than one lookup of 500.
    lines = ["def hub():\n    return 1\n"]
    lines += [f"def c{i:04}():\n    hub()\n    return c{(i + 1) % 1200:04}()\n" for i in range(1200)]
    (tmp_path / "m.py").write_text("\n".join(lines))
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(tmp_path)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        hub = "py:m.py:hub"

        def graph(hops: int, limit: int) -> tuple[list[str], set[tuple[str, str]], bool]:
            g = services.focus_graph(wid, hub, hops=hops, limit=limit)
            short = {n["id"]: n["id"].rsplit(":", 1)[1] for n in g["nodes"]}
            assert all(e["line"] for e in g["edges"])
            return list(short.values()), {(short[e["src"]], short[e["dst"]]) for e in g["edges"]}, g["truncated"]

        calls = {(f"c{i:04}", "hub") for i in range(1200)}
        ring = {(f"c{i:04}", f"c{(i + 1) % 1200:04}") for i in range(1200)}
        assert graph(1, 2000) == (["hub", *(f"c{i:04}" for i in range(1200))], calls, False)
        assert graph(2, 2000) == (["hub", *(f"c{i:04}" for i in range(1200))], calls | ring, False)
        # Cut at the limit on the first hop: the second adds no symbol, only the calls among those kept.
        kept = {"hub", *(f"c{i:04}" for i in range(9))}
        nodes, edges, truncated = graph(2, 10)
        assert set(nodes) == kept and truncated
        assert edges == {(a, b) for a, b in calls | ring if a in kept and b in kept}
        assert graph(1, 1201)[2] is False and graph(1, 1200)[2] is True
    finally:
        services.close()
