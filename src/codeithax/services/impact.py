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
from codeithax.services import history, testing
from codeithax.services.flows import MAX_DEPTH
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import Store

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


_PREFIXES = frozenset("abciow")  # git's a/ b/, and with diff.mnemonicPrefix i/ w/ c/ o/
_UNREAD = -1  # a combined (merge) diff of the file, which is not read


def _path(header: str, prefixed: bool | None = None) -> str | None:
    """``prefixed``: True or False from the ``diff --git`` line; None without one, when only a/ b/ are."""
    name = header.strip()
    name = _unquote(name) if name.startswith('"') else name.split("\t", 1)[0].strip()
    if name == "/dev/null":
        return None
    if prefixed is None:
        return name[2:] if _has_prefix(name, frozenset("ab")) else name
    return name[2:] if prefixed and _has_prefix(name) else name


def _has_prefix(name: str, prefixes: frozenset[str] = _PREFIXES) -> bool:
    return len(name) > 2 and name[1] == "/" and name[0] in prefixes


_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[^ ]+')


def _git_prefixed(names: str) -> bool:
    """Whether both names of a ``diff --git`` line carry a prefix (``--no-prefix`` gives none). Names
    with spaces are not quoted by git, so any split at a space where both halves carry one will do."""
    if '"' in names:
        pair = [_unquote(t) if t.startswith('"') else t for t in _TOKEN.findall(names)]
        return len(pair) == 2 and all(_has_prefix(n) for n in pair)
    if not _has_prefix(names[:3]):
        return False
    # Look only at the two characters after each space: slicing the rest at each one is quadratic.
    return any(c == " " and _has_prefix(names[i + 1 : i + 4]) for i, c in enumerate(names))


def _starts_file(rows: list[str], i: int) -> bool:
    """A ``--- ``/``+++ ``/``@@`` run at ``i`` that reads as the next file's headers, even inside a hunk
    whose counts claim more lines (a diff written by hand or by an agent): the names carry a/ and b/, are
    the same path, one is ``/dev/null``, or they carry diff -u's tab and timestamp. A removed
    ``-- c`` and an added ``++ d`` line (SQL comments) do not, and so neither does a rename written by
    hand with bare names after a miscounted hunk: git and diff -u never write one."""
    if not (
        rows[i].startswith("--- ")
        and i + 2 < len(rows)
        and rows[i + 1].startswith("+++ ")
        and rows[i + 2].startswith("@@")
    ):
        return False
    old, new = rows[i][4:], rows[i + 1][4:]
    if "\t" in old and "\t" in new:
        return True
    if old.startswith("a/") and new.startswith("b/"):
        return True  # git's own prefixes, a rename included
    old_path, new_path = _path(old), _path(new)
    return old_path is None or new_path is None or old_path == new_path


def parse_diff(text: str) -> dict[str, set[int]]:
    """Path -> new-side lines a unified diff touches: each added line, and for a removal that no added line
    replaces the lines either side of where it was, so a removal at the end of a function still names the
    function (more tests rather than fewer). A deleted, emptied or renamed file maps to ``{0}`` (every
    symbol it had or has); a file in a combined (merge) diff to ``{-1}`` (not read). A hunk ends when its
    line counts are used up, or at the next ``@@``, ``diff `` line or file headers."""
    files: dict[str, set[int]] = {}
    old: str | None = None
    lines: set[int] | None = None
    at = old_left = new_left = 0
    prefixed: bool | None = None
    git = False  # git: "diff --git" lines start every file, so headers need no guessing
    gap: set[int] = set()  # lines either side of removals not (yet) replaced by added lines
    rows = [line.removesuffix("\r") for line in text.split("\n")]  # not splitlines(): \f is text
    for i, raw in enumerate(rows):
        if (old_left > 0 or new_left > 0) and (raw.startswith(("@@", "diff ")) or (not git and _starts_file(rows, i))):
            old_left = new_left = 0  # the counts overstated the hunk
            if lines is not None:
                lines |= gap
            gap.clear()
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
        elif raw.startswith(("diff --cc ", "diff --combined ")):
            files.setdefault(_path(raw.split(" ", 2)[2], prefixed=False) or "", set()).add(_UNREAD)
            lines = None
        elif raw.startswith("diff --git "):
            prefixed, git = _git_prefixed(raw[11:]), True
            lines = None
        elif raw.startswith(("rename from ", "rename to ")):
            files.setdefault(_path(raw.split(" ", 2)[2], prefixed=False) or "", set()).add(_WHOLE)
        elif raw.startswith("--- "):
            old, lines = _path(raw[4:], prefixed), None
        elif raw.startswith("+++ "):
            new = _path(raw[4:], prefixed)
            target = new or old
            lines = files.setdefault(target, set()) if target is not None else None
            if lines is not None and new is None:
                lines.add(_WHOLE)
        elif (m := _HUNK.match(raw)) and lines is not None:
            old_left, start, new_left = int(m.group(1) or 1), int(m.group(2)), int(m.group(3) or 1)
            at = start if new_left else start + 1  # "+N,0": the removal follows line N
            if start == 0 and new_left == 0:
                lines.add(_WHOLE)  # the file is left empty
    files.pop("", None)
    return files


def _changed(ws: Workspace, files: dict[str, set[int]]) -> tuple[dict[str, list[int]], list[str]]:
    """Changed symbol id -> its changed lines: for each line, the innermost symbol around it other than the
    module, else the module; and the paths the index does not hold."""
    spans = ws.store.symbol_spans(files)
    out: dict[str, list[int]] = {}
    for path, lines in files.items():
        if _UNREAD in lines:
            continue
        syms = spans.get(path, [])
        for line in sorted(lines):
            if line == _WHOLE:
                for sid, _, _ in syms:
                    out.setdefault(sid, [])
                continue
            # Of two as long, the one inside: a notebook cell that is one function changes that function.
            around = sorted(
                (b - a, -len(sid), sid, not sid.endswith(":<module>")) for sid, a, b in syms if a <= line <= b
            )
            inner = [x for x in around if x[3]] or around
            if inner:
                out.setdefault(inner[0][2], []).append(line)
    return out, sorted(p for p, lines in files.items() if p not in spans and _UNREAD not in lines)


# What a read carries a change through: a value (an enum's members are values), or a function handed on by
# name (``sub(_mask, text)``). A class or module is read by every check and import that names it, which says
# little about a change in it.
_READ = {"constant", "enum", "variable", "attribute", "function", "method"}


def impact(
    ws: Workspace,
    symbol_id: str = "",
    diff: str = "",
    depth: int = 3,
    min_confidence: Confidence = Confidence.MEDIUM,
    limit: int = 500,
    include_disputed: bool = False,
    uncommitted: bool = False,
) -> dict[str, Any]:
    """What a change affects: ``changed`` symbols (``symbol_id``, or those a ``diff`` touches, or with
    ``uncommitted`` those the working folder changed since the last commit), their callers
    within ``depth`` calls, and the code that reads them (a constant, or a function passed by name)
    (``affected``, each with the changed symbol it reaches, ``via``), the entry points
    among them (``flows``) and the ``tests`` to run. Tests come in tiers: ``changed`` (the test itself, or
    code of its file outside any test), ``coverage`` (their coverage ran a changed symbol, or one the change
    removed: ``removed`` lists those; ``stale`` when measured before the file last changed), ``static`` and
    ``naming`` (linked to a changed symbol), ``reachable`` (linked to an affected caller, or one itself).
    ``unread`` lists files of a combined (merge) diff, or changed files that could not be read.
    ``unfollowed`` counts calls the index could not follow
    whose name is that of a changed or affected symbol: callers this answer may be missing.
    ``hidden`` counts the callers within ``depth`` that the index has but this answer left out: ``disputed``
    (a precise indexer did not confirm them, IDX-07; ``include_disputed`` follows them) and
    ``low_confidence`` (below ``min_confidence``). At most
    ``limit`` changed symbols, callers and tests; ``truncated`` says a cap cut a list or the walk."""
    if [bool(symbol_id), bool(diff), uncommitted].count(True) != 1:
        raise CodeIthaxError("bad_request", "give exactly one of symbol_id, diff or uncommitted")
    if not 1 <= depth <= MAX_DEPTH:
        raise CodeIthaxError("bad_request", f"depth must be 1 to {MAX_DEPTH}")
    if len(diff.encode()) > MAX_DIFF:
        raise CodeIthaxError("bad_request", f"diff over {MAX_DIFF} bytes")
    limit, store = max(1, min(limit, 2000)), ws.store
    files: dict[str, set[int]] = {}
    if uncommitted:
        files, unread = history.uncommitted_lines(ws)
        files |= {p: {_UNREAD} for p in unread}
    with store.snapshot():
        if symbol_id:
            if store.get_symbol(symbol_id) is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            changed: dict[str, list[int]] = {symbol_id: []}
            unindexed: list[str] = []
        else:
            files = files if uncommitted else parse_diff(diff)
            changed, unindexed = _changed(ws, files)
        truncated = len(changed) > limit
        changed = dict(sorted(changed.items())[:limit])
        rows = {s: store.get_symbol(s) for s in changed}
        affected: dict[str, dict[str, Any]] = {}
        via = {s: s for s in changed}
        kinds = {s: r.kind for s, r in rows.items() if r is not None}
        frontier = sorted(changed)
        for level in range(1, depth + 1):
            reached: list[str] = []
            for callee, e in store.edges_of(
                frontier, "in", (EdgeKind.CALLS, EdgeKind.READS), min_confidence, include_disputed
            ):
                if e.other_id in via or (e.kind == "reads" and kinds.get(callee) not in _READ):
                    continue
                if len(affected) >= limit:
                    truncated = True
                    continue
                via[e.other_id], kinds[e.other_id] = via[callee], e.other_kind
                affected[e.other_id] = {
                    "id": e.other_id, "name": e.other_name, "path": e.other_path, "kind": e.other_kind,
                    "depth": level, "via": via[callee],
                }  # fmt: skip
                reached.append(e.other_id)
            frontier = reached
        hidden = _hidden(store, via, kinds, affected, depth, min_confidence, include_disputed)
        entries = store.entries_of(via)
        flows = [
            {"entry": entry, "via": via[sid], "depth": affected[sid]["depth"] if sid in affected else 0}
            for sid, found in sorted(entries.items())
            for entry in found
        ]
        # Coverage of symbols the index no longer has, in the files the diff names: code the change removed.
        removed = [r for r in store.removed_coverage() if SymbolId.parse(r[1]).path in files]
        tests = _tests(ws, set(changed), set(affected), removed)
        unfollowed, _ = store.unfollowed_calls([*changed, *affected])
    truncated = truncated or len(tests) > limit
    return {
        "changed": [
            {"id": s, "name": r.name, "path": r.path, "kind": r.kind, "lines": changed[s]}
            for s, r in sorted(rows.items())
            if r is not None
        ],
        "unindexed": unindexed,
        "unread": sorted(p for p, lines in files.items() if _UNREAD in lines),
        "removed": sorted({sid for _, sid, _ in removed}),
        "affected": sorted(affected.values(), key=lambda a: (a["depth"], a["id"])),
        "unfollowed": unfollowed,
        "hidden": hidden,
        "flows": flows,
        "tests": tests[:limit],
        "truncated": truncated,
    }


def _hidden(
    store: Store,
    via: dict[str, str],
    kinds: dict[str, str],
    affected: dict[str, dict[str, Any]],
    depth: int,
    floor: Confidence,
    disputed: bool,
) -> dict[str, int]:
    """The callers of the walked symbols that the walk left out, by why; one it reached another way is not
    left out, nor is a caller past ``depth``."""
    walked = sorted(s for s in via if s not in affected or affected[s]["depth"] < depth)
    out: dict[str, set[str]] = {"disputed": set(), "low_confidence": set()}
    for callee, e in store.edges_of(walked, "in", (EdgeKind.CALLS, EdgeKind.READS), Confidence.LOW, True):
        if e.other_id in via or (e.kind == "reads" and kinds.get(callee) not in _READ):
            continue
        if e.disputed and not disputed:
            out["disputed"].add(e.other_id)
        elif Confidence[e.confidence.upper()] < floor:
            out["low_confidence"].add(e.other_id)
    # A caller known both ways (it calls one symbol for sure enough, another not) counts once.
    return {"disputed": len(out["disputed"]), "low_confidence": len(out["low_confidence"] - out["disputed"])}


def _tests(
    ws: Workspace, changed: set[str], affected: set[str], removed: list[tuple[str, str, bool]]
) -> list[dict[str, Any]]:
    """The discovered tests to run, each once, in its best tier."""
    by_symbol, by_file, every = testing._tests_by_source(ws)
    best: dict[str, tuple[int, str, str, bool]] = {}  # test id -> (tier, reason, via, stale)

    def offer(test_id: str, reason: str, sid: str, stale: bool = False) -> None:
        tier = (_TIERS[reason], stale)
        if test_id in every and (test_id not in best or tier < (best[test_id][0], best[test_id][3])):
            best[test_id] = (_TIERS[reason], reason, sid, stale)

    for test_id, sid, _ in removed:
        offer(test_id, "coverage", sid, True)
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
