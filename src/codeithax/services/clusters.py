"""Module clusters for the overview (ADPT-01, ADR-43): computed on request, per sub-project, only when
that sub-project's files or links changed since they were stored."""

from __future__ import annotations

import threading
from collections import Counter
from typing import Any

from codeithax.core.models import Confidence, EdgeKind
from codeithax.graph.clusters import Cluster, cluster_files, input_key
from codeithax.store.repo import ClusterRow, Store

KINDS = (EdgeKind.CALLS, EdgeKind.IMPORTS, EdgeKind.INHERITS)  # as the module graph counts them
_LOCK = threading.Lock()  # one computation at a time; a second caller then finds them stored


def ensure(store: Store) -> list[ClusterRow]:
    """The clusters of every sub-project, computed again for the sub-projects whose input changed.

    Input: the files with facts and their links (calls, imports, inherits; low confidence and up;
    disputed edges left out), within one sub-project. Its digest is stored with the clusters.
    """
    with _LOCK:
        with store.snapshot():
            subs = store.file_subprojects()
            links = store.file_links(KINDS, Confidence.LOW)
            stored = store.clusters()
        files: dict[str, list[str]] = {}
        for path, sub in sorted(subs.items()):
            files.setdefault(sub, []).append(path)
        weights: dict[str, Counter[tuple[str, str]]] = {}
        for a, b, _kind, n, _disputed in links:
            if a in subs and subs.get(b) == subs[a]:
                weights.setdefault(subs[a], Counter())[(a, b)] += n
        names: dict[str, list[str]] | None = None
        out: list[ClusterRow] = []
        for sub, paths in sorted(files.items()):
            sub_links = sorted((a, b, n) for (a, b), n in weights.get(sub, Counter()).items())
            key = input_key(paths, sub_links)
            old = [c for c in stored if c.subproject == sub]
            if old and all(c.input_key == key for c in old):
                out += old
                continue
            if names is None:
                names = store.symbol_names_by_file()
            taken = {c.id for c in stored if c.subproject != sub} | {c.id for c in out}
            previous = [Cluster(c.id, c.subproject, c.name, c.folder, c.members) for c in old]
            rows = [
                ClusterRow(c.id, sub, c.name, c.folder, c.members, key)
                for c in cluster_files(sub, paths, sub_links, names, previous, taken)
            ]
            store.replace_clusters(sub, rows)
            out += rows
        if {c.subproject for c in stored} - set(files):
            store.drop_clusters_except(set(files))
        return out


def of_files(rows: list[ClusterRow]) -> dict[str, str]:
    """Path -> id of the cluster it is in."""
    return {path: c.id for c in rows for path in c.members}


def listing(store: Store, prefix: str) -> dict[str, Any]:
    """The clusters with a file under ``prefix`` (all for ''), largest first, with their members."""
    rows = ensure(store)
    with store.snapshot():
        sizes = store.symbol_counts()

    def under(path: str) -> bool:
        return not prefix or path == prefix or path.startswith(prefix + "/")

    out: list[dict[str, Any]] = [
        {
            "id": c.id,
            "name": c.name,
            "subproject": c.subproject,
            "folder": c.folder,
            "files": len(c.members),
            "symbols": sum(sizes.get(p, 0) for p in c.members),
            "members": list(c.members),
        }
        for c in rows
        if any(under(p) for p in c.members)
    ]
    out.sort(key=lambda c: (-c["files"], c["id"]))
    return {"path_prefix": prefix, "clusters": out}
