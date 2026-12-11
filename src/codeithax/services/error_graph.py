"""The path of a traced error drawn on the graph (TRACE-04, ADR-53).

The path is the error's mapped frames, outermost first, with repeats of one symbol in a row merged: the
first is where the trace enters the project, the last raised the error. Consecutive path symbols are
joined by the index's ``calls`` edge between them when it has one, and otherwise by an edge seen only in
the trace (``indexed`` false, ``resolver`` "trace"). Around each path symbol come up to ``around`` of each
of: its callers that are not on the path, the data it reads or writes, and the tests that test or cover
it. Each node carries its ``role`` (path, caller, data or test) and, on the path, its ``step``.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services.workspaces import Workspace

MAX_AROUND = 20
RANK = {"high": 2, "medium": 1, "low": 0}
# role -> (direction from the path symbol, edge kinds); a symbol in two roles keeps the first (a test
# that calls a path symbol is a test)
AROUND: dict[str, tuple[str, tuple[EdgeKind, ...]]] = {
    "test": ("in", (EdgeKind.TESTS, EdgeKind.COVERS)),
    "caller": ("in", (EdgeKind.CALLS,)),
    "data": ("out", (EdgeKind.READS, EdgeKind.WRITES)),
}


def _path(frames: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """(symbol, frame line) of the mapped frames, outermost first; a symbol's frames in a row merge into
    the innermost of them."""
    out: list[tuple[str, int]] = []
    for f in frames:
        if not f["symbol_id"]:
            continue
        if out and out[-1][0] == f["symbol_id"]:
            out[-1] = (f["symbol_id"], f["line"])
        else:
            out.append((f["symbol_id"], f["line"]))
    return out


def graph(
    ws: Workspace, error_id: str, around: int = 5, floor: Confidence = Confidence.LOW, include_disputed: bool = False
) -> dict[str, Any]:
    """The error's path and what surrounds it, as nodes and edges."""
    if not 0 <= around <= MAX_AROUND:
        raise CodeIthaxError("bad_request", f"around is 0 to {MAX_AROUND}")
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    path = _path(err["frames"])
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    for step, (sid, line) in enumerate(path):
        if sid in nodes:
            continue  # recursion: a symbol keeps the step it first appears at
        sym = ws.store.get_symbol(sid)
        if sym is None:  # dropped by a later index pass
            continue
        nodes[sid] = {
            "id": sid, "name": sym.name, "kind": sym.kind, "path": sym.path, "parent": sym.parent_id,
            "role": "path", "step": step, "line": line,
        }  # fmt: skip
    for (a, line), (b, _) in pairwise(path):
        if a not in nodes or b not in nodes:
            continue
        found = [e for _, e in ws.store.edges_of([a], "out", [EdgeKind.CALLS], Confidence.LOW, True) if e.other_id == b]
        if found:
            e = found[0]
            edges[(a, b, e.kind)] = {
                "src": a, "dst": b, "kind": e.kind, "confidence": e.confidence, "resolver": e.resolver,
                "line": e.line, "disputed": e.disputed, "on_path": True, "indexed": True,
            }  # fmt: skip
        else:
            edges[(a, b, "calls")] = {
                "src": a, "dst": b, "kind": "calls", "confidence": None, "resolver": "trace",
                "line": line, "disputed": False, "on_path": True, "indexed": False,
            }  # fmt: skip
    on_path = [sid for sid, _ in path if sid in nodes]
    truncated = False
    if around:
        for role, (direction, kinds) in AROUND.items():
            found_by: dict[str, list[Any]] = {}
            for sid, e in ws.store.edges_of(sorted(set(on_path)), direction, kinds, floor, include_disputed):
                if e.other_id in on_path:
                    continue  # a path edge or a link between two path symbols drawn from its own side
                found_by.setdefault(sid, []).append(e)
            for sid in dict.fromkeys(on_path):
                near = sorted(found_by.get(sid, []), key=lambda e: (-RANK.get(e.confidence, 0), e.other_id))
                kept = list(dict.fromkeys(e.other_id for e in near))[:around]
                truncated = truncated or len(set(e.other_id for e in near)) > around
                for e in near:
                    if e.other_id not in kept:
                        continue
                    nodes.setdefault(
                        e.other_id,
                        {"id": e.other_id, "name": e.other_name, "kind": e.other_kind, "path": e.other_path,
                         "parent": e.other_parent, "role": role, "step": None, "line": None},
                    )  # fmt: skip
                    src, dst = (sid, e.other_id) if direction == "out" else (e.other_id, sid)
                    edges.setdefault(
                        (src, dst, e.kind),
                        {"src": src, "dst": dst, "kind": e.kind, "confidence": e.confidence,
                         "resolver": e.resolver, "line": e.line, "disputed": e.disputed, "on_path": False,
                         "indexed": True},
                    )  # fmt: skip
    return {
        "error_id": error_id,
        "path": on_path,
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "truncated": truncated,
    }
