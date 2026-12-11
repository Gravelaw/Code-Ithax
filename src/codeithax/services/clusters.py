"""Module clusters for the overview (ADPT-01, ADR-43): computed on request, per sub-project, only when
that sub-project's files, links, symbol names or pins changed since they were stored. The user's renames
and pins live in state.db (ADR-47) and are applied here."""

from __future__ import annotations

import dataclasses
import threading
import weakref
from collections import Counter
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.graph.clusters import KEEP_ID, Cluster, cluster_files, input_key
from codeithax.store.repo import ClusterOverride, ClusterRow, Store

KINDS = (EdgeKind.CALLS, EdgeKind.IMPORTS, EdgeKind.INHERITS)  # as the module graph counts them
_LOCKS: weakref.WeakKeyDictionary[Store, threading.RLock] = weakref.WeakKeyDictionary()
_LOCKS_LOCK = threading.Lock()
NAME_MAX = 200


def _lock(store: Store) -> threading.RLock:
    """One computation or change at a time per store; a second caller then finds them stored. Reentrant,
    so a change computes the clusters and writes its override under one hold."""
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(store, threading.RLock())


def _overlap(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def ensure(store: Store) -> list[ClusterRow]:
    """The clusters of every sub-project, computed again for the sub-projects whose input changed.

    Input: the files with facts and their links (calls, imports, inherits; low confidence and up;
    disputed edges left out), within one sub-project. Its digest is stored with the clusters.
    """
    with _lock(store):
        with store.snapshot():
            subs = store.file_subprojects()
            links = store.file_links(KINDS, Confidence.LOW)
            stored = store.clusters()
            names = store.symbol_names_by_file()
            overrides = store.cluster_overrides()
            files: dict[str, list[str]] = {}
            for path, sub in sorted(subs.items()):
                files.setdefault(sub, []).append(path)
            weights: dict[str, Counter[tuple[str, str]]] = {}
            for a, b, _kind, n, _disputed in links:
                if a in subs and subs.get(b) == subs[a]:
                    weights.setdefault(subs[a], Counter())[(a, b)] += n
            inputs = {
                sub: (paths, sorted((a, b, n) for (a, b), n in weights.get(sub, Counter()).items()))
                for sub, paths in files.items()
            }
            pins: dict[str, list[Cluster]] = {}
            for o in overrides:
                if o.pinned:
                    pins.setdefault(o.subproject, []).append(Cluster(o.id, o.subproject, "", "", o.members))
            keys = {
                sub: input_key(paths, sub_links, {p: names.get(p, ()) for p in paths}, pins.get(sub, ()))
                for sub, (paths, sub_links) in inputs.items()
            }
            current = {
                sub
                for sub in inputs
                if (old := [c for c in stored if c.subproject == sub]) and all(c.input_key == keys[sub] for c in old)
            }
        out: list[ClusterRow] = []
        for sub, (paths, sub_links) in sorted(inputs.items()):
            old = [c for c in stored if c.subproject == sub]
            if sub in current:
                out += old
                continue
            taken = {c.id for c in stored if c.subproject != sub} | {c.id for c in out}
            previous = [Cluster(c.id, c.subproject, c.name, c.folder, c.members) for c in old]
            rows = [
                ClusterRow(c.id, sub, c.name, c.folder, c.members, keys[sub])
                for c in cluster_files(sub, paths, sub_links, names, previous, taken, pins.get(sub, ()))
            ]
            store.replace_clusters(sub, rows)
            out += rows
        if {c.subproject for c in stored} - set(files):
            store.drop_clusters_except(set(files))
        return _apply(store, out, overrides)


def _apply(store: Store, rows: list[ClusterRow], overrides: list[ClusterOverride]) -> list[ClusterRow]:
    """The user's names and pins on the computed clusters. A pinned cluster keeps its id, and so does a
    renamed one while a cluster has it; otherwise a rename goes to the cluster that shares most of its
    files (at least half, as ids are kept) and moves with it. A rename that matches no cluster is kept,
    unshown, until one does."""
    by_id = {r.id: i for i, r in enumerate(rows)}
    claimed: set[int] = set()
    out = list(rows)
    # First every override whose cluster kept its id, then renames by the files they share.
    first = [o for o in overrides if o.id in by_id]
    rest = sorted((o for o in overrides if o.id not in by_id and not o.pinned), key=lambda o: o.id)
    for o in [*sorted(first, key=lambda o: o.id), *rest]:
        if o.id in by_id:
            i: int | None = by_id[o.id]
        else:
            best = max(
                (
                    (_overlap(o.members, r.members), -j)
                    for j, r in enumerate(rows)
                    if r.subproject == o.subproject and j not in claimed
                ),
                default=(0.0, 0),
            )
            i = -best[1] if best[0] >= KEEP_ID else None
        if i is None or i in claimed:
            continue
        claimed.add(i)
        r = rows[i]
        out[i] = dataclasses.replace(r, name=o.name or r.name, auto_name=r.name if o.name else "", pinned=o.pinned)
        if (o.id, o.members) != (r.id, r.members) and not any(x.id == r.id for x in overrides if x is not o):
            store.put_cluster_override(dataclasses.replace(o, id=r.id, members=r.members), replaces=o.id)
    return out


def change(store: Store, cluster_id: str, name: str | None = None, pinned: bool | None = None) -> ClusterRow:
    """Rename a cluster (``name``; '' gives back the computed name) or pin or unpin it (``pinned``)."""
    if name is not None:
        name = " ".join(name.split())
        if len(name) > NAME_MAX:
            raise CodeIthaxError("bad_request", f"a cluster name has at most {NAME_MAX} characters")
    with _lock(store):  # the override is read under the same hold as the clusters it was applied to
        row = next((r for r in ensure(store) if r.id == cluster_id), None)
        if row is None:
            raise CodeIthaxError("not_found", f"no cluster {cluster_id!r}")
        old = next((o for o in store.cluster_overrides() if o.id == cluster_id), None)
        new = ClusterOverride(
            cluster_id,
            row.subproject,
            (old.name if old else None) if name is None else (name or None),
            (old.pinned if old else False) if pinned is None else pinned,
            row.members,
        )
        store.put_cluster_override(new)
        return next(r for r in ensure(store) if r.id == cluster_id)


def stored(store: Store) -> list[ClusterRow]:
    """The clusters as last computed, without computing them again: to tag file and folder nodes."""
    return store.clusters()


def of_files(rows: list[ClusterRow]) -> dict[str, str]:
    """Path -> id of the cluster it is in."""
    return {path: c.id for c in rows for path in c.members}


def _out(c: ClusterRow, sizes: dict[str, int]) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "auto_name": c.auto_name or c.name,
        "renamed": bool(c.auto_name),
        "pinned": c.pinned,
        "subproject": c.subproject,
        "folder": c.folder,
        "files": len(c.members),
        "symbols": sum(sizes.get(p, 0) for p in c.members),
        "members": list(c.members),
    }


def listing(store: Store, prefix: str) -> dict[str, Any]:
    """The clusters with a file under ``prefix`` (all for ''), largest first, with their members."""
    rows = ensure(store)
    with store.snapshot():
        sizes = store.symbol_counts()

    def under(path: str) -> bool:
        return not prefix or path == prefix or path.startswith(prefix + "/")

    out = [_out(c, sizes) for c in rows if any(under(p) for p in c.members)]
    out.sort(key=lambda c: (-c["files"], c["id"]))
    return {"path_prefix": prefix, "clusters": out}


def update(store: Store, cluster_id: str, name: str | None = None, pinned: bool | None = None) -> dict[str, Any]:
    """Rename, pin or unpin one cluster; the cluster as it now is."""
    row = change(store, cluster_id, name, pinned)
    with store.snapshot():
        sizes = store.symbol_counts()
    return _out(row, sizes)
