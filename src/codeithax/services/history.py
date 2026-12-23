"""Symbol history (HIST-01, HIST-04; ADR-38): walk the workspace's git history into ``state.db`` and read
one symbol's timeline back, across renames and moves. Uncommitted changes per symbol and a symbol's diff
between two versions (HIST-02, HIST-03; ADR-54).

The walk reads git objects only and runs nothing of the project, so it needs no workspace trust. A
commit read once is never read again: each walk goes on from where the last one stopped.
"""

from __future__ import annotations

import difflib
import sys
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Any

import pygit2

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import SymbolId, SymbolIdError
from codeithax.core.models import SymbolKind
from codeithax.history.graph import FileEdge, edges_from, extract
from codeithax.history.source import GitSource, HistoryError, NoRepositoryError, blob_id, blob_limit, open_source
from codeithax.history.walker import Commit, compare, first_parents, folder_prefix, symbols_from, symbols_of, walk
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import adapter_for, default_adapters
from codeithax.index.resolver import MODULE_NAMERS, MODULE_SPACES, ModuleIndex
from codeithax.lang.notebook import source_text
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.services import trend
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

WALK_LIMIT = 1000  # commits one walk reads when no limit is given
MAX_WALK_LIMIT = 100_000
BATCH = 50  # commits stored per transaction, so a cancelled walk keeps what it read


def _refused(e: HistoryError) -> CodeIthaxError:
    """What a request that needs history answers: ``not_git`` where there is no repository to read."""
    return CodeIthaxError("not_git" if isinstance(e, NoRepositoryError) else "bad_request", str(e))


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
        "trend": trend.fill_past(ws, ctx, line),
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


# Names a file has that are not its own code's: they say nothing about what the project defines.
_NOT_OWN = frozenset({SymbolKind.IMPORT, SymbolKind.MODULE})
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
        if not path.is_file() or path.stat().st_size > blob_limit(rel):
            return True, None
        return True, path.read_bytes()
    except OSError:
        return True, None


def _unread_change(root: Path, rel: str, oid: str | None, source: GitSource) -> bool:
    """Whether a file on disk that ``_on_disk`` did not read differs from HEAD's ``oid``: too large to parse,
    it is still hashed. A link where HEAD holds a file changed; one HEAD holds as a link too, or not at all
    (``GitSource.tree`` leaves links out), is not reported: the file it leads to is compared on its own."""
    path = root / rel
    if oid is None:
        return not path.is_symlink()
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        return True
    try:
        now_ = path.read_bytes() if path.is_file() else None
    except OSError:
        return True
    if now_ is None or blob_id(now_, oid) == oid:
        return now_ is None
    then = source.blob(oid, sys.maxsize)
    return then is None or not _same(then, now_)


def _same(a: bytes, b: bytes) -> bool:
    """One content, whatever line endings checkout gave it (``core.autocrlf``)."""
    return a == b or a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


@dataclass
class _Edited:
    """A file whose content differs from HEAD's: ``then`` None is a new file, ``now`` None a deleted one;
    both None one that changed but could not be read."""

    rel: str
    then: bytes | None = None
    now: bytes | None = None


def _edited(ws: Workspace, source: GitSource, path_prefix: str, only: Collection[str] | None) -> Iterator[_Edited]:
    """Each file the index reads or HEAD holds under ``path_prefix`` whose content differs from HEAD's (line
    endings aside), in path order. Reads git objects and the files only: never ``git status``, which can run a
    repository's filters."""
    adapters = default_adapters()
    rules = IgnoreRules(ws.root)
    prefix = folder_prefix(ws.root, source)
    tree = (source.tree("HEAD") or {}) if source.head() else {}
    committed = {p[len(prefix) :]: oid for p, oid in tree.items() if p.startswith(prefix)}
    modules = tuple(p for p, oid in committed.items() if not oid)  # submodule folders: their files are theirs
    paths = sorted(
        p
        for p in set(committed) | ws.store.indexed_paths()
        if p.startswith(path_prefix)
        and (only is None or p in only)
        and not p.startswith(modules)
        and not rules.ignored(p)
        and adapter_for(Path(p).name, adapters)
    )
    for rel in paths:
        there, now_ = _on_disk(ws.root, rel)
        oid = committed.get(rel)
        if not there and oid is None:
            continue  # indexed, gone since and never committed: nothing changed against HEAD
        if there and now_ is None:  # too large, a link, unreadable: not taken for deleted
            if _unread_change(ws.root, rel, oid, source):
                yield _Edited(rel)
            continue
        if oid is not None and now_ is not None and blob_id(now_, oid) == oid:
            continue  # unchanged: no git object read, nothing parsed
        then = source.blob(oid, blob_limit(rel)) if oid is not None else None
        if oid is not None and then is None:  # HEAD's side is too large or binary; deleted since, it changed too
            whole = source.blob(oid, sys.maxsize) if now_ is not None else None
            if whole is None or now_ is None or not _same(whole, now_):
                yield _Edited(rel)
            continue
        if now_ is not None and _same(then or b"", now_):
            continue  # only line endings differ
        yield _Edited(rel, then, now_)


def _new_side(then: bytes, now_: bytes) -> set[int]:
    """The lines of ``now_`` a change touches: each added or replaced line, and the lines either side of a
    removal, so that one at the end of a function still names the function (as impact.parse_diff reads a diff)."""
    out: set[int] = set()
    a, b = (x.replace(b"\r\n", b"\n") for x in (then, now_))
    last = len(b.splitlines())
    # As text whatever is in it: a NUL byte must not make the change disappear.
    for hunk in pygit2.Patch.create_from(a, b, flag=pygit2.enums.DiffOption.FORCE_TEXT, context_lines=0).hunks:
        at = hunk.new_start
        out |= set(range(at, at + hunk.new_lines)) if hunk.new_lines else {n for n in (at, at + 1) if 1 <= n <= last}
    return out


def uncommitted_lines(ws: Workspace) -> tuple[dict[str, set[int]], list[str]]:
    """The working folder's changes against HEAD as impact.parse_diff gives a diff's: path -> the lines
    changed, ``{0}`` for a file that is new, deleted or left empty (every symbol it has or had); and the paths
    that changed but could not be read."""
    lines: dict[str, set[int]] = {}
    unread: list[str] = []
    try:
        source = open_source(ws.root)
    except HistoryError as e:
        raise _refused(e) from e
    try:
        for f in _edited(ws, source, "", None):
            if f.then is None and f.now is None:
                unread.append(f.rel)
                continue
            # As the index reads them: a notebook's lines are those of its code cells (ADR-61).
            then, now_ = (source_text(f.rel, x) if x is not None else None for x in (f.then, f.now))
            if then != now_:  # the same: only a notebook's outputs or prose changed
                lines[f.rel] = _new_side(then, now_) if then and now_ else {0}
    except HistoryError as e:
        raise _refused(e) from e
    finally:
        source.close()
    return lines, unread


def uncommitted(
    ws: Workspace, path_prefix: str = "", limit: int = 1000, only: Collection[str] | None = None
) -> dict[str, Any]:
    """What the working folder changed against HEAD, per symbol (HIST-02, ADR-54): each file the index
    reads or HEAD holds under ``path_prefix`` whose content differs from HEAD's, both versions parsed and
    their symbols compared as the walker compares a commit's. ``elsewhere`` lists the changed files none of
    whose functions or classes changed (a constant, an import, module code), so an edit never reads as no
    change; ``unread`` those that changed but could not be read or parsed. ``only`` keeps to those files.
    Reads git objects and the files only (``_edited``)."""
    if not 1 <= limit <= MAX_CHANGES:
        raise CodeIthaxError("bad_request", f"limit must be 1 to {MAX_CHANGES}")
    adapters = default_adapters()
    try:
        source = open_source(ws.root)
    except HistoryError as e:
        raise _refused(e) from e
    try:
        head = source.head()
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        changed_files: set[str] = set()
        unread: list[str] = []
        for f in _edited(ws, source, path_prefix, only):
            ad = adapter_for(Path(f.rel).name, adapters)
            assert ad is not None
            old_syms = symbols_of(f.rel, f.then, ad) if f.then is not None else {}
            new_syms = symbols_of(f.rel, f.now, ad) if f.now is not None else {}
            if (f.then is None and f.now is None) or old_syms is None or new_syms is None:
                unread.append(f.rel)
                continue
            changed_files.add(f.rel)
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
        with_symbols = {i["path"] for i in items} | {where[i["old_symbol_id"]] for i in items if i["old_symbol_id"]}
    except HistoryError as e:
        raise _refused(e) from e
    finally:
        source.close()
    elsewhere = sorted(changed_files - with_symbols)
    lists = (items, elsewhere, unread)
    return {
        "head": head,
        "files": len(with_symbols),
        "total": len(items),
        "truncated": any(len(x) > limit for x in lists),
        "items": items[:limit],
        "elsewhere": elsewhere[:limit],
        "elsewhere_total": len(elsewhere),
        "unread": unread[:limit],
        "unread_total": len(unread),
    }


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
            data = source.blob(oid, blob_limit(path)) if oid is not None else None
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
        raise _refused(e) from e
    try:
        prefix = folder_prefix(ws.root, source)
        old = _version(ws, source, prefix, from_rev, ids)
        new = _version(ws, source, prefix, to_rev, ids)
    except HistoryError as e:
        raise _refused(e) from e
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


MAX_GRAPH_FILES = 500  # changed files one graph comparison reads at most


def graph_changes(
    ws: Workspace,
    from_rev: str = "HEAD~1",
    to_rev: str | None = "HEAD",
    path_prefix: str = "",
    limit: int = 1000,
    include_outside: bool = False,
) -> dict[str, Any]:
    """Edges added and removed between two versions (HIST-06, ADR-56): ``from_rev`` and ``to_rev`` are
    HEAD, HEAD~N or a commit id (``to_rev`` None: the working folder). Only files that differ are read,
    both versions parsed with the index's adapters; an edge is its source symbol, kind and target, the
    target named by its ID when the file defines it or the index holds one symbol of that name, else by
    the name used. A symbol renamed or moved between the versions keeps its edges (its old ID is read
    as its new one), so only what its code changed shows. Calls, reads and writes of a name that nothing in
    the project has (`len`, `x.append`, a library's) are counted in ``outside``, and listed only with
    ``include_outside``: in most changes they hide the edges of the project's own code."""
    if not 1 <= limit <= MAX_CHANGES:
        raise CodeIthaxError("bad_request", f"limit must be 1 to {MAX_CHANGES}")
    if to_rev == "working":
        to_rev = None
    adapters = default_adapters()
    rules = IgnoreRules(ws.root)
    try:
        source = open_source(ws.root)
    except HistoryError as e:
        raise _refused(e) from e
    try:
        prefix = folder_prefix(ws.root, source)

        def files(rev: str | None) -> dict[str, str | None]:
            if rev is None:  # the working folder: what HEAD and the index know of
                head = source.tree("HEAD") or {}
                known = {p[len(prefix) :] for p, oid in head.items() if p.startswith(prefix) and oid}
                return {p: None for p in known | ws.store.indexed_paths()}
            tree = source.tree(rev)
            if tree is None:
                raise CodeIthaxError("bad_request", f"no commit {rev}")
            return {p[len(prefix) :]: oid for p, oid in tree.items() if p.startswith(prefix) and oid}

        old, new = files(from_rev), files(to_rev)
        head = source.tree("HEAD") or {}
        modules = tuple(p[len(prefix) :] for p, oid in head.items() if not oid and p.startswith(prefix))  # "dir/"
        paths = sorted(
            p
            for p in set(old) | set(new)
            if p.startswith(path_prefix)
            and not p.startswith(modules)
            and not rules.ignored(p)
            and adapter_for(Path(p).name, adapters)
        )
        changed: list[tuple[str, bytes | None, bytes | None]] = []
        for rel in paths:
            if len(changed) > MAX_GRAPH_FILES:
                break  # one past the cap is enough to say truncated; nothing more is read
            # Absent on a side is an empty side; there but not read (too large, binary, a link) leaves the
            # file out, so its edges are not taken for added or removed. A file with the same blob id on both
            # sides is not read at all.
            oa = old.get(rel)
            b: bytes | None = None
            if to_rev is None:
                there, b = _on_disk(ws.root, rel)
                if there and b is None:
                    continue
                if oa and b is not None and blob_id(b, oa) == oa:
                    continue
            else:
                ob = new.get(rel)
                if oa == ob:
                    continue
                if ob:
                    b = source.blob(ob, blob_limit(rel))
                    if b is None:
                        continue
            a: bytes | None = None
            if oa:
                a = source.blob(oa, blob_limit(rel))
                if a is None:
                    continue
            if (a is None and b is None) or (a is not None and b is not None and _same(a, b)):
                continue
            changed.append((rel, a, b))
        truncated_files = len(changed) > MAX_GRAPH_FILES
        changed = changed[:MAX_GRAPH_FILES]
        before_syms: dict[str, Any] = {}
        after_syms: dict[str, Any] = {}
        own: set[str] = set()  # what the versions compared define: a constant deleted since is ours too
        before: list[FileEdge] = []
        after: list[FileEdge] = []
        compared = 0
        for rel, a, b in changed:
            ad = adapter_for(Path(rel).name, adapters)
            assert ad is not None
            fa = extract(rel, a, ad) if a is not None else None
            fb = extract(rel, b, ad) if b is not None else None
            if (a is not None and fa is None) or (b is not None and fb is None):
                continue  # one side cannot be parsed: left out, not taken for every edge gone
            ea = edges_from(fa, rel) if fa is not None and a is not None else []
            eb = edges_from(fb, rel) if fb is not None and b is not None else []
            sa = symbols_from(fa, rel, a) if fa is not None and a is not None else {}
            sb = symbols_from(fb, rel, b) if fb is not None and b is not None else {}
            compared += 1
            own.update(d.name for f in (fa, fb) if f is not None for d in f.definitions if d.kind not in _NOT_OWN)
            before += ea
            after += eb
            before_syms.update(sa)
            after_syms.update(sb)
    except HistoryError as e:
        raise _refused(e) from e
    finally:
        source.close()
    renamed = {c.old_symbol_id: c.symbol_id for c in compare(before_syms, after_syms) if c.old_symbol_id}

    def bare(e: FileEdge) -> str | None:
        """The name to look up in the index: unqualified, or on self, cls or this, and bound by no import;
        a name on any other qualifier (another object) is never resolved by name alone."""
        if e.kind == "imports" or e.target is not None or e.via is not None:
            return None
        qual, _, name = e.name.rpartition(".")
        return name if qual in ("", "self", "cls", "this") else None

    edges = (*before, *after)
    names = {n for e in edges if (n := bare(e))}
    vias = {(_lang(e.source), e.via) for e in edges if e.via and e.kind != "imports" and e.target is None}
    with ws.store.snapshot():  # names and module files from one index state: two short reads (#212 minor)
        found = ws.store.ids_named(names | {v.rpartition(".")[2] for _, v in vias} | {_last(e.name) for e in edges})
        through = _through_imports(ws, vias, found)
    unique = {n: ids[0] for n, ids in found.items() if n in names and len(ids) == 1}

    def key(e: FileEdge, side_renamed: dict[str, str]) -> tuple[str, str, str]:
        name = bare(e)
        target = e.target or (through.get((_lang(e.source), e.via)) if e.via else unique.get(name) if name else None)
        source_id = side_renamed.get(e.source, e.source)
        target_key = side_renamed.get(target, target) if target else f"?{e.name}"
        return source_id, e.kind, target_key

    def side(edges: list[FileEdge], side_renamed: dict[str, str]) -> dict[tuple[str, str, str], FileEdge]:
        out: dict[tuple[str, str, str], FileEdge] = {}
        for e in edges:
            out.setdefault(key(e, side_renamed), e)
        return out

    was, now_ = side(before, renamed), side(after, {})
    own |= found.keys()
    ours = _in_modules(set(old) | set(new), vias)

    def outside(k: tuple[str, str, str], e: FileEdge) -> bool:
        if not k[2].startswith("?") or e.kind in ("imports", "inherits"):
            return False
        # `from b import helper as h`: the name it has there counts as well as the one used here, and so does
        # its module, which may be a file that was not compared.
        return own.isdisjoint({_last(e.name), _last(e.via or "")}) and (_lang(e.source), e.via) not in ours

    def row(k: tuple[str, str, str], e: FileEdge) -> dict[str, Any]:
        target = None if k[2].startswith("?") else k[2]
        how = "file" if e.target else ("import" if target and e.via else "name" if target else None)
        return {"source": k[0], "kind": k[1], "target": target, "name": e.name, "line": e.line, "resolved": how}

    came, went = sorted(now_.keys() - was.keys()), sorted(was.keys() - now_.keys())
    away = {k for k in came if outside(k, now_[k])} | {k for k in went if outside(k, was[k])}
    left_out = set() if include_outside else away
    added = [row(k, now_[k]) for k in came if k not in left_out]
    removed = [row(k, was[k]) for k in went if k not in left_out]
    total = len(added) + len(removed)
    return {
        "from_rev": from_rev,
        "to_rev": to_rev,
        "files": compared,
        "total": total,
        "outside": len(away),
        "truncated": truncated_files or total > limit,
        "added": added[:limit],
        "removed": removed[: max(limit - len(added), 0)],
    }


def _lang(sid: str) -> str:
    return sid.split(":", 1)[0]


def _last(name: str) -> str:
    """The last part of a dotted or C++ name."""
    return name.rpartition(".")[2].rpartition("::")[2]


def _in_modules(paths: set[str], vias: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The (language, import binding module.name) pairs whose module is one of these files, or several. A
    member of an imported class (``b.Box.make``) is its module's too."""
    adapters = default_adapters()
    langs = {p: ad.lang_id for p in paths if (ad := adapter_for(Path(p).name, adapters))}
    out: set[tuple[str, str]] = set()
    for lang in {lang for lang, _ in vias} & MODULE_SPACES.keys():
        files = sorted(p for p, one in langs.items() if one in MODULE_SPACES[lang])
        entries = [(p, n, n) for n, p in enumerate(files)]
        names = ModuleIndex(entries, MODULE_NAMERS[lang], python=lang == "py").by_name
        for one, via in vias:
            module = via.rpartition(".")[0] if one == lang else ""
            while module and module not in names:
                module = module.rpartition(".")[0]
            if module:
                out.add((one, via))
    return out


def _through_imports(
    ws: Workspace, vias: set[tuple[str, str]], found: dict[str, list[str]]
) -> dict[tuple[str, str], str]:
    """For each (language of the referring file, import binding module.name): the one indexed symbol it
    names, found the way the index finds modules (``ModuleIndex``: Python package roots and source roots;
    a JavaScript module by its whole path; only files of the referring language's module space), then the
    top-level symbol of that name in that file. A module outside the project, or two files with its name,
    give none, so a library's name is never an edge (ADR-56 addendum 2)."""
    out: dict[tuple[str, str], str] = {}
    indexes: dict[tuple[str, ...], ModuleIndex] = {}
    for lang, via in vias:
        space, namer = MODULE_SPACES.get(lang), MODULE_NAMERS.get(lang)
        if space is None or namer is None:
            continue
        modules = indexes.get(space)
        if modules is None:
            entries = [e for one in space for e in ws.store.module_files(one)]
            modules = indexes[space] = ModuleIndex(entries, namer, python=space == ("py",))
        module, _, name = via.rpartition(".")
        msid = modules.find(module) if module else None
        if msid is None:
            continue
        path = modules.path_of[modules.file_of[msid]]
        hits = []
        for sid in found.get(name, []):
            try:
                parsed = SymbolId.parse(sid)
            except SymbolIdError:
                continue
            if parsed.path == path and parsed.qualname == name:
                hits.append(sid)
        if len(hits) == 1:
            out[(lang, via)] = hits[0]
    return out
