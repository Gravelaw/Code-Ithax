"""Execution flows (ADPT-02, ADR-51): paths over the call graph from where execution starts (a main, a CLI
command, an HTTP route, a test), each step marked confirmed when a test's coverage ran it.

Flows are walked on request from the stored entry points and call edges, so they are never out of step
with the index. A step is ``covered`` when a test's fresh coverage ran its symbol (a ``covers`` edge, ADR-34);
a call is ``observed`` when a test run saw it happen (runtime evidence, ADR-35).
"""

from __future__ import annotations

from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.store.repo import EdgeRow, Store, SymbolRow

ENTRY_KINDS = ("main", "cli", "route", "test")
MAX_DEPTH = 5  # the spec caps graph depth at 5
MAX_NODES = 2000  # NFR-04, as the focus graph
# A function handed on by name (`call(services.list_tests)`) runs when what it was handed to calls it, so a
# read of a function is followed as a call is (ADR-87). Reads of data are not.
_FOLLOWED = (EdgeKind.CALLS, EdgeKind.READS)
_RUNS = frozenset({"function", "method"})


def _next(
    store: Store, ids: list[str], direction: str, floor: Confidence, disputed: bool, kinds: dict[str, str]
) -> list[tuple[str, EdgeRow]]:
    """The edges a flow follows from ``ids``: calls, and reads of a function (``kinds`` has the kind of each
    of ``ids``). A symbol both called and handed on is one call."""
    out: dict[tuple[str, str], EdgeRow] = {}
    for mine, e in store.edges_of(ids, direction, _FOLLOWED, floor, disputed):
        if e.kind != "calls" and (e.other_kind if direction == "out" else kinds[mine]) not in _RUNS:
            continue
        if (mine, e.other_id) not in out or e.kind == "calls":
            out.pop((mine, e.other_id), None)  # a call takes its own place in the order of lines
            out[(mine, e.other_id)] = e
    return [(mine, e) for (mine, _), e in out.items()]


def _kinds(value: str) -> list[str]:
    names = [k.strip() for k in value.split(",") if k.strip()]
    bad = [k for k in names if k not in ENTRY_KINDS]
    if bad:
        raise CodeIthaxError("bad_request", f"unknown entry kind {bad[0]!r}; use {', '.join(ENTRY_KINDS)}")
    return names


def entries(store: Store, kind: str = "", prefix: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """The entry points of one kind (or all) whose symbol is under ``prefix``, paged."""
    _kinds(kind)
    if "," in kind:
        raise CodeIthaxError("bad_request", "kind takes one entry kind")
    limit, offset = max(1, min(limit, 1000)), max(0, offset)
    with store.snapshot():
        rows, counts = store.entry_points(kind, prefix.strip("/"), limit, offset)
    return {"entries": rows, "total": sum(counts.values()), "by_kind": counts, "limit": limit, "offset": offset}


def _node(sym: SymbolRow | EdgeRow, depth: int) -> dict[str, Any]:
    if isinstance(sym, SymbolRow):
        return {"id": sym.id, "name": sym.name, "path": sym.path, "kind": sym.kind, "depth": depth}
    return {"id": sym.other_id, "name": sym.other_name, "path": sym.other_path, "kind": sym.other_kind, "depth": depth}


def _edge(src: str, dst: str, e: EdgeRow) -> dict[str, Any]:
    return {
        "src": src,
        "dst": dst,
        "confidence": e.confidence,
        "resolver": e.resolver,
        "line": e.line,
        "disputed": e.disputed,
        "passed": e.kind != "calls",
    }


def _confirm(store: Store, flows: list[dict[str, Any]]) -> None:
    """Mark each step covered and each call observed, count the covered steps of every flow, and tell a property's read
    from a function handed on."""
    ids = {n["id"] for f in flows for n in f["steps"]}
    covered = store.covered(ids)
    observed = store.observed_calls({e["src"] for f in flows for e in f["edges"]})
    getters = store.getters({e["dst"] for f in flows for e in f["edges"] if e["passed"]})
    for f in flows:
        for n in f["steps"]:
            n["covered"] = n["id"] in covered
        for e in f["edges"]:
            e["observed"] = (e["src"], e["dst"]) in observed
            e["passed"] = e["passed"] and e["dst"] not in getters  # a property runs where it is read
        f["confirmed_steps"] = sum(n["covered"] for n in f["steps"])
        f["confirmed"] = f["confirmed_steps"] == len(f["steps"])


def trace(
    store: Store,
    entry_id: str = "",
    symbol_id: str = "",
    depth: int = 3,
    min_confidence: Confidence = Confidence.MEDIUM,
    limit: int = 50,
    kinds: str = "",
    include_disputed: bool = False,
) -> dict[str, Any]:
    """Flows through the call graph, with coverage confirmation.

    With ``entry_id`` (an entry point): one flow, every symbol its calls reach within ``depth`` calls, each
    step with the call depth it was first reached at, and the calls between them (at most 2,000 steps).
    With ``symbol_id``: the flows that reach the symbol, one per entry point (of ``kinds``, comma-separated;
    all when empty) among its callers within ``depth`` calls, each the shortest call path from the entry
    point to the symbol; at most ``limit`` flows, mains first, then CLI commands, routes and tests, shorter
    paths first. ``truncated`` says a cap cut the walk or the list short. An edge with ``passed`` is no call:
    the function was handed on by name, to be called later (ADR-87)."""
    if bool(entry_id) == bool(symbol_id):
        raise CodeIthaxError("bad_request", "give entry_id or symbol_id, not both")
    if not 1 <= depth <= MAX_DEPTH:
        raise CodeIthaxError("bad_request", f"depth must be 1 to {MAX_DEPTH}")
    wanted, limit = _kinds(kinds), max(1, min(limit, 500))
    with store.snapshot():
        root = store.get_symbol(entry_id or symbol_id)
        if root is None:
            raise CodeIthaxError("not_found", f"no symbol {entry_id or symbol_id}")
        if entry_id:
            flows, truncated = _forward(store, root, depth, min_confidence, include_disputed)
        else:
            flows, truncated = _backward(store, root, depth, min_confidence, include_disputed, wanted, limit)
        _confirm(store, flows)
    return {"root": root.id, "depth": depth, "flows": flows, "truncated": truncated}


def _forward(
    store: Store, root: SymbolRow, depth: int, floor: Confidence, disputed: bool
) -> tuple[list[dict[str, Any]], bool]:
    found = store.entries_of([root.id]).get(root.id)
    if not found:
        raise CodeIthaxError("bad_request", f"{root.id} is not an entry point; trace it with symbol_id")
    nodes = {root.id: _node(root, 0)}
    edges: list[dict[str, Any]] = []
    frontier, truncated = [root.id], False
    for level in range(1, depth + 1):
        reached: list[str] = []
        for sid, e in _next(store, frontier, "out", floor, disputed, {}):
            if e.other_id not in nodes:
                if len(nodes) >= MAX_NODES:
                    truncated = True
                    continue
                nodes[e.other_id] = _node(e, level)
                reached.append(e.other_id)
            edges.append(_edge(sid, e.other_id, e))
        frontier = reached
    return [{"entry": found[0], "steps": list(nodes.values()), "edges": edges}], truncated


def _backward(
    store: Store, root: SymbolRow, depth: int, floor: Confidence, disputed: bool, wanted: list[str], limit: int
) -> tuple[list[dict[str, Any]], bool]:
    # Callers breadth first; toward[caller] is the call it makes one step nearer the symbol, on a shortest path.
    toward: dict[str, tuple[str, EdgeRow]] = {}
    seen: dict[str, dict[str, Any]] = {root.id: _node(root, 0)}
    frontier, truncated = [root.id], False
    for level in range(1, depth + 1):
        reached: list[str] = []
        for callee, e in _next(store, frontier, "in", floor, disputed, {s: seen[s]["kind"] for s in frontier}):
            if e.other_id in seen:
                continue
            if len(seen) >= MAX_NODES:
                truncated = True
                continue
            seen[e.other_id] = _node(e, level)
            toward[e.other_id] = (callee, e)
            reached.append(e.other_id)
        frontier = reached
    flows: list[dict[str, Any]] = []
    order = {k: i for i, k in enumerate(ENTRY_KINDS)}
    for sid, found in store.entries_of(seen).items():
        for entry in found:
            if wanted and entry["kind"] not in wanted:
                continue
            steps, edges, at = [], [], sid
            while at != root.id:
                callee, e = toward[at]
                steps.append(seen[at])
                edges.append(_edge(at, callee, e))
                at = callee
            steps.append(seen[root.id])
            # depth counts calls from the entry point here, so the entry point is step 0
            steps = [{**s, "depth": i} for i, s in enumerate(steps)]
            flows.append({"entry": entry, "steps": steps, "edges": edges})
    flows.sort(key=lambda f: (order[f["entry"]["kind"]], len(f["steps"]), f["entry"]["id"]))
    return flows[:limit], truncated or len(flows) > limit
