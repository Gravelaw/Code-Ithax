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
from pathlib import Path

from codeithax.core.ids import SymbolIdError, make_id
from codeithax.core.logging import get_logger
from codeithax.core.models import Definition, FileFacts, SymbolKind
from codeithax.history.source import CommitInfo, GitSource, HistoryError, blob_limit, open_source
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import adapter_for
from codeithax.lang.base import LanguageAdapter
from codeithax.lang.notebook import source_text

SIMILAR = 0.8  # the share of tokens two bodies must share to be one symbol renamed or moved
MIN_TOKENS = 16  # a shorter body pairs with one of another name in another file only by name or file
MAX_PAIRS = 40_000  # removed x added symbols compared by tokens in one commit; past it, hash and text only
TRACKED = {
    SymbolKind.CLASS,
    SymbolKind.STRUCT,
    SymbolKind.FUNCTION,
    SymbolKind.METHOD,
    SymbolKind.TEST,
    SymbolKind.INTERFACE,
    SymbolKind.ENUM,
    SymbolKind.TYPE_ALIAS,
    SymbolKind.CELL,  # NB-07: a notebook cell's code, never its outputs or execution count
}
_TOKEN = re.compile(r"\w+|[^\w\s]")
log = get_logger("history")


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
    start_line: int = 0

    def tokens(self) -> list[str]:
        return _TOKEN.findall("\n".join(self.lines))

    def shape(self) -> tuple[str, ...]:
        """The tokens with the symbol's own name set aside, so a rename keeps its shape."""
        return tuple("\0" if t == self.name else t for t in self.tokens())


def first_parents(root: Path) -> list[CommitInfo]:
    """The commits on HEAD's first-parent line, newest first: the history the walker reads. A
    commit's place on it counted from the root commit (0) is its ``seq``, which orders timelines:
    commit times tie and jump after a rebase."""
    source = open_source(root)
    try:
        return source.line()
    finally:
        source.close()


def folder_prefix(root: Path, source: GitSource) -> str:
    """The workspace folder's path in the repository, "" or ending in "/"."""
    try:
        prefix = Path(root).resolve().relative_to(source.workdir).as_posix()
    except ValueError as e:
        raise HistoryError(f"{root} is outside the repository's working folder") from e
    return "" if prefix == "." else prefix + "/"


def walk(
    root: Path,
    adapters: Sequence[LanguageAdapter],
    walked: set[str],
    limit: int,
    cancelled: Callable[[], bool] = lambda: False,
    line: list[CommitInfo] | None = None,
) -> Iterator[Commit]:
    """Up to ``limit`` commits of HEAD's first-parent line (``line``, from ``first_parents``) not in
    ``walked``, newest first, each with what it did to each symbol against its first parent: a merge
    carries what its side branch brought, and the side branch's own commits are not read (ADR-38).
    Paths are relative to the workspace folder; files outside it, and those the index ignores, are
    left out."""
    source = open_source(root)
    try:
        if line is None:
            line = source.line()
        prefix = folder_prefix(root, source)
        rules = IgnoreRules(Path(root))
        done = 0
        for i, info in enumerate(line):
            if done >= limit or cancelled():
                return
            if info.rev in walked or info.boundary:  # a shallow clone's oldest commit waits for its parent
                continue
            done += 1
            yield _commit(source, info, adapters, prefix, rules, len(line) - 1 - i)
    finally:
        source.close()


def _commit(
    source: GitSource,
    info: CommitInfo,
    adapters: Sequence[LanguageAdapter],
    prefix: str,
    rules: IgnoreRules,
    seq: int,
) -> Commit:
    before: dict[str, _Sym] = {}
    after: dict[str, _Sym] = {}
    for f in source.changes(info):
        old = _symbols(source, f.old_path, f.old_blob, adapters, prefix, rules)
        new = _symbols(source, f.new_path, f.new_blob, adapters, prefix, rules)
        if old is None or new is None:
            # A side that cannot be read (too large, binary, the adapter failed) would make every
            # symbol of the other side look deleted or added and cut its timeline: leave the file out.
            continue
        before.update(old)
        after.update(new)
    out = Commit(info.rev, info.parent, info.time, info.author, info.message, seq)
    out.changes = compare(before, after)
    return out


def _symbols(
    source: GitSource,
    path: str | None,
    oid: str | None,
    adapters: Sequence[LanguageAdapter],
    prefix: str,
    rules: IgnoreRules,
) -> dict[str, _Sym] | None:
    """The tracked symbols of one side of a changed file; empty for no side or a file the walk does
    not read, None for one it reads but cannot (too large, binary, missing, or the adapter failed)."""
    if path is None or oid is None or not path.startswith(prefix):
        return {}
    rel = path[len(prefix) :]
    if rules.ignored(rel):  # the workspace's ignore files as they are now, as the index reads them
        return {}
    ad = adapter_for(Path(rel).name, list(adapters))
    if ad is None:
        return {}
    src = source.blob(oid, blob_limit(rel))
    if src is None:
        return None
    return symbols_of(rel, src, ad)


def symbols_of(rel: str, src: bytes, ad: LanguageAdapter) -> dict[str, _Sym] | None:
    """The tracked symbols of one version of a file, by ID; None when the adapter fails on it."""
    try:
        facts = ad.extract(rel, src)
    except Exception:  # adapters must not raise; one bad file never stops the walk
        log.exception("history: %s failed on a version of %s", type(ad).__name__, rel)
        return None
    return symbols_from(facts, rel, src)


def symbols_from(facts: FileFacts, rel: str, src: bytes) -> dict[str, _Sym]:
    """The tracked symbols of one version of a file, from the facts an adapter extracted from it."""
    lines = source_text(rel, src).decode("utf-8", "replace").splitlines()  # a notebook's code cells only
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
    return _Sym(sid, path, d.name, d.kind, d.body_hash, tuple(lines[d.start_line - 1 : d.end_line]), d.start_line)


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
