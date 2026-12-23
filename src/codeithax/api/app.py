"""HTTP API (REST + WebSocket) and the mounted MCP endpoint.

Security baseline (ADR-18): bind 127.0.0.1 only; every request needs the session token
(Bearer header, or the HttpOnly cookie set by /launch); Host must be a loopback name with our
port; a browser Origin must be our own. The SDK's own rebinding check is off because this
middleware does the same job for every route, /mcp included.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import anyio
from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Match

from codeithax.api import models as m
from codeithax.core import logging as clog
from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import prove_token
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services

T = TypeVar("T")
COOKIE = "codeithax_token"
LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}
# The built web app (web/packages/app, `vite build`); the wheel ships it, a source checkout builds it.
WEBUI = Path(__file__).resolve().parents[1] / "webui"
NOT_BUILT = (
    "<!doctype html><title>Code-Ithax</title><p>The web app is not built. In a source checkout run "
    "<code>scripts/check_web.sh build</code>, then reload.</p>"
)
log = clog.get_logger("api")


class Body(BaseModel):
    """A request body. A field it does not know is refused (422): ignored, a mistyped `test_ids` would run
    every test."""

    model_config = ConfigDict(extra="forbid")


class OpenWorkspace(Body):
    root: str


class RunTests(Body):
    test_ids: list[str] | None = None


class BlockRun(Body):
    symbol_id: str
    inputs: dict[str, Any] | None = None  # args, kwargs, init_args, init_kwargs
    case_id: str | None = None
    timeout_s: float | None = None
    max_rss_mb: int | None = None


class BlockCaseIn(Body):
    symbol_id: str
    name: str
    inputs: dict[str, Any] = {}


class BlockExport(Body):
    job_id: str | None = None  # a finished run of the case, whose result the test checks
    path: str | None = None  # relative to the workspace root; default tests/test_<module>_<name>_<case>.py
    write: bool = False


class NoteIn(Body):
    symbol_id: str
    body: str
    tags: list[str] = []
    author: str = ""


class NotePatch(Body):
    body: str | None = None
    tags: list[str] | None = None
    status: str | None = None
    symbol_id: str | None = None  # move the note to another symbol


class BookmarkIn(Body):
    symbol_id: str
    category: str = ""
    comment: str = ""


class ConceptIn(Body):
    status: Literal["approved", "hidden"] = "approved"
    meaning: str | None = None  # None keeps what was written before, or else the drafted meaning
    aliases: list[str] | None = None  # None keeps those given before


class BookmarkPatch(Body):
    category: str | None = None  # '' clears it
    comment: str | None = None  # '' clears it
    symbol_id: str | None = None  # move the bookmark to another symbol


class ErrorIn(Body):
    trace: str  # a Python traceback, pytest report, Node stack, sanitizer report or gdb/lldb backtrace; 1,000,000 chars
    source: str = "paste"  # paste | mcp | test | block


class NodeStyleIn(Body):
    label: str | None = None  # None or '' for none, for each
    color: str | None = None  # #rrggbb
    tooltip: str | None = None


class SharingIn(Body):
    enabled: bool


class ImpactIn(Body):
    symbol_id: str = ""
    diff: str = ""
    depth: int = 3
    min_confidence: str = "medium"
    limit: int = 500
    include_disputed: bool = False
    uncommitted: bool = False  # the working folder's changes since the last commit, in place of a diff


class QueryIn(Body):
    sql: str
    limit: int = 100


class ClusterPatch(Body):
    name: str | None = None  # '' gives back the computed name
    pinned: bool | None = None


class AgentRunTests(Body):
    test_ids: list[str] | None = None
    symbol_id: str | None = None
    with_coverage: bool = False
    approval_id: str | None = None


class AgentRunBlock(Body):
    symbol_id: str
    inputs: dict[str, Any] | None = None
    case_id: str | None = None
    timeout_s: float | None = None
    max_rss_mb: int | None = None
    approval_id: str | None = None


class AgentSaveSummary(Body):
    path: str
    markdown: str
    approval_id: str | None = None


class AgentSaveExplanation(Body):
    hypotheses: list[dict[str, Any]]
    approval_id: str | None = None


class EditorAnswer(Body):
    answer: str
    model: str  # the model that answered, as the editor names it


class EditorExplanation(EditorAnswer):
    suspects: list[str] = Field(max_length=100)  # as the prompt gave them


class EditorSummary(EditorAnswer):
    path: str
    source_hash: str
    doc_hash: str | None


class SummaryStart(Body):  # where code is sent is set only by `codeithax llm`
    path: str = ""


class HypothesisCheck(Body):
    inputs: dict[str, Any] | None = None  # the user's inputs for the blamed suspect; None: the stored case


class SummaryAccept(Body):
    markdown: str | None = None  # the user's edit of the draft; None: the draft as saved
    force: bool = False  # write even though the doc changed since the draft was saved


class AgentAddNote(Body):
    symbol_id: str
    body: str
    tags: list[str] | None = None
    approval_id: str | None = None


def _host_ok(host: str | None, port: int) -> bool:
    if not host:
        return False
    if host.startswith("["):
        name, _, rest = host.partition("]")
        name += "]"
        p = rest[1:] if rest.startswith(":") else ""
    else:
        name, _, p = host.partition(":")
    return name in LOOPBACK and p in ("", str(port))


def _origin_ok(origin: str | None, port: int) -> bool:
    if origin is None:
        return True  # non-browser clients (CLI, extension host, agents) send no Origin
    return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


def _framed(resp: Response) -> Response:
    """No page may frame ours: a page on another port of 127.0.0.1 is same-site for the cookie, so it could
    load the UI in a frame and lure clicks onto an approval (security review, 2026-12)."""
    resp.headers["x-frame-options"] = "DENY"
    resp.headers["content-security-policy"] = "frame-ancestors 'none'"
    resp.headers["x-content-type-options"] = "nosniff"
    return resp


def create_app(services: Services, token: str, port: int, webui: Path = WEBUI) -> FastAPI:
    mcp = build_mcp(LocalBackend(services))
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Code-Ithax", version="1", lifespan=lifespan, docs_url=None, redoc_url=None)

    def token_ok(given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given.encode(), token.encode())

    def request_token(headers: Any, cookies: dict[str, str]) -> str | None:
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return str(auth[7:].strip())
        return cookies.get(COOKIE)

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        tok = clog.request_id.set(rid)
        try:
            return _framed(await checked(request, call_next, rid))
        finally:
            clog.request_id.reset(tok)

    async def checked(request: Request, call_next: Callable[[Request], Awaitable[Response]], rid: str) -> Response:
        if not _host_ok(request.headers.get("host"), port):
            return JSONResponse(CodeIthaxError("forbidden_origin", "bad Host header").problem(), 403)
        if not _origin_ok(request.headers.get("origin"), port):
            return JSONResponse(CodeIthaxError("forbidden_origin", "bad Origin").problem(), 403)
        if request.url.path in ("/launch", "/api/v1/prove"):
            return await call_next(request)
        if not token_ok(request_token(request.headers, request.cookies)):
            return JSONResponse(CodeIthaxError("unauthorized").problem(), 401)
        resp = await call_next(request)
        resp.headers["x-request-id"] = rid
        return resp

    @app.exception_handler(CodeIthaxError)
    async def on_error(request: Request, exc: CodeIthaxError) -> JSONResponse:
        return JSONResponse(exc.problem(str(request.url.path)), exc.status, media_type="application/problem+json")

    async def call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await anyio.to_thread.run_sync(lambda: fn(*args, **kwargs))

    @app.get("/launch")
    async def launch(token_param: str = Query(alias="token"), next_page: str = Query("/", alias="next")) -> Response:
        """The UI is opened with ?token=…; move it into a cookie and drop it from the URL. ``next`` is
        the app's page to open (an editor's "Show in graph", ADR-60 addendum): a path on this server
        only, so the redirect can never leave it."""
        if not token_ok(token_param):
            return JSONResponse(CodeIthaxError("unauthorized").problem(), 401)
        local = next_page.startswith("/") and not next_page.startswith("//") and "\\" not in next_page
        resp = RedirectResponse(next_page if local and next_page.isprintable() else "/", status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=False, path="/")
        return resp

    @app.get("/api/v1/prove")
    async def prove(
        challenge: str = Query(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"),
    ) -> dict[str, str]:
        """Show that this server holds the discovery file's token without anyone sending it: a client checks
        the answer before it sends the token, so a program that took a stale port never sees the token
        (security review, 2026-12)."""
        return {"proof": prove_token(token, challenge)}

    @app.get("/api/v1/hello")
    async def hello() -> dict[str, Any]:
        return services.hello()

    @app.get("/api/v1/ws", response_model=list[m.WorkspaceOut])
    async def list_ws() -> list[dict[str, Any]]:
        return await call(services.list_workspaces)

    @app.post("/api/v1/ws", response_model=m.WorkspaceOut)
    async def open_ws(body: OpenWorkspace) -> dict[str, Any]:
        return await call(services.open_workspace, Path(body.root).expanduser())

    @app.post("/api/v1/sample", response_model=m.WorkspaceOut)
    async def open_sample() -> dict[str, Any]:
        """Open the tutorial's sample project and index it. The first time it is copied to Code-Ithax's own
        folder; after that the copy is opened as it was left (NAV-08, ADR-99)."""
        return await call(services.open_sample)

    @app.get("/api/v1/ws/{ws}", response_model=m.WorkspaceDetailOut)
    async def get_ws(ws: str) -> dict[str, Any]:
        return await call(services.workspace, ws)

    @app.delete("/api/v1/ws/{ws}", status_code=204)
    async def forget_ws(ws: str, purge: bool = False) -> Response:
        """Close the workspace and delete its index; with purge, its notes, test runs and settings too (ADR-71)."""
        await call(services.forget_workspace, ws, purge)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/settings", response_model=m.WorkspaceSettingsOut)
    async def get_ws_settings(ws: str) -> dict[str, Any]:
        return await call(services.workspace_settings, ws)

    @app.put("/api/v1/ws/{ws}/settings", response_model=m.WorkspaceSettingsOut)
    async def put_ws_settings(ws: str, body: m.WorkspaceSettingsIn) -> dict[str, Any]:
        """Set skip patterns (a full index pass follows) and the test run time limit; commands stay CLI-only."""
        return await call(services.put_workspace_settings, ws, body.skip, body.test_run_timeout_s)

    @app.post("/api/v1/ws/{ws}/index")
    async def index(ws: str, started_by: str = "user") -> dict[str, Any]:
        return await call(services.start_index, ws, started_by)

    @app.post("/api/v1/ws/{ws}/precise")
    async def precise(ws: str, started_by: str = "user") -> dict[str, Any]:
        """Upgrade Python call edges with Jedi (high confidence) as a background job."""
        return await call(services.start_precise, ws, started_by)

    @app.post("/api/v1/ws/{ws}/precise/scip")
    async def precise_scip(ws: str, langs: str | None = None, started_by: str = "user") -> dict[str, Any]:
        """Run the SCIP indexers (py, ts; comma-separated, default all) and upgrade or dispute edges with
        their answers, as a ``scip`` job (ADR-70; trusted workspaces only)."""
        chosen = [x for x in (langs or "").split(",") if x] or None
        return await call(services.start_scip, ws, chosen, started_by)

    @app.post("/api/v1/ws/{ws}/precise/pyright")
    async def precise_pyright(ws: str, started_by: str = "user") -> dict[str, Any]:
        """Check every Python call and read with pyright or basedpyright, and upgrade or dispute those edges, as a
        ``pyright`` job (ADR-93; trusted workspaces only)."""
        return await call(services.start_pyright, ws, started_by)

    @app.post("/api/v1/ws/{ws}/precise/lsp")
    async def precise_lsp(ws: str, id: str, started_by: str = "user") -> dict[str, Any]:
        """Ask the language server (pyright, typescript-language-server, clangd) where the calls and reads
        inside one symbol go, and upgrade or dispute those edges, as an ``lsp`` job (ADR-72; trusted
        workspaces only)."""
        return await call(services.start_lsp, ws, id, started_by)

    @app.post("/api/v1/ws/{ws}/tests/discover")
    async def discover_tests(ws: str, started_by: str = "user") -> dict[str, Any]:
        """Find the project's tests with its own interpreter, as a job (trusted workspaces only)."""
        return await call(services.start_test_discovery, ws, started_by)

    @app.post("/api/v1/ws/{ws}/tests/run")
    async def run_tests(ws: str, body: RunTests | None = None, started_by: str = "user") -> dict[str, Any]:
        """Run tests by id, or every test without ids, as a job; results stream as tests.result events."""
        return await call(services.start_test_run, ws, body.test_ids if body else None, started_by)

    @app.post("/api/v1/ws/{ws}/blocks/run")
    async def run_block(ws: str, body: BlockRun, started_by: str = "user") -> dict[str, Any]:
        """Call one Python, JavaScript, TypeScript or C++ function or method with JSON inputs, or a saved
        case's, as a blocks.run job (trusted workspaces only, RUN-01, RUN-03, RUN-04, ADR-59, ADR-63); the job's result
        has the value, output and traceback."""
        return await call(
            services.start_block_run, ws, body.symbol_id, body.inputs, body.case_id, body.timeout_s,
            body.max_rss_mb, started_by,
        )  # fmt: skip

    @app.get("/api/v1/ws/{ws}/blocks/params", response_model=m.BlockParamsOut)
    async def block_params(ws: str, id: str) -> dict[str, Any]:
        """The parameters a function or method takes, and its class's constructor, each with its type and
        default as written, for a form (RUN-01)."""
        return await call(services.block_params, ws, id)

    @app.get("/api/v1/ws/{ws}/blocks/cases", response_model=m.BlockCasesOut)
    async def list_block_cases(ws: str, id: str) -> dict[str, Any]:
        """A block's saved input cases, oldest first (RUN-02)."""
        return await call(services.list_block_cases, ws, id)

    @app.post("/api/v1/ws/{ws}/blocks/cases", response_model=m.BlockCaseOut, status_code=201)
    async def add_block_case(ws: str, body: BlockCaseIn) -> dict[str, Any]:
        return await call(services.add_block_case, ws, body.symbol_id, body.name, body.inputs)

    @app.post("/api/v1/ws/{ws}/blocks/cases/{case_id}/export", response_model=m.BlockExportOut)
    async def export_block_case(ws: str, case_id: str, body: BlockExport | None = None) -> dict[str, Any]:
        """A case as a pytest file (RUN-02, ADR-57 addendum): returned, and written into the project with
        write (never over a file: conflict)."""
        b = body or BlockExport()
        return await call(services.export_block_case, ws, case_id, b.job_id, b.path, b.write)

    @app.delete("/api/v1/ws/{ws}/blocks/cases/{case_id}", status_code=204)
    async def delete_block_case(ws: str, case_id: str) -> Response:
        await call(services.delete_block_case, ws, case_id)
        return Response(status_code=204)

    @app.post("/api/v1/ws/{ws}/tests/agent-run", response_model=m.AgentRunOut, response_model_exclude_none=True)
    async def agent_run_tests(ws: str, body: AgentRunTests) -> dict[str, Any]:
        """An agent's test run under the folder's agent policy (ADR-37): started, refused (policy_denied,
        not_approved), or pending until the user allows it; `codeithax mcp` sends run_tests here."""
        return await call(
            services.agent_run_tests, ws, body.test_ids, body.symbol_id, body.with_coverage, body.approval_id
        )

    @app.post("/api/v1/ws/{ws}/blocks/agent-run", response_model=m.AgentRunOut, response_model_exclude_none=True)
    async def agent_run_block(ws: str, body: AgentRunBlock) -> dict[str, Any]:
        """An agent's block run under the folder's agent policy (ADR-58): off (policy_denied) until the
        user turns it on with `codeithax policy FOLDER ask --tool run_block`; then started, refused
        (not_approved), or pending until the user allows it. `codeithax mcp` sends run_block here."""
        return await call(
            services.agent_run_block, ws, body.symbol_id, body.inputs, body.case_id, body.timeout_s,
            body.max_rss_mb, body.approval_id,
        )  # fmt: skip

    @app.post("/api/v1/ws/{ws}/notes/agent-add", response_model=m.AgentNoteOut, response_model_exclude_none=True)
    async def agent_add_note(ws: str, body: AgentAddNote) -> dict[str, Any]:
        """An agent's note under the folder's agent policy (ADR-37 addendum): added, refused
        (policy_denied, not_approved), or pending until the user allows it; `codeithax mcp` sends add_note
        here."""
        return await call(services.agent_add_note, ws, body.symbol_id, body.body, body.tags, body.approval_id)

    @app.post("/api/v1/ws/{ws}/summaries", response_model=m.SummaryJobOut)
    async def start_summary(ws: str, body: SummaryStart) -> dict[str, Any]:
        """Write a summary of a folder (path '' for the project) with the LLM set by `codeithax llm`, as a
        cancellable ``summary`` job whose result names the draft (DOC-01, DOC-04, DOC-07; ADR-75).
        ``unsupported`` when no LLM or key is set up; ``busy`` (409) while the model works on another
        request (one LLM job at a time on the server); the same folder again gets the running job."""
        return await call(services.start_summary, ws, body.path)

    @app.get("/api/v1/llm", response_model=m.LlmOut)
    async def llm_setting() -> dict[str, Any]:
        """The LLM route summaries use, as set by `codeithax llm` (never the key; ADR-75)."""
        return await call(services.llm_setting)

    @app.post(
        "/api/v1/ws/{ws}/summaries/agent-save", response_model=m.AgentSummaryOut, response_model_exclude_none=True
    )
    async def agent_save_summary(ws: str, body: AgentSaveSummary) -> dict[str, Any]:
        """An agent's summary draft under the folder's agent policy (ADR-73): saved, refused (policy_denied,
        not_approved), or pending until the user allows it; `codeithax mcp` sends save_summary here. A saved
        draft is still written to the repository only when the user accepts it."""
        return await call(services.agent_save_summary, ws, body.path, body.markdown, body.approval_id)

    @app.get("/api/v1/ws/{ws}/start-here", response_model=m.StartHereOut)
    async def start_here(ws: str, path: str = "") -> dict[str, Any]:
        """The reading order a folder's README (the project's for path '') gives: the indexed files and
        folders it links to, in order (VIEW-01, ADR-80); for a project whose README gives none, the files its
        programs start in and those most others import, each with why (ADR-89)."""
        return await call(services.start_here, ws, path)

    @app.get("/api/v1/ws/{ws}/explore", response_model=m.ExploreOut)
    async def explore(
        ws: str,
        q: str = "",
        budget: int = 2000,
        expand: Annotated[list[str] | None, Query()] = None,
        known: Annotated[list[str] | None, Query()] = None,
    ) -> dict[str, Any]:
        """A question in plain words to a reading path through the code, in about ``budget`` tokens (300 to
        20,000): the symbols that answer it, callers first, the best with their code (NAV-05). ``expand``
        (repeated) names symbols to read whole; ``known`` those already seen, whose code is not sent."""
        return await call(services.explore, ws, q, budget, expand, known)

    @app.get("/api/v1/ws/{ws}/summaries/context", response_model=m.SummaryContextOut)
    async def summary_context(ws: str, path: str = "") -> dict[str, Any]:
        """What a summary of a folder (or the project, path '') is written from, read from the index:
        outline, most used symbols, links, tests, stats and the README it would replace (DOC-02)."""
        return await call(services.summary_context, ws, path)

    @app.get("/api/v1/ws/{ws}/summaries/prompt", response_model=m.SummaryPromptOut)
    async def summary_prompt(ws: str, path: str = "") -> dict[str, Any]:
        """The text that asks a model for a summary of a folder (path '' for the project), for the model of
        the user's editor (ADR-97); needs a trusted workspace."""
        return await call(services.summary_prompt, ws, path)

    @app.post("/api/v1/ws/{ws}/summaries/answer", response_model=m.SummaryOut)
    async def summary_answer(ws: str, body: EditorSummary) -> dict[str, Any]:
        """The summary the editor's model wrote, kept as a draft for review (ADR-97)."""
        return await call(
            services.summary_answer, ws, body.path, body.answer, body.model, body.source_hash, body.doc_hash
        )

    @app.get("/api/v1/ws/{ws}/summaries", response_model=m.SummariesOut)
    async def list_summaries(ws: str, path: str | None = None, status: str = "", limit: int = 100) -> dict[str, Any]:
        """Summary drafts and their outcomes, newest first, each with ``stale`` (DOC-05)."""
        return await call(services.list_summaries, ws, path, status, limit)

    @app.get("/api/v1/ws/{ws}/summaries/{summary_id}", response_model=m.SummaryOut)
    async def get_summary(ws: str, summary_id: str) -> dict[str, Any]:
        """One summary with its markdown and the README as it is now, for review as a diff (DOC-03)."""
        return await call(services.get_summary, ws, summary_id)

    @app.post("/api/v1/ws/{ws}/summaries/{summary_id}/accept", response_model=m.SummaryOut)
    async def accept_summary(ws: str, summary_id: str, body: SummaryAccept | None = None) -> dict[str, Any]:
        """Write a draft, or the user's edit of it, to its README and mark it accepted (DOC-03); conflict
        when the README changed since the draft was saved, unless ``force``."""
        b = body or SummaryAccept()
        return await call(services.accept_summary, ws, summary_id, b.markdown, b.force)

    @app.post("/api/v1/ws/{ws}/summaries/{summary_id}/discard", response_model=m.SummaryOut)
    async def discard_summary(ws: str, summary_id: str) -> dict[str, Any]:
        """Mark a draft discarded; nothing is written."""
        return await call(services.discard_summary, ws, summary_id)

    @app.get("/api/v1/ws/{ws}/approvals", response_model=m.ApprovalsOut)
    async def list_approvals(ws: str, state: str | None = None, limit: int = 100) -> dict[str, Any]:
        """Agent requests waiting for, or given, the user's answer, newest first (ADR-37)."""
        return await call(services.list_approvals, ws, state, limit)

    @app.post("/api/v1/ws/{ws}/approvals/{approval_id}", response_model=m.ApprovalOut)
    async def decide_approval(ws: str, approval_id: str, decision: str) -> dict[str, Any]:
        """Allow or deny one pending agent request (decision=allow|deny); conflict when already answered.
        No MCP tool reaches this (ADR-37)."""
        return await call(services.decide_approval, ws, approval_id, decision)

    @app.post("/api/v1/ws/{ws}/tests/coverage")
    async def measure_coverage(ws: str, body: RunTests | None = None, started_by: str = "user") -> dict[str, Any]:
        """Measure per-test coverage of tests by id, or of every test, as a tests.coverage job."""
        return await call(services.start_test_coverage, ws, body.test_ids if body else None, started_by)

    @app.get("/api/v1/ws/{ws}/tests/coverage", response_model=m.TestCoverageOut)
    async def test_coverage(ws: str, test: str) -> dict[str, Any]:
        """The lines one test ran in each symbol, from its last coverage run; unknown_test (404) when no
        such test was discovered, empty items when it was never measured."""
        return await call(services.test_coverage, ws, test)

    @app.post("/api/v1/ws/{ws}/history/walk")
    async def walk_history(ws: str, limit: int | None = None, started_by: str = "user") -> dict[str, Any]:
        """Read up to ``limit`` (1000) commits not read before, newest first, into per-symbol changes, as a
        history.walk job. It runs no project code, so the workspace need not be trusted."""
        return await call(services.start_history_walk, ws, limit, started_by)

    @app.get("/api/v1/ws/{ws}/history", response_model=m.HistoryOut)
    async def symbol_history(ws: str, id: str, limit: int = 200) -> dict[str, Any]:
        """One symbol's changes, newest first, followed back past renames and moves."""
        return await call(services.get_history, ws, id, limit)

    @app.get("/api/v1/ws/{ws}/history/hotspots", response_model=m.HotspotsOut)
    async def hotspots(ws: str, commits: int = 500, prefix: str = "", limit: int = 50) -> dict[str, Any]:
        """Symbols under ``prefix`` scored by changes over the newest ``commits`` walked commits times their
        lines now (HIST-05, ADR-55)."""
        return await call(services.hotspots, ws, commits, prefix, limit)

    @app.get("/api/v1/ws/{ws}/history/graph", response_model=m.GraphChangesOut)
    async def graph_changes(
        ws: str,
        from_rev: str = "HEAD~1",
        to_rev: str = "HEAD",
        prefix: str = "",
        limit: int = 1000,
        include_outside: bool = False,
    ) -> dict[str, Any]:
        """Edges added and removed between two versions (HEAD, HEAD~N or a commit id; ``to_rev``
        "working": the working folder) in files under ``prefix`` (HIST-06, ADR-56). Uses of names
        that nothing in the project has are counted in ``outside``, and listed with ``include_outside``."""
        return await call(services.graph_changes, ws, from_rev, to_rev, prefix, limit, include_outside)

    @app.get("/api/v1/ws/{ws}/history/uncommitted", response_model=m.UncommittedOut)
    async def uncommitted(ws: str, prefix: str = "", limit: int = 1000) -> dict[str, Any]:
        """What the working folder changed against HEAD, per symbol, under ``prefix`` (HIST-02, ADR-54)."""
        return await call(services.uncommitted_changes, ws, prefix, limit)

    @app.get("/api/v1/ws/{ws}/history/diff", response_model=m.SymbolDiffOut)
    async def symbol_diff(
        ws: str,
        id: str,
        from_rev: str = "HEAD",
        to_rev: str | None = None,
        old_id: Annotated[list[str] | None, Query()] = None,
    ) -> dict[str, Any]:
        """A symbol's text at two versions (HEAD, HEAD~N or a commit id; ``to_rev`` left out: the working
        folder) and the line diff between them (HIST-03, ADR-54). ``old_id`` (repeatable) adds IDs to look
        for: a rename or move not yet committed, as ``/history/uncommitted`` gives it."""
        return await call(services.diff_symbol, ws, id, from_rev, to_rev, old_id or [])

    @app.get("/api/v1/ws/{ws}/tests/status", response_model=m.TestStatusOut)
    async def test_status(ws: str) -> dict[str, Any]:
        """Test status of each code symbol a test is linked to: failing, passing or not_run. A symbol left
        out has no linked test (untested)."""
        return await call(services.test_status, ws)

    @app.get("/api/v1/ws/{ws}/tests/for", response_model=m.LinkedTestsOut)
    async def tests_for(ws: str, id: str) -> dict[str, Any]:
        """Discovered tests linked to a symbol, statically or by name, with each link's best confidence."""
        return await call(services.tests_for, ws, id)

    @app.get("/api/v1/ws/{ws}/tests/links", response_model=m.TestLinksOut)
    async def test_links(ws: str, test: str) -> dict[str, Any]:
        """Code symbols one discovered test is linked to (from its symbol, its test class or its file's
        module), with each link's best confidence: the inverse of /tests/for."""
        return await call(services.test_links, ws, test)

    @app.get("/api/v1/ws/{ws}/tests/unreached", response_model=m.UntestedLinesOut)
    async def untested_lines(
        ws: str, prefix: str = "", limit: Annotated[int, Query()] = 100, offset: Annotated[int, Query()] = 0
    ) -> dict[str, Any]:
        """Lines no test reaches (TEST-07, ADR-39): statement lines of each measured application file under a
        folder or file that no test's fresh coverage holds, grouped by the function around them."""
        return await call(services.untested_lines, ws, prefix, limit, offset)

    @app.get("/api/v1/ws/{ws}/tests/summary", response_model=m.TestSummaryOut)
    async def test_summary(ws: str, prefix: str = "", group_by: str | None = None) -> dict[str, Any]:
        """Test stats under a folder or file (STATS-04, STATS-05): tests by state, last result and flaky
        (also per framework, language or folder with group_by), the share of functions a test is linked
        to, and the share of measured statement lines some test reaches."""
        return await call(services.test_summary, ws, prefix, group_by)

    @app.get("/api/v1/ws/{ws}/stats/trend", response_model=m.StatsTrendOut)
    async def stats_trend(ws: str, limit: int = 100) -> dict[str, Any]:
        """Stats snapshots, one per commit, oldest first: application and test totals, symbols, test counts
        and coverage shares, taken when an index pass first sees a commit and after each test or coverage
        run (STATS-08). Reading the git history adds commits from before the first index, with null for
        everything about tests; ``uncounted`` is true while that was not done."""
        return await call(services.stats_trend, ws, limit)

    @app.get("/api/v1/ws/{ws}/stats/health", response_model=m.ProjectHealthOut)
    async def project_health(ws: str, prefix: str = "", limit: int = 20) -> dict[str, Any]:
        """Health counts under a folder or file (STATS-07): import cycles between files, functions and
        methods nothing in the project uses, files that failed to index or parsed with errors, and notes
        waiting for review; and what breaks each folder rule (STATS-10); each with its first ``limit`` items."""
        return await call(services.project_health, ws, prefix, limit)

    @app.post("/api/v1/ws/{ws}/rules", response_model=m.RuleOut, status_code=201)
    async def add_rule(ws: str, body: m.RuleIn) -> dict[str, Any]:
        """Add a folder rule to `.codeithax/rules.json` (STATS-10): what a folder may not use, or all it may
        use. 409 when it is there already, or when the file cannot be read. `GET /stats/health` checks them."""
        return await call(services.add_rule, ws, body.folder, body.kind, body.to, body.why)

    @app.delete("/api/v1/ws/{ws}/rules/{rule_id}", status_code=204)
    async def delete_rule(ws: str, rule_id: str) -> Response:
        await call(services.delete_rule, ws, rule_id)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/notes", response_model=m.NotesOut)
    async def list_notes(
        ws: str,
        id: str = "",
        status: str = "",
        state: str = "",
        author: str = "",
        tag: str = "",
        prefix: str = "",
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Notes, newest first, narrowed by symbol, status (open, resolved), anchor state (attached, moved,
        needs_review), author, tag and folder or file (NOTE-06). `limit` and `offset` give one page;
        `limit=0` gives only `total`, which always counts every match."""
        return await call(services.list_notes, ws, id, status, state, author, tag, prefix, limit, offset)

    @app.post("/api/v1/ws/{ws}/notes", response_model=m.NoteOut, status_code=201)
    async def add_note(ws: str, body: NoteIn) -> dict[str, Any]:
        """A new open note on a symbol (NOTE-01), anchored by its ID, fingerprint and text (NOTE-02)."""
        return await call(services.add_note, ws, body.symbol_id, body.body, body.tags, body.author)

    @app.get("/api/v1/ws/{ws}/notes/sharing", response_model=m.NotesSyncOut, response_model_exclude_none=True)
    async def notes_sharing(ws: str) -> dict[str, Any]:
        """Whether notes are shared through git as `.codeithax/notes/<id>.json` files (NOTE-04)."""
        return await call(services.notes_sharing, ws)

    @app.put("/api/v1/ws/{ws}/notes/sharing", response_model=m.NotesSyncOut, response_model_exclude_none=True)
    async def set_notes_sharing(ws: str, body: SharingIn) -> dict[str, Any]:
        """Turn sharing through git on (the files are written and read at once) or off (they stay)."""
        return await call(services.set_notes_sharing, ws, body.enabled)

    @app.post("/api/v1/ws/{ws}/notes/sync", response_model=m.NotesSyncOut, response_model_exclude_none=True)
    async def sync_notes(ws: str) -> dict[str, Any]:
        """Read and write `.codeithax/notes` now, as after a pull (ADR-46)."""
        return await call(services.sync_notes, ws)

    @app.get("/api/v1/ws/{ws}/notes/{note_id}", response_model=m.NoteOut)
    async def get_note(ws: str, note_id: str) -> dict[str, Any]:
        return await call(services.get_note, ws, note_id)

    @app.patch("/api/v1/ws/{ws}/notes/{note_id}", response_model=m.NoteOut)
    async def update_note(ws: str, note_id: str, body: NotePatch) -> dict[str, Any]:
        """Change a note's text, tags or status, or move it to another symbol (which ends its review)."""
        return await call(services.update_note, ws, note_id, body.body, body.tags, body.status, body.symbol_id)

    @app.delete("/api/v1/ws/{ws}/notes/{note_id}", status_code=204)
    async def delete_note(ws: str, note_id: str) -> Response:
        await call(services.delete_note, ws, note_id)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/bookmarks", response_model=m.BookmarksOut)
    async def list_bookmarks(
        ws: str, id: str = "", category: str = "", state: str = "", prefix: str = ""
    ) -> dict[str, Any]:
        """Bookmarks, newest first, narrowed by symbol, category, anchor state (attached, moved,
        needs_review) and folder or file, with every category in use (ADPT-08)."""
        return await call(services.list_bookmarks, ws, id, category, state, prefix)

    @app.post("/api/v1/ws/{ws}/bookmarks", response_model=m.BookmarkOut, status_code=201)
    async def add_bookmark(ws: str, body: BookmarkIn) -> dict[str, Any]:
        """A bookmark on a symbol, kept on it through edits, moves and renames as a note is (ADR-48)."""
        return await call(services.add_bookmark, ws, body.symbol_id, body.category, body.comment)

    @app.patch("/api/v1/ws/{ws}/bookmarks/{mark_id}", response_model=m.BookmarkOut)
    async def update_bookmark(ws: str, mark_id: str, body: BookmarkPatch) -> dict[str, Any]:
        """Change a bookmark's category or comment, or move it to another symbol (which ends its review)."""
        return await call(services.update_bookmark, ws, mark_id, body.category, body.comment, body.symbol_id)

    @app.delete("/api/v1/ws/{ws}/bookmarks/{mark_id}", status_code=204)
    async def delete_bookmark(ws: str, mark_id: str) -> Response:
        await call(services.delete_bookmark, ws, mark_id)
        return Response(status_code=204)

    @app.post("/api/v1/ws/{ws}/errors", response_model=m.TracedErrorOut, status_code=201)
    async def trace_error(ws: str, body: ErrorIn) -> dict[str, Any]:
        """Parse a pasted stack trace, map each frame to a symbol (or mark it library or unmapped), redact
        secrets and store it; the same exception through the same project frames counts as a repeat
        (TRACE-02, -03, -10, -11; ADR-50). 400 when the text holds no traceback."""
        return await call(services.trace_error, ws, body.trace, body.source)

    @app.get("/api/v1/ws/{ws}/errors", response_model=m.ErrorsOut)
    async def list_errors(ws: str, limit: int = 100, offset: int = 0, test_id: str = "") -> dict[str, Any]:
        """Traced errors, last seen first, with a count per repeated path (TRACE-10); with ``test_id`` those
        its latest run raised (TRACE-01)."""
        return await call(services.list_errors, ws, limit, offset, test_id)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}", response_model=m.ErrorOut)
    async def get_error(ws: str, error_id: str) -> dict[str, Any]:
        """One traced error with its trace and frames; each frame says whether the index has a call edge
        from the frame before it."""
        return await call(services.get_error, ws, error_id)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}/suspects", response_model=m.SuspectsOut)
    async def error_suspects(ws: str, error_id: str, limit: int = 20) -> dict[str, Any]:
        """The symbols likeliest to have caused an error, highest score first, each with the signals behind
        its score: pass and fail coverage, distance from the raising frame, recent change, data written
        and read at the raising line, no tests (TRACE-05, ADR-52). Computed when asked."""
        return await call(services.error_suspects, ws, error_id, limit)

    @app.post("/api/v1/ws/{ws}/errors/{error_id}/explain", response_model=m.ExplainJobOut)
    async def explain_error(ws: str, error_id: str) -> dict[str, Any]:
        """Ask the LLM set by `codeithax llm` for hypotheses about an error's cause, as a cancellable
        ``explain`` job (TRACE-06, ADR-76). The model gets the redacted error, its path and the top
        suspects' code and latest change. ``unsupported`` when no LLM or key is set up; ``busy`` (409)
        while the model works on another request."""
        return await call(services.explain_error, ws, error_id)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}/prompt", response_model=m.ExplanationPromptOut)
    async def explain_prompt(ws: str, error_id: str) -> dict[str, Any]:
        """The text that asks a model to explain an error, for the model of the user's editor (ADR-97);
        needs a trusted workspace, as every request to a model does."""
        return await call(services.explain_prompt, ws, error_id)

    @app.post("/api/v1/ws/{ws}/errors/{error_id}/answer", response_model=m.ExplanationOut)
    async def explain_answer(ws: str, error_id: str, body: EditorExplanation) -> dict[str, Any]:
        """What the editor's model answered, stored as suggestions (ADR-97)."""
        return await call(services.explain_answer, ws, error_id, body.answer, body.model, body.suspects)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}/context", response_model=m.ErrorContextOut)
    async def error_context(ws: str, error_id: str) -> dict[str, Any]:
        """What an explanation of an error is written from (ADR-96): the redacted error, its path, the top
        suspects with their code and latest change, and how to answer; for an agent that explains it."""
        return await call(services.error_context, ws, error_id)

    @app.post(
        "/api/v1/ws/{ws}/errors/{error_id}/agent-explain",
        response_model=m.AgentExplanationOut,
        response_model_exclude_none=True,
    )
    async def agent_save_explanation(ws: str, error_id: str, body: AgentSaveExplanation) -> dict[str, Any]:
        """An agent's hypotheses about an error under the folder's agent policy (ADR-96): saved as
        suggestions, refused (policy_denied, not_approved), or pending until the user allows them;
        `codeithax mcp` sends save_explanation here."""
        return await call(services.agent_save_explanation, ws, error_id, body.hypotheses, body.approval_id)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}/hypotheses", response_model=m.HypothesesOut)
    async def error_hypotheses(ws: str, error_id: str, limit: int = 100) -> dict[str, Any]:
        """An error's hypotheses from the LLM, newest explanation first. Each is a suggestion, pending
        until a check confirms or rules it out (TRACE-06, ADR-76)."""
        return await call(services.error_hypotheses, ws, error_id, limit)

    @app.post("/api/v1/ws/{ws}/errors/{error_id}/hypotheses/{hypothesis_id}/check", response_model=m.CheckJobOut)
    async def check_hypothesis(ws: str, error_id: str, hypothesis_id: str, body: HypothesisCheck) -> dict[str, Any]:
        """Run a hypothesis's check as a block run of the suspect it blames: its stored case, or the given
        inputs (TRACE-06, ADR-77). A cancellable ``hypothesis.check`` job: the hypothesis becomes confirmed
        when the run raises the error's type, ruled_out when it returns or raises another, and stays as it
        was when the run never reached the code. Runs project code, so the workspace must be trusted."""
        return await call(services.check_hypothesis, ws, error_id, hypothesis_id, body.inputs)

    @app.get("/api/v1/ws/{ws}/errors/{error_id}/graph", response_model=m.ErrorGraphOut)
    async def error_graph(
        ws: str, error_id: str, around: int = 5, min_confidence: str = "low", include_disputed: bool = False
    ) -> dict[str, Any]:
        """An error's path on the graph (TRACE-04, ADR-53): its mapped symbols from where the trace enters
        the project to the one that raised it, joined by the index's call edges or, where the index has
        none, by a call only the trace shows; and up to ``around`` (0 to 20) callers, data and tests beside
        each path symbol."""
        return await call(services.error_graph, ws, error_id, around, min_confidence, include_disputed)

    @app.delete("/api/v1/ws/{ws}/errors/{error_id}", status_code=204)
    async def delete_error(ws: str, error_id: str) -> Response:
        await call(services.delete_error, ws, error_id)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/views", response_model=m.ViewsOut)
    async def list_views(ws: str) -> dict[str, Any]:
        """The named views saved in the project as `.codeithax/views/<id>.json` files (VIEW-09)."""
        return await call(services.list_views, ws)

    @app.post("/api/v1/ws/{ws}/views", response_model=m.ViewOut, status_code=201)
    async def save_view(ws: str, body: m.ViewIn) -> dict[str, Any]:
        """Save what a screen shows under a name; 409 when the name is taken, unless `replace` is set."""
        return await call(services.save_view, ws, body.name, body.screen, body.state.model_dump(), body.replace)

    @app.delete("/api/v1/ws/{ws}/views/{view_id}", status_code=204)
    async def delete_view(ws: str, view_id: str) -> Response:
        await call(services.delete_view, ws, view_id)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/concepts", response_model=m.ConceptsOut)
    async def list_concepts(ws: str, q: str = "", status: str = "") -> dict[str, Any]:
        """The project's own words, each with a meaning and the code behind it (NAV-06): approved ones first,
        then drafts found in the code. Hidden ones only with status=hidden."""
        return await call(services.list_concepts, ws, q, status)

    @app.get("/api/v1/ws/{ws}/concept", response_model=m.ConceptDetailOut)
    async def get_concept(ws: str, term: str) -> dict[str, Any]:
        """One concept: its code, the most used first, and the concepts it works with."""
        return await call(services.get_concept, ws, term)

    @app.put("/api/v1/ws/{ws}/concept", response_model=m.ConceptDetailOut)
    async def put_concept(ws: str, term: str, body: ConceptIn) -> dict[str, Any]:
        """Approve a word with a meaning and other words for it, or hide it. A word the code lacks can be added."""
        return await call(services.put_concept, ws, term, body.status, body.meaning, body.aliases)

    @app.delete("/api/v1/ws/{ws}/concept", status_code=204)
    async def forget_concept(ws: str, term: str) -> Response:
        """Drop what was decided: a word of the code is a draft again."""
        await call(services.forget_concept, ws, term)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/node-styles", response_model=m.NodeStylesOut)
    async def list_node_styles(ws: str) -> dict[str, Any]:
        """Every custom node label, colour and tooltip, by symbol ID (ADPT-07)."""
        return await call(services.list_node_styles, ws)

    @app.put("/api/v1/ws/{ws}/node-styles", response_model=m.NodeStyleOut)
    async def put_node_style(ws: str, id: str, body: NodeStyleIn) -> dict[str, Any]:
        """Set a symbol's label, colour (#rrggbb) and tooltip; a style with none of them is removed."""
        return await call(services.put_node_style, ws, id, body.label, body.color, body.tooltip)

    @app.delete("/api/v1/ws/{ws}/node-styles", status_code=204)
    async def delete_node_style(ws: str, id: str) -> Response:
        await call(services.delete_node_style, ws, id)
        return Response(status_code=204)

    @app.get("/api/v1/ws/{ws}/tests/history", response_model=m.TestHistoryOut)
    async def test_history(ws: str, test: str, limit: int = 50) -> dict[str, Any]:
        """One test's runs, newest first, each with the code it ran on, and whether the test is flaky:
        passed and failed on the same code (TEST-06)."""
        return await call(services.test_history, ws, test, limit)

    @app.get("/api/v1/ws/{ws}/tests/gaps", response_model=m.CoverageGapsOut)
    async def coverage_gaps(ws: str, prefix: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Coverage gaps: functions and methods under a folder or file that no discovered test is linked to
        (statically, by name or by coverage), with how many functions there are and how many are tested."""
        return await call(services.coverage_gaps, ws, prefix, limit, offset)

    @app.get("/api/v1/ws/{ws}/tests/map", response_model=m.TestMapOut)
    async def test_map(ws: str, prefix: str = "", limit: int = 200) -> dict[str, Any]:
        """The Test map: functions and methods of application code under a folder or file (at most
        ``limit``, by path and line), the discovered tests linked to them, and each link's best confidence
        and types. Untested functions are listed with no link."""
        return await call(services.test_map, ws, prefix, limit)

    @app.get("/api/v1/ws/{ws}/tests", response_model=m.TestsOut)
    async def list_tests(ws: str, last: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Discovered tests with their last result; last=passed|failed|skipped|error|none filters on it, and
        last=flaky keeps tests that passed and failed on the same code (TEST-06)."""
        return await call(services.list_tests, ws, last, limit, offset)

    @app.get("/api/v1/ws/{ws}/files", response_model=m.FileStatusOut)
    async def file_status(ws: str, status: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        return await call(services.file_status, ws, status, limit, offset)

    @app.get("/api/v1/ws/{ws}/files/search", response_model=m.FileSearchOut)
    async def find_files(ws: str, q: str, limit: int = 20) -> dict[str, Any]:
        """Files whose path has every word of ``q`` in it, best first, each with the id that opens it."""
        return await call(services.find_files, ws, q, limit)

    @app.get("/api/v1/ws/{ws}/jobs")
    async def jobs(ws: str) -> list[dict[str, Any]]:
        return await call(services.list_jobs, ws)

    @app.get("/api/v1/ws/{ws}/jobs/{job_id}")
    async def job(ws: str, job_id: str) -> dict[str, Any]:
        return await call(services.job_status, ws, job_id)

    @app.post("/api/v1/ws/{ws}/jobs/{job_id}/cancel")
    async def cancel(ws: str, job_id: str) -> dict[str, Any]:
        return await call(services.cancel_job, ws, job_id)

    @app.post("/api/v1/ws/{ws}/jobs/{job_id}/retry", response_model=m.JobRetryOut)
    async def retry(ws: str, job_id: str) -> dict[str, Any]:
        """Start a failed or cancelled job again with what it was started with: a new job whose attempt is
        one higher (409 for a job in any other state; ADR-62)."""
        return await call(services.retry_job, ws, job_id)

    @app.get("/api/v1/ws/{ws}/symbols", response_model=m.SymbolSearchOut)
    async def search(
        ws: str,
        q: str,
        limit: int = 50,
        offset: int = 0,
        kind: Annotated[list[str] | None, Query()] = None,
        lang: Annotated[list[str] | None, Query()] = None,
    ) -> dict[str, Any]:
        """Symbol search. ``kind`` and ``lang`` may repeat, and each value may be a comma-separated list."""
        kinds = ",".join(kind) if kind else None
        langs = ",".join(lang) if lang else None
        return await call(services.search_symbols, ws, q, limit, offset, kinds, langs)

    @app.get("/api/v1/ws/{ws}/symbol", response_model=m.SymbolDetailOut)
    async def symbol(ws: str, id: str, include_disputed: bool = False) -> dict[str, Any]:
        """A symbol with its children, callers and callees; disputed calls only with include_disputed."""
        return await call(services.get_symbol, ws, id, include_disputed)

    @app.get("/api/v1/ws/{ws}/symbol/docs", response_model=m.SymbolDocsOut)
    async def symbol_docs(ws: str, id: str, limit: int = 20) -> dict[str, Any]:
        """The passages of the project's documents (Markdown, reStructuredText) that name a symbol, or link to its
        file for a module: only where the name can mean nothing else (DOC-08, ADR-91)."""
        return await call(services.symbol_docs, ws, id, limit)

    @app.get("/api/v1/ws/{ws}/symbol/blocks", response_model=m.SymbolBlocksOut)
    async def symbol_blocks(ws: str, id: str) -> dict[str, Any]:
        """A symbol's inner blocks (if, for, while, do, try, with, match, switch) in source order, each with
        its block path (as in `<symbol id>/if[2]/for[1]`), kind and lines, read from the file now (ADR-49)."""
        return await call(services.symbol_blocks, ws, id)

    @app.post("/api/v1/ws/{ws}/symbol/suggest-calls", response_model=m.SuggestCallsJobOut)
    async def suggest_calls(ws: str, id: str) -> dict[str, Any]:
        """Ask the LLM set by `codeithax llm` which function each of a symbol's low-confidence or unresolved
        calls reaches, as a cancellable ``suggest_calls`` job (TRACE-09, ADR-78). The model gets the symbol's
        redacted code and the indexed candidates of each call's name; its picks are stored as suggestions
        and never change the graph. ``unsupported`` with no LLM set up; ``bad_request`` when no call has a
        target to choose; ``busy`` while the model works on another request."""
        return await call(services.suggest_calls, ws, id)

    @app.get("/api/v1/ws/{ws}/symbol/call-suggestions", response_model=m.CallSuggestionsOut)
    async def call_suggestions(ws: str, id: str, limit: int = 100) -> dict[str, Any]:
        """A symbol's suggested call targets from the LLM, newest answer first; each a suggestion, kept apart
        from the edges (TRACE-09)."""
        return await call(services.call_suggestions, ws, id, limit)

    @app.get("/api/v1/ws/{ws}/symbol/edges", response_model=m.EdgesOut)
    async def edges(
        ws: str,
        id: str,
        dir: str = "out",
        kinds: str = "calls",
        min_confidence: str = "low",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        ks = [k for k in kinds.split(",") if k]
        return await call(services.symbol_edges, ws, id, dir, ks, min_confidence, include_disputed)

    @app.get("/api/v1/ws/{ws}/outline", response_model=m.OutlineOut)
    async def outline(ws: str, path: str) -> dict[str, Any]:
        return await call(services.file_outline, ws, path)

    @app.get("/api/v1/ws/{ws}/source", response_model=m.SourceOut)
    async def source(ws: str, path: str, start: int | None = None, end: int | None = None) -> dict[str, Any]:
        """Lines of an indexed file; start and end are 1-based and inclusive."""
        return await call(services.file_source, ws, path, start, end)

    @app.get("/api/v1/ws/{ws}/stats", response_model=m.ProjectStatsOut)
    async def stats(
        ws: str,
        group_by: str = "language",
        prefix: str = "",
        include_tests: bool = True,
        include_generated: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Line counts, language share, symbol counts by kind, and the largest files and functions."""
        return await call(services.project_stats, ws, group_by, prefix, include_tests, include_generated, limit)

    @app.get("/api/v1/ws/{ws}/editor", response_model=m.EditorLinksOut)
    async def editor_links(ws: str, id: str = "", path: str = "") -> dict[str, Any]:
        """Where a symbol (id) or an indexed file (path, first line) is on disk, and links that open it
        in VS Code or a JetBrains IDE. Give one of id and path."""
        return await call(services.editor_links, ws, id, path)

    @app.post("/api/v1/ws/{ws}/editor/open", response_model=m.EditorOpenOut)
    async def editor_open(ws: str, id: str = "", path: str = "") -> dict[str, Any]:
        """Run the user's editor command on a symbol (id) or an indexed file (path); 409 when none is set."""
        return await call(services.open_in_editor, ws, id, path)

    @app.get("/api/v1/settings/editor", response_model=m.EditorCommand)
    async def editor_command() -> dict[str, Any]:
        """The user's editor command, read only: `codeithax editor set` sets it (ADR-30)."""
        return await call(services.editor_command)

    @app.get("/api/v1/ws/{ws}/definition", response_model=m.DefinitionOut)
    async def definition(ws: str, path: str, line: int, column: int) -> dict[str, Any]:
        """What the name at a 1-based line and column refers to."""
        return await call(services.go_to_definition, ws, path, line, column)

    @app.get("/api/v1/ws/{ws}/references", response_model=m.ReferencesOut)
    async def references(
        ws: str,
        id: str,
        limit: int = 50,
        offset: int = 0,
        min_confidence: str = "low",
        kinds: str = "",
        symbol_kinds: str = "",
        langs: str = "",
        include_disputed: bool = False,
        test_states: str = "",
    ) -> dict[str, Any]:
        """Every place that uses a symbol, at min_confidence or above. kinds (edge kinds), symbol_kinds
        (the using symbol's kind), langs (the file's language) and test_states (the using symbol's test
        status: failing, passing, not_run, untested) are comma-separated filters; uses on disputed edges
        only with include_disputed."""
        return await call(
            services.find_references,
            ws,
            id,
            limit,
            offset,
            min_confidence,
            kinds,
            symbol_kinds,
            langs,
            include_disputed,
            test_states,
        )

    @app.get("/api/v1/ws/{ws}/symbol/calls", response_model=m.CallHierarchyOut)
    async def calls(
        ws: str,
        id: str,
        dir: str = "in",
        depth: int = 1,
        min_confidence: str = "low",
        limit: int = 200,
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """Callers (dir=in) or callees (dir=out) of a symbol, to a depth of at most 5."""
        return await call(services.call_hierarchy, ws, id, dir, depth, min_confidence, limit, include_disputed)

    @app.get("/api/v1/ws/{ws}/graph/focus", response_model=m.FocusGraphOut)
    async def focus_graph(
        ws: str,
        id: str,
        hops: int = 2,
        min_confidence: str = "low",
        limit: int = 500,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """Every symbol within ``hops`` (1 to 3) edges of a symbol, both ways, and the edges between them."""
        return await call(services.focus_graph, ws, id, hops, min_confidence, limit, kinds, include_disputed)

    @app.get("/api/v1/ws/{ws}/graph/modules", response_model=m.ModuleGraphOut)
    async def module_graph(
        ws: str,
        prefix: str = "",
        level: str = "folder",
        min_confidence: str = "low",
        limit: int = 200,
        include_disputed: bool = False,
        cluster: str | None = None,
        overlay: str | None = None,
    ) -> dict[str, Any]:
        """Folders, files or module clusters under a path prefix and the dependencies between them;
        ``cluster`` keeps the files of one cluster, ``overlay`` (cycles, unused or untested) counts on each
        node what is marked of its total."""
        return await call(
            services.module_graph, ws, prefix, level, min_confidence, limit, include_disputed, cluster, overlay
        )

    @app.get("/api/v1/ws/{ws}/graph/export", response_model=m.GraphExportOut)
    async def export_graph(
        ws: str,
        view: str = "focus",
        format: str = "json",
        id: str = "",
        hops: int = 2,
        kinds: str = "",
        prefix: str = "",
        level: str = "folder",
        cluster: str | None = None,
        min_confidence: str = "low",
        limit: int | None = None,
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """The focus graph (``id``) or the module graph (``prefix``) as JSON, GraphML, DOT or Mermaid text
        (WS-03, ADR-67), with the file name and media type to save it under."""
        return await call(
            services.export_graph,
            ws,
            view,
            format,
            id,
            hops,
            kinds,
            prefix,
            level,
            cluster,
            min_confidence,
            limit,
            include_disputed,
        )

    @app.get("/api/v1/ws/{ws}/clusters", response_model=m.ClustersOut)
    async def clusters(ws: str, prefix: str = "") -> dict[str, Any]:
        """Module clusters (ADPT-01) with a file under a path prefix, largest first, with their files."""
        return await call(services.clusters, ws, prefix)

    @app.get("/api/v1/ws/{ws}/flows", response_model=m.EntriesOut)
    async def entry_points(
        ws: str, kind: str = "", prefix: str = "", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """Entry points of execution flows (ADPT-02, ADR-51): mains, CLI commands, HTTP routes and tests."""
        return await call(services.entry_points, ws, kind, prefix, limit, offset)

    @app.get("/api/v1/ws/{ws}/flows/trace", response_model=m.FlowsOut)
    async def trace_flow(
        ws: str,
        entry: str = "",
        id: str = "",
        depth: int = 3,
        min_confidence: str = "medium",
        limit: int = 50,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """The flow from an entry point (``entry``), or the flows through a symbol (``id``), each step marked
        covered when a test ran it and each call observed when a test run saw it."""
        return await call(services.trace_flow, ws, entry, id, depth, min_confidence, limit, kinds, include_disputed)

    @app.post("/api/v1/ws/{ws}/impact", response_model=m.ImpactOut)
    async def impact(ws: str, body: ImpactIn) -> dict[str, Any]:
        """What a symbol, a unified diff (new-side lines as indexed) or the uncommitted changes affect: changed
        symbols, callers, entry points and tests to run, coverage links first (ADPT-03)."""
        return await call(
            services.impact, ws, body.symbol_id, body.diff, body.depth, body.min_confidence, body.limit,
            body.include_disputed, body.uncommitted,
        )  # fmt: skip

    @app.post("/api/v1/ws/{ws}/query", response_model=m.QueryOut)
    async def query_graph(ws: str, body: QueryIn) -> dict[str, Any]:
        """One read-only SELECT over the documented views of the index (v_symbols, v_edges, v_files,
        v_entry_points), at most 1,000 rows and 2 seconds."""
        return await call(services.query_graph, ws, body.sql, body.limit)

    @app.patch("/api/v1/ws/{ws}/clusters/{cluster_id}", response_model=m.ClusterOut)
    async def update_cluster(ws: str, cluster_id: str, body: ClusterPatch) -> dict[str, Any]:
        """Rename a module cluster ('' gives back the computed name), or pin it so that it keeps its
        files when the clusters are computed again (ADPT-01, ADR-47). Kept in state.db."""
        return await call(services.update_cluster, ws, cluster_id, body.name, body.pinned)

    # -- WebSocket (ADR-19): hello/capabilities, request/response, events with seq/since ----------
    RPC: dict[str, Callable[..., Any]] = {
        "list_workspaces": services.list_workspaces,
        "search_symbols": services.search_symbols,
        "get_symbol": services.get_symbol,
        "symbol_edges": services.symbol_edges,
        "file_outline": services.file_outline,
        "file_source": services.file_source,
        "project_stats": services.project_stats,
        "go_to_definition": services.go_to_definition,
        "find_references": services.find_references,
        "call_hierarchy": services.call_hierarchy,
        "focus_graph": services.focus_graph,
        "module_graph": services.module_graph,
        "clusters": services.clusters,
        "update_cluster": services.update_cluster,
        "entry_points": services.entry_points,
        "trace_flow": services.trace_flow,
        "impact": services.impact,
        "query_graph": services.query_graph,
        "file_status": services.file_status,
        "start_index": services.start_index,
        "start_precise": services.start_precise,
        "job_status": services.job_status,
    }

    @app.websocket("/api/v1/events")
    async def events(ws: WebSocket) -> None:
        if not (_host_ok(ws.headers.get("host"), port) and _origin_ok(ws.headers.get("origin"), port)):
            await ws.close(code=4403)
            return
        if not token_ok(request_token(ws.headers, ws.cookies)):
            await ws.close(code=4401)
            return
        await ws.accept()
        try:
            first = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=10))
        except (TimeoutError, ValueError, WebSocketDisconnect):
            await ws.close(code=4400)
            return
        if not isinstance(first, dict) or first.get("type") != "hello":
            await ws.close(code=4400)
            return
        queue = services.bus.subscribe()
        try:
            await ws.send_json({"type": "hello", **services.hello()})
            since = first.get("since")
            if isinstance(since, int):
                missed = services.bus.since(since)
                if missed is None:
                    await ws.send_json({"type": "resync", "seq": services.bus.seq})
                else:
                    for ev in missed:
                        await ws.send_json(ev.to_json())  # an event: its own type, with a seq

            async def pump() -> None:
                while True:
                    ev = await queue.get()
                    await ws.send_json(ev.to_json())

            async def reply_error(rid: Any, detail: str) -> None:
                problem = CodeIthaxError("bad_request", detail).problem()
                await ws.send_json({"type": "response", "id": rid, "error": problem})

            async def serve_requests() -> None:
                while True:
                    try:
                        msg = json.loads(await ws.receive_text())
                    except ValueError:
                        await reply_error(None, "message is not JSON")
                        continue
                    if not isinstance(msg, dict):
                        await reply_error(None, "message must be a JSON object")
                        continue
                    if msg.get("type") != "request":
                        continue
                    rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
                    if not isinstance(params, dict):
                        await reply_error(rid, "params must be a JSON object")
                        continue
                    fn = RPC.get(str(method))
                    if fn is None:
                        await reply_error(rid, f"no method {method}")
                        continue
                    try:
                        result = await call(fn, **params)
                        await ws.send_json({"type": "response", "id": rid, "result": result})
                    except CodeIthaxError as e:
                        await ws.send_json({"type": "response", "id": rid, "error": e.problem()})
                    except TypeError as e:
                        await reply_error(rid, str(e))

            async with anyio.create_task_group() as tg:

                async def run_and_cancel(f: Callable[[], Awaitable[None]]) -> None:
                    with contextlib.suppress(WebSocketDisconnect, ValueError):
                        await f()
                    tg.cancel_scope.cancel()

                tg.start_soon(run_and_cancel, pump)
                tg.start_soon(run_and_cancel, serve_requests)
        finally:
            services.bus.unsubscribe(queue)

    app.mount("/mcp", mcp_app)

    # -- the web app: static files, and index.html for client-side routes (deep links) -------------
    root = webui.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def web_app(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            scope = {"type": "http", "path": f"/{path}", "method": "GET"}
            allowed = sorted(
                m
                for r in app.router.routes
                if isinstance(r, APIRoute) and r.matches(scope)[0] == Match.PARTIAL
                for m in r.methods or ()
            )
            if allowed:
                err = CodeIthaxError("method_not_allowed", f"GET is not allowed on /{path}")
                return JSONResponse(
                    err.problem(f"/{path}"),
                    err.status,
                    headers={"allow": ", ".join(allowed)},
                    media_type="application/problem+json",
                )
            raise CodeIthaxError("not_found", f"no route /{path}")
        index = root / "index.html"
        if not index.is_file():
            return HTMLResponse(NOT_BUILT, 503)
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(target, headers={"cache-control": cache})
        if path.startswith("assets/"):
            # An open page asks for its own version's files, gone after an update: no page stands in for one.
            return PlainTextResponse("not found", 404, headers={"cache-control": "no-store"})
        return FileResponse(index, headers={"cache-control": "no-cache"})

    return app
