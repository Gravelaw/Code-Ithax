"""Finding, checking and starting the local Code-Ithax server, as the VS Code extension does (ADR-60).

The discovery file is the server's ``server.json`` in the user's runtime folder (``$XDG_RUNTIME_DIR/codeithax``,
else ``$CODEITHAX_HOME/run`` or ``~/.codeithax/run``): its port, token, version and process ID. A file is
live only when the server proves it holds the token (``/prove``) and ``/hello`` then answers 200 with it.
This package does not import codeithax: the server may be installed in another environment.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from tornado.httpclient import AsyncHTTPClient, HTTPClientError, HTTPRequest

API_MAJOR = "1"  # the API major version this extension speaks (the server's /hello api_version)
START_WAIT_S = 20.0

# What a started server keeps of Jupyter's environment (as the VS Code extension's starter.ts): the
# server's own run-time needs and where it keeps its files. Jupyter's tokens and the rest stay out.
KEEP = frozenset(
    k.upper()
    for k in (
        "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG",
        "LC_ALL", "LC_CTYPE", "TERM", "VIRTUAL_ENV", "CONDA_PREFIX", "APPDATA", "LOCALAPPDATA", "SHELL",
        "USER", "LOGNAME", "XDG_RUNTIME_DIR", "CODEITHAX_HOME",
    )
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Server:
    port: int
    token: str
    version: str
    api_version: str

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class NotConnected(Exception):
    """No usable server: ``code`` is ``not_running``, ``start_failed`` or ``incompatible``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


def discovery_file(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    if env.get("XDG_RUNTIME_DIR"):
        return Path(env["XDG_RUNTIME_DIR"]) / "codeithax" / "server.json"
    home = Path(env["CODEITHAX_HOME"]).expanduser() if env.get("CODEITHAX_HOME") else Path.home() / ".codeithax"
    return home / "run" / "server.json"


def server_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k.upper() in KEEP}


async def read_server(path: Path) -> Server | None:
    """The server the discovery file names, if it proves it holds the token and answers ``/hello`` with it.
    The token is sent only after the proof, so a program on a dead server's port never receives it."""
    try:
        st = os.lstat(path)  # ours and a plain file, as the CLI reads it: another user's file names their server
        if not stat.S_ISREG(st.st_mode) or (os.name == "posix" and st.st_uid != os.getuid()):
            return None
        info = json.loads(path.read_text("utf-8"))
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not 0 < port < 65536:
        return None
    base = f"http://127.0.0.1:{port}/api/v1"
    challenge = secrets.token_urlsafe(24)
    expected = hmac.new(token.encode(), b"codeithax-prove:" + challenge.encode(), hashlib.sha256).hexdigest()
    try:
        proof = json.loads(
            (await AsyncHTTPClient().fetch(f"{base}/prove?challenge={challenge}", request_timeout=2.0)).body
        )
        if not hmac.compare_digest(str(proof.get("proof", "")).encode(), expected.encode()):
            return None
        request = HTTPRequest(f"{base}/hello", headers={"Authorization": f"Bearer {token}"}, request_timeout=2.0)
        hello = json.loads((await AsyncHTTPClient().fetch(request)).body)
    except (HTTPClientError, OSError, ValueError, AttributeError):
        return None
    return Server(port, token, str(hello.get("version", "")), str(hello.get("api_version", "")))


class Connection:
    """One server for the Jupyter server process: found again when it stops answering, started at most
    once at a time, and refused when its API major version is not this extension's."""

    def __init__(self, command: list[str], env: dict[str, str] | None = None) -> None:
        self.command = command
        self.env = dict(os.environ) if env is None else env
        self._server: Server | None = None
        self._lock = asyncio.Lock()

    def forget(self) -> None:
        self._server = None

    async def get(self, recheck: bool = False) -> Server:
        """The server; with ``recheck``, the one known is asked again first (and forgotten when the
        discovery file no longer names it or it no longer answers), as ``/codeithax/hello`` does."""
        async with self._lock:
            if recheck and self._server is not None and await read_server(discovery_file(self.env)) != self._server:
                self._server = None
            if self._server is None:
                self._server = await self._find()
            return self._server

    async def _find(self) -> Server:
        path = discovery_file(self.env)
        server = await read_server(path)
        if server is None:
            if not self.command:
                raise NotConnected("not_running", "Code-Ithax is not running; start it with `codeithax serve`.")
            self._start()
            loop = asyncio.get_running_loop()
            deadline = loop.time() + START_WAIT_S
            while server is None and loop.time() < deadline:
                await asyncio.sleep(0.25)
                server = await read_server(path)
            if server is None:
                raise NotConnected("start_failed", "Code-Ithax did not start; see ~/.codeithax/logs.")
        if server.api_version.split(".")[0] != API_MAJOR:
            raise NotConnected(
                "incompatible",
                f"Code-Ithax {server.version} speaks API {server.api_version}; this extension needs {API_MAJOR}.x.",
            )
        return server

    def _start(self) -> None:
        """``<command> serve --headless --quiet``, detached, in the user's home (never a project folder),
        with the filtered environment."""
        try:
            subprocess.Popen(
                [*self.command, "serve", "--headless", "--quiet"],
                cwd=Path.home(),
                env=server_env(self.env),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=sys.platform != "win32",
            )
        except OSError as e:
            raise NotConnected("start_failed", f"could not run {self.command[0]}: {e.strerror or e}") from e
