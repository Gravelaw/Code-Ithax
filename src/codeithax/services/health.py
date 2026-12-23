"""Health counts (STATS-07, ADR-44): import cycles between files, functions nothing uses, files that failed
to index or parsed with errors, notes waiting for review, and what breaks the folder rules (STATS-10)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.lang.notebook import source_text
from codeithax.services import notes, rules
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow

# Names a framework or the language calls without a call the index can see: special methods, `main`,
# JS/TS class constructors (run by `new`), a VS Code extension's `activate`/`deactivate`, and Jupyter's
# server-extension hooks. Hooks by prefix: pytest calls a plugin's or conftest's `pytest_*` functions.
# Decorated Python definitions are left out too (``health``).
_ENTRY = frozenset(
    {
        "main",
        "constructor",
        "activate",
        "deactivate",
        "_jupyter_server_extension_points",
        "_load_jupyter_server_extension",
        "_jupyter_labextension_paths",
    }
)
_HOOK_PREFIXES = ("pytest_",)
_DECLARATIONS = (".d.ts", ".d.mts", ".d.cts")  # TypeScript declaration files describe code found elsewhere
# asv (airspeed velocity) runs the benchmarks in a "benchmarks" folder by name: time_*, mem_*, peakmem_*,
# track_*, timeraw_*, and the setup and teardown hooks around them. Nothing in the project calls them.
_ASV_PREFIXES = ("time_", "timeraw_", "mem_", "peakmem_", "track_")
_ASV_HOOKS = frozenset({"setup", "teardown", "setup_cache"})


def _asv_benchmark(lang: str, path: str, name: str) -> bool:
    """A Python benchmark that asv finds by its name, in a "benchmarks" folder (asv's default)."""
    return (
        lang == "py" and "benchmarks" in path.split("/")[:-1] and (name.startswith(_ASV_PREFIXES) or name in _ASV_HOOKS)
    )


def _under(path: str, prefix: str) -> bool:
    return not prefix or path == prefix or path.startswith(prefix + "/")


def cycles(links: list[tuple[str, str]]) -> list[list[str]]:
    """The strongly connected groups of two or more files in the import graph ``links`` (source, target),
    each sorted by path, largest first (Tarjan's algorithm, iterative so a deep chain cannot overflow)."""
    graph: dict[str, list[str]] = {}
    for a, b in links:
        graph.setdefault(a, []).append(b)
        graph.setdefault(b, [])
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    found: list[list[str]] = []
    for start in sorted(graph):
        if start in index:
            continue
        work = [(start, iter(sorted(graph[start])))]
        index[start] = low[start] = len(index)
        stack.append(start)
        on_stack.add(start)
        while work:
            node, rest = work[-1]
            nxt = next(rest, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = len(index)
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(sorted(graph[nxt]))))
                elif nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index[node]:
                group: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    group.append(member)
                    if member == node:
                        break
                if len(group) > 1:
                    found.append(sorted(group))
    return sorted(found, key=lambda g: (-len(g), g))


def import_links(ws: Workspace, prefix: str = "") -> list[tuple[str, str]]:
    """The imports files make when they load, as (importer, imported) under ``prefix`` (ADR-44)."""
    return [
        (a, b)
        for a, b, _kind, _n, _disputed in ws.store.file_links((EdgeKind.IMPORTS,), Confidence.MEDIUM, from_modules=True)
        if _under(a, prefix) and _under(b, prefix)
    ]


def unused(ws: Workspace, prefix: str = "") -> tuple[list[SymbolRow], list[SymbolRow]]:
    """The functions and methods under ``prefix`` that nothing in the project seems to use (ADR-44), and
    those that only disputed calls reach."""
    lines: dict[str, list[str]] = {}

    def decorated(path: str, line: int) -> bool:
        """A Python definition starts at its first decorator, which a framework may call it through."""
        if path not in lines:
            try:
                data = source_text(path, (ws.root / path).read_bytes())
                lines[path] = data.decode("utf-8", errors="replace").splitlines()
            except OSError:
                lines[path] = []
        text = lines[path]
        return 0 < line <= len(text) and text[line - 1].lstrip().startswith("@")

    found = [
        s
        for s in ws.store.unused_functions(prefix)
        if s.name not in _ENTRY
        and not s.name.startswith(_HOOK_PREFIXES)
        and not s.path.endswith(_DECLARATIONS)
        and not (s.name.startswith("__") and s.name.endswith("__"))
        and not (s.lang == "py" and decorated(s.path, s.start_line))
        and not _asv_benchmark(s.lang, s.path, s.name)
    ]
    # One that only disputed calls reach (IDX-07) is not known to be unused, so it is kept apart.
    doubted = ws.store.disputed_calls([s.id for s in found], "in")
    return [s for s in found if s.id not in doubted], [s for s in found if s.id in doubted]


def health(ws: Workspace, path_prefix: str, limit: int) -> dict[str, Any]:
    """Health counts for the files under ``path_prefix`` (a folder or file; empty for all), each with its
    first ``limit`` items. Read inside the store's snapshot."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 1000")
    prefix = path_prefix.strip("/")
    store = ws.store
    groups = cycles(import_links(ws, prefix))
    possibly, only_doubted = unused(ws, prefix)
    unreadable = store.unreadable_files(prefix)
    return {
        "path_prefix": prefix,
        "cycles": {
            "count": len(groups),
            "files": sum(len(g) for g in groups),
            "items": [{"files": g} for g in groups[:limit]],
        },
        "unused": {
            "count": len(possibly),
            "items": [asdict(s) for s in possibly[:limit]],
            "disputed": len(only_doubted),
            "disputed_items": [asdict(s) for s in only_doubted[:limit]],
        },
        "unreadable": {
            "count": len(unreadable),
            "failed": sum(1 for _p, state, _n in unreadable if state == "failed"),
            "items": [{"path": p, "state": state, "parse_errors": n} for p, state, n in unreadable[:limit]],
        },
        "notes_needing_review": sum(
            1 for n in store.notes(state="needs_review") if notes.under(n["anchor_symbol"] or "", prefix)
        ),
        "rules": rules.check(ws, prefix, limit),
    }
