"""Change detection (ADPT-03, UC-09, ADR-51 addendum): from a symbol or a unified diff to the symbols it
changes, their callers, the execution flows that reach them and the tests to run, coverage links first.

A diff is read against the index as it is: its new-side line numbers are taken to be the indexed file's,
as they are for uncommitted changes the watcher has indexed (``git diff --relative`` of the working tree,
run in the workspace folder, so that paths are relative to it).
"""

from __future__ import annotations

import re
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import SymbolId
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services import testing
from codeithax.services.flows import MAX_DEPTH
from codeithax.services.workspaces import Workspace

MAX_DIFF = 5 * 1024 * 1024
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_WHOLE = 0  # a deleted file: every symbol it had
_TIERS = {"changed": 0, "coverage": 1, "static": 2, "naming": 3, "reachable": 4}


def _unquote(name: str) -> str:
    """A path git wrote C-quoted (``core.quotePath``: ``"b/caf\\303\\251.py"``), as text."""
    if len(name) < 2 or name[0] != '"' or name[-1] != '"':
        return name
    raw, out, i = name[1:-1], bytearray(), 0
    simple = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
    while i < len(raw):
        c = raw[i]
        if c == "\\" and i + 1 < len(raw):
            if raw[i + 1 : i + 4].isdigit() and len(raw[i + 1 : i + 4]) == 3:
                out.append(int(raw[i + 1 : i + 4], 8))
                i += 4
                continue
            out.append(simple.get(raw[i + 1], ord(raw[i + 1])))
            i += 2
            continue
        out += c.encode()
        i += 1
    return out.decode("utf-8", "replace")


def _path(header: str) -> str | None:
    name = header[4:].strip()
    name = _unquote(name) if name.startswith('"') else name.split("\t", 1)[0].strip()
    if name == "/dev/null":
        return None
    return name[2:] if name[:2] in {"a/", "b/"} else name


def parse_diff(text: str) -> dict[str, set[int]]:
    """Path -> new-side lines a unified diff touches: each added line, and for a removal that no added line
    replaces the lines either side of where it was, so a removal at the end of a function still names the
    function (more tests rather than fewer). A deleted or emptied file maps to ``{0}`` (every symbol it
    had). File headers count only between hunks, whose line counts say where each one ends."""
    files: dict[str, set[int]] = {}
    old: str | None = None
    lines: set[int] | None = None
    at = old_left = new_left = 0
    gap: set[int] = set()  # lines either side of removals not (yet) replaced by added lines
    for raw in (line.removesuffix("\r") for line in text.split("\n")):  # not splitlines(): \f is text
        if old_left > 0 or new_left > 0:
            if lines is None or raw.startswith("\\"):
                continue
            if raw.startswith("+"):
                gap.clear()  # a replacement: the added lines say where
                lines.add(at)
                at, new_left = at + 1, new_left - 1
            elif raw.startswith("-"):
                gap.update(n for n in (at - 1, at) if n >= 1)
                old_left -= 1
            else:
                lines |= gap
                gap.clear()
                at, old_left, new_left = at + 1, old_left - 1, new_left - 1
            if old_left <= 0 and new_left <= 0:
                lines |= gap
                gap.clear()
        elif raw.startswith("--- "):
            old, lines = _path(raw), None
        elif raw.startswith("+++ "):
            new = _path(raw)
            target = new or old
            lines = files.setdefault(target, set()) if target is not None else None
            if lines is not None and new is None:
                lines.add(_WHOLE)
        elif (m := _HUNK.match(raw)) and lines is not None:
            old_left, start, new_left = int(m.group(1) or 1), int(m.group(2)), int(m.group(3) or 1)
            at = start if new_left else start + 1  # "+N,0": the removal follows line N
            if start == 0 and new_left == 0:
                lines.add(_WHOLE)  # the file is left empty
    return files


def _changed(ws: Workspace, files: dict[str, set[int]]) -> tuple[dict[str, list[int]], list[str]]:
    """Changed symbol id -> its changed lines: for each line, the innermost symbol around it other than the
    module, else the module; and the paths the index does not hold."""
    spans = ws.store.symbol_spans(files)
    out: dict[str, list[int]] = {}
    for path, lines in files.items():
        syms = spans.get(path, [])
        for line in sorted(lines):
            if line == _WHOLE:
                for sid, _, _ in syms:
                    out.setdefault(sid, [])
                continue
            around = sorted((b - a, not sid.endswith(":<module>"), sid) for sid, a, b in syms if a <= line <= b)
            inner = [x for x in around if x[1]] or around
            if inner:
                out.setdefault(inner[0][2], []).append(line)
    return out, sorted(p for p in files if p not in spans)


def impact(
    ws: Workspace,
    symbol_id: str = "",
    diff: str = "",
    depth: int = 3,
    min_confidence: Confidence = Confidence.MEDIUM,
    limit: int = 500,
) -> dict[str, Any]:
    """What a change affects: ``changed`` symbols (``symbol_id``, or those a ``diff`` touches), their callers
    within ``depth`` calls (``affected``, each with the changed symbol it reaches, ``via``), the entry points
    among them (``flows``) and the ``tests`` to run. Tests come in tiers: ``changed`` (the test itself, or
    code of its file outside any test),
    ``coverage`` (their coverage ran a
    changed symbol; ``stale`` when measured before the file last changed), ``static`` and ``naming`` (linked
    to a changed symbol), ``reachable`` (linked to an affected caller, or one itself). At most ``limit``
    callers; ``truncated`` says the cap cut the walk."""
    if bool(symbol_id) == bool(diff):
        raise CodeIthaxError("bad_request", "give exactly one of symbol_id or diff")
    if not 1 <= depth <= MAX_DEPTH:
        raise CodeIthaxError("bad_request", f"depth must be 1 to {MAX_DEPTH}")
    if len(diff.encode()) > MAX_DIFF:
        raise CodeIthaxError("bad_request", f"diff over {MAX_DIFF} bytes")
    limit, store = max(1, min(limit, 2000)), ws.store
    with store.snapshot():
        if symbol_id:
            if store.get_symbol(symbol_id) is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            changed: dict[str, list[int]] = {symbol_id: []}
            unindexed: list[str] = []
        else:
            changed, unindexed = _changed(ws, parse_diff(diff))
        rows = {s: store.get_symbol(s) for s in changed}
        affected: dict[str, dict[str, Any]] = {}
        via = {s: s for s in changed}
        frontier, truncated = sorted(changed), False
        for level in range(1, depth + 1):
            reached: list[str] = []
            for callee, e in store.edges_of(frontier, "in", (EdgeKind.CALLS,), min_confidence):
                if e.other_id in via:
                    continue
                if len(affected) >= limit:
                    truncated = True
                    continue
                via[e.other_id] = via[callee]
                affected[e.other_id] = {
                    "id": e.other_id, "name": e.other_name, "path": e.other_path, "kind": e.other_kind,
                    "depth": level, "via": via[callee],
                }  # fmt: skip
                reached.append(e.other_id)
            frontier = reached
        entries = store.entries_of(via)
        flows = [
            {"entry": entry, "via": via[sid], "depth": affected[sid]["depth"] if sid in affected else 0}
            for sid, found in sorted(entries.items())
            for entry in found
        ]
        tests = _tests(ws, set(changed), set(affected))
    return {
        "changed": [
            {"id": s, "name": r.name, "path": r.path, "kind": r.kind, "lines": changed[s]}
            for s, r in sorted(rows.items())
            if r is not None
        ],
        "unindexed": unindexed,
        "affected": sorted(affected.values(), key=lambda a: (a["depth"], a["id"])),
        "flows": flows,
        "tests": tests,
        "truncated": truncated,
    }


def _tests(ws: Workspace, changed: set[str], affected: set[str]) -> list[dict[str, Any]]:
    """The discovered tests to run, each once, in its best tier."""
    by_symbol, by_file, every = testing._tests_by_source(ws)
    best: dict[str, tuple[int, str, str, bool]] = {}  # test id -> (tier, reason, via, stale)

    def offer(test_id: str, reason: str, sid: str, stale: bool = False) -> None:
        tier = (_TIERS[reason], stale)
        if test_id in every and (test_id not in best or tier < (best[test_id][0], best[test_id][3])):
            best[test_id] = (_TIERS[reason], reason, sid, stale)

    for test_id, sid, stale in ws.store.coverage_tests(changed | affected):
        offer(test_id, "reachable" if sid in affected else "coverage", sid, stale)  # per test, never per file
    for sid in sorted(changed | affected):
        for src, path, _, _, how in ws.store.test_links(sid):
            if how != "coverage":  # coverage rows were read above, test by test
                for t in testing._linked(src, path, by_symbol, by_file):
                    offer(t.id, "reachable" if sid in affected else how, sid)
        for t in by_symbol.get(sid, []):  # a test that is itself changed, or calls into the change
            offer(t.id, "reachable" if sid in affected else "changed", sid)
        if sid in changed and sid not in by_symbol:
            # A change in a test file outside any test (module code, a fixture, a helper, a JS `it` body):
            # every test of that file.
            for t in by_file.get(SymbolId.parse(sid).path, []):
                offer(t.id, "changed", sid)
    return [
        {**testing._item(every[tid]), "reason": reason, "via": sid, "stale": stale}
        for tid, (_, reason, sid, stale) in sorted(best.items(), key=lambda b: (b[1][0], b[1][3], b[0]))
    ]
