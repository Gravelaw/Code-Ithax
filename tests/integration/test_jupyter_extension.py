"""The Jupyter server extension (codeithax-jupyter, ADR-65): /codeithax/* forwarded to a real server."""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from codeithax_jupyter import handlers
from codeithax_jupyter.discovery import discovery_file, read_server, server_env
from codeithax_jupyter.handlers import forwardable

# pytest-jupyter's fixtures for this module only: loaded as a plugin, its call hook would run every test of
# the session on its own event loop.
from pytest_jupyter.jupyter_server import *  # noqa: F403
from tornado.httpclient import HTTPClientError

from codeithax.api.app import create_app
from codeithax.core import paths
from codeithax.services.core import Services

TOKEN = "t" * 40


def json_type() -> dict[str, str]:
    """A fresh header dict each time: jp_fetch adds its sign-in header to the one it is given."""
    return {"Content-Type": "application/json"}


class Live:
    """A real Code-Ithax server on a socket, and its discovery file."""

    def __init__(self, runtime: Path) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = int(s.getsockname()[1])
        self.services = Services(workers=1, watch=False)
        config = uvicorn.Config(
            create_app(self.services, TOKEN, self.port), host="127.0.0.1", port=self.port, log_level="warning"
        )
        self.srv = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.srv.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.srv.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert self.srv.started
        self.info = {"pid": os.getpid(), "port": self.port, "token": TOKEN, "version": "0.0.1"}
        self.runtime = runtime

    def publish(self, name: str = "server.json") -> None:
        (self.runtime / "codeithax").mkdir(parents=True, exist_ok=True)
        (self.runtime / "codeithax" / name).write_text(json.dumps(self.info))

    def stop(self) -> None:
        self.srv.should_exit = True
        self.thread.join(10)
        self.services.close()


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "run"
    path.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(path))
    return path


@pytest.fixture
def static(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The panel page's built files: a stand-in folder, empty until a test writes it."""
    path = tmp_path / "static"
    path.mkdir()
    monkeypatch.setattr(handlers, "STATIC", path)
    return path


@pytest.fixture
def jp_server_config(runtime: Path, command: list[str], static: Path) -> dict[str, Any]:
    return {"ServerApp": {"jpserver_extensions": {"codeithax_jupyter": True}}, "CodeIthax": {"command": command}}


@pytest.fixture
def live(runtime: Path) -> Iterator[Live]:
    server = Live(runtime)
    server.publish()
    yield server
    server.stop()


Fetch = Callable[..., Any]


def on_jupyter_loop(test: Callable[..., Any]) -> Callable[..., None]:
    """Runs an async test on the loop the Jupyter server serves on (pytest-jupyter's), not pytest-asyncio's."""
    sig = inspect.signature(test)
    loop_param = inspect.Parameter("jp_asyncio_loop", inspect.Parameter.KEYWORD_ONLY)

    @functools.wraps(test)
    def run(*args: Any, jp_asyncio_loop: Any, **kwargs: Any) -> None:
        jp_asyncio_loop.run_until_complete(test(*args, **kwargs))

    del run.__wrapped__  # type: ignore[attr-defined]
    run.__signature__ = sig.replace(parameters=[*sig.parameters.values(), loop_param])  # type: ignore[attr-defined]
    return run


async def _json(jp_fetch: Fetch, *parts: str, **kw: Any) -> tuple[int, Any]:
    try:
        r = await jp_fetch(*parts, **kw)
    except HTTPClientError as e:
        assert e.response is not None
        return e.code, json.loads(e.response.body)
    return r.code, json.loads(r.body)


@on_jupyter_loop
async def test_no_server_and_none_to_start(jp_fetch: Fetch, jp_serverapp: Any) -> None:
    assert await _json(jp_fetch, "codeithax", "hello") == (
        503,
        {"code": "not_running", "detail": "Code-Ithax is not running; start it with `codeithax serve`."},
    )


@on_jupyter_loop
async def test_requests_go_through_with_the_token_kept_out_of_the_page(
    jp_fetch: Fetch, jp_serverapp: Any, jp_root_dir: Path, live: Live
) -> None:
    code, hello = await _json(jp_fetch, "codeithax", "hello")
    assert code == 200 and hello["connected"] and hello["api_version"].startswith("1.")
    (jp_root_dir / "a.py").write_text("def f():\n    return 1\n")
    code, ws = await _json(jp_fetch, "codeithax", "workspace", method="POST", body="")
    assert code == 200 and Path(ws["root"]) == jp_root_dir.resolve()
    # A write with a body and a query, then a read with an encoded path part, both forwarded as sent.
    code, job = await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws["id"], "index", method="POST", body="")
    assert code == 200 and "job_id" in job
    live.services.jobs.wait(job["job_id"], timeout=30)
    code, found = await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws["id"], "symbols", params={"q": "f"})
    assert code == 200 and [s["id"] for s in found["items"]] == ["py:a.py:f"]
    # The server's own answer comes back, error or not, with only its content type.
    r = await jp_fetch(
        "codeithax", "api", "v1", "ws", ws["id"], "symbol", params={"id": "py:a.py:g"}, raise_error=False
    )
    assert r.code == 404 and json.loads(r.body)["code"] == "not_found"
    assert TOKEN not in r.body.decode() and not any(TOKEN in v for _, v in r.headers.get_all())


@pytest.mark.parametrize(
    "path",
    [
        "codeithax/api/v1/%2e%2e/launch",
        "codeithax/api/v1/ws/../../launch",
        "codeithax/api/v1/ws/%2E.",
        "codeithax/launch",
    ],
)
@on_jupyter_loop
async def test_only_the_api_is_forwarded(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], live: Live, path: str
) -> None:
    r = await http_server_client.fetch(f"{jp_base_url}{path}", headers=jp_auth_header, raise_error=False)
    assert r.code == 404


@on_jupyter_loop
async def test_a_page_not_signed_in_to_jupyter_reaches_nothing(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], live: Live
) -> None:
    url = f"{jp_base_url}codeithax/api/v1/ws"
    assert (await http_server_client.fetch(url, headers=jp_auth_header, raise_error=False)).code == 200
    for method, body in (("GET", None), ("POST", b"{}")):
        r = await http_server_client.fetch(url, method=method, body=body, raise_error=False)
        assert r.code == 403


@on_jupyter_loop
async def test_a_restarted_server_is_found_again(jp_fetch: Fetch, jp_serverapp: Any, live: Live, runtime: Path) -> None:
    assert (await _json(jp_fetch, "codeithax", "api", "v1", "ws"))[0] == 200
    second = Live(runtime)
    try:
        live.stop()
        second.publish()
        assert await _json(jp_fetch, "codeithax", "api", "v1", "ws") == (200, [])
    finally:
        second.stop()


@on_jupyter_loop
async def test_a_server_of_another_api_version_is_refused(
    jp_fetch: Fetch, jp_serverapp: Any, live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codeithax.services.core.API_VERSION", "2.0")
    code, out = await _json(jp_fetch, "codeithax", "api", "v1", "ws")
    assert (code, out["code"]) == (503, "incompatible")


@on_jupyter_loop
async def test_edits_and_deletes_go_through(jp_fetch: Fetch, jp_serverapp: Any, jp_root_dir: Path, live: Live) -> None:
    (jp_root_dir / "a.py").write_text("def f():\n    return 1\n")
    ws = (await _json(jp_fetch, "codeithax", "workspace", method="POST", body=""))[1]["id"]
    job = (await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws, "index", method="POST", body=""))[1]
    live.services.jobs.wait(job["job_id"], timeout=30)
    notes = ("codeithax", "api", "v1", "ws", ws, "notes")
    code, note = await _json(
        jp_fetch, *notes, method="POST", body=json.dumps({"symbol_id": "py:a.py:f", "body": "x"}), headers=json_type()
    )
    assert code == 201
    code, note = await _json(
        jp_fetch, *notes, note["id"], method="PATCH", body=json.dumps({"body": "y"}), headers=json_type()
    )
    assert (code, note["body"]) == (200, "y")
    code, sharing = await _json(
        jp_fetch, *notes, "sharing", method="PUT", body=json.dumps({"enabled": False}), headers=json_type()
    )
    assert (code, sharing["enabled"]) == (200, False)
    # A 204 comes back as a 204 with no body (not as Jupyter's 500), and the note is gone.
    r = await jp_fetch(*notes, note["id"], method="DELETE")
    assert (r.code, r.body) == (204, b"")
    assert (await _json(jp_fetch, *notes, note["id"]))[0] == 404


@on_jupyter_loop
async def test_a_refused_write_is_sent_to_the_restarted_server(
    jp_fetch: Fetch, jp_serverapp: Any, jp_root_dir: Path, live: Live, runtime: Path
) -> None:
    assert (await _json(jp_fetch, "codeithax", "api", "v1", "ws"))[0] == 200
    second = Live(runtime)
    try:
        live.stop()
        second.publish()
        body = json.dumps({"root": str(jp_root_dir)})
        code, ws = await _json(jp_fetch, "codeithax", "api", "v1", "ws", method="POST", body=body, headers=json_type())
        assert code == 200 and Path(ws["root"]) == jp_root_dir.resolve()
        assert [w["id"] for w in second.services.list_workspaces()] == [ws["id"]]
    finally:
        second.stop()


class _ReadOnly:
    """A Jupyter authorizer that lets a signed-in user read the extension's routes but not write."""

    def is_authorized(self, handler: Any, user: Any, action: str, resource: str) -> bool:
        return resource != "codeithax" or action == "read"


@on_jupyter_loop
async def test_jupyters_authorizer_decides_who_may_write(
    jp_fetch: Fetch, jp_serverapp: Any, live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(jp_serverapp.web_app.settings, "authorizer", _ReadOnly())
    assert (await _json(jp_fetch, "codeithax", "api", "v1", "ws"))[0] == 200
    assert (await _json(jp_fetch, "codeithax", "hello"))[0] == 200
    for parts in (("codeithax", "workspace"), ("codeithax", "api", "v1", "ws")):
        r = await jp_fetch(*parts, method="POST", body="{}", raise_error=False)
        assert r.code == 403, parts


@pytest.mark.parametrize("how", ["no such program", "exits without starting"])
@on_jupyter_loop
async def test_a_server_that_does_not_start_is_reported(
    jp_fetch: Fetch, jp_serverapp: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    connection = jp_serverapp.web_app.settings["codeithax_connection"]
    if how == "no such program":
        monkeypatch.setattr(connection, "command", [str(tmp_path / "no-codeithax")])
    else:
        monkeypatch.setattr(connection, "command", [sys.executable, "-c", "pass"])
        monkeypatch.setattr("codeithax_jupyter.discovery.START_WAIT_S", 0.5)
    code, out = await _json(jp_fetch, "codeithax", "hello")
    assert (code, out["code"]) == (503, "start_failed")


class _NoExecute:
    """A Jupyter authorizer that lets a signed-in user read and write but not run code."""

    def is_authorized(self, handler: Any, user: Any, action: str, resource: str) -> bool:
        return action != "execute"


@on_jupyter_loop
async def test_running_code_needs_jupyters_execute(
    jp_fetch: Fetch, jp_serverapp: Any, live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(jp_serverapp.web_app.settings, "authorizer", _NoExecute())
    api = ("codeithax", "api", "v1", "ws", "w1")
    for rest in (("tests", "run"), ("blocks", "run"), ("tests", "agent-run"), ("jobs", "j1", "retry")):
        r = await jp_fetch(*api, *rest, method="POST", body="{}", headers=json_type(), raise_error=False)
        assert r.code == 403, rest
    # A write that runs nothing still reaches the server (which does not know the workspace).
    r = await jp_fetch(*api, "notes", method="POST", body="{}", headers=json_type(), raise_error=False)
    assert r.code in (404, 422)


@on_jupyter_loop
async def test_only_folders_inside_jupyters_root_are_opened(
    jp_fetch: Fetch, jp_serverapp: Any, jp_root_dir: Path, tmp_path: Path, live: Live
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (jp_root_dir / "sub").mkdir()
    for folder, code in ((outside, 403), (jp_root_dir / ".." / "elsewhere", 403), (jp_root_dir / "sub", 200)):
        body = json.dumps({"root": str(folder)})
        r = await jp_fetch(
            "codeithax", "api", "v1", "ws", method="POST", body=body, headers=json_type(), raise_error=False
        )
        assert r.code == code, folder
    # The tutorial's sample project is outside it too (ADR-99).
    r = await jp_fetch(
        "codeithax", "api", "v1", "sample", method="POST", body="", headers=json_type(), raise_error=False
    )
    assert r.code == 403
    assert [Path(w["root"]) for w in live.services.list_workspaces()] == [(jp_root_dir / "sub").resolve()]


@pytest.mark.parametrize(
    "rest",
    ["ws/w1/tests/%72un", "ws/w1/tests%2Frun", "ws/w1/blocks/r%75n", "ws/w1/jobs/j1/r%65try", "ws/a%2Fb/precise"],
)
@on_jupyter_loop
async def test_an_encoded_path_does_not_get_around_execute(
    http_server_client: Any,
    jp_serverapp: Any,
    jp_base_url: str,
    jp_auth_header: dict[str, str],
    live: Live,
    monkeypatch: pytest.MonkeyPatch,
    rest: str,
) -> None:
    monkeypatch.setitem(jp_serverapp.web_app.settings, "authorizer", _NoExecute())
    url = f"{jp_base_url}codeithax/api/v1/{rest}"
    r = await http_server_client.fetch(url, method="POST", body=b"{}", headers=jp_auth_header, raise_error=False)
    assert r.code == 403


@on_jupyter_loop
async def test_an_encoded_path_or_a_relative_folder_does_not_get_around_the_root(
    http_server_client: Any,
    jp_serverapp: Any,
    jp_base_url: str,
    jp_auth_header: dict[str, str],
    jp_root_dir: Path,
    tmp_path: Path,
    live: Live,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "elsewhere").mkdir()
    (jp_root_dir / "inner").mkdir()
    # Relative folders are refused even when Jupyter would find them inside its root: the server resolves
    # them against its own working folder, which may be anywhere.
    monkeypatch.chdir(jp_root_dir)
    headers = {**jp_auth_header, "Content-Type": "application/json"}
    for url, root in (
        ("codeithax/api/v1/w%73", str(tmp_path / "elsewhere")),
        ("codeithax/api/v1/%77s", str(tmp_path / "elsewhere")),
        ("codeithax/api/v1/s%61mple", "inner"),
        ("codeithax/api/v1/ws", "inner"),
        ("codeithax/api/v1/ws", "../elsewhere"),
    ):
        body = json.dumps({"root": root}).encode()
        r = await http_server_client.fetch(
            f"{jp_base_url}{url}", method="POST", body=body, headers=headers, raise_error=False
        )
        assert r.code == 403, (url, root)
    assert live.services.list_workspaces() == []


@on_jupyter_loop
async def test_hello_notices_a_server_that_stopped(jp_fetch: Fetch, jp_serverapp: Any, live: Live) -> None:
    assert (await _json(jp_fetch, "codeithax", "hello"))[0] == 200
    live.stop()
    assert (await _json(jp_fetch, "codeithax", "hello"))[1]["code"] == "not_running"


@pytest.fixture
def starter(tmp_path: Path) -> list[str]:
    """A stand-in for `codeithax`: records how it was run, then publishes a staged discovery file."""
    script = tmp_path / "fake_codeithax.py"
    script.write_text(
        "import json, os, sys\n"
        "run = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'codeithax')\n"
        "json.dump({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'env': sorted(os.environ)},"
        " open(os.path.join(run, 'started.json'), 'w'))\n"
        "os.replace(os.path.join(run, 'staged.json'), os.path.join(run, 'server.json'))\n"
    )
    return [sys.executable, "-I", str(script)]


@pytest.fixture
def command(request: pytest.FixtureRequest, starter: list[str]) -> list[str]:
    """No server is started, unless the test is marked `starts`."""
    return starter if request.node.get_closest_marker("starts") else []


@pytest.mark.starts
@on_jupyter_loop
async def test_a_missing_server_is_started_with_a_filtered_environment(
    jp_fetch: Fetch, jp_serverapp: Any, runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = Live(runtime)
    try:
        server.publish("staged.json")  # the started program publishes it
        monkeypatch.setenv("JUPYTER_TOKEN_SECRET", "x")
        code, hello = await _json(jp_fetch, "codeithax", "hello")
        assert code == 200 and hello["connected"]
        started = json.loads((runtime / "codeithax" / "started.json").read_text())
        assert started["argv"] == ["serve", "--headless", "--quiet"]
        assert Path(started["cwd"]) == Path.home()
        assert "XDG_RUNTIME_DIR" in started["env"] and not any("TOKEN" in k for k in started["env"])
    finally:
        server.stop()


@pytest.mark.parametrize(
    "env", [{"XDG_RUNTIME_DIR": "/r"}, {"CODEITHAX_HOME": "/h"}, {}, {"XDG_RUNTIME_DIR": "/r", "CODEITHAX_HOME": "/h"}]
)
def test_the_discovery_file_is_where_the_server_writes_it(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("CODEITHAX_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    env = {k: str(tmp_path / v.strip("/")) for k, v in env.items()}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert discovery_file(dict(os.environ)) == paths.runtime_dir() / "server.json"


def test_the_started_server_keeps_only_what_it_needs() -> None:
    kept = server_env({"PATH": "/bin", "Path": "x", "JUPYTER_TOKEN": "s", "GH_TOKEN": "s", "CODEITHAX_HOME": "/h"})
    assert kept == {"PATH": "/bin", "Path": "x", "CODEITHAX_HOME": "/h"}


def test_paths_that_could_leave_the_api_are_not_forwarded() -> None:
    assert forwardable("/api/v1/ws") and forwardable("/api/v1/ws/w-%2Fp/symbol")
    for path in (
        "/launch", "/api/v1/", "/api/v1/ws//x", "/api/v1/../launch", "/api/v1/%2e%2e/launch", "/api/v1/ws/%2E.",
        "/api/v1/./ws", "/api/v2/ws", "/api/v1/ws?x", "/api/v1/ws#x", "/api/v1/ws/a b",
    ):  # fmt: skip
        assert not forwardable(path), path


@pytest.mark.parametrize("proof", [b'"0"', b'"\\u00e9"'])
def test_a_program_on_a_stale_port_never_receives_the_token(runtime: Path, proof: bytes) -> None:
    """The extension asks for the proof first; a program answering 200 to all never gets the token."""
    seen: list[bytes] = []
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()

    def answer() -> None:
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            with conn:
                seen.append(conn.recv(65536))
                body = b'{"proof":' + proof + b"}"
                head = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body)
                conn.sendall(head + body)

    threading.Thread(target=answer, daemon=True).start()
    info = {"pid": os.getpid(), "port": int(sock.getsockname()[1]), "token": TOKEN, "version": "9"}
    (runtime / "codeithax").mkdir(parents=True, exist_ok=True)
    (runtime / "codeithax" / "server.json").write_text(json.dumps(info))
    try:
        assert asyncio.run(read_server(runtime / "codeithax" / "server.json")) is None
    finally:
        sock.close()
    assert seen and all(TOKEN.encode() not in s for s in seen)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX links")
def test_a_discovery_file_that_is_a_link_is_not_read(live: Live, runtime: Path) -> None:
    """Only a plain file of ours names the server: a link (or another user's file) could name theirs."""
    real = runtime / "codeithax" / "server.json"
    moved = runtime / "elsewhere.json"
    real.rename(moved)
    real.symlink_to(moved)
    assert asyncio.run(read_server(real)) is None
    real.unlink()
    moved.rename(real)
    assert asyncio.run(read_server(real)) is not None


class Stub:
    """A stand-in server that answers /prove and /hello, records each request line, and per path answers
    problem+json (`/api/v1/echo`), 401 (`/api/v1/denied`) or drops the connection unanswered (anything
    else)."""

    def __init__(self, runtime: Path) -> None:
        self.lines: list[str] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = int(self.sock.getsockname()[1])
        threading.Thread(target=self._serve, daemon=True).start()
        (runtime / "codeithax").mkdir(parents=True, exist_ok=True)
        info = {"pid": os.getpid(), "port": self.port, "token": TOKEN, "version": "9"}
        (runtime / "codeithax" / "server.json").write_text(json.dumps(info))

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                head_part, _, rest = data.partition(b"\r\n\r\n")
                length = next(
                    (
                        int(h.split(b":", 1)[1])
                        for h in head_part.split(b"\r\n")
                        if h.lower().startswith(b"content-length:")
                    ),
                    0,
                )
                while len(rest) < length:  # read the whole body: closing with unread data resets on Windows
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    rest += chunk
                line = data.split(b"\r\n", 1)[0].decode()
                if " /api/v1/hello " in line:
                    body = json.dumps({"version": "9", "api_version": "1.0"}).encode()
                    kind = b"application/json"
                elif " /api/v1/prove?challenge=" in line:  # it holds the token, as a real server does
                    challenge = line.split("challenge=", 1)[1].split(" ", 1)[0]
                    body = json.dumps({"proof": paths.prove_token(TOKEN, challenge)}).encode()
                    kind = b"application/json"
                else:
                    self.lines.append(line)
                    if " /api/v1/denied" in line:
                        body, kind = b'{"code":"unauthorized"}', b"application/json"
                    elif " /api/v1/echo" in line:
                        body, kind = json.dumps({"line": line}).encode(), b"application/problem+json"
                    else:
                        continue  # dropped unanswered
                head = {
                    b"application/problem+json": b"HTTP/1.1 400 Bad Request\r\n",
                    b"application/json": b"HTTP/1.1 401 Unauthorized\r\n"
                    if "/denied" in line
                    else b"HTTP/1.1 200 OK\r\n",
                }[kind]
                conn.sendall(
                    head
                    + b"Content-Type: "
                    + kind
                    + b"\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body)
                    + body
                )

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def stub(runtime: Path) -> Iterator[Stub]:
    s = Stub(runtime)
    yield s
    s.close()


@on_jupyter_loop
async def test_the_answer_keeps_its_content_type_and_jupyter_sign_in_stays_out(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], stub: Stub
) -> None:
    jupyter_token = jp_auth_header["Authorization"].split()[-1]  # the page signs in with ?token= this time
    url = f"{jp_base_url}codeithax/api/v1/echo?q=a+b&token={jupyter_token}&n=1"
    r = await http_server_client.fetch(url, raise_error=False)
    assert (r.code, r.headers["Content-Type"]) == (400, "application/problem+json")
    assert stub.lines == ["GET /api/v1/echo?q=a+b&n=1 HTTP/1.1"]


@on_jupyter_loop
async def test_a_lost_answer_is_asked_again_only_for_a_read(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], stub: Stub
) -> None:
    for method, body, sent in (("GET", None, 2), ("POST", b"{}", 1)):
        stub.lines.clear()
        url = f"{jp_base_url}codeithax/api/v1/ws"
        r = await http_server_client.fetch(url, method=method, body=body, headers=jp_auth_header, raise_error=False)
        assert (r.code, json.loads(r.body)["code"]) == (502, "unreachable")
        assert len(stub.lines) == sent, method  # a write that may have been made is not sent twice


@on_jupyter_loop
async def test_a_401_looks_the_server_up_again_and_resends_once(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], stub: Stub
) -> None:
    url = f"{jp_base_url}codeithax/api/v1/denied"
    r = await http_server_client.fetch(url, method="POST", body=b"{}", headers=jp_auth_header, raise_error=False)
    # Another server on the port (here the same stub, found again) still refuses: its answer comes back.
    assert (r.code, json.loads(r.body)["code"]) == (401, "unauthorized")
    assert stub.lines == ["POST /api/v1/denied HTTP/1.1"] * 2


@on_jupyter_loop
async def test_a_body_over_the_limit_is_not_sent(
    http_server_client: Any,
    jp_serverapp: Any,
    jp_base_url: str,
    jp_auth_header: dict[str, str],
    stub: Stub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("codeithax_jupyter.handlers.MAX_BODY", 10)
    url = f"{jp_base_url}codeithax/api/v1/echo"
    for body, code in ((b"x" * 11, 413), (b"x" * 10, 400)):
        stub.lines.clear()
        r = await http_server_client.fetch(url, method="POST", body=body, headers=jp_auth_header, raise_error=False)
        assert r.code == code
        assert len(stub.lines) == (code == 400)


@on_jupyter_loop
async def test_the_panel_page_loads_its_built_files_under_jupyters_sign_in(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str], static: Path
) -> None:
    (static / "panel.js").write_text("console.log(1)")
    (static / "panel.css").write_text("body{}")
    r = await http_server_client.fetch(f"{jp_base_url}codeithax/panel", headers=jp_auth_header)
    page = r.body.decode()
    assert r.code == 200 and r.headers["Content-Type"].startswith("text/html")
    assert f'data-base="{jp_base_url}"' in page
    assert f'src="{jp_base_url}codeithax/static/panel.js"' in page
    assert f'href="{jp_base_url}codeithax/static/panel.css"' in page
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'self'" in csp and "default-src 'none'" in csp
    assert TOKEN not in page
    # The page sets Jupyter's XSRF cookie for its writes, even when no JupyterLab page set it first.
    assert any(c.startswith("_xsrf=") for c in r.headers.get_list("Set-Cookie"))
    js = await http_server_client.fetch(f"{jp_base_url}codeithax/static/panel.js", headers=jp_auth_header)
    assert js.code == 200 and js.body == b"console.log(1)"
    # Signed out: the page sends to Jupyter's login and the files are not served.
    out = await http_server_client.fetch(f"{jp_base_url}codeithax/panel", follow_redirects=False, raise_error=False)
    assert out.code == 302 and "login" in out.headers["Location"]
    out = await http_server_client.fetch(
        f"{jp_base_url}codeithax/static/panel.js", follow_redirects=False, raise_error=False
    )
    assert out.code == 302 and "login" in out.headers["Location"]
    # Only files in the build folder.
    up = await http_server_client.fetch(
        f"{jp_base_url}codeithax/static/..%2F..%2Frun", headers=jp_auth_header, raise_error=False
    )
    assert up.code in (403, 404)


@on_jupyter_loop
async def test_the_panel_page_says_when_it_was_not_built(
    http_server_client: Any, jp_serverapp: Any, jp_base_url: str, jp_auth_header: dict[str, str]
) -> None:
    r = await http_server_client.fetch(f"{jp_base_url}codeithax/panel", headers=jp_auth_header, raise_error=False)
    assert r.code == 503 and b"pnpm --filter @codeithax/jupyterlab build" in r.body


@on_jupyter_loop
async def test_the_first_open_of_jupyters_folder_indexes_it(
    jp_fetch: Fetch, jp_serverapp: Any, jp_root_dir: Path, live: Live
) -> None:
    (jp_root_dir / "a.py").write_text("def f():\n    return 1\n")
    code, ws = await _json(jp_fetch, "codeithax", "workspace", method="POST", body="")
    assert code == 200
    _, jobs = await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws["id"], "jobs")
    index = [j for j in jobs if j["type"] == "index"]
    assert len(index) == 1
    live.services.jobs.wait(index[0]["id"], timeout=30)
    code, found = await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws["id"], "symbols", params={"q": "f"})
    assert [s["id"] for s in found["items"]] == ["py:a.py:f"]
    # Opened again (another panel, a reload): no second pass; the server's watcher keeps it fresh.
    assert (await _json(jp_fetch, "codeithax", "workspace", method="POST", body=""))[0] == 200
    _, jobs = await _json(jp_fetch, "codeithax", "api", "v1", "ws", ws["id"], "jobs")
    assert len([j for j in jobs if j["type"] == "index"]) == 1
