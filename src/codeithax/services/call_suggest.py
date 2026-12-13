"""Suggested targets for a symbol's low-confidence calls, from the LLM the user set up (TRACE-09, ADR-78).

On the user's request only, the model gets one symbol's code (capped as an explanation's suspect code
is) and its calls that the index bound only by a bare name or could not bind, each with
the indexed functions, methods and classes of that name to choose from. It may pick one of them or none.
Its picks are stored apart from the graph as suggestions: they never add an edge or change one's
confidence, and a target it did not get as a candidate is never kept. Every text sent is redacted first:
the code, each call's arguments, each candidate's signature and docstring.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.services import explain
from codeithax.services.workspaces import Workspace

MAX_CALLS = 30  # calls one request asks about, in source order
MAX_CANDIDATES = 8  # targets shown for one call, those in the caller's folder first
MAX_ARGS = 200
MAX_DOC = 200
MAX_WHY = 1000

SYSTEM = (
    "You help a developer read a call graph. A static index could not tell for sure which function each "
    "numbered call below reaches: it found the name defined somewhere, or nowhere it could bind. You get the "
    "calling symbol's code and, for each call, the indexed functions, methods and classes of that name. "
    "Answer with JSON only: an object with a list 'suggestions', one item per call you can decide, each with "
    "'call' (its number), 'target' (the id of one of that call's candidates, or null when none fits or you "
    "cannot tell) and 'why' (one or two sentences: what in the code points to it). Never give an id that is "
    "not among that call's candidates."
)


def _near(caller_path: str, path: str) -> int:
    """How many leading folders two paths share: candidates near the caller come first."""
    a, b = caller_path.split("/")[:-1], path.split("/")[:-1]
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def context(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    """What the model is asked: the symbol and its code, and its weak calls that have any candidate. A call
    bound by a bare name has one (the name tier binds only a name defined once): the model may agree with
    it or pick none. ``bad_request`` when no call is left to ask about, so nothing is sent."""
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    calls: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, int | None]] = set()
    for ref in ws.store.weak_calls(symbol_id):
        key = (ref["name"], ref["qualifier"], ref["line"])
        if key in seen:
            continue
        seen.add(key)
        found = sorted(
            ws.store.callables_named(ref["name"], sym.lang),
            key=lambda s: (-_near(sym.path, s.path), s.path, s.start_line),
        )
        if not found:
            continue  # nothing to choose from
        calls.append(
            {"call": len(calls) + 1, "name": ref["name"], "qualifier": ref["qualifier"], "line": ref["line"],
             "args": redact(ref["args"] or "")[:MAX_ARGS] or None, "bound_to": ref["target"],
             "candidates": [
                 {"id": s.id, "kind": s.kind, "qualname": s.qualname, "path": s.path,
                  "signature": redact(s.signature)[:MAX_ARGS] if s.signature else None,
                  "doc": redact((s.docstring or "").strip().split("\n")[0])[:MAX_DOC] or None}
                 for s in found[:MAX_CANDIDATES]
             ]}
        )  # fmt: skip
        if len(calls) == MAX_CALLS:
            break
    if not calls:
        raise CodeIthaxError("bad_request", f"{symbol_id} makes no low-confidence call with a target to choose")
    return {
        "symbol": {"id": sym.id, "kind": sym.kind, "path": sym.path, "lines": [sym.start_line, sym.end_line],
                   "code": explain._code(ws, sym.path, sym.start_line, sym.end_line)},
        "calls": calls,
    }  # fmt: skip


def prompt(ctx: dict[str, Any]) -> tuple[str, str]:
    """The system and user text for one request; bounded by the caps above and the code caps of ADR-76."""
    text = json.dumps(ctx, separators=(",", ":"), ensure_ascii=False)
    return SYSTEM, f"Suggest the targets of these calls. Context (JSON):\n{text}"


_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n(.*)\n```\s*$", re.S)


def parse(answer: str, ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """The picks of an answer: for each call at most one, and only a target among that call's candidates.
    A null pick, a number that names no call and anything that is not the JSON asked for are dropped."""
    text = answer.strip()
    if m := _FENCE.match(text):
        text = m.group(1).strip()
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data.get("suggestions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    calls = {c["call"]: c for c in ctx["calls"]}
    out: dict[int, dict[str, Any]] = {}
    for it in items:
        if not isinstance(it, dict) or type(it.get("call")) is not int:
            continue
        call = calls.get(it["call"])
        target = it.get("target")
        if call is None or it["call"] in out or not isinstance(target, str):
            continue
        if target not in {c["id"] for c in call["candidates"]}:
            continue
        why = it.get("why")
        out[it["call"]] = {"name": call["name"], "line": call["line"], "target": target,
                           "why": why.strip()[:MAX_WHY] if isinstance(why, str) else ""}  # fmt: skip
    return [out[n] for n in sorted(out)]


def save(ws: Workspace, symbol_id: str, items: list[dict[str, Any]], author: str, route: str) -> str:
    """Store one answer's picks as suggestions; its batch id."""
    batch, when = uuid.uuid4().hex[:16], explain.now()
    rows = [
        {"id": uuid.uuid4().hex[:16], "src": symbol_id, "name": s["name"], "line": s["line"],
         "target": s["target"], "why": s["why"], "batch": batch, "author": author, "route": route,
         "created_at": when}
        for s in items
    ]  # fmt: skip
    ws.store.add_call_suggestions(rows)
    return batch


def listing(ws: Workspace, symbol_id: str, limit: int = 100) -> dict[str, Any]:
    """A symbol's suggested call targets, newest answer first. Each is a suggestion; ``target_exists`` is
    false once the index no longer has the target (renamed, moved or deleted)."""
    if not 1 <= limit <= 500:
        raise CodeIthaxError("bad_request", "limit is 1 to 500")
    rows = ws.store.call_suggestions(symbol_id, limit)
    items = [
        {"id": r["id"], "batch": r["batch"], "name": r["name"], "line": r["line"], "target": r["target"],
         "why": r["why"] or "", "author": r["author"], "route": r["route"], "created_at": r["created_at"],
         "suggestion": True, "target_exists": ws.store.get_symbol(r["target"]) is not None}
        for r in rows
    ]  # fmt: skip
    return {"symbol_id": symbol_id, "items": items}
