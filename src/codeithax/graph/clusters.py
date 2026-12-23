"""Module clusters: groups of files that depend on each other more than on the rest (ADPT-01, ADR-43).

Louvain community detection (networkx, BSD) on the file graph of one sub-project, edges weighted by
the symbol-level dependencies they stand for. The same input always gives the same clusters (a fixed
seed and a sorted graph), a cluster keeps its id while most of its files stay together, and its name
is the folder most of its code is in and the file most of its links meet at. Pure functions: the services layer
reads the index and stores the result.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import networkx as nx

SEED = 7
# A file linked to more files than this is a hub (a shared header or helper module): it is left out of
# community detection, which it slows down and blurs, and joins the cluster it depends on most.
MIN_HUB_DEGREE = 50
HUB_SHARE = 50  # ... or more than 1 file in 50 of the sub-project, whichever is more
KEEP_ID = 0.5  # a new cluster takes an old id when they share at least half of their files (Jaccard)
RULES = b"2"  # part of every digest: raise it when the same input should give other clusters or names
# A folder of one of these names says where code is, not what it is: its parent names the cluster.
_PLACES = frozenset({"src", "lib", "include", "packages", "test", "tests", "__tests__"})
_ASIDE = re.compile(r"(^|/)(tests?|__tests__|fixtures)/|(^|/)test_[^/]*$|_test\.[^/.]*$|\.(test|spec)\.[^/]*$")
_FRONTS = re.compile(r"^(__init__|__main__|index|mod)\.")  # files that stand for their folder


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
    pinned: Iterable[Cluster] = (),
) -> str:
    """A digest of one sub-project's clustering input: its files, weighted links and its pinned
    clusters. The clusters of a sub-project are computed again only when this changes."""
    h = hashlib.sha256(RULES + b"\1")
    files = sorted(files)
    for f in files:
        h.update(f.encode() + b"\0")
    h.update(b"\1")
    for a, b, n in sorted(links):
        h.update(f"{a}\0{b}\0{n}\0".encode())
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


def _home(members: Sequence[str]) -> str:
    """The deepest folder that holds more than half of the members ('' for the root)."""
    here: list[str] = []
    while True:
        inside = [m.split("/") for m in members]
        inside = [p for p in inside if p[: len(here)] == here and len(p) > len(here) + 1]
        counts = Counter(p[len(here)] for p in inside)
        name, n = min(counts.items(), key=lambda kv: (-kv[1], kv[0]), default=("", 0))
        if n * 2 <= len(members):
            return "/".join(here)
        here.append(name)


def _name(members: Sequence[str], links: Sequence[tuple[str, str, int]]) -> str:
    """The folder most of the members are in and the file the most links between them meet at: places a
    reader knows from the file tree. Tests and samples count only when there is nothing else, and a file
    that stands for its folder (``__init__.py``, ``index.ts``) only when it is alone."""
    own = [m for m in members if not _ASIDE.search(m)] or list(members)
    parts = [p for p in _home(own).split("/") if p]
    while len(parts) > 1 and parts[-1] in _PLACES:
        parts.pop()
    inside, weight = set(members), Counter[str]()
    for a, b, n in links:
        if a != b and a in inside and b in inside:
            weight[a] += n
            weight[b] += n
    named = [m for m in own if not _FRONTS.match(m.rsplit("/", 1)[-1])] or own
    central = min(named, key=lambda m: (-weight[m], m)).rsplit("/", 1)[-1]
    return f"{parts[-1]}: {central}" if parts else central


def _join_loose(loose: Iterable[str], groups: list[set[str]]) -> None:
    """Put each file with no links into the group that has the most files in its folder, else in the
    nearest folder above it that has any; the ones with no such group are grouped by folder."""
    counts: dict[str, Counter[int]] = {}
    for i, group in enumerate(groups):
        for path in group:
            folder = path
            while "/" in folder:
                folder = folder.rsplit("/", 1)[0]
                counts.setdefault(folder, Counter())[i] += 1
    alone: dict[str, set[str]] = {}
    for path in sorted(loose):
        folder = path
        while "/" in folder:
            folder = folder.rsplit("/", 1)[0]
            if folder in counts:
                groups[min(counts[folder].items(), key=lambda kv: (-kv[1], kv[0]))[0]].add(path)
                break
        else:
            alone.setdefault(path.rsplit("/", 1)[0] if "/" in path else ".", set()).add(path)
    groups += [alone[k] for k in sorted(alone)]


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
    # In an order of their own, so that joining by count breaks ties the same way each time.
    groups = sorted((c for c in found if len(c) > 1), key=min)
    # One-file communities (files with no links to other non-hub files) say nothing on a map of groups:
    # those linked only to hubs are grouped by folder, or go with their hub when alone in it.
    loose = sorted(path for c in found if len(c) == 1 for path in c)
    by_folder: dict[str, set[str]] = {}
    for path in loose:
        if graph[path]:
            by_folder.setdefault(path.rpartition("/")[0], set()).add(path)
    groups += [by_folder[k] for k in sorted(by_folder) if len(by_folder[k]) > 1]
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
    for path in (next(iter(g)) for _k, g in sorted(by_folder.items()) if len(g) == 1):
        groups[where[min(graph[path], key=lambda h: (-graph[path][h]["weight"], h))]].add(path)
    _join_loose((path for path in loose if not graph[path]), groups)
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
    previous: Sequence[Cluster] = (),
    taken: Iterable[str] = (),
    pinned: Sequence[Cluster] = (),
) -> list[Cluster]:
    """The clusters of one sub-project's files. ``links`` are (file, file, weight) within it,
    ``previous`` the clusters it had (whose ids are kept by overlap), ``taken`` the ids other sub-projects
    use and ``pinned`` the clusters the user pinned: they keep their id and those of their files that
    still exist, and the other files are clustered without them."""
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
        name = _name(members, links)
        seen_names[name] += 1
        if seen_names[name] > 1:
            name = f"{name} {seen_names[name]}"
        out.append(Cluster(cid, subproject, name, folder, tuple(members)))
    return out
