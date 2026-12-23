"""Precise upgrade of Python call and read edges with Jedi (IDX-07; System Architecture, "Symbol resolution tiers").

Runs after indexing, as a background job: each file is analysed without holding the index lock, and
its answers are written under the lock only if the file's facts are still the ones analysed.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Collection
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from codeithax.core.logging import get_logger
from codeithax.core.models import Confidence, EdgeKind, Resolver
from codeithax.index.resolver import SourceRoots
from codeithax.precise import lsp
from codeithax.precise.jedi_upgrade import Answers, CallSite, Target
from codeithax.precise.jedi_worker import JediProcess
from codeithax.precise.scip_index import Definitions, ScipError, Site, read_index, resolve
from codeithax.precise.scip_run import INDEXERS, ScipRun
from codeithax.store.repo import Store, SymbolRow

log = get_logger("precise")


@dataclass
class UpgradeReport:
    files: int = 0
    calls: int = 0
    reads: int = 0
    confirmed: int = 0  # calls
    confirmed_reads: int = 0
    disputed: int = 0  # low-confidence call edges Jedi did not confirm
    skipped: int = 0  # files the worker did not check (it stopped on them, or after its last restart)
    refused: bool = False  # the worker refused the untrusted workspace: the rest was not checked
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
    trusted: bool = False,
) -> UpgradeReport:
    report = UpgradeReport()
    files = python_files(store, paths)
    resolver = JediProcess(root, trusted)  # Jedi runs in a worker process, so the server keeps answering (ADR-81)
    try:
        _check_files(root, store, lock, files, resolver, report, progress, cancelled)
    finally:
        resolver.close()
    if report.files:
        with lock:
            store.relink_tests()  # confirmed and disputed calls change what tests reach
    return report


MAX_ORDERS = 12  # of a file's import roots; answers more roots could decide are left open


def _check_file(
    resolver: JediProcess, roots: SourceRoots, path: str, data: bytes, calls: list[CallSite]
) -> tuple[list[Target], set[int]] | None:
    """The answers for a file that hold whichever order its import roots are in (``SourceRoots``), and the
    refs looked at. A site whose answers differ is in neither, so its edges keep their state."""
    answer = resolver.resolve(path, data, calls, roots.of(path))
    if answer is None:
        return None
    met = roots.met(path)
    names = met.union(*(roots.shared(t.path) for t in answer.found))
    if not names:
        return answer.found, answer.checked
    checked = set(answer.checked)
    # Site -> file -> the target there ("": it was found, but where no edge goes, as in a library). With no
    # doubtful import, only an answer under a shared name is in doubt.
    got: dict[int, dict[str, Target | None]] = {}

    def keep(more: Answers) -> None:
        for t in more.found:
            got.setdefault(t.ref_id, {}).setdefault(t.path, t)
        for ref in more.elsewhere:
            got.setdefault(ref, {})[""] = None

    keep(answer)
    asked = {c.ref_id for c in calls if met or any(roots.shared(p) for p in got.get(c.ref_id, ()))}
    orders = roots.orders(path, names)
    for i, order in enumerate(orders[1:MAX_ORDERS]):
        # After the second order, only a site with one answer so far can still change.
        ask = [c for c in calls if c.ref_id in asked and (i == 0 or len(got.get(c.ref_id, ())) == 1)]
        again = resolver.resolve(path, data, ask, order) if ask else Answers([], set(), set())
        if again is None:
            return None
        keep(again)
        if i == 0:
            checked = (checked - asked) | (checked & again.checked)
    if len(orders) > 2:
        checked -= asked - got.keys()  # another order might have found it
    out: list[Target] = []
    for ref, answers in got.items():
        stands: str | None = next(iter(answers))
        if ref in asked:
            stands = roots.settle(path, answers)
            if len(orders) > MAX_ORDERS and not (stands and roots.clear(path, stands)):
                stands = None
        if stands is None:
            checked.discard(ref)
        elif (target := answers[stands]) is not None:
            out.append(target)
            checked.add(ref)
    return out, checked


def _check_files(
    root: Path,
    store: Store,
    lock: threading.Lock,
    files: list[str],
    resolver: JediProcess,
    report: UpgradeReport,
    progress: Callable[[float, str], None] | None,
    cancelled: Callable[[], bool] | None,
) -> None:
    roots = SourceRoots(
        python_files(store, None), store.imported_modules()
    )  # of the whole workspace, whatever files are checked
    for i, path in enumerate(files):
        if cancelled and cancelled():
            report.cancelled = True
            return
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
        calls = [CallSite(r, line, col, name, kind == EdgeKind.READS) for r, line, col, name, kind in refs]
        answer = _check_file(resolver, roots, path, data, calls)
        if answer is None:  # not checked: its edges keep their state
            if resolver.refused:
                report.refused = True
                break
            report.skipped += 1
            continue
        found, checked = answer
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


@dataclass
class LspReport:
    server: str = ""
    sites: int = 0  # calls and reads in the symbol
    calls: int = 0  # of them, calls
    looked: int = 0  # sites the server answered for
    confirmed: int = 0  # calls
    confirmed_reads: int = 0
    disputed: int = 0
    changed: bool = False  # the file changed since it was indexed: nothing recorded
    cancelled: bool = False


def upgrade_with_lsp(
    root: Path,
    store: Store,
    lock: threading.Lock,
    client: lsp.LspClient,
    symbol: SymbolRow,
    cancelled: Callable[[], bool] | None = None,
) -> LspReport:
    """Ask a language server where each call and read inside one symbol goes, and record its answers as
    the other precise tiers do (ADR-72): LSP evidence at high confidence, a ref rebound when the server
    names another target, a low-confidence call edge all of whose sites in the file it looked at and
    none confirmed disputed. Nothing is recorded when the file changed since it was indexed."""
    with lock:
        indexed = set(store.indexed_paths())
    report = _ask_file(root, store, lock, client, symbol.path, indexed, symbol, cancelled)
    if report.confirmed or report.confirmed_reads or report.disputed:
        with lock:
            store.relink_tests()  # confirmed and disputed calls change what tests reach
    return report


def _ask_file(
    root: Path,
    store: Store,
    lock: threading.Lock,
    client: lsp.LspClient,
    path: str,
    indexed: Collection[str],
    symbol: SymbolRow | None,
    cancelled: Callable[[], bool] | None,
) -> LspReport:
    """The server's answers for a file's calls and reads, those inside ``symbol`` alone when one is given."""
    report = LspReport()
    with lock:
        sites = store.precise_sites(path)
    try:
        raw = (root / path).read_bytes()
    except OSError:
        raw = None
    if sites is None or raw is None or hashlib.blake2b(raw, digest_size=16).digest() != sites[0]:
        report.changed = True
        return report
    content_hash, refs = sites
    mine = [r for r in refs if symbol is None or symbol.start_line <= r[1] <= symbol.end_line]
    report.sites = len(mine)
    report.calls = sum(kind != EdgeKind.READS for *_, kind in mine)
    if not mine:
        return report
    asked = [lsp.Site(r, line, col, name, kind == EdgeKind.READS) for r, line, col, name, kind in mine]
    found, checked = lsp.answers(client, root, path, raw, asked, indexed.__contains__, cancelled)
    if cancelled and cancelled():
        report.cancelled = True
        return report
    if symbol is not None and symbol.lang == "cpp" and found:
        found = _definitions_kept(store, symbol, found)
    for ref_id, target, line, name in list(found):
        if not any(s.name == name for s in store.symbols_around(target, line)):
            # Not a definition the index holds (the import a server stops at, say): not looked at, so
            # nothing is disputed for it.
            found.remove((ref_id, target, line, name))
            checked.discard(ref_id)
    report.looked = len(checked)
    with lock:
        done, report.disputed = store.apply_precise(path, content_hash, found, checked, resolver=Resolver.LSP)
    read_ids = {r for r, *_, kind in mine if kind == EdgeKind.READS}
    report.confirmed_reads = sum(r in read_ids for r in done)
    report.confirmed = len(done) - report.confirmed_reads
    return report


@dataclass
class PyrightReport:
    server: str = ""
    files: int = 0
    calls: int = 0
    reads: int = 0
    looked: int = 0  # calls and reads the server answered for
    confirmed: int = 0  # calls
    confirmed_reads: int = 0
    disputed: int = 0
    skipped: int = 0  # files changed since they were indexed, or that the server failed on
    cancelled: bool = False


MAX_FAILURES = 3  # files in a row a server fails on before the run gives up


def upgrade_with_pyright(
    root: Path,
    store: Store,
    lock: threading.Lock,
    lease: Callable[[], AbstractContextManager[lsp.LspClient]],
    progress: Callable[[float, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> PyrightReport:
    """Ask pyright (or basedpyright) where every call and read of the Python files goes, as ``upgrade_with_lsp``
    does for one symbol (ADR-93). ``lease`` gives the running server, for one file at a time: a symbol's own check
    gets its turn between two files, and a server that died or grew too large is started again."""
    report = PyrightReport()
    files = python_files(store, None)
    with lock:
        indexed = set(store.indexed_paths())
    failures, failed = 0, None
    try:
        for i, path in enumerate(files):
            if cancelled and cancelled():
                report.cancelled = True
                break
            try:
                with lease() as client:
                    report.server = Path(client.argv[0]).name
                    try:
                        one = _ask_file(root, store, lock, client, path, indexed, None, cancelled)
                    finally:  # also after a failure; one that ended here shows on the next file
                        with suppress(lsp.LspError):
                            client.shut(root / path)
            except lsp.LspError as e:
                failures, failed = failures + 1, e
                if failures == MAX_FAILURES:
                    raise
                log.warning("the language server failed on %s: %s", path, e)
                report.skipped += 1
                continue
            if one.cancelled:
                report.cancelled = True
                break
            if one.changed:
                report.skipped += 1
                continue
            if one.sites:  # the server answered: a file with nothing to ask says nothing about it
                failures = 0
                report.files += 1
            report.calls += one.calls
            report.reads += one.sites - one.calls
            report.looked += one.looked
            report.confirmed += one.confirmed
            report.confirmed_reads += one.confirmed_reads
            report.disputed += one.disputed
            if progress and i % 5 == 0:
                progress((i + 1) / len(files), f"Checked {i + 1} of {len(files)} files")
        if failed is not None and not report.files and not report.cancelled:
            raise failed  # it never answered: an error, not a check
    finally:  # what was recorded before a failure stays, so what tests reach follows it
        if report.confirmed or report.confirmed_reads or report.disputed:
            with lock:
                store.relink_tests()
    return report


def _definitions_kept(
    store: Store, symbol: SymbolRow, found: list[tuple[int, str, int, str]]
) -> list[tuple[int, str, int, str]]:
    """clangd without a project index answers with the declaration a header gives, not the definition
    in another file. An answer on a declaration of the function the call is already bound to (the same
    qualified name and overload, ADR-29) confirms that binding instead of moving it to the header."""
    bound: dict[str, SymbolRow] = {}
    for _, edge in store.edges_of([symbol.id], "out", (EdgeKind.CALLS, EdgeKind.READS), Confidence.LOW, True):
        target = store.get_symbol(edge.other_id)
        if target is not None:
            bound[edge.other_id.split(":", 2)[-1]] = target  # the ID without its language and file
    kept = []
    for ref_id, path, line, name in found:
        at = [s for s in store.symbols_around(path, line) if s.name == name]
        same = bound.get(at[-1].id.split(":", 2)[-1]) if at else None
        if same is not None and same.path != path:
            kept.append((ref_id, same.path, same.start_line, same.name))
        else:
            kept.append((ref_id, path, line, name))
    return kept
