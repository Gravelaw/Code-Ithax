"""Module clusters: groups of files that depend on each other more than on the rest (ADPT-01, ADR-43).

Louvain community detection (networkx, BSD) on the file graph of one sub-project, edges weighted by
the symbol-level dependencies they stand for. The same input always gives the same clusters (a fixed
seed and a sorted graph), a cluster keeps its id while most of its files stay together, and its name
comes from its common folder and the words its symbols use most. Pure functions: the services layer
reads the index and stores the result.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import networkx as nx

SEED = 7
# A file linked to more files than this is a hub (a shared header or helper module): it is left out of
# community detection, which it slows down and blurs, and joins the cluster it depends on most.
MIN_HUB_DEGREE = 50
HUB_SHARE = 50  # ... or more than 1 file in 50 of the sub-project, whichever is more
KEEP_ID = 0.5  # a new cluster takes an old id when they share at least half of their files (Jaccard)
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")  # letters only: numbers name nothing
_COMMON = frozenset(
    {
        "the",
        "and",
        "for",
        "get",
        "set",
        "init",
        "new",
        "main",
        "run",
        "test",
        "tests",
        "self",
        "this",
        "from",
        "with",
        "to",
        "of",
        "in",
        "is",
        "on",
        "add",
        "has",
        "make",
        "src",
        "lib",
        "app",
        "index",
        "module",
        "value",
        "values",
        "data",
        "item",
        "items",
        "type",
        "types",
        "util",
        "utils",
        "impl",
    }
)


@dataclass(frozen=True, slots=True)
class Cluster:
    id: str
    subproject: str  # "" for files outside any sub-project
    name: str
    folder: str  # the deepest folder holding all its files ("." for the workspace root)
    members: tuple[str, ...]  # file paths, sorted


def input_key(
    files: Iterable[str],
    links: Iterable[tuple[str, str, int]],
    names: Mapping[str, Sequence[str]] | None = None,
    pinned: Iterable[Cluster] = (),
) -> str:
    """A digest of one sub-project's clustering input: its files, weighted links, the symbol names of
    its files (they name the clusters) and its pinned clusters. The clusters of a sub-project are
    computed again only when this changes."""
    h = hashlib.sha256()
    files = sorted(files)
    for f in files:
        h.update(f.encode() + b"\0")
    h.update(b"\1")
    for a, b, n in sorted(links):
        h.update(f"{a}\0{b}\0{n}\0".encode())
    h.update(b"\1")
    for f in files:
        for word in sorted((names or {}).get(f, ())):
            h.update(f"{f}\0{word}\0".encode())
    h.update(b"\1")
    for c in sorted(pinned, key=lambda c: c.id):
        h.update(("\0".join([c.id, *sorted(c.members)]) + "\1").encode())
    return h.hexdigest()


def folder_of(paths: Sequence[str]) -> str:
    """The deepest folder that holds every path ('.' when only the root does)."""
    parts = [p.split("/")[:-1] for p in paths]
    common: list[str] = []
    for level in zip(*parts, strict=False):
        if len(set(level)) != 1:
            break
        common.append(level[0])
    return "/".join(common) or "."


def _words(name: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(name) if len(w) >= 3 and w.lower() not in _COMMON}


def _name(folder: str, members: Sequence[str], names: Mapping[str, Sequence[str]]) -> str:
    """Folder plus the word the most member files use in their symbol names (or file names)."""
    counts: Counter[str] = Counter()
    for path in members:
        stem = path.rsplit("/", 1)[-1].split(".", 1)[0]
        words = set().union(*(_words(n) for n in names.get(path, ())), _words(stem))
        counts.update(words)
    word = min(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0] if counts else ""
    base = folder.rsplit("/", 1)[-1] if folder != "." else ""
    if base and word and word != base.lower():
        return f"{base}: {word}"
    return base or word or "root"


def _communities(files: Sequence[str], links: Sequence[tuple[str, str, int]]) -> list[set[str]]:
    graph = nx.Graph()
    graph.add_nodes_from(sorted(files))
    for a, b, n in sorted(links):
        if a != b:
            graph.add_edge(a, b, weight=graph.get_edge_data(a, b, {"weight": 0})["weight"] + n)
    cap = max(MIN_HUB_DEGREE, len(files) // HUB_SHARE)
    # At most one file in HUB_SHARE (at least one) is a hub, the most linked first, so a dense group of
    # files is still split by Louvain rather than taken out of it whole.
    over = sorted((-d, n) for n, d in graph.degree() if d > cap)
    hubs = sorted(n for _d, n in over[: max(1, len(files) // HUB_SHARE)])
    rest = graph.subgraph(n for n in graph if n not in set(hubs))
    found = [set(c) for c in nx.community.louvain_communities(rest, weight="weight", seed=SEED)]
    # One-file communities (files with no links to other non-hub files) are grouped by folder instead.
    groups = [c for c in found if len(c) > 1]
    loose: dict[str, set[str]] = {}
    for c in found:
        if len(c) == 1:
            (path,) = c
            loose.setdefault(path.rsplit("/", 1)[0] if "/" in path else ".", set()).add(path)
    groups += [loose[k] for k in sorted(loose)]
    where = {path: i for i, c in enumerate(groups) for path in c}
    for hub in hubs:  # the cluster with the most weight to the hub, else a cluster of its own
        weight: Counter[int] = Counter()
        for other, data in graph[hub].items():
            if other in where:
                weight[where[other]] += data["weight"]
        if weight:
            best = min(weight.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        else:
            best = len(groups)
            groups.append(set())
        groups[best].add(hub)
        where[hub] = best
    return [g for g in groups if g]


def _new_id(subproject: str, members: Sequence[str], taken: set[str]) -> str:
    digest = hashlib.sha256(("\0".join([subproject, *members])).encode()).hexdigest()
    for size in range(10, len(digest) + 1):
        if (cid := "c" + digest[:size]) not in taken:
            return cid
    raise AssertionError("cluster id space exhausted")  # 64 hex digits never collide in practice


def cluster_files(
    subproject: str,
    files: Sequence[str],
    links: Sequence[tuple[str, str, int]],
    names: Mapping[str, Sequence[str]],
    previous: Sequence[Cluster] = (),
    taken: Iterable[str] = (),
    pinned: Sequence[Cluster] = (),
) -> list[Cluster]:
    """The clusters of one sub-project's files. ``links`` are (file, file, weight) within it, ``names``
    the symbol names of each file, ``previous`` the clusters it had (whose ids are kept by overlap),
    ``taken`` the ids other sub-projects use and ``pinned`` the clusters the user pinned: they keep
    their id and those of their files that still exist, and the other files are clustered without them."""
    present = set(files)
    fixed: list[tuple[str, list[str]]] = []
    held: set[str] = set()
    for pin in sorted(pinned, key=lambda c: c.id):
        members = sorted(set(pin.members) & present - held)
        if members:
            fixed.append((pin.id, members))
            held |= set(members)
    free = [f for f in files if f not in held]
    groups = [
        sorted(g) for g in _communities(free, [(a, b, n) for a, b, n in links if a not in held and b not in held])
    ]
    used = set(taken) | {cid for cid, _m in fixed}
    previous = [old for old in previous if old.id not in used]
    # Greedy matching by overlap, largest first, so a cluster that grows or shrinks keeps its id.
    pairs = sorted(
        (
            (len(set(g) & set(old.members)) / len(set(g) | set(old.members)), i, old.id)
            for i, g in enumerate(groups)
            for old in previous
            if set(g) & set(old.members)
        ),
        key=lambda p: (-p[0], p[1], p[2]),
    )
    ids: dict[int, str] = {}
    for share, i, old_id in pairs:
        if share >= KEEP_ID and i not in ids and old_id not in used:
            ids[i] = old_id
            used.add(old_id)
    out: list[Cluster] = []
    seen_names: Counter[str] = Counter()
    chosen = [(cid, members) for cid, members in fixed]
    for i, members in enumerate(groups):
        cid = ids.get(i) or _new_id(subproject, members, used)
        used.add(cid)
        chosen.append((cid, members))
    for cid, members in sorted(chosen, key=lambda e: (-len(e[1]), e[1][0])):
        folder = folder_of(members)
        name = _name(folder, members, names)
        seen_names[name] += 1
        if seen_names[name] > 1:
            name = f"{name} {seen_names[name]}"
        out.append(Cluster(cid, subproject, name, folder, tuple(members)))
    return out
