"""Overlays of the module graph (VIEW-07, ADR-86): per file, how much of it is in an import cycle, looks
unused or has no test. The facts are those of the health counts (ADR-44) and the coverage gaps (TEST-07),
over the whole project, so a box says the same whichever folder is open."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.services import health, testing
from codeithax.services.workspaces import Workspace

KINDS = ("cycles", "unused", "untested")
MAX_CYCLES = 100  # groups listed in one answer; the marks count every one


@dataclass
class Overlay:
    """``marked`` of ``total`` per file: files (one each) for cycles, functions and methods for the others.
    ``cycles`` are the groups of files, largest first; ``links`` the imports that hold them together."""

    kind: str
    marked: dict[str, int]
    total: dict[str, int]
    cycles: list[list[str]] = field(default_factory=list)
    links: set[tuple[str, str]] = field(default_factory=set)

    def on(self, nodes: Collection[str], node: Callable[[str], str | None]) -> dict[str, Any]:
        """The overlay on the graph's ``nodes``, where ``node`` gives the node a file is in: each node's
        counts, the pairs of nodes that an import inside a cycle joins, and the cycles with a file here."""
        marks: dict[str, list[int]] = {}
        for path, n in self.total.items():
            if (key := node(path)) in nodes and key is not None:
                mark = marks.setdefault(key, [0, 0])
                mark[0] += self.marked.get(path, 0)
                mark[1] += n
        pairs = {(node(a), node(b)) for a, b in self.links}
        return {
            "kind": self.kind,
            "marks": [{"id": k, "marked": m, "total": t} for k, (m, t) in sorted(marks.items())],
            "links": [
                {"src": a, "dst": b}
                for a, b in sorted((a, b) for a, b in pairs if a and b and a != b and a in nodes and b in nodes)
            ],
            "cycles": [g for g in self.cycles if any(node(f) in nodes for f in g)][:MAX_CYCLES],
        }


def compute(ws: Workspace, kind: str, files: Iterable[str]) -> Overlay:
    """The overlay ``kind`` of the indexed ``files``. Read inside the store's snapshot."""
    if kind not in KINDS:
        raise CodeIthaxError("bad_request", f"overlay must be one of {', '.join(KINDS)}")
    if kind == "cycles":
        imports = health.import_links(ws)
        groups = health.cycles(imports)
        of = {path: i for i, group in enumerate(groups) for path in group}
        links = {(a, b) for a, b in imports if a in of and of[a] == of.get(b)}
        return Overlay(kind, dict.fromkeys(of, 1), dict.fromkeys(files, 1), groups, links)
    functions = ws.store.code_functions("")
    if kind == "unused":
        found, _only_disputed = health.unused(ws)
    else:
        tested = testing.status_map(ws)["symbols"]
        found = [s for s in functions if s.id not in tested]
    return Overlay(kind, Counter(s.path for s in found), Counter(s.path for s in functions))
