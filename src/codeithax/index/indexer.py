"""Structural indexing: walk the workspace, skip unchanged files by hash, extract, store, resolve."""

from __future__ import annotations

import fnmatch
import hashlib
import multiprocessing
import os
from collections import deque
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from codeithax.core.ids import normalize_path
from codeithax.core.logging import get_logger
from codeithax.core.models import FileFacts
from codeithax.index.cpp_config import CppConfig, read_cpp_config
from codeithax.index.ignore import IgnoreRules
from codeithax.index.js_config import JsConfig, read_js_config
from codeithax.index.resolver import resolve_imports
from codeithax.lang.base import LanguageAdapter
from codeithax.lang.cpp.adapter import CppAdapter
from codeithax.lang.javascript.adapter import JavaScriptAdapter, TypeScriptAdapter
from codeithax.lang.notebook import NotebookAdapter
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.store.repo import Store

log = get_logger("index")

MAX_FILE_BYTES = 2_000_000
MAX_CHANGED_FOR_PARTIAL = 2000  # beyond this many changed files, decide every import again
WRITE_BATCH = 200  # files written per transaction
POOL_AFTER = 64  # changed files extracted in this process before a process pool takes over
IN_FLIGHT = 8  # files queued per pool worker


def content_hash(data: bytes) -> bytes:
    """The hash a file's content is indexed under (``files.content_hash``)."""
    return hashlib.blake2b(data, digest_size=16).digest()


def default_adapters() -> list[LanguageAdapter]:
    return [PythonAdapter(), NotebookAdapter(), JavaScriptAdapter(), TypeScriptAdapter(), CppAdapter()]


@dataclass
class IndexReport:
    seen: int = 0
    changed: int = 0
    removed: int = 0
    skipped_large: int = 0
    failed: int = 0
    resolved: int = 0
    cancelled: bool = False
    written: list[str] = field(default_factory=list)  # files whose facts this pass wrote


def _extract(ad: LanguageAdapter, rel: str, src: bytes) -> FileFacts | str:
    """One file's facts, or why the adapter failed: adapters must not raise, but one bad file never
    stops the index."""
    try:
        return ad.extract(rel, src)
    except Exception as e:
        log.exception("extract failed for %s", rel)
        return f"the {ad.lang_id} adapter failed: {type(e).__name__}: {str(e)[:200]}"


_worker_adapters: dict[str, LanguageAdapter] = {}


def _extract_in_worker(kind: str, rel: str, src: bytes) -> FileFacts | str:
    """Runs in a pool process, with the default adapters (the pool is used only with those), named by
    class: two adapters can share a language (Python files and notebooks)."""
    if not _worker_adapters:
        _worker_adapters.update({type(a).__name__: a for a in default_adapters()})
    return _extract(_worker_adapters[kind], rel, src)


class _Extraction:
    """Extracts files in this process, then in a process pool once enough files have changed to pay for
    starting one: a first index or a branch switch, not a save. Parsing runs no project code."""

    def __init__(self, pooled: bool) -> None:
        self.workers = min((os.cpu_count() or 1) - 1, 8) if pooled else 0
        self.pool: ProcessPoolExecutor | None = None
        self.count = 0

    @property
    def window(self) -> int:
        """How many files may wait for their facts before the oldest is taken."""
        return IN_FLIGHT * self.workers if self.pool else 0

    def submit(self, ad: LanguageAdapter, rel: str, src: bytes) -> Future[FileFacts | str]:
        self.count += 1
        if self.pool is None and self.workers > 0 and self.count > POOL_AFTER:
            # spawn, not fork: the server has threads, and a forked child could inherit a held lock.
            self.pool = ProcessPoolExecutor(self.workers, mp_context=multiprocessing.get_context("spawn"))
        if self.pool is not None:
            try:
                return self.pool.submit(_extract_in_worker, type(ad).__name__, rel, src)
            except RuntimeError:  # the pool broke (BrokenProcessPool): parse the rest in this process
                log.warning("the parse pool stopped; parsing in this process instead", exc_info=True)
                self.close()
                self.pool, self.workers = None, 0
        done: Future[FileFacts | str] = Future()
        done.set_result(_extract(ad, rel, src))
        return done

    def close(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(cancel_futures=True)


def adapter_for(name: str, adapters: list[LanguageAdapter]) -> LanguageAdapter | None:
    """The adapter that reads a file with this name, if any."""
    for ad in adapters:
        if any(fnmatch.fnmatch(name, g) for g in ad.file_globs):
            return ad
    return None


def iter_source_files(
    root: Path, adapters: list[LanguageAdapter], rules: IgnoreRules | None = None, under: str = ""
) -> Iterator[tuple[str, Path, LanguageAdapter]]:
    """Source files the index reads, in the whole workspace or in the folder ``under``."""
    rules = rules or IgnoreRules(root)
    for dirpath, dirnames, filenames in os.walk(root / under):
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
    """What a full walk would index among the named paths: a file, or every file in a folder."""
    rules = IgnoreRules(root)
    out: dict[str, tuple[str, Path, LanguageAdapter]] = {}
    for rel in sorted(set(paths)):
        full = root / rel
        if full.is_dir() and not full.is_symlink():  # os.walk does not follow folder links either
            if not rules.ignored(rel, is_dir=True):
                out.update((f[0], f) for f in iter_source_files(root, adapters, rules, under=rel))
        elif (ad := adapter_for(full.name, adapters)) is not None and full.is_file() and not rules.ignored(rel):
            out[normalize_path(rel)] = (normalize_path(rel), full, ad)
    return sorted(out.values())


def _under(indexed: set[str], paths: Collection[str]) -> set[str]:
    """Indexed files named in ``paths`` or inside a folder named there."""
    named = {normalize_path(p) for p in paths}
    return {f for f in indexed if f in named or any(f.startswith(p + "/") for p in named)}


def index_workspace(
    root: Path,
    store: Store,
    adapters: list[LanguageAdapter] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    paths: Collection[str] | None = None,
) -> IndexReport:
    """Index the workspace, or with ``paths`` only those files and folders (workspace-relative):
    each file is re-indexed if it changed, or removed from the index if it is gone or now ignored."""
    default = adapters is None  # only the default adapters can be rebuilt in a pool process
    adapters = adapters or default_adapters()
    report = IndexReport()
    stored_js, stored_cpp = store.index_meta("js_config"), store.index_meta("cpp_config")
    js_text, cpp_text = stored_js, stored_cpp
    if paths is None:
        files = list(iter_source_files(root, adapters))
        known = store.indexed_paths()
        js_text = read_js_config(root).to_json()  # a pass over named files maps as the last full pass did
        cpp_text = read_cpp_config(root).to_json()
    else:
        files = _listed_files(root, paths, adapters)
        known = _under(store.indexed_paths(), paths)
    total = max(len(files), 1)
    written: set[str] = set()
    new_module = False  # a file gained facts it did not have, so module names may have changed
    # A pass that changed facts and stopped before resolving them (a crash or a kill) leaves this set;
    # its files now look unchanged, so only deciding every import again repairs their dependents.
    interrupted = store.facts_unresolved()
    marked = interrupted

    def changing() -> None:
        nonlocal marked
        if not marked:
            store.set_facts_unresolved(True)
            marked = True

    extraction = _Extraction(pooled=default)
    queue: deque[tuple[str, LanguageAdapter, bytes, bytes, int, Future[FileFacts | str]]] = deque()
    batch: list[tuple[FileFacts, bytes, int, int]] = []

    def take() -> None:
        rel, ad, src, digest, mtime_ns, fut = queue.popleft()
        try:
            facts = fut.result()
        except Exception:  # the pool broke (a worker died): extract here instead
            log.exception("the parse pool failed on %s", rel)
            facts = _extract(ad, rel, src)
        if isinstance(facts, str):
            store.mark_file(rel, ad.lang_id, "failed", facts, len(src), mtime_ns)
            report.failed += 1
            return
        batch.append((facts, digest, len(src), mtime_ns))
        written.add(rel)
        report.changed += 1
        if len(batch) >= WRITE_BATCH:
            changing()
            store.write_files(batch)
            batch.clear()

    try:
        for i, (rel, path, ad) in enumerate(files):
            if cancelled and cancelled():
                report.cancelled = True
                break
            report.seen += 1
            known.discard(rel)
            try:
                st = path.stat()
                most = int(getattr(ad, "max_bytes", MAX_FILE_BYTES))  # notebooks: outputs are not read
                if st.st_size > most:
                    limit = f"larger than {most // 1_000_000} MB"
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
            digest = content_hash(src)
            if stamp and stamp.state == "indexed" and stamp.content_hash == digest:
                # Read again but unchanged: record when it was checked, so a touched or racy file can take
                # the size-and-mtime shortcut next time instead of being read on every pass.
                store.set_file_mtime(rel, st.st_mtime_ns)
                continue
            new_module = new_module or not (stamp and stamp.state == "indexed")
            queue.append((rel, ad, src, digest, st.st_mtime_ns, extraction.submit(ad, rel, src)))
            while len(queue) > extraction.window:
                take()
            if progress and (i % 25 == 0):
                progress(0.9 * (i + 1) / total, f"Parsed {i + 1} of {len(files)} files")
        # Files already read are written even after a cancel: their facts are complete.
        while queue:
            take()
        if batch:
            changing()
            store.write_files(batch)
    finally:
        extraction.close()
    # A file is gone only if the walk reached its end without finding it. After a cancel, the files
    # not reached yet are still in ``known`` but may well exist, so nothing is removed.
    if not report.cancelled:
        for gone in known:
            changing()
            store.remove_file(gone)
            report.removed += 1
    if paths is not None and not (report.changed or report.removed or interrupted):
        return report  # no facts changed, so no reference can resolve differently
    if progress:
        progress(0.95, "Resolving references")
    # Added or removed files change module names and packages, which any import may depend on.
    layout = new_module or interrupted or report.removed > 0 or len(written) > MAX_CHANGED_FOR_PARTIAL
    # tsconfig paths, workspace packages or C++ include folders changed: any import may differ
    remap = js_text != stored_js or cpp_text != stored_cpp
    js, cpp = JsConfig.from_json(js_text), CppConfig.from_json(cpp_text)
    partial = None if layout or remap else written
    report.resolved = resolve_imports(store, partial, js, cpp) + store.resolve_pending(partial)
    for key, text, stored in (("js_config", js_text, stored_js), ("cpp_config", cpp_text, stored_cpp)):
        if text is not None and text != stored:
            store.set_index_meta(key, text)  # after resolving, so a pass killed before repeats it
    report.written = sorted(written)
    if marked:
        store.set_facts_unresolved(False)
    store.checkpoint()
    if progress:
        progress(1.0, "Done")
    return report
