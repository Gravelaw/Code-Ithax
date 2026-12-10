"""Structural indexing: walk the workspace, skip unchanged files by hash, extract, store, resolve."""

from __future__ import annotations

import fnmatch
import hashlib
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pathspec

from codeithax.core.ids import normalize_path
from codeithax.core.logging import get_logger
from codeithax.index.resolver import resolve_imports
from codeithax.lang.base import LanguageAdapter
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.store.repo import Store

log = get_logger("index")

ALWAYS_SKIP = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".codeithax",
    ".idea",
    ".vscode",
}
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


def _ignore_spec(root: Path) -> pathspec.PathSpec[Any]:
    lines: list[str] = []
    for name in (".gitignore", ".codeithaxignore"):
        f = root / name
        if f.is_file():
            lines += f.read_text("utf-8", "replace").splitlines()
    return pathspec.PathSpec.from_lines("gitignore", lines)


def iter_source_files(root: Path, adapters: list[LanguageAdapter]) -> Iterator[tuple[str, Path, LanguageAdapter]]:
    spec = _ignore_spec(root)
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in ALWAYS_SKIP and not d.startswith(".") and not spec.match_file(rel_dir + d + "/")
        )
        for fn in sorted(filenames):
            rel = rel_dir + fn
            if spec.match_file(rel):
                continue
            for ad in adapters:
                if any(fnmatch.fnmatch(fn, g) for g in ad.file_globs):
                    yield normalize_path(rel), Path(dirpath) / fn, ad
                    break


def index_workspace(
    root: Path,
    store: Store,
    adapters: list[LanguageAdapter] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> IndexReport:
    adapters = adapters or default_adapters()
    report = IndexReport()
    files = list(iter_source_files(root, adapters))
    known = store.indexed_paths()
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
