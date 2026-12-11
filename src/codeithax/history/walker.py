"""The history walker (HIST-01, HIST-04; ADR-38): what each commit did to each symbol, from git with
pygit2, without running anything of the project.

Commits are walked newest first along HEAD's first-parent line, each against its first parent. Only files a language
adapter reads are parsed, both sides of each changed file, and the symbols are compared by ID and
body hash. A symbol that leaves one place and one that appears in another in the same commit are
one symbol renamed (same file) or moved (another file) when they match: the same body hash, the same
text once their own names are set aside, or, for symbols of the same kind, tokens at least
``SIMILAR`` alike. The walker returns facts; the caller stores them.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pygit2

from codeithax.core.ids import SymbolIdError, make_id
from codeithax.core.models import Definition, SymbolKind
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import adapter_for
from codeithax.lang.base import LanguageAdapter

SIMILAR = 0.8  # the share of tokens two bodies must share to be one symbol renamed or moved
MIN_TOKENS = 16  # a shorter body pairs with one of another name in another file only by name or file
MAX_PAIRS = 40_000  # removed x added symbols compared by tokens in one commit; past it, hash and text only
MAX_BLOB = 2_000_000  # a larger file is not parsed (as the index skips large files)
TRACKED = {
    SymbolKind.CLASS,
    SymbolKind.STRUCT,
    SymbolKind.FUNCTION,
    SymbolKind.METHOD,
    SymbolKind.TEST,
    SymbolKind.INTERFACE,
    SymbolKind.ENUM,
    SymbolKind.TYPE_ALIAS,
}
_TOKEN = re.compile(r"\w+|[^\w\s]")


class HistoryError(Exception):
    """The workspace's history cannot be read (no repository, or one this pygit2 cannot open)."""


@dataclass(frozen=True, slots=True)
class Change:
    symbol_id: str  # as the symbol was named after the commit (before it, for a deletion)
    change: str  # added|modified|renamed|moved|deleted
    old_symbol_id: str | None
    body_hash: bytes | None
    lines_added: int
    lines_removed: int


@dataclass(slots=True)
class Commit:
    rev: str
    parent: str | None
    time: str  # ISO 8601, UTC, from the committer's time
    author: str
    message: str  # the first line
    seq: int  # its place on HEAD's first-parent line, 0 for the root commit
    changes: list[Change] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Sym:
    id: str
    path: str
    name: str
    kind: SymbolKind
    body_hash: bytes | None
    lines: tuple[str, ...]

    def tokens(self) -> list[str]:
        return _TOKEN.findall("\n".join(self.lines))

    def shape(self) -> tuple[str, ...]:
        """The tokens with the symbol's own name set aside, so a rename keeps its shape."""
        return tuple("\0" if t == self.name else t for t in self.tokens())


def open_repo(root: Path) -> pygit2.Repository:
    try:
        path = pygit2.discover_repository(str(root))
        if path is None:
            raise HistoryError(f"{root} is not inside a git repository")
        return pygit2.Repository(path)
    except pygit2.GitError as e:  # libgit2 1.9 cannot open a SHA-256 repository, for one
        raise HistoryError(f"git history cannot be read: {e}") from e


def first_parents(root: Path) -> list[str]:
    """The commits on HEAD's first-parent line, newest first: the history the walker reads. A
    commit's place on it counted from the root commit (0) is its ``seq``, which orders timelines:
    commit times tie and jump after a rebase."""
    repo = open_repo(root)
    if repo.head_is_unborn:
        return []
    walker = repo.walk(repo.head.target, pygit2.enums.SortMode.TOPOLOGICAL)
    walker.simplify_first_parent()
    return [str(c.id) for c in walker]


def walk(
    root: Path,
    adapters: Sequence[LanguageAdapter],
    walked: set[str],
    limit: int,
    cancelled: Callable[[], bool] = lambda: False,
    line: list[str] | None = None,
) -> Iterator[Commit]:
    """Up to ``limit`` commits of HEAD's first-parent line (``line``, from ``first_parents``) not in
    ``walked``, newest first, each with what it did to each symbol against its first parent: a merge
    carries what its side branch brought, and the side branch's own commits are not read (ADR-38).
    Paths are relative to the workspace folder; files outside it, and those the index ignores, are
    left out."""
    repo = open_repo(root)
    if line is None:
        line = first_parents(root)
    workdir = Path(repo.workdir or root).resolve()
    try:
        prefix = Path(root).resolve().relative_to(workdir).as_posix()
    except ValueError as e:
        raise HistoryError(f"{root} is outside the repository's working folder") from e
    prefix = "" if prefix == "." else prefix + "/"
    rules = IgnoreRules(Path(root))
    done = 0
    for i, rev in enumerate(line):
        if done >= limit or cancelled():
            return
        if rev in walked:
            continue
        commit = repo.get(rev)
        if not isinstance(commit, pygit2.Commit):
            continue
        done += 1
        yield _commit(repo, commit, adapters, prefix, rules, len(line) - 1 - i)


def _commit(
    repo: pygit2.Repository,
    commit: pygit2.Commit,
    adapters: Sequence[LanguageAdapter],
    prefix: str,
    rules: IgnoreRules,
    seq: int,
) -> Commit:
    parent = commit.parents[0] if commit.parents else None
    diff = parent.tree.diff_to_tree(commit.tree) if parent is not None else commit.tree.diff_to_tree(swap=True)
    diff.find_similar()  # file renames, so a moved file's symbols pair up
    before: dict[str, _Sym] = {}
    after: dict[str, _Sym] = {}
    for delta in diff.deltas:
        old, new = delta.old_file, delta.new_file
        if delta.status != pygit2.enums.DeltaStatus.ADDED:
            before.update(_symbols(repo, old.path, old.id, adapters, prefix, rules))
        if delta.status != pygit2.enums.DeltaStatus.DELETED:
            after.update(_symbols(repo, new.path, new.id, adapters, prefix, rules))
    when = datetime.fromtimestamp(commit.commit_time, UTC).isoformat()
    message = commit.message.strip().split("\n", 1)[0]
    out = Commit(str(commit.id), str(parent.id) if parent else None, when, commit.author.name, message, seq)
    out.changes = compare(before, after)
    return out


def _symbols(
    repo: pygit2.Repository,
    path: str,
    oid: pygit2.Oid,
    adapters: Sequence[LanguageAdapter],
    prefix: str,
    rules: IgnoreRules,
) -> dict[str, _Sym]:
    if not path.startswith(prefix):
        return {}
    rel = path[len(prefix) :]
    if rules.ignored(rel):  # the workspace's ignore files as they are now, as the index reads them
        return {}
    ad = adapter_for(Path(rel).name, list(adapters))
    blob = repo.get(oid)
    if ad is None or not isinstance(blob, pygit2.Blob) or blob.size > MAX_BLOB or blob.is_binary:
        return {}
    src = blob.data
    try:
        facts = ad.extract(rel, src)
    except Exception:  # adapters must not raise; one bad file never stops the walk
        return {}
    lines = src.decode("utf-8", "replace").splitlines()
    out: dict[str, _Sym] = {}
    for d in facts.definitions:
        if d.kind not in TRACKED:
            continue
        sym = _sym(facts.lang, rel, d, lines)
        if sym is not None:
            out[sym.id] = sym
    return out


def _sym(lang: str, path: str, d: Definition, lines: list[str]) -> _Sym | None:
    try:
        sid = make_id(lang, path, d.qualname, d.overload)
    except SymbolIdError:
        return None
    return _Sym(sid, path, d.name, d.kind, d.body_hash, tuple(lines[d.start_line - 1 : d.end_line]))


def compare(before: dict[str, _Sym], after: dict[str, _Sym]) -> list[Change]:
    """What one commit did to each symbol, from the symbols of its changed files before and after."""
    out: list[Change] = []
    for sid in sorted(before.keys() & after.keys()):
        old, new = before[sid], after[sid]
        if old.body_hash != new.body_hash or old.lines != new.lines:
            out.append(Change(sid, "modified", None, new.body_hash, *_counts(old.lines, new.lines)))
    gone = [before[s] for s in sorted(before.keys() - after.keys())]
    came = [after[s] for s in sorted(after.keys() - before.keys())]
    for old, new in _pairs(gone, came):
        kind = "renamed" if old.path == new.path else "moved"
        out.append(Change(new.id, kind, old.id, new.body_hash, *_counts(old.lines, new.lines)))
    paired = {c.old_symbol_id for c in out} | {c.symbol_id for c in out}
    out += [Change(s.id, "added", None, s.body_hash, len(s.lines), 0) for s in came if s.id not in paired]
    out += [Change(s.id, "deleted", None, s.body_hash, 0, len(s.lines)) for s in gone if s.id not in paired]
    return out


def _by_hash(s: _Sym) -> object:
    return (s.kind, s.body_hash) if s.body_hash else None


def _by_shape(s: _Sym) -> object:
    return (s.kind, s.shape())


def _plausible(old: _Sym, new: _Sym) -> bool:
    """Whether two symbols may be one: same name or same file, or a body long enough that a match is
    not just boilerplate (`pass`, `return None`, `...`) that unrelated stubs share."""
    return old.name == new.name or old.path == new.path or len(old.tokens()) >= MIN_TOKENS


def _pairs(gone: list[_Sym], came: list[_Sym]) -> list[tuple[_Sym, _Sym]]:
    """Each removed symbol with the added one that is the same symbol under another name or place: by
    body hash, then by text with the names set aside, then (same kind) by token likeness, best first."""
    pairs: list[tuple[_Sym, _Sym]] = []
    left, right = list(gone), list(came)
    for key in (_by_hash, _by_shape):
        index: dict[object, list[_Sym]] = {}
        for s in right:
            k = key(s)
            if k is not None:
                index.setdefault(k, []).append(s)
        for old in list(left):
            match = [n for n in index.get(key(old) or object(), []) if _plausible(old, n)]
            if match:
                new = match[0]
                index[key(old)].remove(new)
                pairs.append((old, new))
                left.remove(old)
                right.remove(new)
    if left and right and len(left) * len(right) <= MAX_PAIRS:
        scored = []
        right_tokens = [s.tokens() for s in right]
        for i, old in enumerate(left):
            matcher = difflib.SequenceMatcher(None, autojunk=False)
            matcher.set_seq1(old.tokens())
            for j, new in enumerate(right):
                if old.kind == new.kind and _plausible(old, new):
                    matcher.set_seq2(right_tokens[j])
                    ratio = matcher.ratio()
                    if ratio >= SIMILAR:
                        scored.append((-ratio, i, j))
        used_l: set[int] = set()
        used_r: set[int] = set()
        for _, i, j in sorted(scored):
            if i not in used_l and j not in used_r:
                used_l.add(i)
                used_r.add(j)
                pairs.append((left[i], right[j]))
    return pairs


def _counts(old: Sequence[str], new: Sequence[str]) -> tuple[int, int]:
    added = removed = 0
    for line in difflib.unified_diff(list(old), list(new), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed
