"""Suspects of a traced error: the symbols likeliest to have caused it, each with a score and the signals
behind it (TRACE-05, ADR-52).

Candidates are the mapped symbols on the error's path and the symbols that write a variable the raising
symbol reads at the raising line. Each gets up to five signals, weighted and summed:

- ``coverage``: the Ochiai score of the tests that ran it, by their last results:
  ``f / sqrt(F * (f + p))``, with ``f`` and ``p`` its failing and passing tests and ``F`` all failing ones;
- ``distance``: ``1 / (1 + d)``, ``d`` its position among the path's distinct mapped symbols counted from the raising
  frame (the raising symbol 0, its direct caller 1);
- ``changed``: it has edits that are not committed, its file changed since its tests last measured it, or a
  commit changed it after the last passing run of a test that runs it;
- ``writes``: it writes a variable read at the raising line;
- ``untested``: no test is linked to it and none ran it (never a test itself).

Suspects are computed when asked, from the index, the stored tests and the history as they are then: a
test run or a new commit changes the ranking without a re-trace.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services import history
from codeithax.services.workspaces import Workspace

WEIGHTS = {"coverage": 0.4, "distance": 0.25, "changed": 0.15, "writes": 0.15, "untested": 0.05}
FAILED = frozenset({"failed", "error"})
MAX_SUSPECTS = 50


def _when(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()  # a naive stamp is local time


def _candidates(ws: Workspace, frames: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Path symbols with their distance from the raising frame, and writers: symbol -> variables it writes
    that the raising symbol reads at the raising line."""
    distance: dict[str, int] = {}
    for f in reversed(frames):  # innermost first
        if f["symbol_id"] and f["symbol_id"] not in distance:
            distance[f["symbol_id"]] = len(distance)
    raising = next((f for f in reversed(frames) if f["symbol_id"]), None)
    writers: dict[str, list[str]] = {}
    if raising is not None:
        read = ws.store.reads_at(raising["symbol_id"], raising["line"])
        for var, edge in ws.store.edges_of(read, "in", [EdgeKind.WRITES], Confidence.LOW):
            names = writers.setdefault(edge.other_id, [])
            sym = ws.store.get_symbol(var)
            if sym is not None and sym.name not in names:
                names.append(sym.name)
    return distance, writers


def edits(ws: Workspace, error_id: str) -> dict[str, str]:
    """The candidates that differ from HEAD, with how: the edits likeliest to have broken something are often
    the ones just made. None in a folder without git or before its first commit. Reads git and parses, so
    call it outside a snapshot, which would keep every other read waiting."""
    with ws.store.snapshot():
        err = ws.store.get_error(error_id)
        distance, writers = _candidates(ws, err["frames"] if err else [])
        symbols = [sym for sid in {*distance, *writers} if (sym := ws.store.get_symbol(sid))]
    paths = {sym.path for sym in symbols}
    if not paths:
        return {}
    try:
        found = history.uncommitted(ws, limit=history.MAX_CHANGES, only=paths)
    except CodeIthaxError:
        return {}
    if found["head"] is None:
        return {}
    # Only these files are compared, so "added" may also be moved here from another.
    modules = {
        sym.id: "code outside its functions and classes changed since the last commit"
        for sym in symbols
        if sym.kind == "module" and sym.path in found["elsewhere"]
    }
    return modules | {
        i["symbol_id"]: "not in this file at the last commit"
        if i["change"] == "added"
        else "changed since the last commit"
        for i in found["items"]
    }


def suspects(ws: Workspace, error_id: str, edited: dict[str, str], limit: int = 20) -> dict[str, Any]:
    """The error's suspects, highest score first, each with its reasons; ``edited`` is what ``edits`` gave."""
    if not 1 <= limit <= MAX_SUSPECTS:
        raise CodeIthaxError("bad_request", f"limit is 1 to {MAX_SUSPECTS}")
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    distance, writers = _candidates(ws, err["frames"])
    ids = sorted(set(distance) | set(writers))
    runs = ws.store.coverage_tests(ids)
    tests, _ = ws.store.tests(ids=sorted({t for t, _, _ in runs}), limit=max(1, len(runs)))
    last = {t.id: t for t in tests}
    failing = ws.store.tests(last="failed", limit=1)[1] + ws.store.tests(last="error", limit=1)[1]
    symbols = {sid: sym for sid in ids if (sym := ws.store.get_symbol(sid))}
    items = []
    for sid, sym in symbols.items():
        reasons: list[dict[str, Any]] = []
        mine = [(t, stale) for t, s, stale in runs if s == sid and t in last]
        fail = sorted({t for t, _ in mine if last[t].last_status in FAILED})
        passed = sorted({t for t, _ in mine if last[t].last_status == "passed"})
        if fail and failing:
            ochiai = len(fail) / math.sqrt(failing * (len(fail) + len(passed)))
            reasons.append(
                {"signal": "coverage", "value": round(ochiai, 4),
                 "detail": f"run by {len(fail)} of {failing} failing tests and {len(passed)} passing tests",
                 "tests": fail[:10]}
            )  # fmt: skip
        if sid in distance:
            d = distance[sid]
            reasons.append(
                {"signal": "distance", "value": round(1 / (1 + d), 4),
                 "detail": "raised the error" if d == 0 else f"{d} call{'s' * (d > 1)} from the raising frame"}
            )  # fmt: skip
        changed = edited.get(sid) or _changed(ws, sid, mine, last)
        if changed:
            reasons.append({"signal": "changed", "value": 1.0, "detail": changed})
        if sid in writers:
            raising = next(f for f in reversed(err["frames"]) if f["symbol_id"])
            reasons.append(
                {"signal": "writes", "value": 1.0,
                 "detail": f"writes {', '.join(writers[sid])}, read at {raising['path']}:{raising['line']}"}
            )  # fmt: skip
        if not sym.is_test and not mine and not ws.store.test_links(sid):
            reasons.append({"signal": "untested", "value": 1.0, "detail": "no test is linked to it or ran it"})
        for r in reasons:
            r["weight"] = WEIGHTS[r["signal"]]
            r.setdefault("tests", [])
        score = sum(r["weight"] * r["value"] for r in reasons)
        items.append(
            {"symbol_id": sid, "name": sym.name, "kind": sym.kind, "path": sym.path, "line": sym.start_line,
             "on_path": sid in distance, "score": round(score, 4), "reasons": reasons}
        )  # fmt: skip
    items.sort(key=lambda s: (-s["score"], distance.get(s["symbol_id"], len(distance)), s["symbol_id"]))
    return {"error_id": error_id, "failing_tests": failing, "weights": WEIGHTS, "items": items[:limit]}


def _changed(ws: Workspace, sid: str, mine: list[tuple[str, bool]], last: dict[str, Any]) -> str | None:
    """Why the symbol counts as recently changed, or None."""
    if any(stale for _, stale in mine):
        return "its file changed since its tests last ran it"
    passes = [w for t, _ in mine if last[t].last_status == "passed" and (w := _when(last[t].last_run_at))]
    commits = ws.store.symbol_history(sid, limit=1)
    if passes and commits and (when := _when(commits[0].rev_time)) and when > max(passes):
        return f"changed in {commits[0].rev[:12]} after its tests last passed"
    return None
