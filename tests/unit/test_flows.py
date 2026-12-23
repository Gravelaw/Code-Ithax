"""Entry points and execution flows (ADPT-02, ADR-51): detection per framework, the stored entry points,
and flows walked from an entry point or through a symbol, with coverage confirmation."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import EdgeKind
from codeithax.index.indexer import index_workspace
from codeithax.index.upgrade import upgrade_calls
from codeithax.lang.cpp.adapter import CppAdapter
from codeithax.lang.javascript.adapter import JavaScriptAdapter
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import RemoteBackend
from codeithax.services.core import Services
from codeithax.store.repo import TestRow as Row


def _entries(facts: Any) -> list[tuple[str, str, str, str | None, int | None]]:
    return [(e.kind, e.framework, e.detail, e.target, e.ref_col) for e in facts.entries]


def test_python_routes_commands_and_the_main_guard() -> None:
    src = b"""from fastapi import FastAPI
import click
app = FastAPI()
@app.get("/users/{id}")
def get_user(id): pass
@app.api_route("/x", methods=["post", "put"])
async def x(): pass
@app.get(f"/{prefix}")
def dynamic(): pass
@app.get("relative")
def relative(): pass
@click.command()
def run(): pass
@cli.group("db")
def db(): pass
class C:
    @app.websocket("/ws")
    def m(self): pass
def outer():
    if __name__ == "__main__":
        pass
if __name__ == '__main__':
    run()
"""
    assert _entries(PythonAdapter().extract("app.py", src)) == [
        ("route", "fastapi", "GET /users/{id}", "get_user", None),
        ("route", "fastapi", "POST|PUT /x", "x", None),
        ("cli", "click", "", "run", None),
        ("cli", "click", "db", "db", None),
        ("route", "fastapi", "WS /ws", "C.m", None),
        ("main", "", "__main__", "<module>", None),  # only the guard at module level
    ]


def test_a_package_main_file_is_an_entry_point_at_its_first_statement() -> None:
    """``python -m package`` runs ``__main__.py`` with no guard (tutorial run: no flow for tinyshop)."""
    src = b'"""Run the shop."""\nfrom shop.cli import main\n\nraise SystemExit(main())\n'
    assert [(e.kind, e.detail, e.target, e.line) for e in PythonAdapter().extract("shop/__main__.py", src).entries] == [
        ("main", "python -m", "<module>", 4)
    ]
    guarded = b"from shop.cli import main\nif __name__ == '__main__':\n    main()\n"
    assert _entries(PythonAdapter().extract("shop/__main__.py", guarded)) == [
        ("main", "", "__main__", "<module>", None)
    ]
    shebang = b'#!/usr/bin/env python\n# -*- coding: utf-8 -*-\n"""Run the shop."""\nimport shop\nshop.run()\n'
    assert [e.line for e in PythonAdapter().extract("shop/__main__.py", shebang).entries] == [5]
    quiet = b'#!/usr/bin/env python\n"""Nothing runs."""\nimport shop\ndef f():\n    pass\n'
    assert PythonAdapter().extract("shop/__main__.py", quiet).entries == []
    # Another file name with top-level code is a module that runs on import, not an entry point.
    assert PythonAdapter().extract("shop/run.py", src).entries == []


def test_flask_routes_default_to_get() -> None:
    src = b'from flask import Blueprint\nbp = Blueprint("b", __name__)\n@bp.route("/a")\ndef a(): pass\n'
    assert _entries(PythonAdapter().extract("b.py", src)) == [("route", "flask", "GET /a", "a", None)]


def test_decorators_of_a_file_without_the_framework_are_not_entries() -> None:
    src = b'import cache\n@cache.get("/key")\ndef f(): pass\n@group.command()\ndef g(): pass\n'
    assert PythonAdapter().extract("c.py", src).entries == []


def test_django_paths_name_their_view_by_reference() -> None:
    src = b"""from django.urls import path, re_path
from . import views
urlpatterns = [path("a/", views.index), re_path(r"^b/$", other), path("c/", views.V.as_view())]
"""
    # The view is the symbol the reference at that column is bound to; an as_view() call is not a name.
    assert _entries(PythonAdapter().extract("app/urls.py", src)) == [
        ("route", "django", "a/", None, 26),
        ("route", "django", "^b/$", None, 57),
    ]


def test_express_routes_with_a_named_handler_and_the_require_main_guard() -> None:
    src = b"""const express = require('express');
const app = express();
app.get('/users', auth, listUsers);
app.post(`/x`, h.create);
app.get('/y', (req, res) => res.send(1));
cache.get('/z', f);
if (require.main === module) { app.listen(3000); }
"""
    assert _entries(JavaScriptAdapter().extract("srv.js", src)) == [
        ("route", "express", "GET /users", None, 24),
        ("route", "express", "POST /x", None, 15),
        ("route", "express", "GET /z", None, 16),  # any object: the file uses express
        ("main", "", "require.main", "<module>", None),
    ]
    assert JavaScriptAdapter().extract("other.js", b"app.get('/a', f);\n").entries == []


def test_cpp_main_at_file_scope_only() -> None:
    facts = CppAdapter().extract("m.cpp", b"int main() { return 0; }\nnamespace n { int main() { return 1; } }\n")
    assert [(e.kind, e.detail, e.target and e.target.split("#")[0]) for e in facts.entries] == [
        ("main", "main", "main")
    ]


FILES = {
    "app/__init__.py": "",
    "app/api.py": (
        "from fastapi import FastAPI\nfrom app.service import handle\napp = FastAPI()\n\n"
        '@app.get("/items")\ndef items():\n    return handle()\n'
    ),
    "app/views.py": "from app.service import handle\n\ndef index(request):\n    return handle()\n",
    "app/urls.py": 'from django.urls import path\nfrom app import views\nurlpatterns = [path("i/", views.index)]\n',
    "app/service.py": "from app.store import save\n\ndef handle():\n    return save()\n",
    "app/store.py": "def save():\n    return write()\n\ndef write():\n    return 1\n",
    "app/cli.py": "from app.store import write\n\nif __name__ == '__main__':\n    write()\n",
    "tests/test_store.py": "from app.store import save\n\ndef test_save():\n    assert save() == 1\n",
}


@pytest.fixture
def flows(tmp_path: Path) -> Iterator[tuple[Services, str]]:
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


def _short(sid: str) -> str:
    return sid.split(":", 1)[1]


def test_entry_points_are_listed_by_kind_with_where_they_are_declared(flows: tuple[Services, str]) -> None:
    services, wid = flows
    out = services.entry_points(wid)
    got = [(e["kind"], e["framework"], e["detail"], _short(e["id"]), e["declared_at"]["path"]) for e in out["entries"]]
    assert got == [
        ("main", "", "__main__", "app/cli.py:<module>", "app/cli.py"),
        ("route", "fastapi", "GET /items", "app/api.py:items", "app/api.py"),
        ("route", "django", "i/", "app/views.py:index", "app/urls.py"),  # bound through the import
        ("test", "", "", "tests/test_store.py:test_save", "tests/test_store.py"),
    ]
    assert out["total"] == 4
    routes = services.entry_points(wid, kind="route", path_prefix="app/views.py")
    assert [_short(e["id"]) for e in routes["entries"]] == ["app/views.py:index"] and routes["total"] == 1
    page = services.entry_points(wid, limit=1, offset=1)
    assert [e["detail"] for e in page["entries"]] == ["GET /items"] and page["total"] == 4
    with pytest.raises(CodeIthaxError, match="unknown entry kind"):
        services.entry_points(wid, kind="job")


def test_a_view_renamed_away_is_no_longer_an_entry_point(flows: tuple[Services, str]) -> None:
    services, wid = flows
    ws = services.workspaces.get(wid)
    (ws.root / "app/views.py").write_text("def other(request):\n    return 1\n")
    index_workspace(ws.root, ws.store)
    assert [e["framework"] for e in services.entry_points(wid, kind="route")["entries"]] == ["fastapi"]
    (ws.root / "app/urls.py").unlink()
    (ws.root / "app/api.py").write_text("def items():\n    return 1\n")
    index_workspace(ws.root, ws.store)
    assert services.entry_points(wid, kind="route")["total"] == 0


def test_the_flow_from_an_entry_point_with_coverage_confirmation(flows: tuple[Services, str]) -> None:
    services, wid = flows
    ws = services.workspaces.get(wid)
    out = services.trace_flow(wid, entry_id="py:app/api.py:items", depth=5)
    (flow,) = out["flows"]
    assert flow["entry"]["detail"] == "GET /items"
    steps = {_short(s["id"]): s["depth"] for s in flow["steps"]}
    assert steps == {"app/api.py:items": 0, "app/service.py:handle": 1, "app/store.py:save": 2, "app/store.py:write": 3}
    assert flow["confirmed_steps"] == 0 and flow["confirmed"] is False
    assert {(_short(e["src"]), _short(e["dst"])) for e in flow["edges"]} == {
        ("app/api.py:items", "app/service.py:handle"),
        ("app/service.py:handle", "app/store.py:save"),
        ("app/store.py:save", "app/store.py:write"),
    }
    # A test's coverage ran save and write, and the run saw save call write.
    test = "pytest:tests/test_store.py::test_save"
    row = Row(test, "py:tests/test_store.py:test_save", test, "tests/test_store.py", 3, {}, "runnable")
    ws.store.replace_tests("pytest", "", [row])
    ws.store.replace_coverage(test, "r1", [("py:app/store.py:save", [2], 1.0), ("py:app/store.py:write", [5], 1.0)])
    store_hash = ws.store.file_hash("app/store.py")
    assert store_hash
    ws.store.record_calls(
        "r1", [("app/store.py", 1, "save", 2, "app/store.py", 4, "write")], {"app/store.py": store_hash}
    )
    ws.store.relink_tests()
    (flow,) = services.trace_flow(wid, entry_id="py:app/api.py:items", depth=5)["flows"]
    covered = {_short(s["id"]) for s in flow["steps"] if s["covered"]}
    assert covered == {"app/store.py:save", "app/store.py:write"} and flow["confirmed_steps"] == 2
    observed = {(_short(e["src"]), _short(e["dst"])) for e in flow["edges"] if e["observed"]}
    assert observed == {("app/store.py:save", "app/store.py:write")}
    # depth limits the walk
    (short,) = services.trace_flow(wid, entry_id="py:app/api.py:items", depth=1)["flows"]
    assert [_short(s["id"]) for s in short["steps"]] == ["app/api.py:items", "app/service.py:handle"]


def test_flows_through_a_symbol_from_every_entry_point_that_reaches_it(flows: tuple[Services, str]) -> None:
    services, wid = flows
    out = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5)
    paths = [(f["entry"]["kind"], [_short(s["id"]).split(":")[1] for s in f["steps"]]) for f in out["flows"]]
    assert paths == [
        ("main", ["<module>", "write"]),
        ("route", ["items", "handle", "save", "write"]),
        ("route", ["index", "handle", "save", "write"]),
        ("test", ["test_save", "save", "write"]),
    ]
    assert [s["depth"] for s in out["flows"][1]["steps"]] == [0, 1, 2, 3]
    assert {(_short(e["src"]), _short(e["dst"])) for e in out["flows"][3]["edges"]} == {
        ("tests/test_store.py:test_save", "app/store.py:save"),
        ("app/store.py:save", "app/store.py:write"),
    }
    # kinds narrows, depth bounds, limit cuts the list
    only = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5, kinds="route")
    assert {f["entry"]["kind"] for f in only["flows"]} == {"route"} and only["truncated"] is False
    near = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=2)
    assert [f["entry"]["kind"] for f in near["flows"]] == ["main", "test"]
    cut = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5, limit=1)
    assert len(cut["flows"]) == 1 and cut["truncated"] is True
    # an entry point traced through itself is a one-step flow
    (own,) = services.trace_flow(wid, symbol_id="py:app/api.py:items", kinds="route")["flows"]
    assert [s["id"] for s in own["steps"]] == ["py:app/api.py:items"] and own["edges"] == []


def test_trace_flow_refuses_bad_arguments(flows: tuple[Services, str]) -> None:
    services, wid = flows
    with pytest.raises(CodeIthaxError, match="not both"):
        services.trace_flow(wid)
    with pytest.raises(CodeIthaxError, match="not both"):
        services.trace_flow(wid, entry_id="py:app/api.py:items", symbol_id="py:app/store.py:save")
    with pytest.raises(CodeIthaxError, match="not an entry point"):
        services.trace_flow(wid, entry_id="py:app/store.py:save")
    with pytest.raises(CodeIthaxError, match="depth"):
        services.trace_flow(wid, symbol_id="py:app/store.py:save", depth=6)
    with pytest.raises(CodeIthaxError, match="unknown entry kind"):
        services.trace_flow(wid, symbol_id="py:app/store.py:save", kinds="route,job")
    with pytest.raises(CodeIthaxError, match="no symbol"):
        services.trace_flow(wid, symbol_id="py:app/store.py:gone")


async def test_mcp_rest_and_the_stdio_proxy_serve_flows(flows: tuple[Services, str]) -> None:
    import json

    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, build_mcp

    services, wid = flows
    mcp = build_mcp(LocalBackend(services))
    res = await mcp.call_tool("trace_flow", {"workspace": wid, "entry_id": "py:app/api.py:items", "depth": 2})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert len(out["flows"][0]["steps"]) == 3
    res = await mcp.call_tool("list_entry_points", {"workspace": wid, "kind": "test"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [e["name"] for e in out["entries"]] == ["test_save"]

    token, port = "t" * 40, 47151
    h = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        listed = c.get(f"/api/v1/ws/{wid}/flows", params={"kind": "main"}, headers=h).json()
        assert [e["detail"] for e in listed["entries"]] == ["__main__"]
        traced = c.get(f"/api/v1/ws/{wid}/flows/trace", params={"entry": "py:app/api.py:items"}, headers=h)
        assert traced.status_code == 200 and len(traced.json()["flows"][0]["steps"]) == 4
        assert c.get(f"/api/v1/ws/{wid}/flows/trace", headers=h).status_code == 400

    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("entry_points", workspace="w", kind="route", path_prefix="app")
    await backend.call("trace_flow", workspace="w", entry_id="py:a.py:f", symbol_id="", depth=2, kinds="route")
    await backend.client.aclose()
    assert seen[0].path == "/api/v1/ws/w/flows" and seen[0].params["prefix"] == "app"
    assert seen[1].path == "/api/v1/ws/w/flows/trace" and seen[1].params["entry"] == "py:a.py:f"
    assert seen[1].params["kinds"] == "route"


def test_the_step_cap_and_the_confidence_floor(flows: tuple[Services, str], monkeypatch: pytest.MonkeyPatch) -> None:
    services, wid = flows
    import codeithax.services.flows as flows_mod

    monkeypatch.setattr(flows_mod, "MAX_NODES", 2)
    fwd = services.trace_flow(wid, entry_id="py:app/api.py:items", depth=5)
    assert len(fwd["flows"][0]["steps"]) == 2 and fwd["truncated"] is True
    back = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5)
    assert back["truncated"] is True
    monkeypatch.undo()
    # A call bound by name only (low) is followed only when asked for.
    ws = services.workspaces.get(wid)
    (ws.root / "tools.py").write_text("def report():\n    write()\n\nif __name__ == '__main__':\n    report()\n")
    index_workspace(ws.root, ws.store)
    names = {f["entry"]["id"] for f in services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5)["flows"]}
    assert "py:tools.py:<module>" not in names
    low = services.trace_flow(wid, symbol_id="py:app/store.py:write", depth=5, min_confidence="low")
    assert "py:tools.py:<module>" in {f["entry"]["id"] for f in low["flows"]}
    with pytest.raises(CodeIthaxError, match="min_confidence"):
        services.trace_flow(wid, symbol_id="py:app/store.py:write", min_confidence="some")


def test_an_express_handler_in_another_file_is_the_route(tmp_path: Path) -> None:
    root = tmp_path / "js"
    root.mkdir()
    (root / "package.json").write_text("{}")
    (root / "users.js").write_text("function list(req, res) { return 1; }\nmodule.exports = { list };\n")
    (root / "srv.js").write_text(
        "const express = require('express');\nconst { list } = require('./users');\n"
        "const app = express();\napp.get('/users', list);\n"
    )
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        (entry,) = services.entry_points(wid, kind="route")["entries"]
        assert (entry["id"], entry["detail"], entry["declared_at"]) == (
            "js:users.js:list",
            "GET /users",
            {"path": "srv.js", "line": 4},
        )
    finally:
        services.close()


def test_test_fixtures_come_after_the_project_entry_points_and_kinds_are_counted(tmp_path: Path) -> None:
    root = tmp_path / "p"
    files = {
        "a/fixtures/demo.py": "def run():\n    return 1\n\nif __name__ == '__main__':\n    run()\n",
        "b/tool.py": "def go():\n    return 2\n\nif __name__ == '__main__':\n    go()\n",
        # Its path sorts first, but only the tests' own helper starts there.
        "a/tests/helper.py": "def aid():\n    return 3\n\nif __name__ == '__main__':\n    aid()\n",
        "c/cli.py": "import click\n\n@click.command()\ndef ship():\n    return 4\n",
        "tests/test_x.py": "def test_x():\n    assert True\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        out = services.entry_points(wid)
        # a/fixtures/ sorts before b/ by path, but a fixture is a sample project the tests index.
        assert [e["path"] for e in out["entries"]] == [
            "b/tool.py", "c/cli.py", "a/tests/helper.py", "a/fixtures/demo.py", "tests/test_x.py",
        ]  # fmt: skip
        assert out["by_kind"] == {"main": 3, "cli": 1, "test": 1} and out["total"] == 5
        assert services.entry_points(wid, kind="test")["by_kind"] == {"test": 1}
    finally:
        services.close()


# `fetch` is defined once in the project, so a guess by its name would bind it.
PASSED = {
    "app/__init__.py": "",
    "app/service.py": (
        "LIMIT = 3\n\n\nclass Service:\n    def fetch(self, n):\n        return self.load()\n\n"
        "    def load(self):\n        return LIMIT\n"
    ),
    "app/api.py": (
        "from fastapi import FastAPI\nfrom app.service import LIMIT, Service\n\n\n"
        "def call(fn, *args):\n    return fn(*args)\n\n\n"
        "def create(service: Service):\n    app = FastAPI()\n\n"
        '    @app.get("/items")\n    def items():\n        return call(service.fetch, LIMIT)\n\n'
        "    return app\n"
    ),
}


def _open(tmp_path: Path, files: dict[str, str]) -> tuple[Services, str]:
    for rel, text in files.items():
        (tmp_path / "p" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "p" / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(tmp_path / "p")["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    return services, wid


def test_a_flow_goes_on_through_a_function_handed_on_by_name(tmp_path: Path) -> None:
    services, wid = _open(tmp_path, PASSED)
    try:
        ws = services.workspaces.get(wid)
        entry = "py:app/api.py:create.items"
        steps = [_short(s["id"]) for s in services.trace_flow(wid, entry_id=entry)["flows"][0]["steps"]]
        assert steps == ["app/api.py:create.items", "app/api.py:call"]  # what `service` is, only Jedi can say
        upgrade_calls(ws.root, ws.store, threading.Lock())
        flow = services.trace_flow(wid, entry_id=entry)["flows"][0]
        assert {(_short(e["dst"]), e["passed"]) for e in flow["edges"]} == {
            ("app/api.py:call", False),
            ("app/service.py:Service.fetch", True),
            ("app/service.py:Service.load", False),
        }  # LIMIT is handed on too, and is no step: it runs nothing
        back = services.trace_flow(wid, symbol_id="py:app/service.py:Service.load")["flows"]
        assert [(f["entry"]["id"], [e["passed"] for e in f["edges"]]) for f in back] == [(entry, [True, False])]
        assert services.trace_flow(wid, symbol_id="py:app/service.py:LIMIT")["flows"] == []
        # The target goes away and comes back: what was only ever Jedi's to say is not guessed by its name.
        service = ws.root / "app/service.py"
        service.write_text(PASSED["app/service.py"].replace("def fetch", "def things"))
        index_workspace(ws.root, ws.store)
        service.write_text(PASSED["app/service.py"])
        index_workspace(ws.root, ws.store)
        assert not [e for e in ws.store.edge_snapshot() if e[0] == entry and e[1].endswith("Service.fetch")]
    finally:
        services.close()


def test_a_function_both_called_and_handed_on_is_one_call(tmp_path: Path) -> None:
    code = "def work():\n    pass\n\n\ndef run(fn):\n    fn()\n\n\ndef go():\n    run(work)\n    work()\n\n\n"
    services, wid = _open(tmp_path, {"m.py": code + "if __name__ == '__main__':\n    go()\n"})
    try:
        edges = services.trace_flow(wid, entry_id="py:m.py:<module>")["flows"][0]["edges"]
        assert [(_short(e["src"]), _short(e["dst"]), e["passed"]) for e in edges] == [
            ("m.py:<module>", "m.py:go", False),
            ("m.py:go", "m.py:run", False),
            ("m.py:go", "m.py:work", False),
        ]
    finally:
        services.close()


def test_a_property_runs_where_it_is_read_and_is_not_handed_on(tmp_path: Path) -> None:
    code = (
        "import functools\n\n\nclass TestC:\n    @property\n    def size(self):\n        return self.count()\n\n"
        "    @functools.cached_property\n    def kept(self):\n        return 1\n\n"
        "    def count(self):\n        return 1\n\n    def test_go(self):\n"
        "        print(self.size, self.kept, self.count)\n"
    )
    services, wid = _open(tmp_path, {"m.py": code})
    try:
        flow = services.trace_flow(wid, entry_id="py:m.py:TestC.test_go")["flows"][0]
        got = {(_short(e["src"]), _short(e["dst"])): e["passed"] for e in flow["edges"]}
        assert got == {
            ("m.py:TestC.test_go", "m.py:TestC.size"): False,
            ("m.py:TestC.test_go", "m.py:TestC.kept"): False,
            ("m.py:TestC.test_go", "m.py:TestC.count"): True,
            ("m.py:TestC.size", "m.py:TestC.count"): False,
        }
        assert [services.get_symbol(wid, f"py:m.py:TestC.{n}")["getter"] for n in ("size", "kept", "count")] == [
            True,
            True,
            False,
        ]
    finally:
        services.close()


def test_a_flow_goes_through_a_property_read_on_the_way_to_a_call(tmp_path: Path) -> None:
    code = (
        "class Link:\n    def send(self):\n        pass\n\n\nclass TestC:\n    @property\n    def conn(self):\n"
        "        return self.make()\n\n    def make(self):\n        return Link()\n\n"
        "    def test_go(self):\n        self.conn.send()\n"
    )
    services, wid = _open(tmp_path, {"m.py": code})
    try:
        flow = services.trace_flow(wid, entry_id="py:m.py:TestC.test_go")["flows"][0]
        got = {(_short(e["src"]), _short(e["dst"])) for e in flow["edges"]}
        assert {("m.py:TestC.test_go", "m.py:TestC.conn"), ("m.py:TestC.conn", "m.py:TestC.make")} <= got
    finally:
        services.close()


@pytest.mark.parametrize(
    ("line", "reads"),
    [
        ("self.p.go()", 1),
        ("self.p.a.go()", 1),
        ("return self.p.a", 1),
        ("cls.p", 1),
        ("call(self.p.a)", 1),
        ("call(self.p)", 1),
        ("self.p.a = 1", 1),
        ("self.p += 1", 1),
        ("self.p.a += 1", 1),
        ("self.p = 1", 0),
        ("with box as self.p: pass", 0),
        ("with box as self.p.a: pass", 1),
        ("for self.p in box: pass", 0),
        ("for self.p, x in box: pass", 0),
        ("[1 for self.p in box]", 0),
        ("del self.p", 0),
        ("del box, (self.p, box)", 0),
        ("del self.p.a", 1),
        ("del self.p[0]", 1),
        ("self.other.go()", 0),
        ("box.p.go()", 0),
        ("f = lambda self: self.p.go()", 0),
        ("def inner(): return self.p", 1),
        ("def inner(self): return self.p", 0),
        ("def inner(cls): return self.p", 1),
        ("def inner(cls): return cls.p", 0),
        ("def inner():\n            def deep(): self.p.go()", 1),
        ("match box:\n            case self.p: pass", 1),
    ],
)
def test_a_property_read_through_self_is_a_read_in_every_form(line: str, reads: int) -> None:
    src = f"class C:\n    @property\n    def p(self): pass\n    def go(self, box, cls):\n        {line}\n"
    refs = PythonAdapter().extract("m.py", src.encode()).references
    assert sum(r.local_target == "C.p" and not r.hidden for r in refs if r.kind == EdgeKind.READS) == reads


def test_a_property_read_through_another_value_in_an_argument_is_found_by_jedi(tmp_path: Path) -> None:
    code = (
        "import functools\n\n\nclass B:\n    @property\n    def size(self):\n        return 1\n\n    @size.setter\n"
        "    def size(self, value):\n        pass\n\n    @functools.cached_property\n    def kept(self):\n"
        "        return 1\n\n    @property\n    def plain(self):\n        return 1\n\n    def fetch(self):\n"
        "        pass\n\n\ndef test_go(b: B):\n    call(b.size, b.kept, b.plain, b.fetch)\n\n\n"
        "class TestSub(B):\n    def test_it(self):\n        call(self.size, self.fetch)\n\n\n"
        "class Mid(B):\n    pass\n\n\nclass S(Mid):\n    @B.size.setter\n    def size(self, value):\n        pass\n\n\n"
        "def test_set(s: S):\n    call(s.size)\n\n\n"
        "class Far(Lib):\n    @Lib.size.setter\n    def size(self, value):\n        pass\n\n\n"
        "def test_far(f: Far):\n    call(f.size, f.fetch)\n"
        "\n\nclass TestSet(B):\n    @B.size.setter\n    def size(self, value):\n        pass\n\n"
        "    def test_own(self):\n        call(self.size)\n\n\n"
        "class TestFar(Lib):\n    @Lib.size.setter\n    def size(self, value):\n        pass\n\n"
        "    def test_lib(self):\n        call(self.size)\n"
    )
    services, wid = _open(tmp_path, {"m.py": code})
    try:
        ws = services.workspaces.get(wid)
        upgrade_calls(ws.root, ws.store, threading.Lock())
        passed = {}
        for entry in ("test_go", "TestSub.test_it", "test_set", "test_far", "TestSet.test_own", "TestFar.test_lib"):
            flow = services.trace_flow(wid, entry_id=f"py:m.py:{entry}")["flows"][0]
            passed[entry] = {_short(e["dst"]): e["passed"] for e in flow["edges"]}
        assert passed == {
            "test_go": {"m.py:B.size": False, "m.py:B.kept": False, "m.py:B.plain": False, "m.py:B.fetch": True},
            "TestSub.test_it": {"m.py:B.size": False, "m.py:B.fetch": True},
            "test_set": {"m.py:B.size": False},  # S only sets it: reading runs B's
            "test_far": {},  # its getter is not in the project
            "TestSet.test_own": {"m.py:B.size": False},
            "TestFar.test_lib": {},
        }
    finally:
        services.close()


def test_a_handler_reached_through_a_property_is_the_entry_point(tmp_path: Path) -> None:
    code = (
        "import argparse\n\n\nclass T:\n    def run(self):\n        pass\n\n\nclass C:\n    @property\n"
        "    def tools(self):\n        return T()\n\n    def build(self):\n"
        "        sub = argparse.ArgumentParser().add_subparsers()\n"
        '        s = sub.add_parser("index")\n        s.set_defaults(func=self.tools.run)\n'
    )
    services, wid = _open(tmp_path, {"m.py": code})
    try:
        ws = services.workspaces.get(wid)
        upgrade_calls(ws.root, ws.store, threading.Lock())
        found = services.entry_points(wid, "cli")["entries"]
        assert [(e["id"], e["detail"]) for e in found] == [("py:m.py:T.run", "index")]
    finally:
        services.close()


def test_what_a_call_is_handed_through_a_local_name_is_a_read() -> None:
    src = b"""class C:
    def start(self, box, name):
        def nested(): pass
        run(self.stop, key=nested)
        run(box.fill, name, [box.lid], self.size)
        run(lambda nested: call(nested))
        box.empty
        if self.wide: return self.stop
    @property
    def wide(self): pass
    def stop(self): pass
"""
    refs = PythonAdapter().extract("m.py", src).references
    assert [(r.qualifier, r.name, r.local_target, r.hidden) for r in refs if r.kind == EdgeKind.READS] == [
        ("self", "stop", "C.stop", False),
        (None, "nested", "C.start.nested", False),
        ("box", "fill", None, True),  # what box is, only the precise tier can say
        ("self", "size", None, True),
        ("self", "wide", "C.wide", False),  # a property runs where it is read, an argument or not
    ]


def test_every_name_a_module_binds_can_hand_a_method_on() -> None:
    src = b"""import lib
a, b = make()
call(a.one, lib.two)
for t in b:
    call(t.three)
with open("x") as u:
    call(u.four)
call(nowhere.five)
"""
    refs = PythonAdapter().extract("m.py", src).references
    assert [(r.qualifier, r.name, r.hidden) for r in refs if r.kind == EdgeKind.READS and r.qualifier] == [
        ("a", "one", True),
        ("lib", "two", False),
        ("t", "three", True),
        ("u", "four", True),
    ]


def test_a_method_handed_on_through_a_module_name_is_followed(tmp_path: Path) -> None:
    code = (
        "import other\n\n\nclass Service:\n    def fetch(self):\n        return 1\n\n    @staticmethod\n"
        "    def tidy():\n        return 2\n\n\nservice = Service()\n\n\ndef call(fn):\n    return fn()\n\n\n"
        "def test_go():\n    call(service.fetch)\n    call(Service.tidy)\n    call(other.thing)\n"
    )
    services, wid = _open(tmp_path, {"m.py": code})
    try:
        ws = services.workspaces.get(wid)

        def reached() -> set[str]:
            flow = services.trace_flow(wid, entry_id="py:m.py:test_go")["flows"][0]
            return {_short(e["dst"]) for e in flow["edges"] if e["passed"]}

        assert reached() == {"m.py:Service.tidy"}  # a class of the file; what `service` is, only Jedi can say
        assert [i["qualname"] for i in services.project_health(wid)["unused"]["items"]] == []
        upgrade_calls(ws.root, ws.store, threading.Lock())
        assert reached() == {"m.py:Service.tidy", "m.py:Service.fetch"}
    finally:
        services.close()


def test_argparse_subcommands_are_commands() -> None:
    src = b"""import argparse
from tool.build import build
def index(args): pass
def main():
    p = argparse.ArgumentParser()
    p.set_defaults(func=index)
    sub = p.add_subparsers()
    s = sub.add_parser("index", help="x")
    s.set_defaults(func=index, level=LEVEL)
    s = sub.add_parser("build")
    s.set_defaults(handler=build)
    sub.add_parser("clean").set_defaults(fn=tool.clean)
    s = other()
    s.set_defaults(func=index)
    s = sub.add_parser("late")
    def add():
        s.set_defaults(func=index)
def shared(s, /, *, t: object = None):
    s.set_defaults(func=index)
    t.set_defaults(func=index)
def unknown():
    s.set_defaults(func=index)
def rebound(sub, others):
    a = sub.add_parser("a")
    for a in others:
        a.set_defaults(func=index)
    c = sub.add_parser("c")
    with other() as c:
        c.set_defaults(func=index)
    d = sub.add_parser("d")
    d, e = others
    d.set_defaults(func=index)
    if (f := sub.add_parser("f")):
        f.set_defaults(func=index)
    g = h = (i := sub.add_parser("g"))
    g.set_defaults(func=index)
    k = l = m = n = q = sub.add_parser("k")
    lambda k: k.set_defaults(func=index)
    [l.set_defaults(func=index) for l in others]
    import m
    m.set_defaults(func=index)
    def n(): pass
    n.set_defaults(func=index)
    from others import x as q
    q.set_defaults(func=index)
    [k.set_defaults(func=index) for l in others]
def made(sub):
    sub.add_parser("made").set_defaults(fn=app().run)  # starts at another call: `app` is no command
    sub.add_parser("made").set_defaults(fn=tools[0].run)
    k = sub.add_parser("kept")
    made[k] = 1
    k.prog, made[k] = "k", 2
    k.set_defaults(func=index)
    self.p = sub.add_parser("lost")
    self.p, x = other(), 1
    self.p.set_defaults(func=index)
"""
    assert [
        (e.kind, e.framework, e.detail, e.line, e.ref_col) for e in PythonAdapter().extract("m.py", src).entries
    ] == [
        ("cli", "argparse", "index", 9, 24),
        ("cli", "argparse", "build", 11, 27),
        ("cli", "argparse", "clean", 12, 44),
        ("cli", "argparse", "late", 17, 28),
        ("cli", "argparse", "f", 34, 28),
        ("cli", "argparse", "g", 36, 24),
        ("cli", "argparse", "k", 46, 25),
        ("cli", "argparse", "kept", 53, 24),  # a key or an attribute in a target binds nothing
    ]
    assert PythonAdapter().extract("m.py", src.replace(b"import argparse", b"import other")).entries == []


def test_an_argparse_command_is_listed_and_its_flow_starts_at_its_function(tmp_path: Path) -> None:
    cli = (
        "import argparse\nfrom tool.build import build\n\n\ndef main():\n    sub = argparse.ArgumentParser()"
        '.add_subparsers()\n    b = sub.add_parser("build")\n    b.set_defaults(func=build, run=LIMIT)\n'
        '    sub.add_parser("serve").set_defaults(func=Serve)\n\n\nclass Serve:\n    pass\n'
        "\n\nLIMIT = 3\n"  # a constant is no command
    )
    code = "def build(args):\n    compile_all()\n\n\ndef compile_all():\n    pass\n"
    services, wid = _open(tmp_path, {"tool/__init__.py": "", "tool/cli.py": cli, "tool/build.py": code})
    try:
        found = services.entry_points(wid, "cli")["entries"]
        assert [(e["name"], e["detail"], e["declared_at"]["line"]) for e in found] == [
            ("build", "build", 8),
            ("Serve", "serve", 9),
        ]
        sql = "SELECT id, detail FROM v_entry_points WHERE framework = 'argparse' ORDER BY detail"
        rows = services.workspaces.get(wid).store.query(sql)["rows"]  # the documented view says the same
        assert [tuple(r) for r in rows] == [("py:tool/build.py:build", "build"), ("py:tool/cli.py:Serve", "serve")]
        flow = services.trace_flow(wid, entry_id="py:tool/build.py:build")["flows"][0]
        assert [_short(s["id"]) for s in flow["steps"]] == ["tool/build.py:build", "tool/build.py:compile_all"]
    finally:
        services.close()
