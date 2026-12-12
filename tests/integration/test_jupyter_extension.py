"""The Jupyter server extension (codeithax-jupyter, ADR-64): /codeithax/* forwarded to a real server."""

from __future__ import annotations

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
from codeithax_jupyter.discovery import discovery_file, server_env
from codeithax_jupyter.handlers import forwardable

# pytest-jupyter's fixtures for this module only: loaded as a plugin, its call hook would run every test of
# the session on its own event loop.
from pytest_jupyter.jupyter_server import *  # noqa: F403
from tornado.httpclient import HTTPClientError

from codeithax.api.app import create_app
from codeithax.core import paths
from codeithax.services.core import Services

TOKEN = "t" * 40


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
def jp_server_config(runtime: Path, command: list[str]) -> dict[str, Any]:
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
