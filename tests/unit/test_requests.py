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


@pytest.mark.parametrize(("prefix", "links"), [("settings.API", set()), ("'/api'", {(2, "user")})])
def test_a_route_that_takes_every_path_is_not_guessed(
    prefix: str, links: set[tuple[int, str]], tmp_path: Path, services: Services
) -> None:
    main = (
        "from fastapi import FastAPI\nfrom users import router\napp = FastAPI()\n"
        f"app.include_router(router, prefix={prefix})\n"
        "@app.get('/{full_path:path}')\ndef spa(full_path): ...\n"
        "@app.get('/{lang}/{rest:path}')\ndef page(lang, rest): ...\n"
    )
    users = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/users/{id}')\ndef user(id): ...\n"
    client = "export function f(id) {\n  fetch(`/api/users/${id}`);\n  fetch(`/users/${id}`);\n}\n"
    wid = _index(services, tmp_path, {"main.py": main, "users.py": users, "web/a.js": client})
    assert _links(services, wid, "js:web/a.js:f") == links  # never spa: a route may have a prefix that is not read


def test_a_fallback_below_a_prefix_does_not_stand_in_for_a_route_of_another_file(
    tmp_path: Path, services: Services
) -> None:
    main = (
        "from fastapi import FastAPI\nfrom users import router\napp = FastAPI()\n"
        "app.include_router(router, prefix=settings.API)\n"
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


# -- prefixes that another file gives a router (ADR-92)


def _routes(services: Services, wid: str) -> dict[str, str]:
    """Handler's name -> the address of its route."""
    return {e["name"]: e["detail"] for e in services.entry_points(wid, "route")["entries"]}


def test_a_router_has_the_prefixes_of_the_files_that_include_it(tmp_path: Path, services: Services) -> None:
    head = "from fastapi import APIRouter\n"
    main = (
        "from fastapi import FastAPI\nfrom app.api import api\nfrom app import admin\nfrom app.items import router\n"
        "PREFIX = '/api'\nadmin_app = FastAPI()\n"
        "@admin_app.get('/roles')\ndef roles(): ...\n"
        "def create():\n    app = FastAPI()\n    v1 = APIRouter(prefix='/v1')\n    v1.include_router(router)\n"
        "    v1.include_router(router=admin.router, prefix='/staff')\n    app.include_router(v1, prefix='/x')\n"
        "    app.include_router(api, prefix=PREFIX)\n    app.mount('/admin', admin_app)\n"
        "    app.include_router(router, prefix='/v2')\n"
    )
    files = {
        "app/__init__.py": "",
        "app/main.py": main,
        "app/api.py": head + "from app import users\napi = APIRouter(prefix='/v0')\napi.include_router(users.router)\n",
        "app/users.py": head + "router = APIRouter(prefix='/users')\n@router.get('')\ndef users(): ...\n",
        "app/items.py": head + "router = APIRouter()\n@router.get('/items/{id}')\ndef item(id): ...\n",
        "app/admin.py": head + "router = APIRouter()\n@router.get('')\ndef staff(): ...\n",
        "app/alone.py": head + "router = APIRouter()\n@router.get('')\ndef alone(): ...\n",
        "tests/test_users.py": "from fastapi import FastAPI\nfrom app.users import router\napp = FastAPI()\n"
        "app.include_router(router, prefix='/t')\n",
        "web/a.js": "export function f(id) {\n  fetch('/api/v0/users');\n  fetch('/users');\n\n"
        "  fetch(`/x/v1/items/${id}`);\n  fetch(`/items/${id}`);\n  fetch('/x/v1/staff');\n  fetch('/admin/roles');\n"
        "  fetch('/t/users');\n  fetch('/');\n}\n"
        "export function g(id) {\n  fetch(`/v2/items/${id}`);\n}\n",
    }
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {
        "users": "GET /api/v0/users",
        "item": "GET /v2/items/{id}, GET /x/v1/items/{id}",
        "staff": "GET /x/v1/staff",
        "roles": "GET /admin/roles",
        "alone": "GET …",
    }
    assert _links(services, wid, "js:web/a.js:f") == {
        (2, "users"), (5, "item"), (7, "staff"), (8, "roles"),
    }  # fmt: skip
    assert _links(services, wid, "js:web/a.js:g") == {(13, "item")}


def test_a_router_found_by_its_name_alone_is_not_taken(tmp_path: Path, services: Services) -> None:
    """The file named does not define it, and a file nothing imports has the only one of that name."""
    files = {
        "pkg/__init__.py": "X = 1\n",
        "main.py": "from fastapi import FastAPI\nimport pkg\nfrom pkg import users\napp = FastAPI()\n"
        "app.include_router(users, prefix='/p')\napp.include_router(pkg.items, prefix='/q')\n",
        "u.py": "from fastapi import APIRouter\nusers = APIRouter()\nitems = APIRouter()\n"
        "@users.get('/users')\ndef a(): ...\n@items.get('/items')\ndef b(): ...\n",
        "m.js": "export const other = 1;\n",
        "app.js": "import express from 'express';\nimport { shop } from './m';\nconst app = express();\n"
        "app.use('/x', shop);\n",
        "r.js": "import { Router } from 'express';\nexport const shop = Router();\n"
        "export function c(req, res) {}\nshop.get('/shop', c);\n",
    }
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {"a": "GET /users", "b": "GET /items", "c": "GET /shop"}


def test_a_changed_prefix_moves_the_routes_of_the_files_it_covers(tmp_path: Path, services: Services) -> None:
    main = "from fastapi import FastAPI\nimport users\napp = FastAPI()\napp.include_router(users.router, prefix='/a')\n"
    users = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/users')\ndef users(): ...\n"
    client = "export function f() {\n  fetch('/a/users');\n  fetch('/b/users');\n  fetch('/users');\n}\n"
    wid = _index(services, tmp_path, {"main.py": main, "users.py": users, "web/a.js": client})
    assert _links(services, wid, "js:web/a.js:f") == {(2, "users")}
    for text, line, route in [
        (main.replace("'/a'", "'/b'"), 3, "GET /b/users"),
        (main.replace("'/a'", "settings.API"), 0, "GET …/users"),
        ("", 4, "GET /users"),
    ]:
        assert _index(services, tmp_path, {"main.py": text}) == wid
        assert _links(services, wid, "js:web/a.js:f") == ({(line, "users")} if line else set())
        assert _routes(services, wid) == {"users": route}


def test_a_blueprint_is_registered_below_a_prefix(tmp_path: Path, services: Services) -> None:
    """Flask: `url_prefix` at the registration stands for the blueprint's own one, and a blueprint in another
    has both. The routes may be in a third file, which imports the blueprint."""
    files = {
        "app.py": "from flask import Flask\nfrom auth import bp\nfrom shop import shop\n"
        "def create_app():\n    app = Flask(__name__)\n    app.register_blueprint(bp, url_prefix='/auth/')\n"
        "    app.register_blueprint(shop)\n",
        "auth.py": "from flask import Blueprint\nbp = Blueprint('auth', __name__, url_prefix='/old')\n",
        "login.py": "from flask import request\nfrom auth import bp\n"
        "@bp.route('/login', methods=['POST'])\ndef login(): ...\n"
        "def one():\n    from auth import bp as b\n    @b.route('/one')\n    def first(): ...\n"
        "def two():\n    from shop import shop as b\n    @b.route('/two')\n    def second(): ...\n"
        "def late(bp):\n    @bp.route('/late')\n    def later(): ...\n",
        "shop.py": "from flask import Blueprint\nshop = Blueprint('shop', __name__, url_prefix='/shop')\n"
        "cart = Blueprint('cart', __name__, url_prefix='/cart')\nshop.register_blueprint(cart)\n"
        "@cart.get('/')\ndef show(): ...\n",
        "web/a.js": "export function f() {\n  fetch('/auth/login', { method: 'POST' });\n  fetch('/shop/cart/');\n}\n",
    }
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {
        "login": "POST /auth/login", "later": "GET /late", "first": "GET /one", "second": "GET /two",
        "show": "GET /shop/cart/",
    }  # fmt: skip
    assert _links(services, wid, "js:web/a.js:f") == {(2, "login"), (3, "show")}


def test_django_urls_are_included_below_a_path(tmp_path: Path, services: Services) -> None:
    head = "from django.urls import include, path\nfrom shop import views\n"
    files = {
        "shop/__init__.py": "",
        "shop/views.py": "".join(f"def {n}(request): ...\n" for n in ("item", "top", "about", "news", "odd")),
        "shop/urls.py": head + "urlpatterns = [path('items/<int:pk>/', views.item)]\n",
        "shop/top.py": head + "urlpatterns = [path('', views.top)]\n",
        "shop/odd.py": head + "urlpatterns = [path('odd/', views.odd)]\n",
        "site_urls.py": head + "from shop import top\nextra = [path('about/', views.about)]\n"
        "urlpatterns = [\n    path('shop/', include('shop.urls')),\n    path('top/', include((top, 'top'))),\n"
        "    path('info/', include(extra)),\n    path('a/', include([path('news/', views.news)])),\n"
        "    path(ODD, include('shop.odd')),\n]\npath(extra, views)\n",
        "web/a.js": "export function f(id) {\n  fetch(`/shop/items/${id}/`);\n  fetch('/top/');\n"
        "  fetch('/info/about/');\n"
        "  fetch('/a/news/');\n  fetch('/news/');\n  fetch('/odd/');\n}\n",
    }
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {
        "item": "shop/items/<int:pk>/", "top": "top/", "about": "info/about/", "news": "a/news/", "odd": "…/odd/",
    }  # fmt: skip
    assert _links(services, wid, "js:web/a.js:f") == {(2, "item"), (3, "top"), (4, "about"), (5, "news")}
    included = {e["other_id"] for e in services.get_symbol(wid, "py:site_urls.py:<module>")["callees"]}
    assert included >= {"py:shop/urls.py:<module>", "py:shop/odd.py:<module>"}  # as Django imports them


def test_express_routers_are_used_below_a_path(tmp_path: Path, services: Services) -> None:
    handler = "function {0}(req, res) {{}}\n"
    files = {
        "srv/app.js": "const express = require('express');\nconst users = require('./users');\n"
        "const app = express();\nmodule.exports = app;\napp.use(express.json());\napp.use('/api', check, users);\n"
        "app.use('/v1', require('./routes'));\napp.use(['/p', '/q'], require('./many'));\nfunction check() {}\n",
        "srv/users.js": "const router = require('express').Router();\nrouter.get('/users/:id', user);\n"
        + handler.format("user") + "module.exports = router;\n",
        "srv/routes.js": "const { Router } = require('express');\nconst items = require('./items');\n"
        "const all = Router();\nall.use('/items/', items);\nmodule.exports = all;\n",
        "srv/items.js": "const r = require('express').Router();\nr.post('/', add);\n"
        + handler.format("add") + "module.exports = r;\n",
        "srv/many.js": "const r = require('express').Router();\nr.get('/many', many);\n"
        + handler.format("many") + "module.exports = r;\n",
        "srv/app.ts": "import express from 'express';\nimport shop, { admin } from './shop';\nconst app = express();\n"
        "app.use('/shop', shop);\napp.use(admin);\n",
        "srv/shop.ts": "import { Router } from 'express';\nconst shop = Router();\nexport const admin = Router();\n"
        "shop.get('/list', list);\nadmin.get('/admin', staff);\n"
        + handler.format("list") + handler.format("staff") + "export default shop;\n",
        "web/a.js": "export function f(id) {\n  fetch(`/api/users/${id}`);\n  fetch(`/users/${id}`);\n"
        "  fetch('/v1/items/', { method: 'POST' });\n  fetch('/shop/list');\n  fetch('/admin');\n"
        "  fetch('/many');\n}\n",
    }  # fmt: skip
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {
        "user": "GET /api/users/:id", "add": "POST /v1/items/", "many": "GET …/many",
        "list": "GET /shop/list", "staff": "GET /admin",
    }  # fmt: skip
    assert _links(services, wid, "js:web/a.js:f") == {(2, "user"), (4, "add"), (5, "list"), (6, "staff")}


def test_routers_that_serve_each_other_end(tmp_path: Path, services: Services) -> None:
    code = (
        "from fastapi import APIRouter\na = APIRouter(prefix='/a')\nb = APIRouter(prefix='/b')\n"
        "a.include_router(b)\nb.include_router(a)\n@a.get('/x')\ndef x(): ...\n"
    )
    wid = _index(services, tmp_path, {"m.py": code})
    assert _routes(services, wid)["x"] in {"GET /a/x", "GET /b/a/x"}


def test_an_exported_router_is_not_served_twice(tmp_path: Path, services: Services) -> None:
    code = (
        "const express = require('express');\nconst app = express();\nconst r = express.Router();\n"
        "r.get('/x', x);\napp.use('/a', r);\nmodule.exports = r;\nfunction x() {}\n"
    )
    assert _routes(services, _index(services, tmp_path, {"m.js": code})) == {"x": "GET /a/x"}


@pytest.mark.parametrize(
    ("use", "route", "line"),
    [
        ("app.use(API, users)", "GET /api/users", 2),
        ("app.use(config.prefix, users)", "GET …/users", 0),
        ("app.use(prefix, users)", "GET …/users", 0),
        ("app.use(check, users)", "GET /users", 3),
        ("app.use(`${API}/v1`, users)", "GET …/users", 0),
        ("module.exports = (app) => { app.use('/api', users) }", "GET /api/users", 2),
    ],
)
def test_what_express_uses_first_is_a_path_or_a_middleware(
    use: str, route: str, line: int, tmp_path: Path, services: Services
) -> None:
    app = "const users = require('./users');\nconst API = '/api';\nfunction check() {}\n" + use + ";\n"
    users = "const r = require('express').Router();\nr.get('/users', list);\nfunction list() {}\nmodule.exports = r;\n"
    client = "export function f() {\n  fetch('/api/users');\n  fetch('/users');\n}\n"
    wid = _index(services, tmp_path, {"app.js": app, "users.js": users, "web/a.js": client})
    assert _routes(services, wid) == {"list": route}
    assert _links(services, wid, "js:web/a.js:f") == ({(line, "list")} if line else set())


@pytest.mark.parametrize(
    ("main", "route"),
    [
        ("from core import app\nfrom users import router\napp.include_router(router, prefix='/api')\n",
         "GET /api/users"),
        ("def init(app):\n    from users import router\n    app.register_blueprint(router, url_prefix='/api')\n",
         "GET /api/users"),
        ("from users import router\nP = '/api'\nP += '/v1'\napp.include_router(router, prefix=P)\n", "GET …/users"),
        ("from users import router\nfor P in ps:\n    app.include_router(router, prefix=P)\n", "GET …/users"),
        ("from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/other')\ndef other(): ...\n"
         "def create(app):\n    from users import router\n    app.include_router(router, prefix='/api')\n",
         "GET /api/users"),
    ],
)  # fmt: skip
def test_a_file_that_only_mounts_and_the_names_it_binds(
    main: str, route: str, tmp_path: Path, services: Services
) -> None:
    users = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/users')\ndef users(): ...\n"
    wid = _index(services, tmp_path, {"main.py": main, "users.py": users, "core.py": "app = make()\n"})
    routes = _routes(services, wid)
    assert routes.pop("other", "GET /other") == "GET /other"
    assert routes == {"users": route}


def test_django_lists_that_are_added_to_others(tmp_path: Path, services: Services) -> None:
    head = "from django.urls import include, path\nimport views\n"
    files = {
        "views.py": "".join(f"def {n}(request): ...\n" for n in "abcde"),
        "sub.py": head + "one = [path('a', views.a)]\ntwo = [path('b', views.b)]\nthree = [path('c', views.c)]\n"
        "urlpatterns = [path('d', views.d), *three] + one\nurlpatterns += two\n",
        "main.py": head + "late = []\nlate += [path('e', views.e)]\n"
        "urlpatterns = [path('api/', include('sub')), path('l/', include(late))]\n",
    }
    wid = _index(services, tmp_path, files)
    assert _routes(services, wid) == {"a": "api/a", "b": "api/b", "c": "api/c", "d": "api/d", "e": "l/e"}


def test_other_ways_to_mount_and_to_name_a_handler(tmp_path: Path, services: Services) -> None:
    files = {
        "main.py": "from fastapi import FastAPI\nfrom core import sub, router, many\napp = FastAPI()\n"
        "app.mount(path='/s', app=sub)\napp.include_router(router, prefix='/items')\n"
        + "".join(f"app.include_router(many, prefix='/m{n:02}')\n" for n in range(20)),
        "core.py": "from fastapi import APIRouter, FastAPI\nsub = FastAPI()\nrouter = APIRouter()\nmany = APIRouter()\n"
        "@sub.get('/u')\ndef u(): ...\n@many.get('/n')\ndef n(): ...\n",
        "items.py": "from fastapi import Depends\nfrom core import router\n@router.get('')\ndef items(): ...\n",
        "app.js": "const app = require('express')();\napp.use('/a', [r]);\nconst r = require('express').Router();\n"
        "r.get('/l', list);\nr.get('/x', require('./h').list);\nfunction list() {}\n",
        "h.js": "function list() {}\nmodule.exports = { list };\n",
    }
    wid = _index(services, tmp_path, files)
    routes = _routes(services, wid)
    assert routes.pop("n") == ", ".join(f"GET /m{n:02}/n" for n in range(16))  # the first 16 addresses
    assert routes == {"u": "GET /s/u", "items": "GET /items", "list": "GET /a/l"}
