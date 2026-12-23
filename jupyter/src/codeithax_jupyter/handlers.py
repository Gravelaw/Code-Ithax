"""The ``/codeithax/*`` routes of the Jupyter server (ADR-65).

The page stays on Jupyter's origin and signs in with Jupyter's own login (and its XSRF check on writes);
these handlers call the Code-Ithax server with its token, which never reaches the page. Only
``/api/v1/...`` is forwarded, to ``127.0.0.1`` on the port the discovery file names, with the request's
method, query, body and content type and nothing else of it (no cookies, Origin or Jupyter headers); the
answer comes back with its status, content type and body only.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode

from jupyter_server.auth.decorator import authorized
from jupyter_server.base.handlers import APIHandler, AuthenticatedFileHandler, JupyterHandler
from jupyter_server.utils import ensure_async, url_path_join
from tornado import web
from tornado.httpclient import AsyncHTTPClient, HTTPClientError, HTTPRequest, HTTPResponse
from traitlets import List, Unicode
from traitlets.config import Configurable

from codeithax_jupyter.discovery import Connection, NotConnected, Server

MAX_BODY = 10_000_000  # the largest request body forwarded
TIMEOUT_S = 60.0
# A forwarded path: percent-encoded segments as the page sent them (workspace IDs may hold %2F).
_PATH = re.compile(r"[A-Za-z0-9._~%:@!$&'()*+,;=-]+(/[A-Za-z0-9._~%:@!$&'()*+,;=-]+)*")
_JUPYTER_PARAMS = frozenset({"token", "_xsrf"})
_DOT = re.compile(r"^(\.|%2e){1,2}$", re.IGNORECASE)
# Writes that run project code or a program on this machine: Jupyter's "execute", not "write". Matched
# against the decoded path, the form the server routes on (an ID part may hold anything).
_EXECUTE = re.compile(
    r"/api/v1/ws/.+/(tests/(discover|run|coverage|agent-run)|blocks/(run|agent-run)|precise"
    r"|approvals/.+|jobs/.+/retry|editor/open)"
)


def forwardable(path: str) -> bool:
    """Whether a path (percent-encoded) is one the extension forwards: under ``/api/v1/``, with no empty,
    ``.`` or ``..`` segment however it is encoded, so it can never climb out to another route."""
    rest = path.removeprefix("/api/v1/")
    return (
        path.startswith("/api/v1/") and bool(_PATH.fullmatch(rest)) and not any(_DOT.match(s) for s in rest.split("/"))
    )


class CodeIthax(Configurable):
    """Settings, read from Jupyter's config as ``c.CodeIthax.<name>``."""

    command = List(
        Unicode(),
        default_value=["codeithax"],
        help="The program started (with `serve --headless --quiet`) when no server answers; [] never starts one.",
    ).tag(config=True)


class _Base(APIHandler):
    # Jupyter's authorizer sees every route as this resource: reads (GET) as "read", the rest as "write".
    auth_resource = "codeithax"

    @property
    def connection(self) -> Connection:
        conn: Connection = self.settings["codeithax_connection"]
        return conn

    def refuse(self, e: NotConnected) -> None:
        self.set_status(503)
        self.finish({"code": e.code, "detail": e.detail})

    async def call(self, method: str, path: str, body: bytes | None, content_type: str | None) -> HTTPResponse | None:
        """The server's answer to one request, found again once if it stopped answering; None when refused."""
        for attempt in (1, 2):
            try:
                server = await self.connection.get()
            except NotConnected as e:
                self.refuse(e)
                return None
            response = await _fetch(server, method, path, body, content_type)
            if isinstance(response, HTTPResponse) and (response.code != 401 or attempt == 2):
                return response
            # Refused (stopped, or restarted on another port), or 401 (another server took the port): look
            # again. Lost mid-request (a timeout, a dropped connection): only a read is sent again, since a
            # write may have been made.
            self.connection.forget()
            if response == LOST and method != "GET":
                break
        self.set_status(502)
        self.finish({"code": "unreachable", "detail": "Code-Ithax did not answer."})
        return None


REFUSED, LOST = "refused", "lost"


async def _fetch(
    server: Server, method: str, path: str, body: bytes | None, content_type: str | None
) -> HTTPResponse | str:
    """The server's answer, whatever its status; ``REFUSED`` when nothing took the request, ``LOST`` when
    it was sent but no answer came (a timeout or a dropped connection)."""
    headers = {"Authorization": f"Bearer {server.token}", "Accept": "application/json"}
    if content_type:
        headers["Content-Type"] = content_type
    request = HTTPRequest(
        f"{server.base}{path}",
        method=method,
        headers=headers,
        body=body if method in {"POST", "PUT", "PATCH"} else None,
        request_timeout=TIMEOUT_S,
        follow_redirects=False,
        allow_nonstandard_methods=True,
    )
    try:
        response: HTTPResponse = await AsyncHTTPClient().fetch(request, raise_error=False)
    except ConnectionRefusedError:  # nothing listens on that port any more
        return REFUSED
    except (OSError, HTTPClientError):  # sent, but timed out or the connection dropped (tornado's 599)
        return LOST
    return LOST if response.code == 599 else response


class HelloHandler(_Base):
    """Whether a server is there and speaks this extension's API version (starting it if needed)."""

    @web.authenticated
    @authorized
    async def get(self) -> None:
        try:
            server = await self.connection.get(recheck=True)
        except NotConnected as e:
            self.refuse(e)
            return
        self.finish({"connected": True, "version": server.version, "api_version": server.api_version})


class WorkspaceHandler(_Base):
    """Opens Jupyter's root folder as a Code-Ithax workspace (``POST /api/v1/ws``) and returns it. The
    first time this Jupyter server opens it, an index pass is started too, as the VS Code extension does
    for a folder (indexing parses files and runs no project code); the server's watcher keeps it fresh."""

    @web.authenticated
    @authorized
    async def post(self) -> None:
        body = json.dumps({"root": str(self.settings["codeithax_root"])}).encode()
        response = await self.call("POST", "/api/v1/ws", body, "application/json")
        if response is None:
            return
        if response.code == 200:
            await self._index_once(json.loads(response.body).get("id"))
        self.answer(response)

    async def _index_once(self, wid: object) -> None:
        indexed: set[str] = self.settings.setdefault("codeithax_indexed", set())
        if not isinstance(wid, str) or wid in indexed:
            return
        try:
            server = await self.connection.get()
        except NotConnected:
            return
        started = await _fetch(server, "POST", f"/api/v1/ws/{quote(wid, safe='')}/index", b"", None)
        if isinstance(started, HTTPResponse) and started.code == 200:
            indexed.add(wid)

    def answer(self, response: HTTPResponse) -> None:
        self.set_status(response.code)
        if response.code in (204, 304) or not response.body:
            # No body at all: tornado refuses to finish a 204 that wrote even an empty chunk (and drops the
            # content type of a 204 or 304 itself).
            self.finish()
            return
        # APIHandler.finish sets its own content type unless told which: the server's, as it sent it.
        self.finish(response.body, set_content_type=response.headers.get("Content-Type", "application/json"))


class ForwardHandler(WorkspaceHandler):
    """``/codeithax/api/v1/<path>`` to the server's ``/api/v1/<path>``."""

    async def forward(self, method: str) -> None:
        prefix = url_path_join(self.base_url, "codeithax")
        path = self.request.path[len(prefix) :]  # still percent-encoded, as the page sent it
        if not forwardable(path):
            raise web.HTTPError(404)
        if len(self.request.body) > MAX_BODY:
            raise web.HTTPError(413)
        routed = unquote(path)  # what the server routes on: it decodes the path before matching routes
        if method != "GET" and _EXECUTE.fullmatch(routed):
            user = self.current_user
            allowed = await ensure_async(self.authorizer.is_authorized(self, user, "execute", self.auth_resource))
            if not allowed:
                raise web.HTTPError(403, "User is not authorized to execute on resource: codeithax.")
        if method == "POST" and routed == "/api/v1/ws" and not self._inside_root():
            raise web.HTTPError(403, "Only a folder inside Jupyter's root can be opened from here.")
        if method == "POST" and routed == "/api/v1/sample":  # it opens a folder outside the root (ADR-99)
            raise web.HTTPError(403, "The sample project is opened in the Code-Ithax app, not from here.")
        # Jupyter's own sign-in parameters stay in Jupyter (a page may sign in with ?token=).
        kept = [(k, v) for k, v in parse_qsl(self.request.query, keep_blank_values=True) if k not in _JUPYTER_PARAMS]
        query = f"?{urlencode(kept)}" if kept else ""
        response = await self.call(method, path + query, self.request.body, self.request.headers.get("Content-Type"))
        if response is not None:
            self.answer(response)

    def _inside_root(self) -> bool:
        """Whether the body of ``POST /api/v1/ws`` names a folder inside Jupyter's root (the page can
        open its own folders, not the rest of the disk). A relative folder is refused: the server would
        resolve it against its own working folder, not Jupyter's."""
        try:
            root = json.loads(self.request.body or b"{}")["root"]
        except (ValueError, KeyError, TypeError):
            return True  # no folder named: the server refuses the body itself
        if not isinstance(root, str):
            return True
        try:
            folder = Path(root).expanduser()
            if not folder.is_absolute():
                return False
            folder = folder.resolve()
        except (OSError, RuntimeError, ValueError):
            return False
        return folder.is_relative_to(Path(self.settings["codeithax_root"]).expanduser().resolve())

    @web.authenticated
    @authorized
    async def get(self, _: str) -> None:
        await self.forward("GET")

    @web.authenticated
    @authorized
    async def post(self, _: str = "") -> None:
        await self.forward("POST")

    @web.authenticated
    @authorized
    async def put(self, _: str) -> None:
        await self.forward("PUT")

    @web.authenticated
    @authorized
    async def patch(self, _: str) -> None:
        await self.forward("PATCH")

    @web.authenticated
    @authorized
    async def delete(self, _: str) -> None:
        await self.forward("DELETE")


# The page's script, styles and fonts, built from web/packages/jupyterlab (`pnpm --filter
# @codeithax/jupyterlab build`, which scripts/check_web.sh runs) into the package.
STATIC = Path(__file__).parent / "static"
# The page may load only its own files and call only Jupyter's origin; only Jupyter's own pages frame it.
_PANEL_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
)


class PanelHandler(JupyterHandler):
    """``/codeithax/panel``: ui-core's screens for a JupyterLab panel's frame or a tab of their own (NB-04,
    NB-05). ``?to=`` is the screen it opens on. It reaches the server only through the routes above."""

    auth_resource = "codeithax"

    @property
    def content_security_policy(self) -> str:
        return _PANEL_CSP

    @web.authenticated
    @authorized
    def get(self) -> None:
        if not (STATIC / "panel.js").is_file():
            self.set_status(503)
            self.finish("Code-Ithax's panel was not built: run `pnpm --filter @codeithax/jupyterlab build` in web/.")
            return
        # Reading the token sets Jupyter's `_xsrf` cookie, which the page's writes send back; a page opened
        # on its own (no JupyterLab page before it) would otherwise have none.
        _ = self.xsrf_token
        static = url_path_join(self.base_url, "codeithax", "static")
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.finish(
            "<!DOCTYPE html>\n"
            '<html lang="en"><head><meta charset="utf-8"><title>Code-Ithax</title>'
            f'<link rel="stylesheet" href="{html.escape(static)}/panel.css"></head>'
            f'<body><div id="root" data-base="{html.escape(self.base_url)}"></div>'
            f'<script src="{html.escape(static)}/panel.js"></script></body></html>'
        )


class StaticHandler(AuthenticatedFileHandler):
    """The page's built files, behind Jupyter's login."""

    auth_resource = "codeithax"


def setup_handlers(server_app: Any) -> None:
    config = CodeIthax(config=server_app.config)
    app = server_app.web_app
    app.settings["codeithax_connection"] = Connection(list(config.command))
    app.settings["codeithax_root"] = server_app.root_dir
    base = app.settings["base_url"]
    app.add_handlers(
        ".*$",
        [
            (url_path_join(base, "codeithax", "hello"), HelloHandler),
            (url_path_join(base, "codeithax", "workspace"), WorkspaceHandler),
            (url_path_join(base, "codeithax", "api", "v1", "(.*)"), ForwardHandler),
            (url_path_join(base, "codeithax", "panel"), PanelHandler),
            (url_path_join(base, "codeithax", "static", "(.*)"), StaticHandler, {"path": str(STATIC)}),
        ],
    )
