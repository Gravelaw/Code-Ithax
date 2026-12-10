"""Structural indexing: walk the workspace, skip unchanged files by hash, extract, store, resolve."""

from __future__ import annotations

import fnmatch
import hashlib
import os
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

from codeithax.core.ids import normalize_path
from codeithax.core.logging import get_logger
from codeithax.index.ignore import IgnoreRules
from codeithax.index.resolver import resolve_imports
from codeithax.lang.base import LanguageAdapter
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.store.repo import Store

log = get_logger("index")

MAX_FILE_BYTES = 2_000_000


def default_adapters() -> list[LanguageAdapter]:
    return [PythonAdapter()]


@dataclass
class IndexReport:
    seen: int = 0
    changed: int = 0
    removed: int = 0
    skipped_large: int = 0
    failed: int = 0
    resolved: int = 0
    cancelled: bool = False


def adapter_for(name: str, adapters: list[LanguageAdapter]) -> LanguageAdapter | None:
    """The adapter that reads a file with this name, if any."""
    for ad in adapters:
        if any(fnmatch.fnmatch(name, g) for g in ad.file_globs):
            return ad
    return None


def iter_source_files(
    root: Path, adapters: list[LanguageAdapter], rules: IgnoreRules | None = None
) -> Iterator[tuple[str, Path, LanguageAdapter]]:
    rules = rules or IgnoreRules(root)
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = sorted(d for d in dirnames if not rules.match(rel_dir + d, is_dir=True))
        for fn in sorted(filenames):
            rel = rel_dir + fn
            ad = adapter_for(fn, adapters)
            if ad is not None and not rules.match(rel, is_dir=False):
                yield normalize_path(rel), Path(dirpath) / fn, ad


def _listed_files(
    root: Path, paths: Collection[str], adapters: list[LanguageAdapter]
) -> list[tuple[str, Path, LanguageAdapter]]:
    """The named files that exist and would be indexed by a full walk; the rest count as gone."""
    rules = IgnoreRules(root)
    out = []
    for rel in sorted(set(paths)):
        full = root / rel
        ad = adapter_for(full.name, adapters)
        if ad is not None and full.is_file() and not rules.ignored(rel):
            out.append((normalize_path(rel), full, ad))
    return out


def index_workspace(
    root: Path,
    store: Store,
    adapters: list[LanguageAdapter] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    paths: Collection[str] | None = None,
) -> IndexReport:
    """Index the workspace, or with ``paths`` only those files (workspace-relative): each is
    re-indexed if it changed, or removed from the index if it is gone or now ignored."""
    adapters = adapters or default_adapters()
    report = IndexReport()
    if paths is None:
        files = list(iter_source_files(root, adapters))
        known = store.indexed_paths()
    else:
        files = _listed_files(root, paths, adapters)
        known = store.indexed_paths() & {normalize_path(p) for p in paths}
    total = max(len(files), 1)
    for i, (rel, path, ad) in enumerate(files):
        if cancelled and cancelled():
            report.cancelled = True
            break
        report.seen += 1
        known.discard(rel)
        try:
            st = path.stat()
            if st.st_size > MAX_FILE_BYTES:
                limit = f"larger than {MAX_FILE_BYTES // 1_000_000} MB"
                store.mark_file(rel, ad.lang_id, "skipped", limit, st.st_size, st.st_mtime_ns)
                report.skipped_large += 1
                continue
            stamp = store.file_stamp(rel)
            if stamp and stamp.unchanged(st.st_size, st.st_mtime_ns):
                continue  # same size and modification time as when indexed: not read or hashed again
            src = path.read_bytes()
        except OSError as e:
            log.warning("cannot read %s: %s", rel, e)
            store.mark_file(rel, ad.lang_id, "failed", f"cannot read the file: {e.strerror or e}", 0, 0)
            report.failed += 1
            continue
        digest = hashlib.blake2b(src, digest_size=16).digest()
        if stamp and stamp.state == "indexed" and stamp.content_hash == digest:
            # Read again but unchanged: record when it was checked, so a touched or racy file can take
            # the size-and-mtime shortcut next time instead of being read on every pass.
            store.set_file_mtime(rel, st.st_mtime_ns)
            continue
        try:
            facts = ad.extract(rel, src)
        except Exception as e:  # adapters must not raise, but one bad file never stops the index
            log.exception("extract failed for %s", rel)
            reason = f"the {ad.lang_id} adapter failed: {type(e).__name__}: {str(e)[:200]}"
            store.mark_file(rel, ad.lang_id, "failed", reason, len(src), st.st_mtime_ns)
            report.failed += 1
            continue
        store.write_file_facts(facts, digest, len(src), mtime_ns=st.st_mtime_ns)
        report.changed += 1
        if progress and (i % 25 == 0):
            progress(0.9 * (i + 1) / total, f"Parsed {i + 1} of {len(files)} files")
    # A file is gone only if the walk reached its end without finding it. After a cancel, the files
    # not reached yet are still in ``known`` but may well exist, so nothing is removed.
    if not report.cancelled:
        for gone in known:
            store.remove_file(gone)
            report.removed += 1
    if progress:
        progress(0.95, "Resolving references")
    report.resolved = resolve_imports(store) + store.resolve_pending()
    store.checkpoint()
    if progress:
        progress(1.0, "Done")
    return report
