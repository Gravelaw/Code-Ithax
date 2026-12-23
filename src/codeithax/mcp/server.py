"""MCP tools (ADR-15). Tools are defined once against a ``Backend``:

- ``LocalBackend`` calls the service layer directly (HTTP MCP mounted in the server);
- ``RemoteBackend`` calls the owner server's REST API (``codeithax mcp`` stdio proxy),
  so a stdio client never opens the databases itself.

Every tool takes ``workspace``: a workspace id, or an absolute folder path to open.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol
from urllib.parse import quote

import anyio
import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, Tool

from codeithax import __version__
from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.lean import Answers
from codeithax.services.core import Services

INSTRUCTIONS = """Code-Ithax answers questions about a codebase from a local index.
With one workspace open, or one holding the folder the agent runs in, `workspace` may be left out;
else call list_workspaces first, or pass an absolute folder path as `workspace`.
Start with explore: ask it your question in plain words. One call gives the code that answers it, in
reading order, within a token budget; use the other tools for exact follow-ups on the IDs it names.
Symbol IDs look like `py:pkg/app.py:Circle.area`. Edges carry a confidence
(high, medium, low): treat low-confidence edges as hints, not facts.
Answers are compact JSON: null fields are left out, and a list of objects is a table of `columns` and
`rows`. An answer over about 4,000 tokens is cut: `cut` names the list, and more(handle) sends the rest."""


class Backend(Protocol):
    async def call(self, method: str, **params: Any) -> Any: ...


def only_workspace(workspaces: list[dict[str, Any]], here: Path | None = None) -> str:
    """The id to use when a tool call names no workspace: the one open workspace, else the innermost open
    workspace that holds ``here`` (the folder the agent started ``codeithax mcp`` in), else an error that
    lists them, so an agent can pick one. ``here`` only chooses among open workspaces: it opens nothing."""
    if len(workspaces) == 1:
        return str(workspaces[0]["id"])
    if here is not None:
        holding = [w for w in workspaces if w.get("root") and _holds(Path(str(w["root"])), here)]
        if holding:
            return str(max(holding, key=lambda w: len(Path(str(w["root"])).parts))["id"])
    if not workspaces:
        raise ToolError("bad_request: no workspace is open; give workspace as a folder path to open one")
    listed = ", ".join(f"{w['id']} ({w.get('root', '')})" for w in workspaces)
    raise ToolError(f"bad_request: {len(workspaces)} workspaces are open; give workspace, one of: {listed}")


def _holds(root: Path, folder: Path) -> bool:
    return folder == root or root in folder.parents


def agent_folder(workspace: str) -> Path:
    """The folder an agent asks to open, refused when it is the file system root, the home folder or one
    above it, or Code-Ithax's own data folder: none is a project, and indexing one reads far more than the
    agent asked for (security review, 2026-12)."""
    from codeithax.core.paths import home

    folder = Path(workspace).expanduser().resolve()
    data = home().resolve()
    user = Path.home().resolve()
    if folder == Path(folder.anchor) or folder == user or folder in user.parents:
        raise ToolError(f"bad_request: {folder} is not a project folder; give the project's own folder")
    if folder == data or data in folder.parents or folder in data.parents:
        raise ToolError("bad_request: a folder holding Code-Ithax's data folder cannot be opened as a workspace")
    return folder


class LocalBackend:
    def __init__(self, services: Services) -> None:
        self.s = services

    def _ws(self, workspace: str) -> str:
        if not workspace:
            return only_workspace(self.s.list_workspaces())
        if workspace.startswith(("/", "~")) or (len(workspace) > 2 and workspace[1] == ":"):
            return str(self.s.open_workspace(agent_folder(workspace))["id"])
        return workspace

    async def call(self, method: str, **params: Any) -> Any:
        def run() -> Any:
            if method == "list_workspaces":
                return self.s.list_workspaces()
            wid = self._ws(params.pop("workspace"))
            fn = getattr(self.s, method)
            return fn(wid, **params)

        try:
            return await anyio.to_thread.run_sync(run)
        except CodeIthaxError as e:
            raise ToolError(f"{e.code}: {e.detail}") from e


_PATH_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")  # workspace, job and error ids: no `/`, `?`, `#`, `%` or `.`


def _path_part(name: str, value: object) -> str:
    """A value the proxy puts in a REST path, checked and percent-encoded: the agent chooses it, so a `/`,
    `?`, `#` or `..` in it must never move the request to another route (an agent approving its own
    request, or reaching POST /blocks/run, through the stdio proxy)."""
    text = str(value)
    if not _PATH_ID.fullmatch(text):
        raise ToolError(f"not_found: no {name.removesuffix('_id')} {text[:80]!r}")
    return quote(text, safe="")


class RemoteBackend:
    """Thin proxy to the owner server's REST API."""

    ROUTES: ClassVar[dict[str, tuple[str, str]]] = {
        "list_workspaces": ("GET", "/api/v1/ws"),
        "workspace": ("GET", "/api/v1/ws/{workspace}"),
        "search_symbols": ("GET", "/api/v1/ws/{workspace}/symbols"),
        "get_symbol": ("GET", "/api/v1/ws/{workspace}/symbol"),
        "symbol_docs": ("GET", "/api/v1/ws/{workspace}/symbol/docs"),
        "symbol_edges": ("GET", "/api/v1/ws/{workspace}/symbol/edges"),
        "file_outline": ("GET", "/api/v1/ws/{workspace}/outline"),
        "file_source": ("GET", "/api/v1/ws/{workspace}/source"),
        "project_stats": ("GET", "/api/v1/ws/{workspace}/stats"),
        "go_to_definition": ("GET", "/api/v1/ws/{workspace}/definition"),
        "find_references": ("GET", "/api/v1/ws/{workspace}/references"),
        "call_hierarchy": ("GET", "/api/v1/ws/{workspace}/symbol/calls"),
        "module_graph": ("GET", "/api/v1/ws/{workspace}/graph/modules"),
        "clusters": ("GET", "/api/v1/ws/{workspace}/clusters"),
        "entry_points": ("GET", "/api/v1/ws/{workspace}/flows"),
        "trace_flow": ("GET", "/api/v1/ws/{workspace}/flows/trace"),
        "impact": ("POST", "/api/v1/ws/{workspace}/impact"),
        "query_graph": ("POST", "/api/v1/ws/{workspace}/query"),
        "focus_graph": ("GET", "/api/v1/ws/{workspace}/graph/focus"),
        "export_graph": ("GET", "/api/v1/ws/{workspace}/graph/export"),
        "file_status": ("GET", "/api/v1/ws/{workspace}/files"),
        "start_index": ("POST", "/api/v1/ws/{workspace}/index"),
        "job_status": ("GET", "/api/v1/ws/{workspace}/jobs/{job_id}"),
        "list_tests": ("GET", "/api/v1/ws/{workspace}/tests"),
        "tests_for": ("GET", "/api/v1/ws/{workspace}/tests/for"),
        "test_links": ("GET", "/api/v1/ws/{workspace}/tests/links"),
        "test_coverage": ("GET", "/api/v1/ws/{workspace}/tests/coverage"),
        "coverage_gaps": ("GET", "/api/v1/ws/{workspace}/tests/gaps"),
        "start_history_walk": ("POST", "/api/v1/ws/{workspace}/history/walk"),
        "get_history": ("GET", "/api/v1/ws/{workspace}/history"),
        "diff_symbol": ("GET", "/api/v1/ws/{workspace}/history/diff"),
        "uncommitted_changes": ("GET", "/api/v1/ws/{workspace}/history/uncommitted"),
        "hotspots": ("GET", "/api/v1/ws/{workspace}/history/hotspots"),
        "graph_changes": ("GET", "/api/v1/ws/{workspace}/history/graph"),
        "untested_lines": ("GET", "/api/v1/ws/{workspace}/tests/unreached"),
        "test_summary": ("GET", "/api/v1/ws/{workspace}/tests/summary"),
        "test_history": ("GET", "/api/v1/ws/{workspace}/tests/history"),
        "stats_trend": ("GET", "/api/v1/ws/{workspace}/stats/trend"),
        "project_health": ("GET", "/api/v1/ws/{workspace}/stats/health"),
        "list_notes": ("GET", "/api/v1/ws/{workspace}/notes"),
        "agent_run_tests": ("POST", "/api/v1/ws/{workspace}/tests/agent-run"),
        "agent_add_note": ("POST", "/api/v1/ws/{workspace}/notes/agent-add"),
        "agent_run_block": ("POST", "/api/v1/ws/{workspace}/blocks/agent-run"),
        "list_concepts": ("GET", "/api/v1/ws/{workspace}/concepts"),
        "get_concept": ("GET", "/api/v1/ws/{workspace}/concept"),
        "explore": ("GET", "/api/v1/ws/{workspace}/explore"),
        "summary_context": ("GET", "/api/v1/ws/{workspace}/summaries/context"),
        "agent_save_summary": ("POST", "/api/v1/ws/{workspace}/summaries/agent-save"),
        "trace_error": ("POST", "/api/v1/ws/{workspace}/errors"),
        "error_suspects": ("GET", "/api/v1/ws/{workspace}/errors/{error_id}/suspects"),
        "error_context": ("GET", "/api/v1/ws/{workspace}/errors/{error_id}/context"),
        "agent_save_explanation": ("POST", "/api/v1/ws/{workspace}/errors/{error_id}/agent-explain"),
        "error_graph": ("GET", "/api/v1/ws/{workspace}/errors/{error_id}/graph"),
    }
    # Methods whose arguments go in a JSON body (test ids may hold commas).
    BODY: ClassVar[frozenset[str]] = frozenset(
        {
            "agent_run_tests",
            "agent_add_note",
            "agent_run_block",
            "agent_save_summary",
            "agent_save_explanation",
            "trace_error",
            "impact",
            "query_graph",
        }
    )
    QUERY_NAMES: ClassVar[dict[str, str]] = {
        "query": "q",
        "question": "q",
        "symbol_id": "id",
        "entry_id": "entry",
        "direction": "dir",
        "path_prefix": "prefix",
        "test_id": "test",
        "old_ids": "old_id",
        "fmt": "format",
    }
    REPEATED: ClassVar[frozenset[str]] = frozenset(
        {"old_id", "expand", "known"}
    )  # list parameters sent repeated, not joined

    def __init__(self, base_url: str, token: str, here: Path | None = None) -> None:
        self.client = httpx.AsyncClient(base_url=base_url, headers={"Authorization": f"Bearer {token}"}, timeout=60.0)
        self._ids: dict[str, str] = {}
        self.here = here.resolve() if here is not None else None  # the agent's folder, see only_workspace

    async def _workspace_id(self, workspace: str) -> str:
        if not workspace:
            r = await self.client.get("/api/v1/ws")
            self._raise(r)
            return only_workspace(r.json(), self.here)
        if workspace in self._ids:
            return self._ids[workspace]
        if workspace.startswith(("/", "~")) or (len(workspace) > 2 and workspace[1] == ":"):
            r = await self.client.post("/api/v1/ws", json={"root": str(agent_folder(workspace))})
            self._raise(r)
            self._ids[workspace] = str(r.json()["id"])
            return self._ids[workspace]
        if not _PATH_ID.fullmatch(workspace):
            raise ToolError(f"not_found: no workspace {workspace[:80]!r} (give a workspace id or a folder path)")
        return workspace

    @staticmethod
    def _raise(r: httpx.Response) -> None:
        if r.status_code >= 400:
            try:
                body = r.json()
                raise ToolError(f"{body.get('code', 'error')}: {body.get('detail', '')}")
            except ValueError:
                raise ToolError(f"http {r.status_code}") from None

    async def call(self, method: str, **params: Any) -> Any:
        verb, path = self.ROUTES[method]
        if "workspace" in params:
            params["workspace"] = await self._workspace_id(params["workspace"])
        in_path = {k: _path_part(k, v) for k, v in params.items() if "{" + k + "}" in path}
        path = path.format(**in_path)
        if method in self.BODY:
            body = {k: v for k, v in params.items() if k not in in_path and v is not None}
            r = await self.client.request(verb, path, json=body)
            self._raise(r)
            return r.json()
        query = {
            self.QUERY_NAMES.get(k, k): v
            for k, v in params.items()
            if k not in {"workspace", "job_id", "error_id"} and v is not None
        }
        for k, v in query.items():
            if isinstance(v, list) and k not in self.REPEATED:
                query[k] = ",".join(v)
        r = await self.client.request(verb, path, params=query)
        self._raise(r)
        return r.json()


def concept_line(c: dict[str, Any]) -> str:
    also = f" (also: {', '.join(c['aliases'])})" if c["aliases"] else ""
    mark = "" if c["status"] == "approved" else f" [{c['status']}]"
    return f"{c['term']}{also}{mark}: {c['meaning'] or 'no meaning yet'}"


def concept_text(c: dict[str, Any]) -> str:
    """One concept as text: its line, the code by symbol ID, and the concepts it works with."""
    out = [concept_line(c), f"\nCode ({c['symbols']} symbols in {c['files']} files):"]
    out += [f"{s['id']} {s['kind']}{'  # ' + s['doc'] if s['doc'] else ''}" for s in c["code"]]
    if c["related"]:
        links = (f"{r['term']} (uses {r['uses']}, used by {r['used_by']})" for r in c["related"])
        out.append("\nWorks with: " + ", ".join(links))
    return "\n".join(out)


# What an agent needs for most work, for clients that load every tool description before the first question.
CORE = frozenset(
    {
        "list_workspaces", "index_workspace", "job_status", "explore", "concepts", "search_symbols", "get_symbol",
        "file_source", "find_references", "get_callers", "impact", "get_tests_for", "run_tests", "add_note", "more",
    }
)  # fmt: skip


def _untitled(schema: Any) -> Any:
    """A JSON schema without the titles pydantic writes: each only repeats its parameter's name."""
    if isinstance(schema, dict):
        return {k: _untitled(v) for k, v in schema.items() if not (k == "title" and isinstance(v, str))}
    return [_untitled(v) for v in schema] if isinstance(schema, list) else schema


class _Server(MCPServer):
    async def list_tools(self) -> list[Tool]:
        listed = await super().list_tools()
        return [t.model_copy(update={"input_schema": _untitled(t.input_schema)}) for t in listed]


def build_mcp(backend: Backend, tools: Literal["all", "core"] = "all") -> MCPServer:
    """The MCP server over ``backend``. ``tools="core"`` offers only ``CORE``."""
    mcp = _Server(name="code-ithax", version=__version__, instructions=INSTRUCTIONS)
    answers = Answers()

    def tool(description: str) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
        """Register a tool whose answer goes out lean (ADR-84), as text only."""

        def register(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
            @functools.wraps(fn)
            async def answer(**kwargs: Any) -> str:
                return answers.write(await fn(**kwargs))

            if tools == "all" or fn.__name__ in CORE:
                mcp.tool(name=fn.__name__, description=description, structured_output=False)(answer)
            return fn

        return register

    def offered(*names: str) -> list[str]:
        """Those of ``names`` that this server has, for texts that point to them."""
        return [n for n in names if tools == "all" or n in CORE]

    @tool(description="The next part of a list that was cut: `handle` is the `more` value of its `cut` entry.")
    async def more(*, handle: str) -> str:
        if (part := answers.more(handle)) is None:
            raise ToolError("not_found: this list is no longer kept; ask the tool again, for less")
        return part

    @tool(description="List open workspaces with their ids, roots and index counts.")
    async def list_workspaces() -> Any:
        return await backend.call("list_workspaces")

    @tool(
        description="Start here. Ask how something works, or where it is, in plain words ('how are redirects "
        "followed?'); names from the code help. One answer in about `budget` tokens (300 to 20000): the symbols "
        "that matter in reading order, callers first, the best with source, the rest as an excerpt or one line, "
        "and the links between them by step number (? marks a low-confidence one; passes = hands the function "
        "on by name). An ID is the `##` heading "
        "joined to the name under it. expand=[ids] reads symbols whole; known=[ids] names code you already "
        "have, so it is not sent again."
    )
    async def explore(
        *,
        workspace: str = "",
        question: str = "",
        budget: int = 2000,
        expand: list[str] | None = None,
        known: list[str] | None = None,
    ) -> str:
        got = await backend.call(
            "explore", workspace=workspace, question=question, budget=budget, expand=expand, known=known
        )
        return str(got["text"])

    @tool(
        description="The project's own words: what each means here and where its code is. With no term, the "
        "list, one line each: meanings the user approved first, then drafts taken from docstrings (marked "
        "draft; treat them as a hint). With a term, its code by symbol ID and the concepts it works with."
    )
    async def concepts(*, workspace: str = "", term: str = "", query: str = "") -> str:
        if term:
            return concept_text(await backend.call("get_concept", workspace=workspace, term=term))
        got = await backend.call("list_concepts", workspace=workspace, query=query)
        return "\n".join(concept_line(c) for c in got["items"]) or "No concepts: index the workspace first."

    @tool(
        description="Find functions, classes, methods and variables by name or words in their docstring. "
        "Narrow with kind (e.g. ['function', 'method'], from: " + ", ".join(Services.SYMBOL_KINDS) + ") "
        "and lang (py, js, ts). Page with offset."
    )
    async def search_symbols(
        *,
        workspace: str = "",
        query: str,
        kind: str | list[str] | None = None,
        lang: str | list[str] | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Any:
        return await backend.call(
            "search_symbols", workspace=workspace, query=query, kind=kind, lang=lang, limit=limit, offset=offset
        )

    @tool(
        description="One symbol: location, signature, docstring, children, callers and callees. callers and "
        "callees hold its incoming and outgoing relations of every kind but contains (calls, reads, "
        "writes, inherits, overrides, imports, references, tests, covers), each with its kind. disputed counts "
        "the calls left out because a precise indexer checked them and did not confirm them; "
        "include_disputed lists those too, marked disputed."
    )
    async def get_symbol(*, workspace: str = "", symbol_id: str, include_disputed: bool = False) -> Any:
        return await backend.call(
            "get_symbol", workspace=workspace, symbol_id=symbol_id, include_disputed=include_disputed
        )

    @tool(
        description="Why a symbol is as it is, in the project's own words: the passages of its documents (decision "
        "records, guides, READMEs) that name it, with document, line and section. Give a module's ID for its file. "
        "Cheaper than searching the documents, and only where the name can mean nothing else."
    )
    async def get_symbol_docs(*, workspace: str = "", symbol_id: str, limit: int = 10) -> Any:
        return await backend.call("symbol_docs", workspace=workspace, symbol_id=symbol_id, limit=limit)

    @tool(
        description="Edges of a symbol. direction 'in' (who uses it) or 'out' (what it uses); "
        "kinds from calls, reads, writes, inherits, imports, contains. min_confidence (low, medium or "
        "high) drops less certain edges; include_disputed also returns edges a precise indexer checked and "
        "did not confirm, marked disputed."
    )
    async def symbol_edges(
        *,
        workspace: str = "",
        symbol_id: str,
        direction: str = "out",
        kinds: list[str] | None = None,
        min_confidence: str = "low",
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "symbol_edges",
            workspace=workspace,
            symbol_id=symbol_id,
            direction=direction,
            kinds=kinds,
            min_confidence=min_confidence,
            include_disputed=include_disputed,
        )

    @tool(description="Outline of one file: its top-level symbols and their members.")
    async def file_outline(*, workspace: str = "", path: str) -> Any:
        return await backend.call("file_outline", workspace=workspace, path=path)

    @tool(
        description="Lines of an indexed file, e.g. a symbol's start_line to end_line from get_symbol. "
        "start and end are 1-based and inclusive; at most 5000 lines per call. stale means the file "
        "changed since it was indexed, so line numbers may be off."
    )
    async def file_source(*, workspace: str = "", path: str, start: int | None = None, end: int | None = None) -> Any:
        return await backend.call("file_source", workspace=workspace, path=path, start=start, end=end)

    @tool(
        description="Size of a project: code, comment and blank lines, application and test code apart; "
        "share per language; symbols by kind; the largest files and functions. group_by is language, "
        "subproject, folder (one level below path_prefix) or file. Generated files are left out unless "
        "include_generated."
    )
    async def get_project_stats(
        *,
        workspace: str = "",
        group_by: str = "language",
        path_prefix: str = "",
        include_tests: bool = True,
        include_generated: bool = False,
        limit: int = 100,
    ) -> Any:
        return await backend.call(
            "project_stats",
            workspace=workspace,
            group_by=group_by,
            path_prefix=path_prefix,
            include_tests=include_tests,
            include_generated=include_generated,
            limit=limit,
        )

    @tool(
        description="What the name at a line and column of a file refers to: its definition, with how "
        "sure the index is (confidence) and how it was found. line and column are 1-based. match is "
        "'reference', 'definition' (you are on the symbol's own name), 'enclosing' (no name there: the "
        "symbol around the line) or 'none'. A reference with no symbol is unresolved, or a library "
        "when how is 'external'."
    )
    async def go_to_definition(*, workspace: str = "", path: str, line: int, column: int) -> Any:
        return await backend.call("go_to_definition", workspace=workspace, path=path, line=line, column=column)

    @tool(
        description="Every place that uses a symbol (calls, reads, writes, imports, subclasses), by file and line, "
        "with confidence and resolver. min_confidence (low, medium or high) drops less certain uses; "
        "kinds (comma-separated edge kinds other than contains, e.g. 'calls,imports') keeps only those; "
        "symbol_kinds (e.g. 'function,method') "
        "keeps uses from those kinds of symbol; langs (e.g. 'py,ts') keeps uses in files of those languages; "
        "test_states (failing, passing, not_run, untested) keeps uses from symbols with that test status. "
        "total counts what is kept; page with offset. include_disputed also returns uses a precise indexer "
        "checked and did not confirm, marked disputed."
    )
    async def find_references(
        *,
        workspace: str = "",
        symbol_id: str,
        limit: int = 50,
        offset: int = 0,
        min_confidence: str = "low",
        kinds: str = "",
        symbol_kinds: str = "",
        langs: str = "",
        include_disputed: bool = False,
        test_states: str = "",
    ) -> Any:
        return await backend.call(
            "find_references",
            workspace=workspace,
            symbol_id=symbol_id,
            limit=limit,
            offset=offset,
            min_confidence=min_confidence,
            kinds=kinds,
            symbol_kinds=symbol_kinds,
            langs=langs,
            include_disputed=include_disputed,
            test_states=test_states,
        )

    calls_help = (
        " depth is 1 to 5 levels; min_confidence (low, medium or high) drops less certain edges. Each node "
        "is listed once with the level it was first reached at; truncated means limit nodes cut the walk. "
        "include_disputed also follows calls a precise indexer checked and did not confirm, marked disputed. "
        "unfollowed counts calls the index could not bind that may belong to this walk (callers: unbound calls "
        "with a node's name; callees: unbound calls the nodes make), and "
        "disputed the disputed calls left out: when either is over 0, an empty or short list is not the whole "
        "answer."
    )

    @tool(description="Who calls a symbol, and who calls those, as a graph of nodes and edges." + calls_help)
    async def get_callers(
        *,
        workspace: str = "",
        symbol_id: str,
        depth: int = 1,
        min_confidence: str = "low",
        limit: int = 100,
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "call_hierarchy",
            workspace=workspace,
            symbol_id=symbol_id,
            direction="in",
            depth=depth,
            min_confidence=min_confidence,
            limit=limit,
            include_disputed=include_disputed,
        )

    @tool(description="What a symbol calls, and what those call, as a graph of nodes and edges." + calls_help)
    async def get_callees(
        *,
        workspace: str = "",
        symbol_id: str,
        depth: int = 1,
        min_confidence: str = "low",
        limit: int = 100,
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "call_hierarchy",
            workspace=workspace,
            symbol_id=symbol_id,
            direction="out",
            depth=depth,
            min_confidence=min_confidence,
            limit=limit,
            include_disputed=include_disputed,
        )

    @tool(
        description="The neighbourhood of a symbol: every symbol within hops (1 to 3) edges of it, both ways "
        "(callers and callees, references, reads and writes, subclassing, imports, tests), each with the hop "
        "it was reached at, and the edges with kind, confidence and resolver. Narrow with min_confidence "
        "or kinds (comma-separated, e.g. 'calls,inherits'); truncated means limit nodes cut the walk short. "
        "include_disputed also follows edges a precise indexer checked and did not confirm, marked disputed."
    )
    async def focus_graph(
        *,
        workspace: str = "",
        symbol_id: str,
        hops: int = 2,
        min_confidence: str = "low",
        limit: int = 200,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "focus_graph",
            workspace=workspace,
            symbol_id=symbol_id,
            hops=hops,
            min_confidence=min_confidence,
            limit=limit,
            kinds=kinds,
            include_disputed=include_disputed,
        )

    @tool(
        description="The project's structure as a dependency graph: folders (level 'folder') or files "
        "(level 'file') under path_prefix, with links counting the calls, imports and subclassing between "
        "them. external_out/external_in count links that leave the prefix. Start at the top, then narrow "
        "path_prefix to the folder you care about. include_disputed also counts edges a precise indexer "
        "checked and did not confirm; each link's disputed says how many of its count those are. A node with "
        "aside holds only tests, generated files or fixtures."
    )
    async def module_graph(
        *,
        workspace: str = "",
        path_prefix: str = "",
        level: str = "folder",
        min_confidence: str = "low",
        limit: int = 200,
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "module_graph",
            workspace=workspace,
            path_prefix=path_prefix,
            level=level,
            min_confidence=min_confidence,
            limit=limit,
            include_disputed=include_disputed,
        )

    @tool(
        description="The focus graph of a symbol (view 'focus', symbol_id, hops, kinds) or the module graph "
        "(view 'modules', path_prefix, level, cluster) as a file's text: format 'mermaid' (to show in "
        "Markdown), 'dot' (Graphviz), 'graphml' (Gephi, yEd) or 'json'. Returns text, a suggested filename "
        "and media_type, node and edge counts, and truncated when the limit cut the graph short."
    )
    async def export_graph(
        *,
        workspace: str = "",
        view: str = "focus",
        format: str = "mermaid",
        symbol_id: str = "",
        hops: int = 2,
        kinds: str = "",
        path_prefix: str = "",
        level: str = "folder",
        cluster: str | None = None,
        min_confidence: str = "low",
        limit: int | None = None,
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "export_graph",
            workspace=workspace,
            view=view,
            fmt=format,
            symbol_id=symbol_id,
            hops=hops,
            kinds=kinds,
            path_prefix=path_prefix,
            level=level,
            cluster=cluster,
            min_confidence=min_confidence,
            limit=limit,
            include_disputed=include_disputed,
        )

    @tool(
        description="Index status of files: fresh, stale (changed since indexed), failed or skipped, with the "
        "parser error. Pass status to list only one kind, e.g. 'failed'; page with offset."
    )
    async def index_status(*, workspace: str = "", status: str | None = None, limit: int = 50, offset: int = 0) -> Any:
        return await backend.call("file_status", workspace=workspace, status=status, limit=limit, offset=offset)

    @tool(description="Start (re)indexing a workspace. Returns a job id; poll job_status.")
    async def index_workspace(workspace: str = "") -> Any:
        return await backend.call("start_index", workspace=workspace, started_by="agent")

    @tool(
        description="Discovered tests with their last result (passed, failed, skipped, error, or none for never "
        "run); last filters on it, e.g. 'failed', and last='flaky' keeps tests that passed and failed on the "
        "same code. Page with offset. Test ids look like 'pytest:tests/t.py::test_a'."
    )
    async def list_tests(*, workspace: str = "", last: str | None = None, limit: int = 100, offset: int = 0) -> Any:
        return await backend.call("list_tests", workspace=workspace, last=last, limit=limit, offset=offset)

    @tool(
        description="Test stats for the workspace or a folder or file (path_prefix): tests by state (discovered, "
        "runnable, broken), by last result (passed, failed, skipped, error, none for never run) and flaky "
        "(passed and failed on the same code); group_by 'framework', 'language' or 'folder' adds the same "
        "counts per group. Also the share of functions a test is linked to and, where coverage was measured, "
        "the share of statement lines some test reaches."
    )
    async def get_test_stats(*, workspace: str = "", path_prefix: str = "", group_by: str | None = None) -> Any:
        return await backend.call("test_summary", workspace=workspace, path_prefix=path_prefix, group_by=group_by)

    @tool(
        description="One test's runs, newest first: status, duration, message, when it started and the code it "
        "ran on (code_rev), and whether the test is flaky (passed and failed on the same code_rev)."
    )
    async def get_test_history(*, workspace: str = "", test_id: str, limit: int = 50) -> Any:
        return await backend.call("test_history", workspace=workspace, test_id=test_id, limit=limit)

    @tool(
        description="How the project's stats changed over commits: one snapshot per commit, oldest first, with "
        "application and test files and lines, symbols, test counts and coverage shares. A snapshot is taken "
        "when indexing first sees a commit and again after each test or coverage run; reading the git history adds "
        "earlier commits, without anything about tests."
    )
    async def get_stats_trend(*, workspace: str = "", limit: int = 100) -> Any:
        return await backend.call("stats_trend", workspace=workspace, limit=limit)

    @tool(
        description="Health counts under a folder or file (path_prefix; empty for the whole workspace): import "
        "cycles between files, functions and methods nothing in the project calls or references (special "
        "methods and main left out; a function only a framework calls is listed too; one that only disputed "
        "calls reach is in disputed_items, since it is not known to be unused), files that failed to "
        "index or parsed with errors, notes waiting for review, and rules: which folders may use which (the project's "
        ".codeithax/rules.json), each with the files that break it. Each list gives its first `limit` items."
    )
    async def get_project_health(*, workspace: str = "", path_prefix: str = "", limit: int = 20) -> Any:
        return await backend.call("project_health", workspace=workspace, path_prefix=path_prefix, limit=limit)

    @tool(
        description="Notes people and agents left on symbols, newest first. Filter by symbol_id, status (open, "
        "resolved), state (attached; moved: found again after a move or rename; needs_review: its symbol is gone), "
        "author, tag and path_prefix (a folder or file). Each note has its Markdown body, tags and symbol."
    )
    async def list_notes(
        *,
        workspace: str = "",
        symbol_id: str = "",
        status: str = "",
        state: str = "",
        author: str = "",
        tag: str = "",
        path_prefix: str = "",
    ) -> Any:
        return await backend.call(
            "list_notes", workspace=workspace, symbol_id=symbol_id, status=status, state=state, author=author,
            tag=tag, path_prefix=path_prefix,
        )  # fmt: skip

    @tool(
        description="Module clusters (communities of files that call, import or extend each other, per "
        "sub-project) with a file under path_prefix, largest first: id, name (the user's name when they "
        "renamed it; auto_name is the computed one), pinned, folder, files, symbols and members (file paths)."
    )
    async def list_clusters(*, workspace: str = "", path_prefix: str = "") -> Any:
        return await backend.call("clusters", workspace=workspace, path_prefix=path_prefix)

    @tool(
        description="Where execution starts (entry points of execution flows): mains (C++ main, Python "
        "`if __name__ == '__main__'`, Node `require.main === module`), CLI commands (click, typer), HTTP routes "
        "(FastAPI, Flask, Django, Express) and tests, each with its symbol, framework and detail (e.g. "
        "'GET /users/{id}') and where it is declared. kind narrows to main, cli, route or test. Page with offset."
    )
    async def list_entry_points(
        *, workspace: str = "", kind: str = "", path_prefix: str = "", limit: int = 100, offset: int = 0
    ) -> Any:
        return await backend.call(
            "entry_points", workspace=workspace, kind=kind, path_prefix=path_prefix, limit=limit, offset=offset
        )

    @tool(
        description="Execution flows over the call graph, with coverage confirmation. entry_id (an entry point "
        "from list_entry_points): one flow, every function its calls reach within depth (1 to 5) calls. "
        "symbol_id: the flows that reach the symbol, the shortest call path from each entry point among its "
        "callers (kinds narrows them: main,cli,route,test). Each step is covered when a test's coverage ran "
        "it, each call observed when a test run saw it; confirmed means every step is covered. An edge with "
        "passed hands the function on by name (a callback), to be called later. Calls below "
        "min_confidence (default medium) are not followed."
    )
    async def trace_flow(
        *,
        workspace: str = "",
        entry_id: str = "",
        symbol_id: str = "",
        depth: int = 3,
        min_confidence: str = "medium",
        limit: int = 50,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "trace_flow", workspace=workspace, entry_id=entry_id, symbol_id=symbol_id, depth=depth,
            min_confidence=min_confidence, limit=limit, kinds=kinds, include_disputed=include_disputed,
        )  # fmt: skip

    @tool(
        description="What a change affects. Give one of symbol_id, uncommitted=true (the working folder's "
        "changes since the last commit: no diff to send) or diff (a unified diff of the working tree, e.g. "
        "`git diff --relative` run in the workspace folder; its new-side lines are read against the index). "
        "Returns changed symbols, their callers and the code that reads them within depth steps (affected, each "
        "with the changed symbol it reaches as via), the entry points "
        "among them (flows) and the tests to run, best first: changed (the test itself), coverage (ran a "
        "changed symbol; stale when "
        "measured before the file last changed), static and naming (linked to a changed symbol), reachable "
        "(linked to an affected caller). unindexed lists diff paths the index does not hold. unfollowed counts "
        "unbound calls named like a changed or affected symbol: callers the answer may be missing. "
        "hidden counts callers left out: disputed (a precise indexer did not confirm them; include_disputed "
        "follows them, with min_confidence low) and low_confidence (below min_confidence)."
    )
    async def impact(
        *,
        workspace: str = "",
        symbol_id: str = "",
        diff: str = "",
        depth: int = 3,
        min_confidence: str = "medium",
        limit: int = 500,
        include_disputed: bool = False,
        uncommitted: bool = False,
    ) -> Any:
        return await backend.call(
            "impact", workspace=workspace, symbol_id=symbol_id, diff=diff, depth=depth,
            min_confidence=min_confidence, limit=limit, include_disputed=include_disputed, uncommitted=uncommitted,
        )  # fmt: skip

    @tool(
        description="One read-only SQL SELECT over the index's views, for questions the other tools do not "
        "answer (e.g. functions with the most callers). Views: "
        + "; ".join(f"{v}({cols})" for v, cols in Services.QUERY_VIEWS.items())
        + ". Recursive CTEs and common functions work; tables, PRAGMA and writes are refused. At most limit "
        "rows (1,000) and 2 seconds; truncated says more rows were left."
    )
    async def query_graph(*, workspace: str = "", sql: str, limit: int = 100) -> Any:
        return await backend.call("query_graph", workspace=workspace, sql=sql, limit=limit)

    @tool(
        description="The discovered tests linked to a symbol, each with its last result, the best confidence of "
        "its links and their types: static (calls it reaches), naming (test_foo for foo) or coverage (it ran "
        "the symbol in its last coverage run)."
    )
    async def get_tests_for(*, workspace: str = "", symbol_id: str) -> Any:
        return await backend.call("tests_for", workspace=workspace, symbol_id=symbol_id)

    @tool(
        description="The code one test is linked to: links (symbols, with link confidence and types) and "
        "coverage (the lines it ran in each symbol in its last coverage run; measured is false when it never "
        "was, and stale marks a symbol whose file changed since)."
    )
    async def get_code_for_test(*, workspace: str = "", test_id: str) -> Any:
        links = await backend.call("test_links", workspace=workspace, test_id=test_id)
        coverage = await backend.call("test_coverage", workspace=workspace, test_id=test_id)
        return {"test_id": test_id, "links": links["items"], "coverage": coverage}

    @tool(
        description="Coverage gaps: functions and methods of application code under path_prefix (a folder or "
        "file; empty for all) that no discovered test is linked to, by path and line, with how many functions "
        "there are and how many are tested. Page with offset."
    )
    async def coverage_gaps(*, workspace: str = "", path_prefix: str = "", limit: int = 100, offset: int = 0) -> Any:
        return await backend.call(
            "coverage_gaps", workspace=workspace, path_prefix=path_prefix, limit=limit, offset=offset
        )

    @tool(
        description="Read the workspace's git history into per-symbol changes: up to limit commits (default "
        "1000) not read before, newest first. Reads git only and runs no project code. Returns a job id; poll "
        "job_status, then call get_history."
    )
    async def walk_history(*, workspace: str = "", limit: int | None = None) -> Any:
        return await backend.call("start_history_walk", workspace=workspace, limit=limit, started_by="agent")

    @tool(
        description="A symbol's change history from git, newest first: each commit that added, modified, "
        "renamed, moved or deleted it, with author, time, message and lines added and removed, followed back "
        "past renames and moves (symbol_id is the ID the symbol had after each change). walked is how many "
        "commits were read; 0 means run walk_history first."
    )
    async def get_history(*, workspace: str = "", symbol_id: str, limit: int = 200) -> Any:
        return await backend.call("get_history", workspace=workspace, symbol_id=symbol_id, limit=limit)

    @tool(
        description="A symbol's code at two versions and the line diff between them: from_rev and to_rev are "
        "HEAD, HEAD~N or a commit id; leave to_rev out for the working folder (uncommitted edits). The symbol "
        "is found by its ID, then by the IDs its history says it had (renames, moves); a version where it is "
        "not found has symbol_id null. old_ids adds IDs to look for too, such as uncommitted_changes' "
        "old_symbol_id for a rename or move not yet committed. Reads git and the files only."
    )
    async def diff_symbol(
        *,
        workspace: str = "",
        symbol_id: str,
        from_rev: str = "HEAD",
        to_rev: str | None = None,
        old_ids: list[str] | None = None,
    ) -> Any:
        return await backend.call(
            "diff_symbol",
            workspace=workspace,
            symbol_id=symbol_id,
            from_rev=from_rev,
            to_rev=to_rev,
            old_ids=old_ids or None,
        )

    @tool(
        description="What the working folder changed against HEAD, per symbol: added, modified, renamed, moved "
        "or deleted functions, methods and classes, with lines added and removed, under path_prefix; "
        "elsewhere lists changed files where none of those changed (a constant, an import, module code), "
        "unread those that could not be parsed. Reads git "
        "and the files only."
    )
    async def uncommitted_changes(*, workspace: str = "", path_prefix: str = "", limit: int = 1000) -> Any:
        return await backend.call("uncommitted_changes", workspace=workspace, path_prefix=path_prefix, limit=limit)

    @tool(
        description="Hotspots: symbols that change often and are large. Over the newest `commits` walked "
        "commits, each symbol under path_prefix scores its number of changes (renames and moves included) times "
        "its lines now, highest first. Needs a history walk (walk_history) first; walked 0 means none ran."
    )
    async def hotspots(*, workspace: str = "", commits: int = 500, path_prefix: str = "", limit: int = 50) -> Any:
        return await backend.call(
            "hotspots", workspace=workspace, commits=commits, path_prefix=path_prefix, limit=limit
        )

    @tool(
        description="Graph changes: the edges (calls, imports, inherits, reads, writes, references) added and "
        "removed between two versions, from_rev and to_rev each HEAD, HEAD~N or a commit id, or to_rev "
        "'working' for the working folder; only files under path_prefix that differ are read. A target is an "
        "ID when the file defines it or one indexed symbol has that name, else just the name used. A renamed "
        "symbol keeps its edges. Uses of names outside the project (libraries, builtins) are counted in `outside` "
        "and listed only with include_outside. Reads git and the files only."
    )
    async def graph_changes(
        *,
        workspace: str = "",
        from_rev: str = "HEAD~1",
        to_rev: str = "HEAD",
        path_prefix: str = "",
        limit: int = 1000,
        include_outside: bool = False,
    ) -> Any:
        return await backend.call(
            "graph_changes",
            workspace=workspace,
            from_rev=from_rev,
            to_rev=to_rev,
            path_prefix=path_prefix,
            limit=limit,
            include_outside=include_outside,
        )

    @tool(
        description="Run tests: by id (test_ids), the tests linked to a symbol (symbol_id), or every test "
        "(neither); with_coverage also measures per-test coverage. Runs project code, so it follows the "
        "workspace's agent policy: by default the user must allow each run in Code-Ithax. Then the answer is "
        "state 'pending' with an approval_id: tell the user, and once they allow it call run_tests again "
        "with the same arguments and that approval_id. 'started' gives a job_id: poll job_status, then read "
        f"results with {offered('list_tests', 'get_tests_for')[0]}."
    )
    async def run_tests(
        *,
        workspace: str = "",
        test_ids: list[str] | None = None,
        symbol_id: str | None = None,
        with_coverage: bool = False,
        approval_id: str | None = None,
    ) -> Any:
        return await backend.call(
            "agent_run_tests",
            workspace=workspace,
            test_ids=test_ids,
            symbol_id=symbol_id,
            with_coverage=with_coverage,
            approval_id=approval_id,
        )

    @tool(
        description="Add a note (Markdown body, optional tags) on a symbol, or on one of its inner blocks "
        "(symbol ID then a block path such as /if[2]/for[1]). Notes are the user's data, so this "
        "follows the workspace's agent policy: by default the user must allow each note in Code-Ithax. Then "
        "the answer is state 'pending' with an approval_id: tell the user, and once they allow it call "
        "add_note again with the same arguments and that approval_id. 'added' gives the note."
    )
    async def add_note(
        *, workspace: str = "", symbol_id: str, body: str, tags: list[str] | None = None, approval_id: str | None = None
    ) -> Any:
        return await backend.call(
            "agent_add_note", workspace=workspace, symbol_id=symbol_id, body=body, tags=tags, approval_id=approval_id
        )

    @tool(
        description="What a README for a folder (path relative to the root) or the project (path '') is "
        "written from, read from the index: its files with their top-level symbols and signatures, the "
        "symbols other code uses most with docstrings and test status, links inside it and to other "
        "folders, test and line stats, and the README it would replace (doc, doc_path). Write the summary "
        "from these facts, then store it with save_summary."
    )
    async def get_summary_context(*, workspace: str = "", path: str = "") -> Any:
        return await backend.call("summary_context", workspace=workspace, path=path)

    @tool(
        description="Save a Markdown summary of a folder (path relative to the root) or the project "
        "(path '') as a draft for the user to review; nothing is written to the repository until the "
        "user accepts it in Code-Ithax, which writes the folder's README.md. Drafts are the user's data, "
        "so this follows the workspace's agent policy: by default the user must allow each save. Then the "
        "answer is state 'pending' with an approval_id: tell the user, and once they allow it call "
        "save_summary again with the same arguments and that approval_id. 'saved' gives the draft's id."
    )
    async def save_summary(
        *, workspace: str = "", path: str = "", markdown: str, approval_id: str | None = None
    ) -> Any:
        return await backend.call(
            "agent_save_summary", workspace=workspace, path=path, markdown=markdown, approval_id=approval_id
        )

    @tool(
        description="Run one Python, JavaScript, TypeScript or C++ function or method with JSON inputs (args, "
        "kwargs, and init_args, init_kwargs to build a method's instance; only Python takes kwargs), or a "
        "saved case's (case_id), in the project's own Python, in Node, or built as a C++ stub, under a time and memory "
        "limit (timeout_s, default 10; max_rss_mb, default 512). It "
        "runs any project code, so it is off unless the user turns it on for the folder; when off the "
        "answer is policy_denied. By default once on, the user must allow each call in Code-Ithax: the "
        "answer is state 'pending' with an approval_id; tell the user, and once they allow it call "
        "run_block again with the same arguments and that approval_id. 'started' gives a job_id: poll "
        "job_status for the value returned, stdout, stderr and any traceback."
    )
    async def run_block(
        *,
        workspace: str = "",
        symbol_id: str,
        inputs: dict[str, Any] | None = None,
        case_id: str | None = None,
        timeout_s: float | None = None,
        max_rss_mb: int | None = None,
        approval_id: str | None = None,
    ) -> Any:
        return await backend.call(
            "agent_run_block",
            workspace=workspace,
            symbol_id=symbol_id,
            inputs=inputs,
            case_id=case_id,
            timeout_s=timeout_s,
            max_rss_mb=max_rss_mb,
            approval_id=approval_id,
        )

    @tool(
        description="Trace an error: give a Python traceback, a pytest failure report, a Node/V8 stack, a C or "
        "C++ sanitizer report or a gdb or lldb backtrace as text. Each frame is mapped to the innermost "
        "symbol holding its line (state 'mapped'), or marked 'library' (installed packages, the standard "
        "library, C and C++ system files) or 'unmapped' (a project file the index does not hold); "
        "edge_from_caller says whether the index has a call edge from the frame before. Secrets are redacted "
        "before the error is stored. The same exception through the same project frames is counted as a "
        "repeat ('repeated', 'count'). 'suspects' gives the first 5 suspects (see error_suspects)."
    )
    async def trace_error(*, workspace: str = "", trace: str) -> Any:
        return await backend.call("trace_error", workspace=workspace, trace=trace, source="mcp")

    @tool(
        description="The suspects of a traced error (its id from trace_error): the symbols likeliest to have "
        "caused it, highest score first. Each has reasons: 'coverage' (Ochiai score of the failing and "
        "passing tests that ran it), 'distance' (how near the raising frame), 'changed' (changed since its "
        "tests last ran or passed), 'writes' (writes a variable read at the raising line), 'untested'. "
        "Suggestions to check, not certain answers."
    )
    async def error_suspects(*, workspace: str = "", error_id: str, limit: int = 20) -> Any:
        return await backend.call("error_suspects", workspace=workspace, error_id=error_id, limit=limit)

    @tool(
        description="What an explanation of a traced error is written from: the error, its path, and the top "
        "five suspects with their reasons, code and latest change. 'how_to_answer' says what to give "
        "save_explanation."
    )
    async def get_error_context(*, workspace: str = "", error_id: str) -> Any:
        return await backend.call("error_context", workspace=workspace, error_id=error_id)

    @tool(
        description="Save your explanation of a traced error, for the user to see beside it in Code-Ithax and "
        "check: 1 to 8 hypotheses about its cause, likeliest first, each with title, why, symbol_id (a "
        "suspect from get_error_context, or null), check and optionally case. They are kept as suggestions. "
        "By default the user must allow each save: on state 'pending', tell the user, and once they allow it "
        "call again with the same arguments and the approval_id."
    )
    async def save_explanation(
        *, workspace: str = "", error_id: str, hypotheses: list[dict[str, Any]], approval_id: str | None = None
    ) -> Any:
        return await backend.call(
            "agent_save_explanation",
            workspace=workspace,
            error_id=error_id,
            hypotheses=hypotheses,
            approval_id=approval_id,
        )

    @tool(
        description="The path of a traced error (its id from trace_error) on the code graph: 'path' lists its "
        "symbols from where the trace enters the project to the one that raised it. Path edges have "
        "on_path true; indexed false marks a call only the trace shows. 'gaps' lists the positions in path whose "
        "step follows left-out frames (library, unmapped, or no longer indexed): no edge joins it to the step "
        "before, and one symbol may appear twice in a row. Beside each path symbol come up to "
        "'around' (0 to 20) nodes of each role: caller (calls it, off the path), data (variables it reads or "
        "writes) and test (tests or covers it)."
    )
    async def error_graph(
        *,
        workspace: str = "",
        error_id: str,
        around: int = 5,
        min_confidence: str = "low",
        include_disputed: bool = False,
    ) -> Any:
        return await backend.call(
            "error_graph", workspace=workspace, error_id=error_id, around=around,
            min_confidence=min_confidence, include_disputed=include_disputed,
        )  # fmt: skip

    @tool(
        description="Lines no test reaches: for each application file under path_prefix (a folder or file; "
        "empty for all) that a coverage run measured and that has not changed since, the statement lines no "
        "test ran, grouped under the function or method around them, with counts of statement and reached "
        "lines. Files never measured are not listed: measure coverage first. Page with offset."
    )
    async def untested_lines(*, workspace: str = "", path_prefix: str = "", limit: int = 100, offset: int = 0) -> Any:
        return await backend.call(
            "untested_lines", workspace=workspace, path_prefix=path_prefix, limit=limit, offset=offset
        )

    @tool(description="State and progress of a background job.")
    async def job_status(*, workspace: str = "", job_id: str) -> Any:
        return await backend.call("job_status", workspace=workspace, job_id=job_id)

    _resources(mcp, backend)
    _prompts(mcp, backend, offered)
    return mcp


def _resources(mcp: MCPServer, backend: Backend) -> None:
    """Resources (ADR-69): read-only JSON an agent client can attach without a tool call. The
    workspace is its id from list_workspaces; a folder path does not fit in a URI segment."""

    async def call(method: str, **params: Any) -> Any:
        try:
            return await backend.call(method, **params)
        except ToolError as e:  # e.g. "not_found: ...": kept as the read's error, not "Error reading resource"
            raise ResourceError(str(e)) from e

    @mcp.resource(
        "codeithax://schema",
        name="schema",
        description="Symbol ID format and the names of symbol kinds, edge kinds, confidences and resolvers.",
        mime_type="application/json",
    )
    def schema() -> str:
        return json.dumps(Services.graph_schema())

    @mcp.resource(
        "codeithax://workspace/{workspace}/summary",
        name="workspace summary",
        description="A workspace's root, trust, index counts and its code by language (files, lines, symbols).",
        mime_type="application/json",
    )
    async def summary(workspace: str) -> str:
        info = await call("workspace", workspace=workspace)
        stats = await call("project_stats", workspace=workspace, group_by="language")
        return json.dumps({"workspace": info, "stats": stats})

    @mcp.resource(
        "codeithax://workspace/{workspace}/modules",
        name="modules",
        description="The workspace's folders and the dependencies between them (as module_graph at folder level).",
        mime_type="application/json",
    )
    async def modules(workspace: str) -> str:
        return json.dumps(await call("module_graph", workspace=workspace, path_prefix="", level="folder"))

    @mcp.resource(
        "codeithax://workspace/{workspace}/index-status",
        name="index status",
        description="How many files are fresh, stale, failed or skipped, and the failed ones with their errors.",
        mime_type="application/json",
    )
    async def index_status(workspace: str) -> str:
        failed = await call("file_status", workspace=workspace, status="failed", limit=100)
        return json.dumps({"counts": failed["counts"], "failed": failed["items"]})


def _context(title: str, data: Any) -> str:
    return f"{title}:\n```json\n{json.dumps(data, indent=1)}\n```"


def _prompts(mcp: MCPServer, backend: Backend, offered: Callable[..., list[str]]) -> None:
    """Prompts (ADR-69): a user message with the index's facts already fetched, and which of the
    ``offered`` tools to call for more. ``workspace`` is an id or an absolute folder path, as for tools."""

    async def call(method: str, **params: Any) -> Any:
        try:
            return await backend.call(method, **params)
        except ToolError as e:  # kept as the prompt's error, not "Error rendering prompt"
            raise MCPError(INVALID_PARAMS, str(e)) from e

    async def symbol(workspace: str, symbol_id: str) -> dict[str, Any]:
        """get_symbol with the symbol's own lines of source (``source``), as file_source gives them."""
        sym = await call("get_symbol", workspace=workspace, symbol_id=symbol_id)
        src = await call(
            "file_source", workspace=workspace, path=sym["path"], start=sym["start_line"], end=sym["end_line"]
        )
        return {**sym, "source": src}

    @mcp.prompt(description="Explain what a symbol does, how it is used and what it depends on.")
    async def explain_symbol(workspace: str, symbol_id: str) -> str:
        sym = await symbol(workspace, symbol_id)
        return "\n\n".join([
            f"Explain `{symbol_id}`: what it does, its inputs and outputs, side effects, and how the rest "
            "of the code uses it. Ground each claim in the source and the call edges below; say when an "
            "edge has low confidence. For more, call "
            f"{', '.join(offered('get_callers', 'get_callees', 'find_references', 'get_tests_for'))} "
            f"with workspace `{workspace}`.",
            _context("The symbol, from the Code-Ithax index", sym),
        ])  # fmt: skip

    @mcp.prompt(description="Review the working folder's uncommitted changes, symbol by symbol, with their impact.")
    async def review_change(workspace: str, path_prefix: str = "") -> str:
        changes = await call("uncommitted_changes", workspace=workspace, path_prefix=path_prefix)
        # One call for the whole change; a folder's part of it is weighed symbol by symbol.
        weigh = "For each changed symbol, call impact (with its symbol_id)" if path_prefix else (
            "Call impact (with uncommitted=true)"
        )  # fmt: skip
        return "\n\n".join([
            "Review these uncommitted changes as a careful reviewer: correctness bugs first, then missing "
            f"tests and risky callers. {weigh} to see what depends on it and which tests to run"
            f"{', and diff_symbol for a symbol before and after' * bool(offered('diff_symbol'))}. "
            f"Use workspace `{workspace}`. Report findings with file and line.",
            _context("Changed symbols, from the Code-Ithax index", changes),
        ])  # fmt: skip

    @mcp.prompt(description="Write tests for a symbol, in the project's own test framework and style.")
    async def write_tests_for(workspace: str, symbol_id: str) -> str:
        sym = await symbol(workspace, symbol_id)
        tests = await call("tests_for", workspace=workspace, symbol_id=symbol_id)
        return "\n\n".join([
            f"Write tests for `{symbol_id}`. Follow the framework, folder and style of the project's "
            f"existing tests{' (get_code_for_test shows one)' * bool(offered('get_code_for_test'))}. "
            "Cover its normal results, edge cases and errors, and the behaviour its callers rely on. Do not "
            "repeat what the tests below already cover"
            f"{'; untested_lines shows lines no test reaches' * bool(offered('untested_lines'))}. "
            f"Use workspace `{workspace}`.",
            _context("The symbol, from the Code-Ithax index", sym),
            _context("Tests linked to it now", tests),
        ])  # fmt: skip
