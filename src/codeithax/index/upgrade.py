"""Precise upgrade of Python call and read edges with Jedi (IDX-07; System Architecture, "Symbol resolution tiers").

Runs after indexing, as a background job: each file is analysed without holding the index lock, and
its answers are written under the lock only if the file's facts are still the ones analysed.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

from codeithax.core.logging import get_logger
from codeithax.core.models import EdgeKind, Resolver
from codeithax.precise.jedi_upgrade import CallSite, JediResolver
from codeithax.precise.scip_index import Definitions, ScipError, Site, read_index, resolve
from codeithax.precise.scip_run import INDEXERS, ScipRun
from codeithax.store.repo import Store

log = get_logger("precise")


@dataclass
class UpgradeReport:
    files: int = 0
    calls: int = 0
    reads: int = 0
    confirmed: int = 0  # calls
    confirmed_reads: int = 0
    disputed: int = 0  # low-confidence call edges Jedi did not confirm
    cancelled: bool = False


def python_files(store: Store, paths: Collection[str] | None) -> list[str]:
    """Indexed Python files, all of them or those named in ``paths`` (files or folders)."""
    indexed = sorted(p for p in store.indexed_paths() if p.endswith((".py", ".pyi")))
    if paths is None:
        return indexed
    named = {p.strip("/") for p in paths}
    return [p for p in indexed if p in named or any(p.startswith(n + "/") for n in named)]


def upgrade_calls(
    root: Path,
    store: Store,
    lock: threading.Lock,
    paths: Collection[str] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> UpgradeReport:
    report = UpgradeReport()
    files = python_files(store, paths)
    resolver = JediResolver(root)
    for i, path in enumerate(files):
        if cancelled and cancelled():
            report.cancelled = True
            break
        with lock:
            sites = store.precise_sites(path)
        if not sites or not sites[1]:
            continue
        content_hash, refs = sites
        try:
            data = (root / path).read_bytes()
        except OSError:
            continue
        if hashlib.blake2b(data, digest_size=16).digest() != content_hash:
            continue  # changed since it was indexed; the next index pass asks again
        found, checked = resolver.resolve(
            path, data, [CallSite(r, line, col, name, kind == EdgeKind.READS) for r, line, col, name, kind in refs]
        )
        with lock:
            done, disputed = store.apply_precise(
                path, content_hash, [(t.ref_id, t.path, t.line, t.name) for t in found], checked
            )
        read_ids = {r for r, *_, kind in refs if kind == EdgeKind.READS}
        report.confirmed_reads += sum(r in read_ids for r in done)
        report.confirmed += sum(r not in read_ids for r in done)
        report.disputed += disputed
        report.files += 1
        report.calls, report.reads = report.calls + len(refs) - len(read_ids), report.reads + len(read_ids)
        if progress and i % 10 == 0:
            progress((i + 1) / len(files), f"Checked calls and reads in {i + 1} of {len(files)} files")
    if report.files:
        with lock:
            store.relink_tests()  # confirmed and disputed calls change what tests reach
    return report


SCIP_SUFFIXES = {
    "py": (".py", ".pyi"),
    "ts": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"),
}


@dataclass
class ScipReport:
    langs: list[str] = field(default_factory=list)  # indexers that ran and gave an index
    errors: dict[str, str] = field(default_factory=dict)  # lang -> why its indexer gave none
    missing: list[str] = field(default_factory=list)  # langs whose indexer program is not there
    files: int = 0
    confirmed: int = 0  # calls
    confirmed_reads: int = 0
    disputed: int = 0
    skipped: int = 0  # files changed since the indexer started
    cancelled: bool = False


def scip_langs(store: Store) -> dict[str, list[str]]:
    """The indexed files of each language a SCIP indexer reads."""
    out: dict[str, list[str]] = {}
    for p in sorted(store.indexed_paths()):
        for lang, suffixes in SCIP_SUFFIXES.items():
            if p.endswith(suffixes):
                out.setdefault(lang, []).append(p)
    return out


def upgrade_with_scip(
    root: Path,
    store: Store,
    lock: threading.Lock,
    run: Callable[[str], ScipRun],
    langs: Collection[str] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ScipReport:
    """Run each language's SCIP indexer (``run``) and record its answers for the calls and reads of the
    files it indexed, as the Jedi tier does (ADR-70): SCIP evidence at high confidence, a ref rebound
    when SCIP names another target, low-confidence edges it looked at and never confirmed disputed.
    A file whose content changed since the run started is left for the next run."""
    report = ScipReport()
    files = scip_langs(store)
    wanted = [lang for lang in SCIP_SUFFIXES if lang in files and (langs is None or lang in langs)]
    for n, lang in enumerate(wanted):
        if cancelled and cancelled():
            report.cancelled = True
            break
        with lock:
            before = {p: sites[0] for p in files[lang] if (sites := store.precise_sites(p)) is not None}
        if progress:
            progress(n / len(wanted), f"Running {INDEXERS[lang]}")
        got = run(lang)
        if got.stopped:
            report.cancelled = True
            break
        if got.data is None:
            report.errors[lang] = got.error
            if got.missing:
                report.missing.append(lang)
            continue
        try:
            docs = read_index(got.data)
        except ScipError as e:
            report.errors[lang] = f"{INDEXERS[lang]} wrote an index that could not be read: {e}"
            continue
        report.langs.append(lang)

        def read_file(path: str) -> bytes | None:
            try:
                return (root / path).read_bytes()
            except OSError:
                return None

        defs = Definitions(docs, read_file)
        if before and docs and not any(doc.path in before for doc in docs):
            # Paths relative to another folder, say: nothing would be upgraded, and that is worth saying.
            report.errors[lang] = (
                f"{INDEXERS[lang]} wrote an index whose {len(docs)} documents match no indexed file "
                f"(first: {docs[0].path!r})"
            )
            report.langs.remove(lang)
            continue
        for doc in docs:
            if doc.path not in before:
                continue
            data = defs.lines(doc.path)
            raw = read_file(doc.path)
            with lock:
                sites = store.precise_sites(doc.path)
            if raw is None or data is None or sites is None or sites[0] != before[doc.path]:
                report.skipped += 1
                continue
            if hashlib.blake2b(raw, digest_size=16).digest() != sites[0]:
                report.skipped += 1  # changed on disk since it was indexed: the next run asks again
                continue
            content_hash, refs = sites
            if not refs:
                continue
            answers, checked = resolve(
                doc, raw, [Site(r, line, col, name, kind == EdgeKind.READS) for r, line, col, name, kind in refs], defs
            )
            with lock:
                done, disputed = store.apply_precise(
                    doc.path, content_hash, [(a.ref_id, a.path, a.line, a.name) for a in answers], checked,
                    resolver=Resolver.SCIP,
                )  # fmt: skip
            read_ids = {r for r, *_, kind in refs if kind == EdgeKind.READS}
            report.confirmed_reads += sum(r in read_ids for r in done)
            report.confirmed += sum(r not in read_ids for r in done)
            report.disputed += disputed
            report.files += 1
    if report.files:
        with lock:
            store.relink_tests()  # confirmed and disputed calls change what tests reach
    return report
