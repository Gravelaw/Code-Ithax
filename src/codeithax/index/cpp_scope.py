"""C++ scope tier (ADR-41): a C++ call its own file could not bind, looked up in the files it includes.

The adapter looks a call's name up in the file alone (``lang/cpp``). When that finds no definition, it
keeps the scopes the name is looked up in, from the inside out, with the qualified names ``using``
declarations and directives give it there (``Reference.lookup``), and the argument count. This tier runs
after includes are bound and before the name fallback. It looks in the referring file and every file it
includes, directly or through other includes: the first scope where those files declare or define a
function with one of the names decides, as in C++. Among that scope's overloads the one whose parameter
count fits the arguments is taken, with the defaults any of those declarations gives; the call is bound to
its definition, wherever that is, or to its declaration when the index has no definition. Two that fit,
or two definitions, bind nothing. A container the referring file does not define stops the lookup unless
the included files show it as a namespace or as a class without a base class, whose members cannot hide
the name. A scope where an included file has a ``using`` of its own, or where the name is a class, type or
variable, binds nothing. A call the tier cannot bind is left to the name fallback, as before.

An answer depends on the files the referring file includes and on the definitions of the name anywhere.
A pass that changes files decides again the calls in those files and in every file that includes one of
them, the calls named like a function those files declare or define or did before, and the calls still
unbound.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any

from codeithax.core.models import SymbolKind
from codeithax.store.repo import Store

_Row = tuple[str, int, str | None, int, bool, int | None, int | None]


def _reach(start: int, graph: dict[int, set[int]]) -> set[int]:
    seen, stack = {start}, [start]
    while stack:
        for nxt in graph.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _choose(
    groups: list[dict[str, Any]],
    nargs: int,
    visible: set[int],
    callables: dict[str, list[_Row]],
    containers: dict[str, list[tuple[str, int, int, bool]]],
    usings: dict[int, set[str]],
    fid: int,
) -> int | None:
    for group in groups:
        at = group.get("at")
        if at is not None and any(at in usings.get(f, ()) for f in visible if f != fid):
            return None  # another file's `using` there may bring in names we do not follow
        found = [r for q in group["c"] for r in callables.get(q, []) if r[3] in visible]
        if any(r[2] is None for r in found):
            return None  # a class, type or variable with the name: not a call of a function
        if found:
            span: dict[tuple[str, str], tuple[int, int | None]] = {}
            for qual, _, tag, _, _, least, most in found:
                assert tag is not None
                low = least or 0
                prev = span.get((qual, tag))
                span[(qual, tag)] = (low if prev is None else min(prev[0], low), most)
            fits = [k for k, (low, most) in span.items() if low <= nargs and (most is None or nargs <= most)]
            if len(fits) != 1:
                return None
            qual, tag = fits[0]
            every = [r for r in callables[qual] if r[2] is not None]
            defs = [r[1] for r in every if r[2] == tag and r[4]]
            if defs:
                return defs[0] if len(defs) == 1 else None
            # The one declared overload without a definition and the one definition without a
            # declaration are one function with its parameter types spelled two ways (ADR-29).
            declared = {r[2] for r in every if not r[4]}
            defined = {r[2] for r in every if r[4]}
            lone = [r for r in every if r[4] and r[2] not in declared]
            # ... with the same number of parameters, so the arguments fit it too.
            if declared - defined == {tag} and len(lone) == 1 and lone[0][6] == span[(qual, tag)][1]:
                return lone[0][1]
            return min(r[1] for r in found if r[0] == qual and r[2] == tag)
        if group.get("stop"):
            return None
        cls = group.get("cls")
        if cls is not None:
            seen = [c for c in containers.get(cls, []) if c[2] in visible]
            if not seen or any(c[1] != SymbolKind.NAMESPACE and c[3] for c in seen):
                return None  # unknown, or a class whose base may hide the name
    return None


def resolve_cpp_scopes(store: Store, changed: Collection[str] | None = None) -> int:
    """Bind the C++ calls this tier can bind; release to the name fallback those it bound before and
    cannot now. Returns the number of answers that changed to a binding."""
    graph: dict[int, set[int]] = {}
    back: dict[int, set[int]] = {}
    for a, b in store.cpp_includes():
        graph.setdefault(a, set()).add(b)
        back.setdefault(b, set()).add(a)
    files: set[int] | None = None
    names = store.take_cpp_dropped_names()  # a function a changed file no longer has
    if changed is not None:
        files = set()
        for fid in store.file_ids(changed).values():
            files |= _reach(fid, back)  # the file and every file that includes it
        names |= store.cpp_callable_names(changed)
    refs = store.cpp_scope_refs(files, names)
    if not refs:
        return 0
    quals: set[str] = set()
    classes: set[str] = set()
    for ref in refs:
        ref["groups"] = json.loads(ref["lookup"])
        for g in ref["groups"]:
            quals.update(g["c"])
            if g.get("cls"):
                classes.add(g["cls"])
    callables: dict[str, list[_Row]] = {}
    for row in store.cpp_callables(quals):
        callables.setdefault(row[0], []).append(row)
    containers: dict[str, list[tuple[str, int, int, bool]]] = {}
    for crow in store.cpp_containers(classes):
        containers.setdefault(crow[0], []).append(crow)
    usings = store.cpp_using_scopes()
    reach: dict[int, set[int]] = {}
    bound: list[tuple[int, int]] = []
    release: list[int] = []
    for ref in refs:
        fid = ref["file_id"]
        visible = reach.get(fid)
        if visible is None:
            visible = reach[fid] = _reach(fid, graph)
        target = _choose(ref["groups"], ref["nargs"] or 0, visible, callables, containers, usings, fid)
        if target == ref["src"]:
            target = None
        if target is not None:
            if not (ref["how"] == "import" and ref["dst"] == target):
                bound.append((ref["id"], target))
        elif ref["how"] == "import":
            release.append(ref["id"])  # left to the name fallback
    if bound or release:
        store.bind_refs(bound, [], release, [], [i for i, _ in bound] + release)
    return len(bound)
