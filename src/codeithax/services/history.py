"""Symbol history (HIST-01, HIST-04; ADR-38): walk the workspace's git history into ``state.db`` and read
one symbol's timeline back, across renames and moves. Uncommitted changes per symbol and a symbol's diff
between two versions (HIST-02, HIST-03; ADR-54).

The walk reads git objects only and runs nothing of the project, so it needs no workspace trust. A
commit read once is never read again: each walk goes on from where the last one stopped.
"""

from __future__ import annotations

import difflib
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import SymbolId, SymbolIdError
from codeithax.history.source import MAX_BLOB, GitSource, HistoryError, blob_id, open_source
from codeithax.history.walker import Commit, compare, first_parents, folder_prefix, symbols_of, walk
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import adapter_for, default_adapters
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

WALK_LIMIT = 1000  # commits one walk reads when no limit is given
MAX_WALK_LIMIT = 100_000
BATCH = 50  # commits stored per transaction, so a cancelled walk keeps what it read


def check_limit(limit: int | None) -> int:
    if limit is None:
        return WALK_LIMIT
    if not 1 <= limit <= MAX_WALK_LIMIT:
        raise CodeIthaxError("bad_request", f"limit must be 1 to {MAX_WALK_LIMIT}")
    return limit


def walk_history(ws: Workspace, ctx: JobContext, limit: int) -> dict[str, Any]:
    """Read up to ``limit`` commits not read before, newest first, and store what each did to each
    symbol."""
    try:
        line = first_parents(ws.root)
    except HistoryError as e:
        raise JobFailed(str(e), "environment") from e
    forgotten = ws.store.keep_history([c.rev for c in line])  # commits rewritten or reset away since the last walk
    walked = ws.store.walked_commits()
    batch: list[Commit] = []
    commits = changes = 0

    def flush() -> None:
        ws.store.record_history(
            [(c.rev, c.parent, c.seq, c.time, c.author, c.message) for c in batch],
            [
                (ch.symbol_id, c.rev, ch.change, ch.old_symbol_id, ch.body_hash, ch.lines_added, ch.lines_removed)
                for c in batch
                for ch in c.changes
            ],
            now(),
        )
        batch.clear()

    try:
        for commit in walk(ws.root, default_adapters(), walked, limit, ctx.cancelled, line):
            batch.append(commit)
            commits += 1
            changes += len(commit.changes)
            if len(batch) >= BATCH:
                flush()
                ctx.progress(commits / limit, f"{commits} commits read")
    except HistoryError as e:
        raise JobFailed(str(e), "environment") from e
    finally:
        if batch:
            flush()
    return {
        "commits": commits,
        "changes": changes,
        "walked": len(walked) + commits,
        "forgotten": forgotten,
        "cancelled": ctx.cancelled(),
    }


def timeline(ws: Workspace, symbol_id: str, limit: int) -> dict[str, Any]:
    """One symbol's changes, newest first, followed back past renames and moves."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000")
    rows = ws.store.symbol_history(symbol_id, limit)
    return {
        "symbol_id": symbol_id,
        "walked": ws.store.walked_count(),
        "items": [
            {
                "rev": r.rev,
                "time": r.rev_time,
                "author": r.author,
                "message": r.message,
                "change": r.change,
                "symbol_id": r.symbol_id,
                "old_symbol_id": r.old_symbol_id,
                "lines_added": r.lines_added,
                "lines_removed": r.lines_removed,
            }
            for r in rows
        ],
    }


MAX_CHANGES = 5000  # uncommitted symbol changes one answer lists


def _on_disk(root: Path, rel: str) -> tuple[bool, bytes | None]:
    """Whether a workspace file is there now, and its bytes: None when it is gone, or there but not read
    (a link, a link on the way out of the workspace, not a regular file, too large to parse, unreadable)."""
    path = root / rel
    try:
        if not path.exists() and not path.is_symlink():
            return False, None
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            return True, None
        if not path.is_file() or path.stat().st_size > MAX_BLOB:
            return True, None
        return True, path.read_bytes()
    except OSError:
        return True, None


def _same(a: bytes, b: bytes) -> bool:
    """One content, whatever line endings checkout gave it (``core.autocrlf``)."""
    return a == b or a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def uncommitted(ws: Workspace, path_prefix: str = "", limit: int = 1000) -> dict[str, Any]:
    """What the working folder changed against HEAD, per symbol (HIST-02, ADR-54): each file the index
    reads or HEAD holds under ``path_prefix`` whose content differs from HEAD's, both versions parsed and
    their symbols compared as the walker compares a commit's. Reads git objects and the files only:
    never ``git status``, which can run a repository's filters."""
    if not 1 <= limit <= MAX_CHANGES:
        raise CodeIthaxError("bad_request", f"limit must be 1 to {MAX_CHANGES}")
    adapters = default_adapters()
    rules = IgnoreRules(ws.root)
    try:
        source = open_source(ws.root)
    except HistoryError as e:
        raise CodeIthaxError("bad_request", str(e)) from e
    try:
        head = source.head()
        prefix = folder_prefix(ws.root, source)
        tree = (source.tree("HEAD") or {}) if head else {}
        committed = {p[len(prefix) :]: oid for p, oid in tree.items() if p.startswith(prefix)}
        modules = tuple(p for p, oid in committed.items() if not oid)  # submodule folders: their files are theirs
        paths = sorted(
            p
            for p in set(committed) | ws.store.indexed_paths()
            if p.startswith(path_prefix)
            and not p.startswith(modules)
            and not rules.ignored(p)
            and adapter_for(Path(p).name, adapters)
        )
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        for rel in paths:
            there, now_ = _on_disk(ws.root, rel)
            oid = committed.get(rel)
            if there and now_ is None:
                continue  # on disk but not read (too large, a link, unreadable): not taken for deleted
            if oid is not None and now_ is not None and blob_id(now_, oid) == oid:
                continue  # unchanged: no git object read, nothing parsed
            then = source.blob(oid) if oid is not None else b""
            if then is None or (now_ is not None and _same(then, now_)):
                continue  # HEAD's side cannot be read (too large, binary), or only line endings differ
            ad = adapter_for(Path(rel).name, adapters)
            assert ad is not None
            old_syms = symbols_of(rel, then, ad) if oid is not None else {}
            new_syms = symbols_of(rel, now_, ad) if now_ is not None else {}
            if old_syms is None or new_syms is None:
                continue
            before.update(old_syms)
            after.update(new_syms)
        # all changed files at once, as the walker compares a commit: a symbol moved to another file pairs
        changes = compare(before, after)
        where = {sid: s.path for sid, s in (before | after).items()}
        items = [
            {
                "symbol_id": c.symbol_id,
                "path": where[c.symbol_id],
                "change": c.change,
                "old_symbol_id": c.old_symbol_id,
                "lines_added": c.lines_added,
                "lines_removed": c.lines_removed,
            }
            for c in changes
        ]
        items.sort(key=lambda i: (i["path"], i["symbol_id"]))
        files = len({i["path"] for i in items} | {where[i["old_symbol_id"]] for i in items if i["old_symbol_id"]})
    except HistoryError as e:
        raise CodeIthaxError("bad_request", str(e)) from e
    finally:
        source.close()
    return {"head": head, "files": files, "total": len(items), "truncated": len(items) > limit, "items": items[:limit]}


def _version(ws: Workspace, source: GitSource, prefix: str, rev: str | None, ids: list[str]) -> dict[str, Any] | None:
    """The first of ``ids`` (the symbol's ID, then the ones it had before) found in its file at ``rev``
    (None: the working folder): its ID, path, first line and lines."""
    tree = None if rev is None else source.tree(rev)
    if rev is not None and tree is None:
        raise CodeIthaxError("bad_request", f"no commit {rev}")
    adapters = default_adapters()
    for sid in ids:
        try:
            path = SymbolId.parse(sid).path
        except SymbolIdError:
            continue
        ad = adapter_for(Path(path).name, adapters)
        if ad is None:
            continue
        if tree is None:
            data = _on_disk(ws.root, path)[1]
        else:
            oid = tree.get(prefix + path)
            data = source.blob(oid) if oid is not None else None
        syms = symbols_of(path, data, ad) if data is not None else None
        if syms and sid in syms:
            s = syms[sid]
            return {"symbol_id": sid, "path": path, "start_line": s.start_line, "lines": list(s.lines)}
    return None


def _side(version: dict[str, Any] | None, rev: str | None) -> dict[str, Any]:
    if version is None:
        return {"rev": rev, "symbol_id": None, "path": None, "start_line": None, "text": None}
    keep = {k: version[k] for k in ("symbol_id", "path", "start_line")}
    return {"rev": rev, **keep, "text": "\n".join(version["lines"])}


def diff(
    ws: Workspace, symbol_id: str, from_rev: str = "HEAD", to_rev: str | None = None, old_ids: Sequence[str] = ()
) -> dict[str, Any]:
    """A symbol's text at two versions and the line diff between them (HIST-03, ADR-54): ``from_rev`` and
    ``to_rev`` are HEAD, HEAD~N or a commit id; ``to_rev`` None is the working folder. At each version
    the symbol is looked up by its ID, then by the IDs its timeline says it had before (renames and
    moves). A side where it is not found is empty: the diff then adds or removes it whole."""
    try:
        SymbolId.parse(symbol_id)
    except SymbolIdError as e:
        raise CodeIthaxError("bad_request", str(e)) from e
    if len(old_ids) > 20:
        raise CodeIthaxError("bad_request", "at most 20 old IDs")
    for given in old_ids:
        try:
            SymbolId.parse(given)
        except SymbolIdError as e:
            raise CodeIthaxError("bad_request", str(e)) from e
    ids = [symbol_id, *(s for s in dict.fromkeys(old_ids) if s != symbol_id)]
    for row in ws.store.symbol_history(symbol_id, 200):
        for sid in (row.symbol_id, row.old_symbol_id):
            if sid and sid not in ids:
                ids.append(sid)
    try:
        source = open_source(ws.root)
    except HistoryError as e:
        raise CodeIthaxError("bad_request", str(e)) from e
    try:
        prefix = folder_prefix(ws.root, source)
        old = _version(ws, source, prefix, from_rev, ids)
        new = _version(ws, source, prefix, to_rev, ids)
    except HistoryError as e:
        raise CodeIthaxError("bad_request", str(e)) from e
    finally:
        source.close()
    a, b = (old or {}).get("lines", []), (new or {}).get("lines", [])
    text = list(difflib.unified_diff(a, b, f"{from_rev}", to_rev or "working", lineterm="", n=3))
    return {
        "symbol_id": symbol_id,
        "old": _side(old, from_rev),
        "new": _side(new, to_rev),
        "diff": "\n".join(text),
        "lines_added": sum(1 for x in text[2:] if x.startswith("+")),  # after the two header lines
        "lines_removed": sum(1 for x in text[2:] if x.startswith("-")),
    }


MAX_WINDOW = 10_000  # commits a hotspot window spans at most


def hotspots(ws: Workspace, commits: int = 500, path_prefix: str = "", limit: int = 50) -> dict[str, Any]:
    """Symbols that change often and are large (HIST-05, ADR-55): over the newest ``commits`` walked
    commits, each indexed symbol the walker tracks (ADR-38) scores its number of changes (renames and
    moves counted toward the symbol as it is named now) times its lines in the index now. Reads the
    stored history only: a history walk must have run."""
    if not 1 <= commits <= MAX_WINDOW:
        raise CodeIthaxError("bad_request", f"commits must be 1 to {MAX_WINDOW}")
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000")
    # Walk back commit by commit, keeping which symbol, by the ID it has now, each ID belonged to at that
    # point ("" for a symbol deleted later). An ID first met belongs to itself. Going back past a commit:
    # an added ID, or one a rename or move entered, belonged to no symbol of this lineage before it ("");
    # a deleted ID belonged to a symbol that is gone (""); a rename's old ID belonged to the renamed
    # symbol. All rows of one commit see the ownership as it was after that commit (a swap is two renames).
    owner: dict[str, str] = {}
    counts: dict[str, list[Any]] = {}  # ID now -> [changes, churn, last change time]
    for _, group in groupby(ws.store.recent_changes(commits), key=lambda r: r[0]):
        rows = list(group)
        before: dict[str, str] = {}
        for _, sid, change, old, when, churn in rows:
            name = owner.get(sid, sid)
            if change == "deleted":
                before[sid] = ""
                continue
            if name:
                c = counts.setdefault(name, [0, 0, when])
                c[0] += 1
                c[1] += churn
            if change in ("added", "renamed", "moved"):
                before.setdefault(sid, "")  # the ID was another symbol's before it came in
            if change in ("renamed", "moved") and old:
                before[old] = name
        owner.update(before)
    found = [s for s in ws.store.symbols_by_id(counts) if s.path.startswith(path_prefix)]
    items = sorted(
        (
            {
                "symbol_id": s.id,
                "kind": s.kind,
                "path": s.path,
                "start_line": s.start_line,
                "lines": s.end_line - s.start_line + 1,
                "changes": counts[s.id][0],
                "churn": counts[s.id][1],
                "last_changed": counts[s.id][2],
                "score": counts[s.id][0] * (s.end_line - s.start_line + 1),
            }
            for s in found
        ),
        key=lambda i: (-i["score"], -i["changes"], i["symbol_id"]),
    )
    return {"walked": ws.store.walked_count(), "commits": commits, "total": len(items), "items": items[:limit]}
