"""Calls from a web client linked to the route that answers them (IDX-10, ADR-90)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.models import EdgeKind
from codeithax.lang.javascript.adapter import TypeScriptAdapter
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.services.core import Services

API = """from fastapi import APIRouter, FastAPI
app = FastAPI()
users = APIRouter(prefix="/users")

@app.get("/health")
def health(): ...

@app.get("/things/{id}")
def thing(id): ...

@app.get("/things/latest")
def latest(): ...

@app.delete("/things/{id}")
def drop(id): ...

@app.get("/files/{path:path}")
def file(path): ...

@app.get("/reports/r-{n}.csv")
def report(n): ...

@app.websocket("/ws")
async def ws(): ...

@users.get("")
def list_users(): ...

@users.post("/{id}/ban")
def ban(id): ...
"""


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _asked(src: str) -> list[tuple[str, str] | None]:
    refs = TypeScriptAdapter().extract("web/a.ts", src.encode()).references
    return [r.request for r in refs if r.kind == EdgeKind.CALLS]


def _index(services: Services, root: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _links(services: Services, wid: str, symbol: str) -> set[tuple[int, str]]:
    """(line, handler's name) of every call matched to a route."""
    callees = services.get_symbol(wid, symbol)["callees"]
    assert all(e["confidence"] == "medium" for e in callees if e["resolver"] == "route")
    return {(e["line"], e["other_id"].rsplit(":", 1)[-1]) for e in callees if e["resolver"] == "route"}


@pytest.mark.parametrize(
    ("call", "request_"),
    [
        ('api.GET("/users/{id}", { params })', ("GET", "/users/{}")),
        ("this.http.post('/users', body)", ("POST", "/users")),
        ("axios.delete(`/users/${id}?force=${f}`)", ("DELETE", "/users/{}")),
        ("client().get('/users#top')", ("GET", "/users")),
        ("api.get('/users/' + id)", ("GET", "/users/{}")),
        ("api.get('/users/' + id + '/posts')", ("GET", "/users/{}/posts")),
        ("api.get('/users?limit=' + n)", ("GET", "/users")),
        ("api.get(base + '/users')", ("GET", "/users")),
        ("fetch('/users')", ("GET", "/users")),
        ("fetch(`${base}/users/${id}`, { method: 'PATCH', body })", ("PATCH", "/users/{}")),
        ("fetch('/users', { headers })", ("GET", "/users")),
        ("fetch('/users', { method })", ("", "/users")),
        ("fetch('/users', { ...opts })", ("", "/users")),
        ("fetch('/users', { ...opts, method: 'PUT' })", ("PUT", "/users")),  # the last one wins
        ("fetch('/users', { method: 'PUT', ...opts })", ("", "/users")),
        ("fetch('/users', opts)", ("", "/users")),
        # Another server's path, no path, no request, or a mock that answers one.
        ("fetch('https://example.org/users')", None),
        ("fetch('//example.org/users')", None),
        ("fetch(`${host}users`)", None),
        ("fetch(url)", None),
        ("map.get('users')", None),
        ("api.Get('/users')", None),
        ("api.find('/users')", None),
        ("mock.get('/users', () => list)", None),
        ("app.get('/users', users.list)", None),  # a route, in a file that is given the server
        ("this.router.post('/users', check(), create)", None),
        ("api.post('/users', body)", ("POST", "/users")),
        ("request(app).get('/users')", ("GET", "/users")),
        ("app.get('/users')", ("GET", "/users")),
    ],
)
def test_a_request_is_read_from_the_call(call: str, request_: tuple[str, str] | None) -> None:
    assert _asked(f"export function f(id, f, n, opts, method) {{ {call}; }}\n")[0] == request_


def test_a_fetch_of_the_project_and_the_routes_of_a_server_are_no_requests() -> None:
    assert _asked("import { fetch } from './net';\nfetch('/users');\n") == [None]
    assert _asked("function fetch(x) {}\nfetch('/users');\n") == [None]
    assert _asked("function g(fetch) { fetch('/users'); }\n") == [None]
    assert _asked("import express from 'express';\nconst app = express();\napp.get('/users', list);\n") == [None, None]


def test_a_method_of_the_same_name_as_the_files_own_function_is_a_request() -> None:
    assert ("GET", "/users") in _asked("export function get() { return client().get('/users'); }\n")


@pytest.mark.parametrize("call", ["document.write", "api.get", "fetch"])
def test_a_long_sum_of_strings_is_read(call: str) -> None:
    asked = _asked(f"{call}('/a'" + " + 'b'" * 5000 + ");\n")
    assert asked == [None if call == "document.write" else ("GET", "/a" + "b" * 5000)]


def test_requests_link_to_the_handler_of_their_route(tmp_path: Path, services: Services) -> None:
    client = [
        "import { api } from './client';",
        "export async function load(id) {",
        "  await api.GET('/health');",
        "  await api.GET('/things/{id}');",
        "  await api.GET('/things/latest');",  # spelled out: not the one with a parameter
        "  await fetch(`/things/${id}`, { method: 'DELETE' });",
        "  await api.GET('/files/a/b/c.txt');",
        "  await api.GET(`/reports/r-${id}.csv`);",
        "  await api.GET('/users/');",  # with the prefix of its router
        "  await api.POST(`/users/${id}/ban`);",
        "  await api.GET(`/${id}/latest`);",  # may be another path: no guess
        "  await api.POST('/health');",  # not that method
        "  await api.GET('/ws');",
        "  await api.GET('/things');",
        "}",
    ]
    files = {
        "api.py": API,
        "web/load.ts": "\n".join(client),
        "web/client.ts": "export const api = make();\nexport const GET = 1;\n",  # an unrelated constant
        "tests/test_api.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/things')\ndef fake(): ...\n",
    }
    wid = _index(services, tmp_path, files)
    load = "ts:web/load.ts:load"
    assert _links(services, wid, load) == {
        (3, "health"), (4, "thing"), (5, "latest"), (6, "drop"), (7, "file"), (8, "report"),
        (9, "list_users"), (10, "ban"),
    }  # fmt: skip
    callees = services.get_symbol(wid, load)["callees"]
    assert "ts:web/client.ts:GET" not in {e["other_id"] for e in callees}
    # Both ways: the handler names its callers, a click on the request leads there.
    (caller,) = [e for e in services.get_symbol(wid, "py:api.py:health")["callers"] if e["kind"] == "calls"]
    assert (caller["other_id"], caller["resolver"]) == (load, "route")
    there = services.go_to_definition(wid, "web/load.ts", 3, client[2].index("GET") + 1)
    assert (there["symbol"]["id"], there["how"], there["confidence"]) == ("py:api.py:health", "route", "medium")


def test_two_handlers_that_fit_alike_give_no_link_until_one_is_gone(tmp_path: Path, services: Services) -> None:
    other = "from flask import Flask\napp = Flask(__name__)\n"
    other += "@app.route('/health', methods=['GET', 'POST'])\ndef up(): ...\n"
    wid = _index(
        services,
        tmp_path,
        {"api.py": API, "other.py": other, "web/a.js": "export const f = () => { fetch('/health'); };\n"},
    )
    f = "js:web/a.js:f"
    assert _links(services, wid, f) == set()
    for text, found in ((other.replace("/health", "/up"), {(1, "health")}), (other, set())):
        (tmp_path / "other.py").write_text(text)  # only the server's file is read again
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
        assert _links(services, wid, f) == found
    (tmp_path / "api.py").write_text(API.replace("/health", "/alive"))
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert _links(services, wid, f) == {(1, "up")}
    (tmp_path / "web/a.js").write_text("\nexport const f = () => { fetch('/alive'); };\n")
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert _links(services, wid, f) == {(2, "health")}


def test_a_client_of_the_project_keeps_its_own_call_beside_the_link(tmp_path: Path, services: Services) -> None:
    client = (
        "import * as http from './http';\nexport function f() { http.get('/health'); }\n"
        "export class Api {\n  get(p) {}\n  ask() { this.get('/health'); }\n}\n"
    )
    wid = _index(services, tmp_path, {"api.py": API, "web/http.ts": "export function get(p) {}\n", "web/a.ts": client})
    for symbol, own in (("ts:web/a.ts:f", "ts:web/http.ts:get"), ("ts:web/a.ts:Api.ask", "ts:web/a.ts:Api.get")):
        callees = {e["other_id"]: e["resolver"] for e in services.get_symbol(wid, symbol)["callees"]}
        assert callees == {own: "treesitter", "py:api.py:health": "route"}


def test_a_test_that_makes_the_request_is_a_test_of_the_handler(tmp_path: Path, services: Services) -> None:
    test = "it('is up', async () => { await fetch('/health'); });\n"
    wid = _index(services, tmp_path, {"api.py": API, "web/up.test.js": test})
    for _ in range(2):  # a second pass finds the test's own link beside the request's
        callers = services.get_symbol(wid, "py:api.py:health")["callers"]
        assert {(e["other_id"], e["kind"]) for e in callers if e["resolver"] == "route"} == {
            ("js:web/up.test.js:<module>", "calls"),
            ("js:web/up.test.js:<module>", "tests"),
        }
        services.jobs.wait(job := services.start_index(wid)["job_id"], timeout=60)
        assert services.job_status(wid, job)["state"] == "done"


def test_express_and_django_routes_answer_too(tmp_path: Path, services: Services) -> None:
    wid = _index(
        services,
        tmp_path,
        {
            "server.js": (
                "const express = require('express');\nconst app = express();\n"
                "function show(req, res) {}\nfunction any(req, res) {}\n"
                "app.get('/posts/:id', show);\napp.all('/any', any);\n"
            ),
            "urls.py": (
                "from django.urls import path, re_path\nimport views\n"
                "urlpatterns = [path('items/<int:pk>/', views.item), re_path('^old/$', views.old)]\n"
            ),
            "views.py": "def item(request, pk): ...\ndef old(request): ...\n",
            "web/a.js": (
                "export function f(id) {\n  fetch(`/posts/${id}`);\n  axios.put('/any');\n"
                "  axios.patch(`/items/${id}`);\n  fetch('/old');\n}\n"
            ),
        },
    )
    assert _links(services, wid, "js:web/a.js:f") == {(2, "show"), (3, "any"), (4, "item")}


def test_a_precise_answer_for_the_method_keeps_the_link(tmp_path: Path, services: Services) -> None:
    client = "export class Api { GET(p) {} }\nexport function f(api) { api.GET('/health'); }\n"
    wid = _index(services, tmp_path, {"api.py": API, "web/a.ts": client})
    store = services.workspaces.get(wid).store
    fhash, sites = store.precise_sites("web/a.ts") or (b"", [])
    (ref,) = [s for s in sites if s[3] == "GET"]
    store.apply_precise("web/a.ts", fhash, [(ref[0], "web/a.ts", 1, "GET")], [ref[0]])
    callees = {e["other_id"]: e["resolver"] for e in services.get_symbol(wid, "ts:web/a.ts:f")["callees"]}
    assert callees == {"ts:web/a.ts:Api.GET": "jedi", "py:api.py:health": "route"}


def test_a_route_that_takes_every_path_is_not_guessed(tmp_path: Path, services: Services) -> None:
    main = (
        "from fastapi import FastAPI\nfrom users import router\napp = FastAPI()\n"
        "app.include_router(router, prefix='/api')\n"
        "@app.get('/{full_path:path}')\ndef spa(full_path): ...\n"
        "@app.get('/{lang}/{rest:path}')\ndef page(lang, rest): ...\n"
    )
    users = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/users/{id}')\ndef user(id): ...\n"
    client = "export function f(id) {\n  fetch(`/api/users/${id}`);\n  fetch(`/users/${id}`);\n}\n"
    wid = _index(services, tmp_path, {"main.py": main, "users.py": users, "web/a.js": client})
    assert _links(services, wid, "js:web/a.js:f") == {(3, "user")}  # not spa: its real route has a prefix


def test_a_fallback_below_a_prefix_does_not_stand_in_for_a_route_of_another_file(
    tmp_path: Path, services: Services
) -> None:
    main = (
        "from fastapi import FastAPI\nfrom users import router\napp = FastAPI()\n"
        "app.include_router(router, prefix='/api')\n"
        "@app.get('/api/{rest:path}')\ndef not_found(rest): ...\n"
    )
    users = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/users/{id}')\ndef user(id): ...\n"
    users += "@router.get('/files/{p:path}')\ndef file(p): ...\n"
    admin = "from fastapi import APIRouter\nr = APIRouter(prefix=f'{V}/admin')\n@r.get('/roles')\ndef roles(): ...\n"
    client = "export function f(id) {\n  fetch(`/api/users/${id}`);\n  fetch('/api/a/b');\n"
    client += "  fetch('/api/v1/admin/roles');\n  fetch('/api/files/a/b/c');\n}\n"
    files = {"main.py": main, "users.py": users, "admin.py": admin, "web/a.js": client}
    wid = _index(services, tmp_path, files)
    assert _links(services, wid, "js:web/a.js:f") == {(3, "not_found")}


def test_a_prefix_that_is_not_read_gives_no_link(tmp_path: Path, services: Services) -> None:
    api = (
        "from fastapi import APIRouter\nV = '/v1'\n"
        "admin = APIRouter(prefix=f'{V}/admin')\n@admin.get('/users')\ndef admins(): ...\n"
        "def make():\n    r = APIRouter(prefix='/made')\n    @r.get('/users')\n    def made(): ...\n"
        "two = APIRouter(prefix='/a')\ntwo = APIRouter()\n@two.get('/two')\ndef b(): ...\n"
        "plain = APIRouter(prefix=None)\n@plain.get('/plain')\ndef plainly(): ...\n"
    )
    client = (
        "export function f() {\n  fetch('/users');\n  fetch('/made/users');\n  fetch('/two');\n"
        "  fetch('/a/two');\n  fetch('/plain');\n}\n"
    )
    wid = _index(services, tmp_path, {"api.py": api, "web/a.js": client})
    assert _links(services, wid, "js:web/a.js:f") == {(3, "make.made"), (6, "plainly")}
    routes = {e.detail for e in PythonAdapter().extract("api.py", api.encode()).entries}
    assert routes == {"GET …/users", "GET /made/users", "GET …/two", "GET /plain"}


def test_a_prefix_belongs_to_the_router_of_its_function() -> None:
    src = (
        "from fastapi import APIRouter\n"
        "def register(router):\n    @router.get('/users')\n    def users(): ...\n"
        "def make():\n    router = APIRouter(prefix='/admin')\n    @router.get('/roles')\n    def roles(): ...\n"
        "outer = APIRouter(prefix='/outer')\n"
        "def more():\n    @outer.get('/one')\n    def one(): ...\n"
        "class App:\n    def __init__(self):\n        self.r = APIRouter(prefix='/app')\n"
        "    def add(self):\n        @self.r.get('/two')\n        def two(): ...\n"
    )
    routes = [e.detail for e in PythonAdapter().extract("api.py", src.encode()).entries]
    assert routes == ["GET /users", "GET /admin/roles", "GET /outer/one", "GET /app/two"]


def test_a_prefix_is_followed_through_global_and_nonlocal() -> None:
    src = (
        "from fastapi import APIRouter\n"
        "def init():\n    global router\n    router = APIRouter(prefix='/x')\n"
        "    def inner():\n        global other\n    other = APIRouter(prefix='/local')\n"
        "@router.get('/a')\ndef a(): ...\n@other.get('/b')\ndef b(): ...\n"
        "def outer():\n    r = None\n    def fill():\n        nonlocal r\n        r = APIRouter(prefix='/y')\n"
        "    @r.get('/c')\n    def c(): ...\n"
        "def far(p, q=None):\n    def mid():\n        def fill():\n            nonlocal p\n"
        "            p = APIRouter(prefix='/z')\n    @p.get('/e')\n    def e(): ...\n"
        "@r.get('/d')\ndef d(): ...\n"
    )
    routes = [e.detail for e in PythonAdapter().extract("api.py", src.encode()).entries]
    assert routes == ["GET /x/a", "GET /b", "GET /y/c", "GET /z/e", "GET /d"]


@pytest.mark.parametrize("bind", ["r, s = None, None", "with a() as r: pass", "for r in (): pass", "import r"])
def test_nonlocal_stops_at_any_way_to_bind_the_name(bind: str) -> None:
    src = (
        "from fastapi import APIRouter\nr = APIRouter()\n@r.get('/d')\ndef d(): ...\n"
        f"def outer():\n    {bind}\n    def fill():\n        nonlocal r\n        r = APIRouter(prefix='/y')\n"
        "    @r.get('/c')\n    def c(): ...\n"
    )
    routes = [e.detail for e in PythonAdapter().extract("api.py", src.encode()).entries]
    assert routes == ["GET /d", "GET /y/c"]


def test_a_query_added_to_the_path_is_not_part_of_its_last_word(tmp_path: Path, services: Services) -> None:
    api = (
        "from fastapi import FastAPI\napp = FastAPI()\n"
        "@app.get('/users')\ndef users(): ...\n@app.get('/{page}')\ndef page(page): ...\n"
        "@app.get('/files/v{n}')\ndef version(n): ...\n@app.get('/files/v')\ndef versions(): ...\n"
    )
    asked = {
        "'/users' + q": "users",
        "`/users${q}`": "users",
        "`/about${q}`": "page",
        "`/files/v${q}`": "versions",
        "`/${q}`": "page",
    }
    client = "".join(f"export function f{i}(q) {{ fetch({path}); }}\n" for i, path in enumerate(asked))
    wid = _index(services, tmp_path, {"api.py": api, "web/a.js": client})
    for i, (path, handler) in enumerate(asked.items()):
        assert {name for _, name in _links(services, wid, f"js:web/a.js:f{i}")} == {handler}, path


def test_a_verb_after_a_parameter_is_spelled_out(tmp_path: Path, services: Services) -> None:
    api = (
        "from fastapi import FastAPI\napp = FastAPI()\n"
        "@app.get('/items/{id}')\ndef item(id): ...\n@app.get('/items/{id}:status')\ndef status(id): ...\n"
        "@app.post('/items/{id}:close')\ndef close(id): ...\n"
        "@app.get('/items/r-{n}.csv')\ndef report(n): ...\n"
    )
    client = (
        "export function f(id) {\n  fetch(`/items/${id}`);\n  fetch(`/items/${id}:status`);\n"
        "  axios.post('/items/new');\n  fetch(`/items/r-${id}.csv`);\n}\n"
    )
    wid = _index(services, tmp_path, {"api.py": api, "web/a.js": client})
    assert _links(services, wid, "js:web/a.js:f") == {(2, "item"), (3, "status"), (5, "report")}


def test_a_route_that_a_test_declares_answers_no_other_test(tmp_path: Path, services: Services) -> None:
    fake = "from fastapi import FastAPI\napp = FastAPI()\n"
    fake += "@app.get('/health')\ndef fake(): ...\n@app.get('/only')\ndef only(): ...\n"
    client = "it('is up', async () => { await fetch('/health');\n await fetch('/only'); });\n"
    wid = _index(services, tmp_path, {"api.py": API, "tests/test_x.py": fake, "web/up.test.js": client})
    assert {name for _, name in _links(services, wid, "js:web/up.test.js:<module>")} == {"health"}
