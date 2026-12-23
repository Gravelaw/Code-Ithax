"""The service layer: the only thing api/ and mcp/ call. Plain synchronous functions returning
JSON-ready dicts; async callers wrap them with ``anyio.to_thread``."""

from __future__ import annotations

import json
import re
import shutil
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar

from codeithax import API_VERSION, __version__
from codeithax.core import build_config, editor_config, llm_config, ws_settings
from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.ids import LANGS, SymbolId, SymbolIdError
from codeithax.core.logging import get_logger
from codeithax.core.models import Confidence, EdgeKind, Resolver, SymbolKind
from codeithax.graph import export as graph_export
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import IndexReport, default_adapters, index_workspace
from codeithax.index.upgrade import (
    UpgradeReport,
    upgrade_calls,
    upgrade_with_lsp,
    upgrade_with_pyright,
    upgrade_with_scip,
)
from codeithax.index.watcher import Watcher
from codeithax.lang.notebook import NOTEBOOK_MAX_BYTES, source_text
from codeithax.llm import client as llm_client
from codeithax.precise import lsp
from codeithax.precise.jedi_upgrade import close_helper, safe_for
from codeithax.precise.scip_run import ScipMissing, ScipRun, run_indexer
from codeithax.runner.jobs import JobContext, JobFailed, JobManager
from codeithax.services import (
    approvals,
    block_params,
    blocks,
    bookmarks,
    call_suggest,
    clusters,
    concepts,
    doc_links,
    editor,
    error_graph,
    errors,
    explain,
    explore,
    flows,
    health,
    history,
    impact,
    node_styles,
    notes,
    notes_share,
    overlays,
    rules,
    sample,
    start_here,
    stats,
    summaries,
    suspects,
    testing,
    trend,
    views,
)
from codeithax.services.workspaces import Workspace, WorkspaceRegistry
from codeithax.store import query as query_views
from codeithax.store.repo import FileRow, NodeRow, SymbolRow

_DRIVE = re.compile(r"[A-Za-z]:")
_NAME = re.compile(r"[^\W\d]\w*")  # an identifier  # a Windows drive letter; other colons are legal in POSIX names

CAPABILITIES = [
    "symbols.search",
    "symbols.search.filters",
    "symbols.get",
    "symbols.edges",
    "files.status",
    "files.source",
    "stats.project",
    "nav.definition",
    "nav.references",
    "graph.calls",
    "graph.modules",
    "jobs",
    "index.precise",
    "index.pyright",
    "events.seq",
    "nav.editor",
    "tests.run",
    "tests.coverage",
    "blocks.run",
    "history",
    "notes",
    "graph.explore",
    "graph.concepts",
]


log = get_logger("services")


TRACED_SUSPECTS = 5  # suspects returned with a newly traced error; GET .../suspects gives more


class Services:
    def __init__(self, workers: int = 2, watch: bool = False, precise: bool = False) -> None:
        self.bus = EventBus()
        self.workspaces = WorkspaceRegistry()
        self.jobs = JobManager(self.bus, workers=workers)
        self.langs = sorted({a.lang_id for a in default_adapters()})
        self.watch = watch  # re-index saved files in every open workspace (IDX-06)
        self.precise = precise  # after each index pass, upgrade changed files' Python calls with Jedi (IDX-07)
        self._watchers: dict[str, Watcher] = {}
        self._docs: dict[str, doc_links.DocIndex] = {}
        self._llm_lock = threading.Lock()
        self._llm_job: tuple[str, str, str, str] | None = None  # the latest LLM job: id, type, workspace, target
        self.lsp = lsp.LspPool(keep=self._may_run_servers)  # kept running between lookups (ADR-72)
        self._closing = False
        self._retry_lock = threading.Lock()  # one retry of a job at a time, so a job is retried once

    def _may_run_servers(self, wid: str) -> bool:
        try:
            return self.workspaces.get(wid).trusted
        except CodeIthaxError:
            return False  # closed

    def close(self) -> None:
        self._closing = True  # a watcher pass still waiting for the index lock then does nothing
        for w in self._watchers.values():
            w.stop()
        self._watchers.clear()
        self.jobs.shutdown()
        self.lsp.close_all()
        self.workspaces.close_all()
        close_helper()  # Jedi's helper is process-wide; any later upgrade starts a new one

    # -- server ------------------------------------------------------------------
    def hello(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "api_version": API_VERSION,
            "capabilities": [*CAPABILITIES, *(["index.watch"] if self.watch else [])],
            "seq": self.bus.seq,
        }

    def open_workspace(self, root: Path) -> dict[str, Any]:
        ws = self.workspaces.open(root)
        self.jobs.resume_workspace(ws.id)
        self._watch(ws)
        return self._ws_info(ws)

    def open_sample(self) -> dict[str, Any]:
        """Open the tutorial's sample project, from the person's own copy, and index it (NAV-08, ADR-99)."""
        info = self.open_workspace(sample.own_copy())
        self.start_index(info["id"])
        return info

    def _watch(self, ws: Workspace) -> None:
        if self.watch and ws.id not in self._watchers:
            watcher = Watcher(
                ws.root,
                lambda paths: self._on_files_changed(ws, paths),
                on_state=lambda state, reason: self.bus.publish("watch.state", ws.id, state=state, reason=reason),
            )
            self._watchers[ws.id] = watcher
            watcher.start()

    def _on_files_changed(self, ws: Workspace, paths: set[str] | None) -> None:
        """Called on the watcher's thread. Changed files are re-indexed right here. A full pass (an
        ignore file changed, or a branch switch changed hundreds of files) runs as an index job, so it
        shows progress and can be cancelled; it still reads only files whose size or time changed.
        Both wait for a running index rather than join it: its walk may be past the changed files."""
        if paths is None:
            self._submit_full_pass(ws)
            return
        with ws.index_lock:
            if self._closing or ws.closed:
                return
            rep = index_workspace(ws.root, ws.store, paths=paths)
        if rep.changed or rep.removed or rep.failed or rep.skipped_large:
            self.bus.publish("index.updated", ws.id, counts=ws.store.counts(), paths=sorted(paths))
        self._after_index(ws, rep, full=False)

    def _submit_full_pass(self, ws: Workspace) -> None:
        def run(ctx: JobContext) -> dict[str, Any]:
            with ws.index_lock:
                with ws.full_pass_lock:
                    if ws.full_pass_job == ctx.job_id:
                        ws.full_pass_job = None  # the walk starts now: later changes need a new pass
                if self._closing:
                    return {}
                rep = index_workspace(ws.root, ws.store, progress=ctx.progress, cancelled=ctx.cancelled)
            if rep.changed or rep.removed or rep.failed or rep.skipped_large:
                self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return self._after_index(ws, rep)

        with ws.full_pass_lock:
            if self._closing or ws.closed:
                return
            if ws.full_pass_job is not None:
                waiting = ws.store.get_job(ws.full_pass_job)
                if waiting is not None and waiting.state in ("queued", "running"):
                    return  # that pass has not started its walk, so it will see this change too
            # Submitted under the lock, so the job cannot look for its id before it is recorded.
            ws.full_pass_job = self.jobs.submit(
                ws.id, ws.store, "index", run, {"reason": "files changed"}, "system", exclusive=False
            )

    def list_workspaces(self) -> list[dict[str, Any]]:
        return [self._ws_info(w) for w in self.workspaces.all()]

    def workspace(self, wid: str) -> dict[str, Any]:
        """The list entry plus what the workspace settings page shows (WS-01, ADR-71)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            overview = ws.store.index_overview()
        scip = ws.store.last_job("scip")
        scip_at = scip.finished_at if scip and ws.store.has_evidence(Resolver.SCIP) else None
        pyright = ws.store.last_job("pyright")
        pyright_at = pyright.finished_at if pyright else None
        if not ws.store.has_evidence(Resolver.LSP, "py", pyright_at):  # one symbol's check records it too (ADR-72)
            pyright_at = None
        return {
            **self._ws_info(ws),
            **overview,
            "subprojects": _subprojects(ws.root),
            "index_bytes": sum(
                f.stat().st_size for n in ("index.db", "index.db-wal") if (f := ws.data_dir / n).is_file()
            ),
            "precise": {"jedi": self.precise, "scip_at": scip_at, "pyright_at": pyright_at},
            "git_branch": _git_branch(ws.root),
        }

    def forget_workspace(self, wid: str, purge: bool = False) -> None:
        """Close a workspace and delete its index (ADR-71). state.db (notes, test runs, approvals) and the
        per-user settings stay unless ``purge``, so opening the folder again brings them back."""
        ws = self.workspaces.detach(wid)  # no new request finds it
        self._docs.pop(wid, None)
        watcher = self._watchers.pop(wid, None)
        if watcher is not None:
            watcher.stop()
        if not self.jobs.stop_workspace(wid):
            self.jobs.resume_workspace(wid)
            self.workspaces.attach(ws)
            self._watch(ws)
            raise CodeIthaxError("conflict", "a job of this workspace did not stop within 30 s; try again")
        self.lsp.close_workspace(wid)  # its lookups have ended
        left: list[str] = []
        try:
            with ws.index_lock:  # a watcher pass still running finishes first
                ws.closed = True
                ws.store.close()
            try:
                for name in ("index.db", "index.db-wal", "index.db-shm"):
                    try:
                        (ws.data_dir / name).unlink(missing_ok=True)
                    except OSError:
                        left.append(str(ws.data_dir / name))
            finally:
                ws.lock.release()
            if purge:  # after the owner lock is released (Windows cannot delete a locked, open file), while
                # the registry still refuses to open the folder again, so no new store is deleted under it
                shutil.rmtree(ws.data_dir, onexc=lambda _f, path, _e: None if path in left else left.append(path))
        finally:  # whatever failed, the folder can be opened again and its jobs run
            self.workspaces.closed(wid)
            self.jobs.resume_workspace(wid)
        self.bus.publish("workspace.closed", wid, purged=purge and not left)
        if left:
            raise CodeIthaxError(
                "conflict", "the workspace was closed but some of its data could not be deleted", {"left": left[:20]}
            )

    def workspace_settings(self, wid: str) -> dict[str, Any]:
        """Per-user settings (ADR-71). Commands are read only here: the CLI sets them (ADR-30, ADR-36)."""
        ws = self.workspaces.get(wid)
        return {
            "skip": ws_settings.load_skip(ws.root),
            "test_run_timeout_s": ws_settings.load_test_timeout(ws.root),
            "build_command": build_config.load_command(ws.root),
            "build_command_cli": "codeithax build set",
        }

    def put_workspace_settings(
        self, wid: str, skip: list[str] | None = None, test_run_timeout_s: int | None = None
    ) -> dict[str, Any]:
        ws = self.workspaces.get(wid)
        if test_run_timeout_s is not None:
            ws_settings.check_timeout(test_run_timeout_s)
        if skip is not None:
            ws_settings.check_skip(skip)  # check both before writing either
        if test_run_timeout_s is not None:
            ws_settings.save_test_timeout(ws.root, test_run_timeout_s)
        if skip is not None and ws_settings.check_skip(skip) != ws_settings.load_skip(ws.root):
            ws_settings.save_skip(ws.root, skip)
            if (watcher := self._watchers.get(wid)) is not None:
                watcher.reload_rules()
            self._submit_full_pass(ws)  # newly skipped files leave the index, unskipped ones come in
        return self.workspace_settings(wid)

    def _ws_info(self, ws: Workspace) -> dict[str, Any]:
        return {
            "id": ws.id,
            "root": str(ws.root),
            "name": ws.root.name,
            "trusted": ws.trusted,
            "counts": ws.store.counts(),
            "watch": watcher.state if (watcher := self._watchers.get(ws.id)) else "off",
        }

    # -- indexing ------------------------------------------------------------------
    def start_index(self, wid: str, started_by: str = "user") -> dict[str, Any]:
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        return {"job_id": self._submit_index(self.workspaces.get(wid), started_by)}

    def _submit_index(self, ws: Workspace, started_by: str) -> str:
        def run(ctx: JobContext) -> dict[str, Any]:
            with ws.index_lock:
                rep = index_workspace(ws.root, ws.store, progress=ctx.progress, cancelled=ctx.cancelled)
            self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return self._after_index(ws, rep)

        return self.jobs.submit(ws.id, ws.store, "index", run, {}, started_by)

    def _after_index(self, ws: Workspace, rep: IndexReport, full: bool = True) -> dict[str, Any]:
        """Queue the precise upgrade for the files a pass wrote (for every file after a whole pass, when the
        last upgrade was cut off by a server that stopped), and after a whole pass that was not cancelled
        snapshot the stats of a commit seen for the first time (STATS-08, ADR-42): a pass over a
        few changed files, or a cancelled one, may leave the index part way to the commit. The pass's
        report as a job result."""
        if not rep.cancelled:
            self._reanchor(ws)
        if full and not rep.cancelled:
            trend.take(ws, refresh=False)
        if self.precise and not self._closing and self._precise_allowed(ws):
            if full and not rep.cancelled and self._precise_owed(ws):
                # files no upgrade has reached that no pass will write again: a server that stopped part
                # way, or a workspace first indexed by `codeithax index`, which runs no upgrade
                self._submit_precise(ws, None, "system")
            elif rep.written:
                self._submit_precise(ws, rep.written, "system")
        return {k: v for k, v in asdict(rep).items() if k != "written"}

    def _reanchor(self, ws: Workspace) -> None:
        """Keep notes, then bookmarks, on their symbols after a pass (NOTE-02, ADR-48). A failure is logged
        and never fails the pass; one in bookmarks never holds back the notes' events."""
        try:
            with ws.index_lock, ws.notes_lock:  # never against an index another pass is part way through
                came = notes_share.sync(ws)[2]  # notes a pull brought, first, so they are placed too (ADR-46)
                changed = notes.reanchor(ws)
                came += notes_share.sync(ws)[2]  # then the files of the notes that moved
        except Exception:  # re-anchoring is a side effect of the pass: never fail it
            log.warning("re-anchoring notes failed", exc_info=True)
        else:
            if came:
                self.bus.publish("note.updated", ws.id, notes=sorted(set(came)))
            if changed:
                self.bus.publish("note.anchor_changed", ws.id, notes=changed)
        try:
            with ws.index_lock, ws.notes_lock:
                marks = notes.reanchor(ws, "bookmarks")  # bookmarks are anchored as notes are (ADR-48)
        except Exception:
            log.warning("re-anchoring bookmarks failed", exc_info=True)
            return
        if marks:
            self.bus.publish("bookmark.anchor_changed", ws.id, bookmarks=marks)

    def start_precise(self, wid: str, started_by: str = "user", fresh_only: bool = False) -> dict[str, Any]:
        """Upgrade every Python file's call edges with Jedi, as a background job (IDX-07)."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        if not self._precise_allowed(ws):
            ws.require_trust("The Jedi upgrade (this workspace overlaps the server's own import path)")
        return {"job_id": self._submit_precise(ws, None, started_by, fresh_only)}

    SCIP_LANGS = ("py", "ts")

    def start_scip(self, wid: str, langs: list[str] | None = None, started_by: str = "user") -> dict[str, Any]:
        """Run the SCIP indexers (scip-python; scip-typescript for JavaScript and TypeScript) over the
        workspace and upgrade or dispute its call and read edges with their answers, as a ``scip`` job
        (ADR-70). The indexers run the project's tooling, so the workspace must be trusted (ADR-18)."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        bad = [lang for lang in langs or () if lang not in self.SCIP_LANGS]
        if bad:
            raise CodeIthaxError("bad_request", f"langs must be among {', '.join(self.SCIP_LANGS)}")
        ws = self.workspaces.get(wid)
        ws.require_trust("Running a SCIP indexer")

        def run(ctx: JobContext) -> dict[str, Any]:
            def index(lang: str) -> ScipRun:
                if not ws.trusted:  # trust may have been withdrawn since the job was queued
                    raise JobFailed("the workspace is no longer trusted", "untrusted")
                try:
                    return run_indexer(ws.root, lang, stop=ctx.cancelled)
                except ScipMissing as e:
                    return ScipRun(lang, None, str(e), missing=True)

            rep = upgrade_with_scip(
                ws.root, ws.store, ws.index_lock, index, langs, progress=ctx.progress, cancelled=ctx.cancelled
            )
            if rep.errors and not rep.langs and not rep.cancelled:
                cause = "environment" if set(rep.missing) == set(rep.errors) else "user_code"
                raise JobFailed("; ".join(rep.errors.values()), cause)
            if rep.files:
                self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return asdict(rep)

        return {"job_id": self.jobs.submit(ws.id, ws.store, "scip", run, {"langs": langs}, started_by, exclusive=False)}

    def start_lsp(self, wid: str, symbol_id: str, started_by: str = "user") -> dict[str, Any]:
        """Ask the language's server (pyright, typescript-language-server, clangd) where each call and read
        inside one symbol goes, and upgrade or dispute those edges with its answers, as an ``lsp`` job
        (ADR-72). Servers read the project's configuration and may load its plugins, so the workspace must
        be trusted (ADR-18). The server is kept running for the next lookup and closed when idle."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        symbol = ws.store.get_symbol(symbol_id)
        if symbol is None:
            raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
        lang = lsp.lang_of(symbol.path)
        if lang is None:
            raise CodeIthaxError("bad_request", "no language server is used for this file")
        if not ws.trusted:
            self.lsp.close_workspace(ws.id)  # a server started while it was trusted runs no longer
        ws.require_trust("Starting a language server")

        def run(ctx: JobContext) -> dict[str, Any]:
            if not ws.trusted:  # trust may have been withdrawn since the job was queued
                self.lsp.close_workspace(ws.id)
                raise JobFailed("the workspace is no longer trusted", "untrusted")
            now = ws.store.get_symbol(symbol_id)  # its lines as indexed now
            if now is None:
                raise JobFailed(f"the symbol {symbol_id} is no longer in the index", "user_code")
            try:
                with self.lsp.lease(ws.id, ws.root, lang) as client:
                    rep = upgrade_with_lsp(ws.root, ws.store, ws.index_lock, client, now, ctx.cancelled)
                    rep.server = Path(client.argv[0]).name
            except lsp.LspMissing as e:
                raise JobFailed(str(e), "environment") from e
            except (lsp.LspError, OSError) as e:
                raise JobFailed(f"the language server failed: {e}", "environment") from e
            if rep.confirmed or rep.confirmed_reads or rep.disputed:
                self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return asdict(rep)

        return {"job_id": self.jobs.submit(ws.id, ws.store, "lsp", run, {"id": symbol_id}, started_by, exclusive=False)}

    def start_pyright(self, wid: str, started_by: str = "user") -> dict[str, Any]:
        """Check every Python call and read with pyright (or basedpyright), as a ``pyright`` job (ADR-93): a second
        checker beside Jedi, run on request. It reads the project's configuration, so the workspace must be trusted."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        if not ws.trusted:
            self.lsp.close_workspace(ws.id)
        ws.require_trust("Starting a language server")

        @contextmanager
        def lease() -> Iterator[lsp.LspClient]:
            if not ws.trusted:  # it may be withdrawn at any file of a long run
                self.lsp.close_workspace(ws.id)
                raise JobFailed("the workspace is no longer trusted", "untrusted")
            with self.lsp.lease(ws.id, ws.root, "py") as client:
                yield client

        def run(ctx: JobContext) -> dict[str, Any]:
            try:
                rep = upgrade_with_pyright(ws.root, ws.store, ws.index_lock, lease, ctx.progress, ctx.cancelled)
            except lsp.LspMissing as e:
                raise JobFailed(str(e), "environment") from e
            except (lsp.LspError, OSError) as e:
                raise JobFailed(f"the language server failed: {e}", "environment") from e
            finally:  # what was recorded before a failure or a stop is in the index too
                self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return asdict(rep)

        return {"job_id": self.jobs.submit(ws.id, ws.store, "pyright", run, {}, started_by)}

    @staticmethod
    def _precise_owed(ws: Workspace) -> bool:
        """Whether files may hold calls no upgrade has checked: no precise job ever ran in this workspace
        (it was indexed by the command line), or the newest was cut off by a server that stopped
        (``fail_interrupted_jobs``)."""
        last = ws.store.newest_job("precise")
        return last is None or (last.state == "failed" and (last.result or {}).get("cause") == "interrupted")

    @staticmethod
    def _precise_allowed(ws: Workspace) -> bool:
        """Jedi imports compiled modules from the server's own import path, so a workspace that overlaps
        that path needs trust first (ADR-18); any other workspace is only read."""
        return ws.trusted or safe_for(ws.root)

    def _submit_precise(self, ws: Workspace, paths: list[str] | None, started_by: str, fresh_only: bool = False) -> str:
        """Queue the precise upgrade of ``paths`` (None: every file) onto the precise job that is queued or
        running, or start one. With ``fresh_only`` (a retry, ADR-62), a live job is ``conflict`` and is
        handed nothing: the check and the queueing are one hold of the lock."""

        def run(ctx: JobContext) -> dict[str, Any]:
            total = UpgradeReport()
            while not ctx.cancelled():
                if not self._precise_allowed(ws):  # trust may have been withdrawn since it was queued
                    with ws.precise_lock:
                        ws.precise_all, ws.precise_paths, ws.precise_job = False, set(), None
                    raise JobFailed("the workspace is no longer trusted", "untrusted")
                with ws.precise_lock:
                    take_all, take = ws.precise_all, ws.precise_paths
                    ws.precise_all, ws.precise_paths = False, set()
                    if not take_all and not take:
                        if ws.precise_job == ctx.job_id:
                            ws.precise_job = None
                        break
                rep = upgrade_calls(
                    ws.root,
                    ws.store,
                    ws.index_lock,
                    None if take_all else take,
                    ctx.progress,
                    ctx.cancelled,
                    trusted=ws.trusted,
                )
                total.files, total.calls = total.files + rep.files, total.calls + rep.calls
                total.reads += rep.reads
                total.confirmed += rep.confirmed
                total.confirmed_reads += rep.confirmed_reads
                total.disputed += rep.disputed
                total.skipped += rep.skipped
                total.cancelled = rep.cancelled
                if rep.refused:  # the worker's own import path holds the workspace (ADR-81 addendum)
                    with ws.precise_lock:
                        ws.precise_all, ws.precise_paths, ws.precise_job = False, set(), None
                    raise JobFailed("the Jedi worker's import path overlaps the workspace: trust it first", "untrusted")
                if rep.cancelled:  # what this pass took goes back in the queue for the next request
                    with ws.precise_lock:
                        ws.precise_all = ws.precise_all or take_all
                        ws.precise_paths |= take
            if total.confirmed or total.confirmed_reads or total.disputed:
                self.bus.publish("index.updated", ws.id, counts=ws.store.counts())
            return asdict(total)

        with ws.precise_lock:
            if fresh_only and ws.precise_job is not None:
                live = ws.store.get_job(ws.precise_job)
                if live is not None and live.state in ("queued", "running"):
                    raise CodeIthaxError(
                        "conflict", f"a precise job is running (job {ws.precise_job}): retry once it has ended"
                    )
            if paths is None:
                ws.precise_all = True
            else:
                ws.precise_paths.update(paths)
            if ws.precise_job is not None:
                running = ws.store.get_job(ws.precise_job)
                if running is not None and running.state in ("queued", "running"):
                    return ws.precise_job  # it takes these paths before it finishes
            ws.precise_job = self.jobs.submit(ws.id, ws.store, "precise", run, {}, started_by, exclusive=False)
            return ws.precise_job

    FILE_STATUSES = ("fresh", "stale", "failed", "skipped")

    def file_status(self, wid: str, status: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Index status of every file: fresh, stale, failed or skipped, with the parser error if any.

        A file is stale when it changed or vanished on disk since it was indexed. A fresh file can
        still carry ``parse_errors`` and ``error``: tree-sitter indexes what it can around them.
        Failed and skipped files keep that status until the next index, even if the file has since
        been fixed or has shrunk on disk.
        """
        if status is not None and status not in self.FILE_STATUSES:
            raise CodeIthaxError("bad_request", f"status must be one of {', '.join(self.FILE_STATUSES)}")
        ws = self.workspaces.get(wid)
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        counts = dict.fromkeys(self.FILE_STATUSES, 0)
        matched: list[dict[str, Any]] = []
        for row in ws.store.file_rows():
            item = {**asdict(row), "status": self._status_of(ws.root, row)}
            counts[item["status"]] += 1
            if status is None or item["status"] == status:
                matched.append(item)
        return {"counts": counts, "items": matched[offset : offset + limit], "limit": limit, "offset": offset}

    @staticmethod
    def _status_of(root: Path, row: FileRow) -> str:
        if row.state != "indexed":
            return row.state
        try:
            st = (root / row.path).stat()
        except OSError:
            return "stale"
        return "fresh" if (st.st_size, st.st_mtime_ns) == (row.size, row.mtime_ns) else "stale"

    # -- jobs --------------------------------------------------------------------
    def job_status(self, wid: str, job_id: str) -> dict[str, Any]:
        job = self.workspaces.get(wid).store.get_job(job_id)
        if job is None:
            raise CodeIthaxError("not_found", f"no job {job_id!r}")
        return asdict(job)

    def list_jobs(self, wid: str) -> list[dict[str, Any]]:
        return [asdict(j) for j in self.workspaces.get(wid).store.list_jobs()]

    def cancel_job(self, wid: str, job_id: str) -> dict[str, Any]:
        self.workspaces.get(wid)
        return {"cancelled": self.jobs.cancel(job_id)}

    RETRYABLE_STATES = ("failed", "cancelled")

    def retry_job(self, wid: str, job_id: str) -> dict[str, Any]:
        """Start a failed or cancelled job again as a new job, attempt one higher, with what it was started
        with (ADR-62; NFR-06). It goes through the same start as the first time, so trust, the test ids
        and the block are checked again. While a job of a type that runs one at a time is running (the
        start hands that one back) the retry is ``conflict`` and the failed job stays retryable. A job is
        retried once: its result then names the new job (``retried_by``), and a second retry of it is
        ``conflict``. The user asks for it (REST); the new job is ``started_by`` user."""
        ws = self.workspaces.get(wid)
        with self._retry_lock:
            job = ws.store.get_job(job_id)
            params = ws.store.job_params(job_id)
            if job is None or params is None:
                raise CodeIthaxError("not_found", f"no job {job_id!r}")
            if job.state not in self.RETRYABLE_STATES:
                raise CodeIthaxError(
                    "conflict", f"job {job_id} is {job.state}: only a failed or cancelled job is retried"
                )
            if done := (job.result or {}).get("retried_by"):  # a second click or tab: retry the retry instead
                raise CodeIthaxError("conflict", f"job {job_id} was retried already, as job {done}")
            with self.jobs.attempt(job.attempt + 1) as created:
                started = self._restart(wid, job.type, params)
            if started["job_id"] not in created:  # one of its type is running (or still ending): not this work
                raise CodeIthaxError(
                    "conflict", f"a {job.type} job is running (job {started['job_id']}): retry once it has ended"
                )
            ws.store.update_job(job_id, result={**(job.result or {}), "retried_by": started["job_id"]})
        return {**started, "retry_of": job_id}

    def _restart(self, wid: str, job_type: str, params: dict[str, Any]) -> dict[str, Any]:
        test_ids = params.get("test_ids")
        if job_type == "index":
            return self.start_index(wid)
        if job_type == "precise":
            return self.start_precise(wid, fresh_only=True)
        if job_type == "pyright":
            return self.start_pyright(wid)
        if job_type == "scip":
            return self.start_scip(wid, params.get("langs"))
        if job_type == "tests.discover":
            return self.start_test_discovery(wid)
        if job_type == "tests.run":
            return self.start_test_run(wid, test_ids)
        if job_type == "tests.coverage":
            return self.start_test_coverage(wid, test_ids)
        if job_type == "history.walk":
            return self.start_history_walk(wid, params.get("limit"))
        if job_type == "blocks.run":  # the inputs that ran, not the case's inputs as they are now
            return self.start_block_run(
                wid,
                str(params.get("symbol_id", "")),
                params.get("inputs") or {},
                timeout_s=params.get("timeout_s"),
                max_rss_mb=params.get("max_rss_mb"),
            )
        raise CodeIthaxError("bad_request", f"a {job_type} job cannot be retried")

    # -- symbols -------------------------------------------------------------------
    @staticmethod
    def _check_id(symbol_id: str) -> None:
        try:
            SymbolId.parse(symbol_id)
        except SymbolIdError as e:
            raise CodeIthaxError("bad_symbol_id", str(e)) from e

    SYMBOL_KINDS = tuple(k.name.lower() for k in SymbolKind)

    @staticmethod
    def graph_schema() -> dict[str, Any]:
        """What the index's answers are made of (MCP resource codeithax://schema, ADR-69): the symbol ID
        format and the names of symbol kinds, edge kinds, confidences and resolvers, from the code."""
        return {
            "symbol_id": {
                "format": "<lang>:<relative path>:<qualified name>[#<overload tag>][/<block>...]",
                "langs": sorted(LANGS),
                "examples": [
                    "py:src/shop/orders.py:OrderService.submit",
                    "cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3",
                    "py:src/shop/orders.py:OrderService.submit/if[2]/for[1]",
                ],
                "escaping": "in the path %, : and # are percent-encoded; in the qualified name %, # and /",
            },
            "symbol_kinds": [k.name.lower() for k in SymbolKind],
            "edge_kinds": [k.name.lower() for k in EdgeKind],
            "confidences": [c.name.lower() for c in Confidence],  # lowest first: a higher one always wins
            # Evidence tiers, weakest first; a request's route weighs as much as a name found in the syntax tree.
            "resolvers": [
                r.name.lower() for r in sorted(Resolver, key=lambda r: 1.5 if r is Resolver.ROUTE else r.value)
            ],
        }

    LANG_ALIASES: ClassVar[dict[str, str]] = {"python": "py", "javascript": "js", "typescript": "ts", "c++": "cpp"}

    @staticmethod
    def _names(value: str | list[str] | None) -> list[str]:
        """Filter values from any client: a list, or one comma-separated string (REST query)."""
        if value is None:
            return []
        items = value.split(",") if isinstance(value, str) else value
        if not isinstance(items, list) or not all(isinstance(v, str) for v in items):
            raise CodeIthaxError("bad_request", "a filter must be a string or a list of strings")
        return [v.strip().lower() for v in items if v.strip()]

    def _symbol_filters(
        self, kind: str | list[str] | None, lang: str | list[str] | None
    ) -> tuple[list[SymbolKind], list[str]]:
        """Symbol kind and language names, checked: ``python`` is accepted for ``py``."""
        kinds: list[SymbolKind] = []
        for k in self._names(kind):
            if k not in self.SYMBOL_KINDS:
                raise CodeIthaxError("bad_request", f"unknown kind {k!r}; one of {', '.join(self.SYMBOL_KINDS)}")
            kinds.append(SymbolKind[k.upper()])
        langs: list[str] = []
        for code in self._names(lang):
            code = self.LANG_ALIASES.get(code, code)
            if code not in self.langs:
                raise CodeIthaxError("bad_request", f"unknown lang {code!r}; one of {', '.join(self.langs)}")
            langs.append(code)
        return kinds, langs

    def search_symbols(
        self,
        wid: str,
        query: str,
        limit: int = 50,
        offset: int = 0,
        kind: str | list[str] | None = None,
        lang: str | list[str] | None = None,
    ) -> dict[str, Any]:
        """Full-text symbol search (NAV-01), optionally narrowed to symbol kinds and languages.

        ``kind`` takes names such as ``function`` or ``class``; ``lang`` takes adapter ids such as
        ``py`` (``python`` is accepted too). Several values in one filter match any of them.
        """
        if not query.strip():
            raise CodeIthaxError("bad_request", "query is empty")
        kinds, langs = self._symbol_filters(kind, lang)
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        store = self.workspaces.get(wid).store
        rows = store.search_symbols(query, limit=limit, offset=offset, kinds=kinds, langs=langs)
        return {
            "items": [asdict(r) for r in rows],
            "limit": limit,
            "offset": offset,
            "kind": [k.name.lower() for k in kinds],
            "lang": langs,
        }

    def find_files(self, wid: str, query: str, limit: int = 20) -> dict[str, Any]:
        """Indexed files whose path has every word of ``query`` in it, best first (NAV-01): a file name
        before a folder's, code before tests, fixtures and generated files."""
        if not query.strip():
            raise CodeIthaxError("bad_request", "query is empty")
        rows = self.workspaces.get(wid).store.find_files(query, max(1, min(limit, 200)))
        return {"items": [{"path": path, "lang": lang, "symbol_id": sid} for path, lang, sid in rows]}

    def get_symbol(self, wid: str, symbol_id: str, include_disputed: bool = False) -> dict[str, Any]:
        """A symbol, its children, and its relations both ways: ``callers`` are the edges into it, of every
        kind but ``contains`` (calls, references, reads and writes, tests and covers, inherits, overrides,
        imports), ``callees`` the edges out of it; calls a precise indexer disputed (IDX-07) only with
        ``include_disputed``, but always counted in ``disputed``. Its children stand for its ``contains`` edges."""
        self._check_id(symbol_id)
        store = self.workspaces.get(wid).store
        # Every kind: the inspector's Relations groups and the Explorer's Reads and Covered by read them here
        # (beta run: they were always empty, as only calls were listed).
        kinds = [k for k in EdgeKind if k != EdgeKind.CONTAINS]
        with store.snapshot():  # the symbol and its relations from one committed index
            sym = store.get_symbol(symbol_id)
            if sym is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            return {
                **asdict(sym),
                "getter": bool(store.getters([symbol_id])),  # its readers run it: nothing hands it on (ADR-87)
                "children": [asdict(c) for c in store.children(symbol_id)],
                "callers": [asdict(e) for e in store.edges(symbol_id, "in", kinds, include_disputed=include_disputed)],
                "callees": [asdict(e) for e in store.edges(symbol_id, "out", kinds, include_disputed=include_disputed)],
                "unfollowed": dict(zip(("calls_in", "calls_out"), store.unfollowed_calls([symbol_id]), strict=True)),
                "disputed": {
                    f"calls_{d}": store.disputed_calls([symbol_id], d).get(symbol_id, 0) for d in ("in", "out")
                },
            }

    def symbol_edges(
        self,
        wid: str,
        symbol_id: str,
        direction: str = "out",
        kinds: list[str] | None = None,
        min_confidence: str = "low",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """A symbol's edges of these kinds, one way, at ``min_confidence`` or above (IDX-05); disputed
        ones (IDX-07) only with ``include_disputed``."""
        self._check_id(symbol_id)
        floor = self._confidence(min_confidence)
        if direction not in {"in", "out"}:
            raise CodeIthaxError("bad_request", "direction must be 'in' or 'out'")
        try:
            ks = [EdgeKind[k.upper()] for k in (kinds or ["calls"])]
        except KeyError as e:
            raise CodeIthaxError("bad_request", f"unknown edge kind {e.args[0]!r}") from e
        rows = self.workspaces.get(wid).store.edges(symbol_id, direction, ks, floor, include_disputed)
        return {"items": [asdict(r) for r in rows]}

    SOURCE_MAX_LINES = 5000
    SOURCE_MAX_BYTES = 1_000_000

    @staticmethod
    def _relative(path: str) -> None:
        """Refuse a path that is not workspace-relative or that climbs out with ``..``."""
        rel = PurePosixPath(path)
        if not path or rel.is_absolute() or ".." in rel.parts or "\\" in path or _DRIVE.match(path):
            raise CodeIthaxError("bad_request", "path must be relative to the workspace root, without '..'")

    def file_source(self, wid: str, path: str, start: int | None = None, end: int | None = None) -> dict[str, Any]:
        """Lines of an indexed file (NAV-02, the inspector's Code tab). ``start`` and ``end`` are
        1-based and inclusive; without them the whole file. Reading a file runs no project code, so
        no trust is needed; only files the index holds can be read, and never outside the root.
        """
        ws = self.workspaces.get(wid)
        self._relative(path)
        row = ws.store.file_row(path)
        if row is None:
            raise CodeIthaxError("not_found", f"no indexed file {path}")
        root = ws.root.resolve()
        full = (root / path).resolve()
        if not full.is_relative_to(root):
            raise CodeIthaxError("bad_request", "path leads outside the workspace root")
        notebook = path.endswith(".ipynb")  # shown as its virtual file, the lines its symbols count (ADR-61)
        cap = NOTEBOOK_MAX_BYTES if notebook else 4 * self.SOURCE_MAX_BYTES
        try:
            with full.open("rb") as f:
                data = f.read(cap + 1)
        except OSError as e:
            raise CodeIthaxError("not_found", f"cannot read {path}: {e.strerror or e}") from e
        if len(data) > cap:
            raise CodeIthaxError("bad_request", "file is too large to show")
        # Lines end at "\n" only, as the indexer counts them; str.splitlines would also break at form
        # feeds and U+2028, shifting every line after them against the symbols' line numbers.
        lines = source_text(path, data).decode("utf-8", errors="replace").split("\n")
        if lines[-1] == "":
            lines.pop()
        lines = [s[:-1] if s.endswith("\r") else s for s in lines]
        first = 1 if start is None else start
        last = len(lines) if end is None else min(end, len(lines))
        if first < 1 or (end is not None and end < first):
            raise CodeIthaxError("bad_request", "start must be at least 1 and end at least start")
        chunk = lines[first - 1 : last] if first <= last else []
        if len(chunk) > self.SOURCE_MAX_LINES or sum(len(s.encode()) + 1 for s in chunk) > self.SOURCE_MAX_BYTES:
            raise CodeIthaxError(
                "bad_request",
                f"ask for at most {self.SOURCE_MAX_LINES} lines and {self.SOURCE_MAX_BYTES // 1000} kB at a time",
            )
        return {
            "path": path,
            "lang": row.lang,
            "start_line": first,
            "end_line": first + len(chunk) - 1,
            "total_lines": len(lines),
            "lines": chunk,
            "stale": self._status_of(ws.root, row) == "stale",
        }

    def go_to_definition(self, wid: str, path: str, line: int, column: int) -> dict[str, Any]:
        """What the name at a 1-based line and column of an indexed file refers to (NAV-02).

        ``match`` says what was found: ``reference`` (a use; ``symbol`` is its target, or None when it
        is unresolved or ``external``, a library), ``definition`` (the cursor is on a symbol's own
        name), ``enclosing`` (no name there: the innermost symbol around the line) or ``none``.
        """
        if line < 1 or column < 1:
            raise CodeIthaxError("bad_request", "line and column are 1-based")
        text = self.file_source(wid, path, line, line)["lines"]  # checks the path and the file
        if not text:
            raise CodeIthaxError("bad_request", f"{path} has fewer than {line} lines")
        out: dict[str, Any] = {"path": path, "line": line, "column": column, "name": None}
        at = next((m for m in _NAME.finditer(text[0]) if m.start() <= column - 1 <= m.end()), None)
        store = self.workspaces.get(wid).store
        with store.snapshot():
            around = store.symbols_around(path, line)
            if at is not None:
                out["name"] = name = at.group()
                byte_col = len(text[0][: at.start()].encode())
                refs = [r for r in store.refs_on_line(path, line) if name in r.name.split(".")]
                if refs:  # the use that starts nearest before the name (a call starts at its object)
                    ref = max((r for r in refs if r.col <= byte_col), key=lambda r: r.col, default=refs[0])
                    target = store.get_symbol(ref.target_id) if ref.target_id else None
                    return {
                        **out,
                        "match": "reference",
                        "symbol": asdict(target) if target else None,
                        "kind": ref.kind,
                        "confidence": ref.confidence,
                        "how": ref.how,
                    }
                own = [s for s in around if s.name == name]
                if own:
                    return {**out, "match": "definition", "symbol": asdict(own[-1])}
            if around:
                return {**out, "match": "enclosing", "symbol": asdict(around[-1])}
            return {**out, "match": "none", "symbol": None}

    def find_references(
        self,
        wid: str,
        symbol_id: str,
        limit: int = 50,
        offset: int = 0,
        min_confidence: str = "low",
        kinds: str = "",
        symbol_kinds: str = "",
        langs: str = "",
        include_disputed: bool = False,
        test_states: str = "",
    ) -> dict[str, Any]:
        """Every place that uses a symbol, by file and line, with how sure each one is (NAV-02), at
        ``min_confidence`` or above (IDX-05). ``kinds`` (comma-separated edge kinds), ``symbol_kinds``
        (the using symbol's kind), ``langs`` (the language of the file holding the use) and
        ``test_states`` (the using symbol's test status: failing, passing, not_run, untested) narrow them
        (VIEW-05), so a filtered list pages on the server."""
        self._check_id(symbol_id)
        floor = self._confidence(min_confidence)
        try:
            ks = [EdgeKind[k.strip().upper()] for k in kinds.split(",") if k.strip()]
        except KeyError as exc:
            raise CodeIthaxError("bad_request", f"unknown edge kind {exc.args[0]!r}") from None
        if EdgeKind.CONTAINS in ks:  # containment is structure, never a use (it would always give 0)
            raise CodeIthaxError("bad_request", "contains is not a reference kind; see symbol edges")
        user_kinds, lang_codes = self._symbol_filters(symbol_kinds, langs)
        limit, offset = max(1, min(limit, 500)), max(0, offset)
        ws = self.workspaces.get(wid)
        store = ws.store
        with store.snapshot():
            if store.get_symbol(symbol_id) is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            users = testing.symbols_in_states(ws, test_states)
            total, rows = store.references(
                symbol_id, limit, offset, floor, ks, user_kinds, lang_codes, include_disputed, users
            )
        return {
            "symbol_id": symbol_id,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [asdict(r) for r in rows],
        }

    MAX_DEPTH = 5  # the spec caps graph depth at 5

    @staticmethod
    def _confidence(value: str) -> Confidence:
        try:
            return Confidence[value.upper()]
        except KeyError:
            raise CodeIthaxError("bad_request", "min_confidence must be low, medium or high") from None

    def call_hierarchy(
        self,
        wid: str,
        symbol_id: str,
        direction: str = "in",
        depth: int = 1,
        min_confidence: str = "low",
        limit: int = 200,
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """Callers (direction "in") or callees ("out") of a symbol, breadth first to ``depth`` levels,
        through call edges at ``min_confidence`` or above. ``nodes`` holds each symbol once with the
        level it was first reached at; ``truncated`` is set when ``limit`` nodes cut the walk short.
        ``unfollowed`` counts the calls the index could not follow that may belong here (calls by name
        to the nodes, or calls the nodes make; ``Store.unfollowed_calls``). ``disputed`` counts the disputed
        calls left out at the nodes the walk went through; 0 once they are followed."""
        self._check_id(symbol_id)
        if direction not in {"in", "out"}:
            raise CodeIthaxError("bad_request", "direction must be 'in' or 'out'")
        if not 1 <= depth <= self.MAX_DEPTH:
            raise CodeIthaxError("bad_request", f"depth must be 1 to {self.MAX_DEPTH}")
        floor, limit = self._confidence(min_confidence), max(1, min(limit, 1000))
        store = self.workspaces.get(wid).store
        with store.snapshot():
            root = store.get_symbol(symbol_id)
            if root is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            nodes = {root.id: {"id": root.id, "name": root.name, "path": root.path, "kind": root.kind, "depth": 0}}
            edges: list[dict[str, Any]] = []
            walked: list[str] = []  # the nodes whose calls were read: not those of the last level
            frontier, truncated = [root.id], False
            for level in range(1, depth + 1):
                walked += frontier
                reached: list[str] = []
                for sid in frontier:
                    for e in store.edges(sid, direction, include_disputed=include_disputed):
                        if Confidence[e.confidence.upper()] < floor:
                            continue
                        if e.other_id not in nodes:
                            if len(nodes) >= limit:
                                truncated = True
                                continue
                            nodes[e.other_id] = {
                                "id": e.other_id,
                                "name": e.other_name,
                                "path": e.other_path,
                                "kind": e.other_kind,
                            }
                            nodes[e.other_id]["depth"] = level
                            reached.append(e.other_id)
                        src, dst = (e.other_id, sid) if direction == "in" else (sid, e.other_id)
                        edges.append(
                            {
                                "src": src,
                                "dst": dst,
                                "confidence": e.confidence,
                                "resolver": e.resolver,
                                "line": e.line,
                                "disputed": e.disputed,
                            }
                        )
                frontier = reached
            calls_in, calls_out = store.unfollowed_calls(list(nodes))
            shown = include_disputed and floor <= Confidence.LOW  # each one is low confidence
            disputed = 0 if shown else sum(store.disputed_calls(walked, direction).values())
        return {
            "root": root.id,
            "direction": direction,
            "depth": depth,
            "nodes": list(nodes.values()),
            "edges": edges,
            "truncated": truncated,
            "unfollowed": calls_in if direction == "in" else calls_out,
            "disputed": disputed,
        }

    GRAPH_KINDS = (EdgeKind.CALLS, EdgeKind.IMPORTS, EdgeKind.INHERITS)
    FOCUS_KINDS = tuple(k for k in EdgeKind if k not in (EdgeKind.CONTAINS, EdgeKind.COVERS))
    MAX_HOPS = 3

    def focus_graph(
        self,
        wid: str,
        symbol_id: str,
        hops: int = 2,
        min_confidence: str = "low",
        limit: int = 500,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """The neighbourhood of a symbol (VIEW-02): every symbol within ``hops`` edges of it, following
        edges both ways (callers and callees, references, reads and writes, subclassing, imports, tests),
        at ``min_confidence`` or above. Each node carries the hop it was first reached at. Edges are those
        walked from a node closer than ``hops``, so links between two nodes on the last hop are not
        shown. ``kinds`` (comma-separated edge kinds) narrows the walk. ``truncated`` is set when ``limit``
        nodes (at most 2,000, NFR-04) cut the walk short."""
        self._check_id(symbol_id)
        if not 1 <= hops <= self.MAX_HOPS:
            raise CodeIthaxError("bad_request", f"hops must be 1 to {self.MAX_HOPS}")
        try:
            names = [k.strip() for k in kinds.split(",") if k.strip()]
            ks = [EdgeKind[k.upper()] for k in names] if names else list(self.FOCUS_KINDS)
        except KeyError as exc:
            raise CodeIthaxError("bad_request", f"unknown edge kind {exc.args[0]!r}") from None
        floor, limit = self._confidence(min_confidence), max(1, min(limit, 2000))
        store = self.workspaces.get(wid).store
        with store.snapshot():
            root = store.get_symbol(symbol_id)
            if root is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
            top = store.symbol_sid(symbol_id)
            assert top is not None  # the same snapshot has the symbol
            # By integer ID: a walk from a hub reads tens of thousands of edges to keep a few thousand.
            nodes = {top: {"id": root.id, "name": root.name, "kind": root.kind, "path": root.path,
                           "parent": root.parent_id, "hop": 0}}  # fmt: skip
            edges: dict[tuple[int, int, str], dict[str, Any]] = {}
            frontier, truncated = [top], False
            for hop in range(1, hops + 1):
                reached: list[int] = []
                for direction in ("out", "in"):
                    full = len(nodes) >= limit
                    links, left = store.edges_near(
                        frontier, direction, ks, floor, include_disputed, within=nodes.keys() if full else None
                    )
                    truncated = truncated or bool(store.symbol_nodes(left))
                    # Only as many symbols as there is room for, and one more to say the walk was cut.
                    fresh = list(dict.fromkeys(e.other for e in links if e.other not in nodes))
                    new: dict[int, NodeRow] = {}
                    for i in range(0, len(fresh), 500):
                        new |= store.symbol_nodes(fresh[i : i + 500])
                        if len(new) > limit - len(nodes):
                            break
                    for e in links:
                        if e.other not in nodes:
                            if e.other not in new:
                                continue  # not an indexed symbol, or past the limit
                            if len(nodes) >= limit:
                                truncated = True
                                continue
                            nodes[e.other] = {**new[e.other]._asdict(), "hop": hop}
                            reached.append(e.other)
                        src, dst = (e.mine, e.other) if direction == "out" else (e.other, e.mine)
                        edges.setdefault(
                            (src, dst, e.kind),
                            {
                                "src": nodes[src]["id"],
                                "dst": nodes[dst]["id"],
                                "kind": e.kind,
                                "confidence": e.confidence,
                                "resolver": e.resolver,
                                "line": e.line,
                                "disputed": e.disputed,
                            },
                        )
                frontier = sorted(reached, key=lambda sid: str(nodes[sid]["id"]))
        return {
            "root": root.id,
            "hops": hops,
            "nodes": list(nodes.values()),
            "edges": list(edges.values()),
            "truncated": truncated,
        }

    def module_graph(
        self,
        wid: str,
        path_prefix: str = "",
        level: str = "folder",
        min_confidence: str = "low",
        limit: int = 200,
        include_disputed: bool = False,
        cluster: str | None = None,
        overlay: str | None = None,
    ) -> dict[str, Any]:
        """Files, folders or module clusters (ADPT-01) under ``path_prefix`` and the dependencies between
        them (calls, imports, inherits), each link counting the symbol-level edges it stands for. Links
        that leave the prefix are counted on their node as ``external_out``/``external_in``. With more
        than ``limit`` nodes, the ones with the most symbols are kept and ``truncated`` is set.

        A node is ``aside`` when it holds only tests, generated files and sample projects, which the
        Overview draws under the project's own code.

        File and folder nodes carry the ``cluster`` they are in as last computed (a folder: the one most
        of its files are in); cluster nodes, ids ``cluster:<id>``, carry its ``name`` and ``folder``.
        ``cluster`` keeps only the files of that cluster.

        ``overlay`` (VIEW-07, ADR-86) adds, per node with any, how much of it is ``marked`` of its
        ``total``: ``cycles`` (files in an import cycle), ``unused`` or ``untested`` (functions and
        methods)."""
        if level not in {"file", "folder", "cluster"}:
            raise CodeIthaxError("bad_request", "level must be 'file', 'folder' or 'cluster'")
        floor, limit = self._confidence(min_confidence), max(1, min(limit, 2000))
        prefix = path_prefix.strip("/")
        store = self.workspaces.get(wid).store
        # Only a view by cluster computes clusters; file and folder nodes are tagged from the stored ones.
        rows = clusters.ensure(store) if level == "cluster" or cluster is not None else clusters.stored(store)
        where = clusters.of_files(rows)
        if cluster is not None and cluster not in {c.id for c in rows}:
            raise CodeIthaxError("not_found", f"no cluster {cluster}")

        def node(path: str) -> str | None:
            if prefix and path != prefix and not path.startswith(prefix + "/"):
                return None
            if cluster is not None and where.get(path) != cluster:
                return None
            if level == "cluster":
                return f"cluster:{where[path]}" if path in where else None
            return path if level == "file" else (path.rsplit("/", 1)[0] if "/" in path else ".")

        with store.snapshot():
            sizes, aside = store.symbol_counts(), store.aside_files()
            links = store.file_links(self.GRAPH_KINDS, floor, include_disputed)
            over = overlays.compute(self.workspaces.get(wid), overlay, sizes) if overlay is not None else None
        nodes: dict[str, dict[str, Any]] = {}
        votes: dict[str, Counter[str]] = {}
        for path, n in sizes.items():
            if (key := node(path)) is not None:
                entry = nodes.setdefault(
                    key,
                    {"id": key, "files": 0, "symbols": 0, "external_out": 0, "external_in": 0, "aside": True},
                )
                entry["aside"] = entry["aside"] and path in aside
                entry["files"] += 1
                entry["symbols"] += n
                if path in where:
                    votes.setdefault(key, Counter())[where[path]] += 1
        named = {f"cluster:{c.id}": c for c in rows}
        for key, entry in nodes.items():
            if not entry["aside"]:
                del entry["aside"]  # said only where it is so: an agent pays for every field
            if level == "cluster":
                entry["name"], entry["folder"] = named[key].name, named[key].folder
            elif key in votes:
                entry["cluster"] = min(votes[key].items(), key=lambda kv: (-kv[1], kv[0]))[0]
        truncated = len(nodes) > limit
        if truncated:
            keep = sorted(nodes.values(), key=lambda x: (-x["symbols"], x["id"]))[:limit]
            nodes = {x["id"]: x for x in keep}
        counted: dict[tuple[str, str, str], list[int]] = {}
        for src_path, dst_path, kind, n, disputed in links:
            a, b = node(src_path), node(dst_path)
            if a is not None and b is not None:
                if a != b and a in nodes and b in nodes:
                    total = counted.setdefault((a, b, kind), [0, 0])
                    total[0] += n
                    total[1] += disputed
            elif a is not None and a in nodes:
                nodes[a]["external_out"] += n
            elif b is not None and b in nodes:
                nodes[b]["external_in"] += n
        return {
            "path_prefix": prefix,
            "level": level,
            "nodes": sorted(nodes.values(), key=lambda x: x["id"]),
            "edges": [
                {"src": a, "dst": b, "kind": k, "count": n, "disputed": d}
                for (a, b, k), (n, d) in sorted(counted.items())
            ],
            "truncated": truncated,
            "overlay": over.on(nodes, node) if over is not None else None,
        }

    def update_cluster(
        self, wid: str, cluster_id: str, name: str | None = None, pinned: bool | None = None
    ) -> dict[str, Any]:
        """Rename, pin or unpin a module cluster (ADPT-01, ADR-47)."""
        return clusters.update(self.workspaces.get(wid).store, cluster_id, name, pinned)

    def export_graph(
        self,
        wid: str,
        view: str = "focus",
        fmt: str = "json",
        symbol_id: str = "",
        hops: int = 2,
        kinds: str = "",
        path_prefix: str = "",
        level: str = "folder",
        cluster: str | None = None,
        min_confidence: str = "low",
        limit: int | None = None,
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """The focus graph of ``symbol_id`` or the module graph under ``path_prefix`` as a file (WS-03,
        ADR-67): JSON, GraphML, DOT or Mermaid text, with the graph's own filters and limit."""
        if fmt not in graph_export.FORMATS:
            raise CodeIthaxError("bad_request", f"format must be one of {', '.join(graph_export.FORMATS)}")
        if view == "focus":
            if not symbol_id:
                raise CodeIthaxError("bad_request", "the focus view needs a symbol id")
            graph = self.focus_graph(
                wid, symbol_id, hops, min_confidence, 500 if limit is None else limit, kinds, include_disputed
            )
            name = symbol_id.rsplit(":", 1)[-1]
        elif view == "modules":
            graph = self.module_graph(
                wid, path_prefix, level, min_confidence, 200 if limit is None else limit, include_disputed, cluster
            )
            name = path_prefix.strip("/").rsplit("/", 1)[-1] or "modules"
        else:
            raise CodeIthaxError("bad_request", "view must be focus or modules")
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "graph"
        return {
            "format": fmt,
            "media_type": graph_export.MEDIA_TYPES[fmt],
            "filename": f"{stem}.{graph_export.EXTENSIONS[fmt]}",
            "nodes": len(graph["nodes"]),
            "edges": len(graph["edges"]),
            "truncated": bool(graph["truncated"]),
            "text": graph_export.export(graph, fmt),
        }

    def clusters(self, wid: str, path_prefix: str = "") -> dict[str, Any]:
        """The module clusters (ADPT-01) with a file under ``path_prefix``, largest first, with their
        member files. Computed when the index changed since they were stored (ADR-43)."""
        return clusters.listing(self.workspaces.get(wid).store, path_prefix.strip("/"))

    def entry_points(
        self, wid: str, kind: str = "", path_prefix: str = "", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """Where execution starts (ADPT-02, ADR-51): mains, CLI commands, HTTP routes and tests, paged."""
        return flows.entries(self.workspaces.get(wid).store, kind, path_prefix, limit, offset)

    def trace_flow(
        self,
        wid: str,
        entry_id: str = "",
        symbol_id: str = "",
        depth: int = 3,
        min_confidence: str = "medium",
        limit: int = 50,
        kinds: str = "",
        include_disputed: bool = False,
    ) -> dict[str, Any]:
        """Execution flows from an entry point, or through a symbol, with coverage confirmation (ADR-51)."""
        for sid in (entry_id, symbol_id):
            if sid:
                self._check_id(sid)
        store = self.workspaces.get(wid).store
        floor = self._confidence(min_confidence)
        return flows.trace(store, entry_id, symbol_id, depth, floor, limit, kinds, include_disputed)

    def impact(
        self,
        wid: str,
        symbol_id: str = "",
        diff: str = "",
        depth: int = 3,
        min_confidence: str = "medium",
        limit: int = 500,
        include_disputed: bool = False,
        uncommitted: bool = False,
    ) -> dict[str, Any]:
        """Symbols, callers, flows and tests that a symbol, a unified diff or the uncommitted changes affect
        (ADPT-03, UC-09)."""
        if symbol_id:
            self._check_id(symbol_id)
        floor = self._confidence(min_confidence)
        ws = self.workspaces.get(wid)
        return impact.impact(ws, symbol_id, diff, depth, floor, limit, include_disputed, uncommitted)

    QUERY_VIEWS = query_views.VIEWS  # documented views and their columns, for the MCP tool text

    def query_graph(self, wid: str, sql: str, limit: int = 100) -> dict[str, Any]:
        """One read-only SELECT over the documented views of the index (ADR-51 addendum 2), capped by rows,
        result size and time."""
        if not sql.strip():
            raise CodeIthaxError("bad_request", "sql is empty")
        if len(sql) > 20_000:
            raise CodeIthaxError("bad_request", "sql over 20,000 characters")
        ws = self.workspaces.get(wid)
        return ws.store.query(sql, limit)

    def file_outline(self, wid: str, path: str) -> dict[str, Any]:
        """A file's top-level symbols, each with its children nested to any depth (a class's methods
        under the class under the module), so an editor finds every symbol of the file (VSC-02). A
        child defined in another file (a C++ namespace's members elsewhere) is listed, not opened."""
        store = self.workspaces.get(wid).store

        def node(s: SymbolRow) -> dict[str, Any]:
            kids = store.children(s.id) if s.path == path else []
            return {**asdict(s), "children": [node(c) for c in kids]}

        with store.snapshot():
            top = store.file_symbols(path)
            if not top:
                raise CodeIthaxError("not_found", f"no indexed file {path}")
            return {"path": path, "items": [node(s) for s in top]}

    # -- stats -----------------------------------------------------------------------
    def project_stats(
        self,
        wid: str,
        group_by: str = "language",
        path_prefix: str = "",
        include_tests: bool = True,
        include_generated: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        store = self.workspaces.get(wid).store
        return stats.project_stats(store, group_by, path_prefix, include_tests, include_generated, limit)

    # -- tests (TEST-01, TEST-04, TEST-05, TEST-08; ADR-32) --------------------------------------
    def start_test_discovery(self, wid: str, started_by: str = "user") -> dict[str, Any]:
        """Find the project's tests with its own interpreter, as a job. Discovery imports test modules,
        so the workspace must be trusted."""
        ws = self._for_tests(wid, started_by, "Test discovery")
        return {
            "job_id": self.jobs.submit(
                ws.id, ws.store, "tests.discover", lambda ctx: testing.discover(ws, ctx), {}, started_by
            )
        }

    def start_test_run(self, wid: str, test_ids: list[str] | None = None, started_by: str = "user") -> dict[str, Any]:
        """Run the given tests (ids from ``list_tests``), or every test when none are given, as a job whose
        id is the run id. Results stream as ``tests.result`` events."""
        ws = self._for_tests(wid, started_by, "Running tests")
        if test_ids is not None:
            testing.check_ids(ws, test_ids)

        def run(ctx: JobContext) -> dict[str, Any]:
            try:
                return testing.run(ws, ctx, self.bus, test_ids)
            finally:
                trend.take(ws, refresh=True)  # the commit's snapshot now has these results (STATS-08)

        params = {"test_ids": test_ids} if test_ids is not None else {}
        return {"job_id": self.jobs.submit(ws.id, ws.store, "tests.run", run, params, started_by)}

    # -- blocks (RUN-01 to RUN-03; ADR-57) ---------------------------------------------------------
    def start_block_run(
        self,
        wid: str,
        symbol_id: str,
        inputs: dict[str, Any] | None = None,
        case_id: str | None = None,
        timeout_s: float | None = None,
        max_rss_mb: int | None = None,
        started_by: str = "user",
    ) -> dict[str, Any]:
        """Call one Python function or method with JSON inputs, or a saved case's, as a ``blocks.run`` job
        under a time and memory limit; its result has the return value, output and any traceback."""
        ws = self._for_tests(wid, started_by, "Running a block")
        self._check_id(symbol_id)
        if case_id is not None:
            case = blocks.get_case(ws, case_id)
            if inputs is not None or case["symbol_id"] != symbol_id:
                raise CodeIthaxError("bad_request", "give inputs or the case of this symbol, not both")
            inputs = case["inputs"]
        given, lim = blocks.inputs(inputs), blocks.limits(timeout_s, max_rss_mb)
        blocks.check(ws, symbol_id, given)

        def run(ctx: JobContext) -> dict[str, Any]:
            out = blocks.run(ws, ctx, symbol_id, given, lim)
            if (error := out.get("error") or {}).get("error_id"):
                self.bus.publish("error.traced", ws.id, error=error["error_id"], repeated=error["repeated"])
            return out

        params = {
            "symbol_id": symbol_id,
            "inputs": given,
            "case_id": case_id,
            "timeout_s": lim.timeout_s,
            "max_rss_mb": lim.max_rss_mb,
        }
        return {"job_id": self.jobs.submit(ws.id, ws.store, "blocks.run", run, params, started_by, exclusive=False)}

    def block_params(self, wid: str, symbol_id: str) -> dict[str, Any]:
        """What a block takes, a name, type and default for each parameter (RUN-01)."""
        self._check_id(symbol_id)
        return block_params.describe(self.workspaces.get(wid), symbol_id)

    def list_block_cases(self, wid: str, symbol_id: str) -> dict[str, Any]:
        """A block's saved input cases, oldest first (RUN-02)."""
        return blocks.listing(self.workspaces.get(wid), symbol_id)

    def add_block_case(self, wid: str, symbol_id: str, name: str, inputs: dict[str, Any] | None) -> dict[str, Any]:
        self._check_id(symbol_id)
        return blocks.add_case(self.workspaces.get(wid), symbol_id, name, inputs)

    def export_block_case(
        self, wid: str, case_id: str, job_id: str | None = None, path: str | None = None, write: bool = False
    ) -> dict[str, Any]:
        """A case as a pytest file, checking what a finished run of it returned or raised (RUN-02)."""
        return blocks.export_case(self.workspaces.get(wid), case_id, job_id, path, write)

    def delete_block_case(self, wid: str, case_id: str) -> None:
        blocks.delete_case(self.workspaces.get(wid), case_id)

    def start_test_coverage(
        self, wid: str, test_ids: list[str] | None = None, started_by: str = "user"
    ) -> dict[str, Any]:
        """Measure per-test coverage of the given tests, or of every test, as a ``tests.coverage`` job; each
        test's lines per symbol are stored (TEST-03, ADR-34). Runs project code: trusted workspaces only."""
        ws = self._for_tests(wid, started_by, "Measuring test coverage")
        if test_ids is not None:
            testing.check_ids(ws, test_ids)

        def measure(ctx: JobContext) -> dict[str, Any]:
            try:
                return testing.coverage(ws, ctx, test_ids)
            finally:
                trend.take(ws, refresh=True)

        params = {"test_ids": test_ids} if test_ids is not None else {}
        return {"job_id": self.jobs.submit(ws.id, ws.store, "tests.coverage", measure, params, started_by)}

    def untested_lines(self, wid: str, path_prefix: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Lines no test reaches, per measured application file under a folder or file (TEST-07, ADR-39)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.unreached(ws, path_prefix, limit, offset)

    def agent_run_tests(
        self,
        wid: str,
        test_ids: list[str] | None = None,
        symbol_id: str | None = None,
        with_coverage: bool = False,
        approval_id: str | None = None,
        client: str = "mcp",
    ) -> dict[str, Any]:
        """An agent's test run (MCP run_tests), under the folder's agent policy (ADR-37): runs at once
        (``allow``), is refused (``deny``), or waits for the user to allow it in the UI (``ask``, the
        default), when the request comes back as ``state: pending`` with an ``approval_id`` to call again
        with. Tests by id, the tests linked to ``symbol_id``, or every test."""
        if test_ids is not None and symbol_id is not None:
            raise CodeIthaxError("bad_request", "give test_ids or symbol_id, not both")
        ws = self._for_tests(wid, "agent", "Running tests")
        if symbol_id is not None:
            self._check_id(symbol_id)
        if test_ids is not None:
            test_ids = sorted(set(test_ids))
            testing.check_ids(ws, test_ids)
        request = {"symbol_id": symbol_id, "test_ids": test_ids, "with_coverage": with_coverage}

        def resolve() -> dict[str, Any]:
            if symbol_id is None:
                return request
            with ws.store.snapshot():
                linked = sorted(t["id"] for t in testing.tests_for(ws, symbol_id)["items"])
            if not linked:
                raise CodeIthaxError("bad_request", f"no discovered test is linked to {symbol_id}")
            testing.check_ids(ws, linked)  # a request the user can allow must be one that can start
            return {**request, "test_ids": linked}

        go = approvals.gate(ws, self.bus, client, "run_tests", request, resolve, approval_id)
        if not isinstance(go, approvals.Go):
            return {"state": "pending", "approval_id": go["id"], "detail": "waiting for the user to allow it"}
        args = go.arguments
        start = self.start_test_coverage if args["with_coverage"] else self.start_test_run
        try:
            job_id = str(start(wid, args["test_ids"], "agent")["job_id"])
        except Exception as e:
            stale = isinstance(e, CodeIthaxError) and e.code in {"not_found", "bad_request"}
            if not stale:  # a retry may start it: the user's yes is given back
                approvals.restore(ws, go)
            elif go.approval_id and isinstance(e, CodeIthaxError):  # the allowed tests are gone: no retry can
                e.detail = f"{e.detail}; ask again without approval_id"  # start it
            why = e.code if isinstance(e, CodeIthaxError) else type(e).__name__
            ws.store.log_agent_activity(client, "run_tests", json.dumps(args, sort_keys=True), f"not started: {why}")
            raise
        how = f" with approval {go.approval_id}" if go.approval_id else ""
        ws.store.log_agent_activity(client, "run_tests", json.dumps(args, sort_keys=True), f"job {job_id}{how}")
        return {"state": "started", "job_id": job_id}

    def agent_add_note(
        self, wid: str, symbol_id: str, body: str, tags: list[str] | None = None, approval_id: str | None = None,
        client: str = "mcp",
    ) -> dict[str, Any]:  # fmt: skip
        """An agent's note (MCP add_note) under the folder's agent policy (ADR-37 addendum): added at once
        (``allow``), refused (``deny``), or pending until the user allows the exact note in the UI (``ask``,
        the default). The note is written as the agent's, with the client as its author."""
        ws = self.workspaces.get(wid)
        approvals.refuse_if_denied(ws, client, "add_note", {"symbol_id": symbol_id, "body": body, "tags": tags})
        self._check_id(symbol_id)
        request = notes.request(ws, symbol_id, body, tags or [])
        go = approvals.gate(ws, self.bus, client, "add_note", request, lambda: request, approval_id)
        if not isinstance(go, approvals.Go):
            return {"state": "pending", "approval_id": go["id"], "detail": "waiting for the user to allow it"}
        args = go.arguments
        with ws.notes_lock:
            try:
                note = notes.add(ws, args["symbol_id"], args["body"], args["tags"], client, "agent")
            except Exception as e:  # no note was added
                stale = isinstance(e, CodeIthaxError) and e.code in {"not_found", "bad_request"}
                if not stale:  # a retry may add it: the user's yes is given back
                    approvals.restore(ws, go)
                elif go.approval_id and isinstance(e, CodeIthaxError):  # the allowed note can never be added
                    e.detail = f"{e.detail}; ask again without approval_id"
                why = e.code if isinstance(e, CodeIthaxError) else type(e).__name__
                ws.store.log_agent_activity(client, "add_note", json.dumps(args, sort_keys=True), f"not added: {why}")
                raise
            notes_share.export(ws, note["id"])  # after the note exists: never gives the approval back
        self.bus.publish("note.updated", ws.id, notes=[note["id"]])
        how = f" with approval {go.approval_id}" if go.approval_id else ""
        ws.store.log_agent_activity(client, "add_note", json.dumps(args, sort_keys=True), f"note {note['id']}{how}")
        return {"state": "added", "note": note}

    def agent_run_block(
        self,
        wid: str,
        symbol_id: str,
        inputs: dict[str, Any] | None = None,
        case_id: str | None = None,
        timeout_s: float | None = None,
        max_rss_mb: int | None = None,
        approval_id: str | None = None,
        client: str = "mcp",
    ) -> dict[str, Any]:
        """An agent's block run (MCP run_block) under the folder's agent policy (ADR-58): off (``deny``)
        until the user sets ``ask`` or ``allow`` for the folder. Under ``ask`` the user allows the exact
        call (symbol, inputs with a case's filled in, limits) in the UI; the agent calls again with the
        ``approval_id``. Starts a ``blocks.run`` job tagged ``started_by=agent``."""
        ws = self.workspaces.get(wid)
        approvals.refuse_if_denied(
            ws, client, "run_block", {"symbol_id": symbol_id, "inputs": inputs, "case_id": case_id}
        )
        ws.require_trust("Running a block")
        self._check_id(symbol_id)
        if case_id is not None:
            case = blocks.get_case(ws, case_id)
            if inputs is not None or case["symbol_id"] != symbol_id:
                raise CodeIthaxError("bad_request", "give inputs or the case of this symbol, not both")
            inputs = case["inputs"]
        given, lim = blocks.inputs(inputs), blocks.limits(timeout_s, max_rss_mb)
        blocks.check(ws, symbol_id, given)
        request = {
            "symbol_id": symbol_id, "inputs": given, "timeout_s": lim.timeout_s, "max_rss_mb": lim.max_rss_mb,
        }  # fmt: skip
        go = approvals.gate(ws, self.bus, client, "run_block", request, lambda: request, approval_id)
        if not isinstance(go, approvals.Go):
            return {"state": "pending", "approval_id": go["id"], "detail": "waiting for the user to allow it"}
        args = go.arguments
        try:
            job_id = str(
                self.start_block_run(
                    wid, args["symbol_id"], args["inputs"], None, args["timeout_s"], args["max_rss_mb"], "agent"
                )["job_id"]
            )
        except Exception as e:
            stale = isinstance(e, CodeIthaxError) and e.code in {"not_found", "bad_request"}
            if not stale:  # a retry may start it: the user's yes is given back
                approvals.restore(ws, go)
            elif go.approval_id and isinstance(e, CodeIthaxError):  # the allowed block is gone
                e.detail = f"{e.detail}; ask again without approval_id"
            why = e.code if isinstance(e, CodeIthaxError) else type(e).__name__
            ws.store.log_agent_activity(client, "run_block", json.dumps(args, sort_keys=True), f"not started: {why}")
            raise
        how = f" with approval {go.approval_id}" if go.approval_id else ""
        ws.store.log_agent_activity(client, "run_block", json.dumps(args, sort_keys=True), f"job {job_id}{how}")
        return {"state": "started", "job_id": job_id}

    # -- summaries (DOC-02, DOC-03, DOC-05, DOC-06; ADR-73) ---------------------------------------
    def start_here(self, wid: str, path: str = "") -> dict[str, Any]:
        """The reading order a folder's README gives: the indexed files and folders it links to (VIEW-01,
        ADR-80); for a project whose README gives none, where its code starts (ADR-89)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return start_here.start_here(ws, path)

    def symbol_docs(self, wid: str, symbol_id: str, limit: int = 20) -> dict[str, Any]:
        """The passages of the project's documents that name a symbol (DOC-08, ADR-91)."""
        self._check_id(symbol_id)
        if not 1 <= limit <= 100:
            raise CodeIthaxError("bad_request", "limit must be between 1 and 100")
        ws = self.workspaces.get(wid)
        symbol = ws.store.get_symbol(symbol_id)
        if symbol is None:
            raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
        return doc_links.docs_for(ws, self._docs.setdefault(ws.id, doc_links.DocIndex()), symbol, limit)

    def explore(
        self,
        wid: str,
        question: str = "",
        budget: int = explore.DEFAULT_BUDGET,
        expand: str | list[str] | None = None,
        known: str | list[str] | None = None,
    ) -> dict[str, Any]:
        """A question in plain words to a reading path through the code within a token budget (NAV-05,
        ADR-82). ``expand`` and ``known`` are symbol ids: read these whole; these were seen already."""
        ids = {}
        for name, value in (("expand", expand), ("known", known)):
            ids[name] = list(dict.fromkeys([value] if isinstance(value, str) and value else value or []))
            for sid in ids[name]:
                self._check_id(sid)

        ws = self.workspaces.get(wid)

        def read(path: str, start: int, end: int) -> list[str] | None:
            try:
                return list(self.file_source(wid, path, start, end)["lines"])
            except CodeIthaxError:  # gone, unreadable or too large to show: the step keeps its one line
                return None

        def changed(path: str) -> bool:
            row = ws.store.file_row(path)
            return row is None or self._status_of(ws.root, row) != "fresh"  # also one that failed or was skipped

        with ws.store.snapshot():
            return explore.explore(
                ws.store, read, changed, question, budget, ids["expand"], ids["known"], ws.store.concepts("approved")
            )

    def list_concepts(self, wid: str, query: str = "", status: str = "") -> dict[str, Any]:
        """The project's own words with their meanings: approved by the user, or drafted from the code (NAV-06)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return concepts.listing(ws, query, status)

    def get_concept(self, wid: str, term: str) -> dict[str, Any]:
        """One concept with the code behind it and the concepts it works with."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return concepts.get(ws, term)

    def put_concept(
        self, wid: str, term: str, status: str = "approved", meaning: str | None = None,
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Approve a word with a meaning and other words for it, or hide it (ADR-83)."""
        return concepts.put(self.workspaces.get(wid), term, status, meaning, aliases)

    def forget_concept(self, wid: str, term: str) -> None:
        concepts.forget(self.workspaces.get(wid), term)

    def summary_context(self, wid: str, path: str = "") -> dict[str, Any]:
        """What a summary of a folder or the project is written from, read from the index (MCP
        get_summary_context)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return summaries.context(ws, path)

    def list_summaries(self, wid: str, path: str | None = None, status: str = "", limit: int = 100) -> dict[str, Any]:
        """Summary drafts and their outcomes, newest first, each with ``stale``."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return summaries.listing(ws, path, status, limit)

    def get_summary(self, wid: str, summary_id: str) -> dict[str, Any]:
        """One summary with its markdown and the doc as it is now, for review as a diff."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return summaries.get(ws, summary_id)

    def accept_summary(
        self, wid: str, summary_id: str, markdown: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        """The user accepts a draft, or their edit of it: written to its README (DOC-03)."""
        ws = self.workspaces.get(wid)
        done = summaries.accept(ws, summary_id, markdown, force)
        self.bus.publish("summary.updated", ws.id, summaries=[summary_id])
        return done

    def discard_summary(self, wid: str, summary_id: str) -> dict[str, Any]:
        ws = self.workspaces.get(wid)
        done = summaries.discard(ws, summary_id)
        self.bus.publish("summary.updated", ws.id, summaries=[summary_id])
        return done

    @staticmethod
    def llm_setting() -> dict[str, Any]:
        """The LLM route summaries use, without the key (ADR-75)."""
        return llm_config.describe()

    @staticmethod
    def _llm() -> tuple[llm_config.LlmConfig, str | None]:
        """The LLM route the user set up with ``codeithax llm``, and its key; ``unsupported`` without one."""
        cfg = llm_config.load()
        if cfg is None:
            raise CodeIthaxError("unsupported", "no LLM is set up: run `codeithax llm setup` first")
        key = llm_config.get_key(str(cfg.provider)) if cfg.route == "api_key" else None
        if cfg.route == "api_key" and not key:
            raise CodeIthaxError(
                "unsupported", f"no API key is stored: run `codeithax llm key --provider {cfg.provider}`"
            )
        return cfg, key

    def _ask_llm(
        self, cfg: llm_config.LlmConfig, key: str | None, system: str, user: str, ctx: JobContext
    ) -> str | None:
        """The model's answer, or None when the job was cancelled (also when the cancel came with the answer)."""
        ctx.progress(0.0, f"asking {cfg.model}")
        try:
            answer = llm_client.complete(cfg, key, system, user, ctx.cancelled)
        except llm_client.LlmCancelled:
            return None
        except llm_client.LlmError as e:
            raise JobFailed(f"the model failed: {e}", "environment") from e
        return None if ctx.cancelled() else answer

    def _submit_llm(
        self, ws: Workspace, job_type: str, target: str, run: Callable[[JobContext], dict[str, Any]], started_by: str
    ) -> dict[str, Any]:
        """Start an LLM job: one at a time on this server, since a model may take minutes and the job pool is
        small (ADR-75 addendum). The same request again gets the running job; any other gets ``busy``."""
        with self._llm_lock:
            if self._llm_job is not None and self.jobs.active(self._llm_job[0]):
                job_id, kind, wid, what = self._llm_job
                if (kind, wid, what) == (job_type, ws.id, target):
                    return {"job_id": job_id}
                raise CodeIthaxError("busy", "the model is busy with another request; try again when it ends")

            def guarded(ctx: JobContext) -> dict[str, Any]:
                ws.require_trust("This request", self._LLM_TRUST)  # trust can be revoked while it waits
                return run(ctx)

            job_id = self.jobs.submit(
                ws.id, ws.store, job_type, guarded, {"target": target}, started_by, exclusive=False
            )
            self._llm_job = (job_id, job_type, ws.id, target)
        return {"job_id": job_id}

    # ADR-18: LLM calls need a trusted workspace, as running its code does: an untrusted folder is browsed
    # structurally and nothing of it leaves the machine (security review, 2026-12).
    _LLM_TRUST = "sends this workspace's code to the model you set up"

    def start_summary(self, wid: str, path: str = "", started_by: str = "user") -> dict[str, Any]:
        """Write a summary of a folder (or the project) with the LLM the user set up, as a ``summary`` job
        (DOC-01, DOC-04, DOC-07; ADR-75). Code leaves the machine only here, on the user's request, and
        only to the route set with ``codeithax llm``. The result is a draft for review, never a file."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        ws.require_trust("A summary", self._LLM_TRUST)
        with ws.store.snapshot():
            folder = summaries.scope(ws, path)
        summaries.check_doc(ws, folder)
        cfg, key = self._llm()

        def run(ctx: JobContext) -> dict[str, Any]:
            with ws.store.snapshot():
                context = summaries.context(ws, folder)
            answer = self._ask_llm(cfg, key, *summaries.prompt(context), ctx)
            if answer is None:  # cancelled: nothing is saved
                return {"path": folder}
            text = summaries.unwrap(answer)[: summaries.MAX_MARKDOWN]
            if not text.strip():
                raise JobFailed("the model gave no Markdown", "environment")
            author = f"{cfg.provider or 'local'}:{cfg.model}"
            basis = (context["source_hash"], context["doc_hash"])  # as read before the model wrote
            draft = summaries.save(ws, folder, text, author, cfg.route, basis)
            self.bus.publish("summary.updated", ws.id, summaries=[draft["id"]])
            return {"path": folder, "summary_id": draft["id"], "model": cfg.model, "route": cfg.route}

        return self._submit_llm(ws, "summary", folder, run, started_by)

    def explain_error(self, wid: str, error_id: str) -> dict[str, Any]:
        """Ask the LLM the user set up for hypotheses about an error's cause, as an ``explain`` job
        (TRACE-06, ADR-76). On the user's request only: the model gets the redacted error, its path and
        the top suspects' code and latest change. Every hypothesis is stored as a suggestion."""
        ws = self.workspaces.get(wid)
        ws.require_trust("An error explanation", self._LLM_TRUST)
        if ws.store.get_error(error_id) is None:
            raise CodeIthaxError("not_found", f"no error {error_id}")
        cfg, key = self._llm()

        def run(ctx: JobContext) -> dict[str, Any]:
            edited = suspects.edits(ws, error_id)
            with ws.store.snapshot():
                context = explain.context(ws, error_id, edited)
            answer = self._ask_llm(cfg, key, *explain.prompt(context), ctx)
            if answer is None:
                return {"error_id": error_id}
            items = explain.parse(answer, {s["symbol_id"] for s in context["suspects"]})
            if not items:
                raise JobFailed("the model gave no hypotheses", "environment")
            with ws.store.snapshot():
                explain.checkable(ws, items)
            batch = explain.save(ws, error_id, items, f"{cfg.provider or 'local'}:{cfg.model}", cfg.route)
            if batch is None:  # the error was deleted while the model wrote
                return {"error_id": error_id, "deleted": True}
            self.bus.publish("error.explained", ws.id, error=error_id, batch=batch)
            return {"error_id": error_id, "batch": batch, "hypotheses": len(items), "model": cfg.model}

        return self._submit_llm(ws, "explain", error_id, run, "user")

    # What an editor's own model is asked and answers (ADR-97): VS Code's extension gets the prompt, sends it
    # through the editor's Language Model API on the user's plan, and gives the answer back.

    _EDITOR_TRUST = "sends this workspace's code to the model you picked in your editor"

    @staticmethod
    def _editor_author(model: str) -> str:
        name = " ".join(model.split())[:100]
        if not name:
            raise CodeIthaxError("bad_request", "model is the name of the model that answered")
        return f"vscode:{name}"

    def explain_prompt(self, wid: str, error_id: str) -> dict[str, Any]:
        """The system and user text ``explain_error`` would send, for the editor's model, with the IDs of the
        suspects shown, which the answer brings back."""
        ws = self.workspaces.get(wid)
        ws.require_trust("An error explanation", self._EDITOR_TRUST)
        edited = suspects.edits(ws, error_id)
        with ws.store.snapshot():
            context = explain.context(ws, error_id, edited)
        system, user = explain.prompt(context)
        return {"system": system, "user": user, "suspects": [s["symbol_id"] for s in context["suspects"]]}

    def explain_answer(self, wid: str, error_id: str, answer: str, model: str, suspects: list[str]) -> dict[str, Any]:
        """Store what the editor's model answered about an error as suggestions, read as any model's answer is.
        It may blame the ``suspects`` it was shown that are still indexed: ranked again, they could be others."""
        ws = self.workspaces.get(wid)
        author = self._editor_author(model)
        with ws.store.snapshot():
            items = explain.parse(answer, {s.id for s in ws.store.symbols_by_id(suspects)})
            if not items:
                raise CodeIthaxError("bad_request", "the model gave no hypotheses")
            explain.checkable(ws, items)
        batch = explain.save(ws, error_id, items, author, "subscription")
        if batch is None:
            raise CodeIthaxError("not_found", f"no error {error_id}")
        self.bus.publish("error.explained", ws.id, error=error_id, batch=batch)
        return {"batch": batch, "hypotheses": len(items)}

    def summary_prompt(self, wid: str, path: str = "") -> dict[str, Any]:
        """The system and user text ``start_summary`` would send, for the editor's model, with the hashes of
        what it was written from, which the answer brings back."""
        ws = self.workspaces.get(wid)
        ws.require_trust("A summary", self._EDITOR_TRUST)
        with ws.store.snapshot():
            context = summaries.context(ws, path)
        summaries.check_doc(ws, context["path"])
        system, user = summaries.prompt(context)
        return {"system": system, "user": user, **{k: context[k] for k in ("path", "source_hash", "doc_hash")}}

    def summary_answer(
        self, wid: str, path: str, answer: str, model: str, source_hash: str, doc_hash: str | None
    ) -> dict[str, Any]:
        """Keep the summary the editor's model wrote as a draft for the user to review."""
        ws = self.workspaces.get(wid)
        author = self._editor_author(model)
        text = summaries.unwrap(answer)[: summaries.MAX_MARKDOWN]
        draft = summaries.save(ws, path, text, author, "subscription", (source_hash, doc_hash))
        self.bus.publish("summary.updated", ws.id, summaries=[draft["id"]])
        return draft

    def error_context(self, wid: str, error_id: str) -> dict[str, Any]:
        """What an explanation of an error is written from (MCP get_error_context, ADR-96): the redacted
        error, its path and the top suspects with their code and latest change, and how to answer."""
        ws = self.workspaces.get(wid)
        edited = suspects.edits(ws, error_id)
        with ws.store.snapshot():
            return {**explain.context(ws, error_id, edited), "how_to_answer": explain.SYSTEM}

    def agent_save_explanation(
        self,
        wid: str,
        error_id: str,
        hypotheses: list[dict[str, Any]],
        approval_id: str | None = None,
        client: str = "mcp",
    ) -> dict[str, Any]:
        """An agent's hypotheses about an error (MCP save_explanation) under the folder's agent policy
        (ADR-96): stored as suggestions, as the model's own are (ADR-76), refused, or pending until the user
        allows exactly these."""
        ws = self.workspaces.get(wid)
        asked = {"error_id": error_id, "hypotheses": hypotheses}
        approvals.refuse_if_denied(ws, client, "save_explanation", asked)
        edited = suspects.edits(ws, error_id)
        with ws.store.snapshot():
            items = explain.given(ws, error_id, hypotheses, edited)  # never ask the user about what cannot be saved
            explain.checkable(ws, items)
        go = approvals.gate(ws, self.bus, client, "save_explanation", asked, lambda: asked, approval_id)
        if not isinstance(go, approvals.Go):
            return {"state": "pending", "approval_id": go["id"], "detail": "waiting for the user to allow it"}
        args = json.dumps(asked, sort_keys=True)
        try:
            batch = explain.save(ws, error_id, items, client, "agent")
        except Exception as e:  # nothing was saved: a retry may, so the user's yes is given back
            approvals.restore(ws, go)
            ws.store.log_agent_activity(client, "save_explanation", args, f"not saved: {type(e).__name__}")
            raise
        if batch is None:
            ws.store.log_agent_activity(client, "save_explanation", args, "not saved: not_found")
            raise CodeIthaxError("not_found", f"no error {error_id}")
        self.bus.publish("error.explained", ws.id, error=error_id, batch=batch)
        how = f" with approval {go.approval_id}" if go.approval_id else ""
        ws.store.log_agent_activity(client, "save_explanation", args, f"explanation {batch}{how}")
        return {"state": "saved", "batch": batch, "hypotheses": len(items)}

    def check_hypothesis(
        self, wid: str, error_id: str, hypothesis_id: str, inputs: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Run a hypothesis's check: its case (or the user's ``inputs``) as a block run of the suspect it
        blames, as a ``hypothesis.check`` job (TRACE-06, ADR-77). The hypothesis is ``confirmed`` when the
        run raises an error of the traced error's type, ``ruled_out`` when it returns or raises another,
        and left as it was when the run never reached the code, or a check asked for later has decided.
        Runs project code: needs trust."""
        ws = self._for_tests(wid, "user", "Running a check")
        with ws.store.snapshot():
            case, error_type = explain.case_for(ws, hypothesis_id, error_id, inputs)
            last = (ws.store.get_hypothesis(hypothesis_id) or {}).get("checked_at")
        lim = blocks.limits(None, None)
        started = explain.stamp(last)  # of two overlapping checks, the one asked for last decides

        def run(ctx: JobContext) -> dict[str, Any]:
            out = blocks.run(ws, ctx, case["symbol_id"], case["inputs"], lim)
            if (error := out.get("error") or {}).get("error_id"):
                self.bus.publish("error.traced", ws.id, error=error["error_id"], repeated=error["repeated"])
            if ctx.cancelled():
                return {"hypothesis_id": hypothesis_id, "run": out}
            with ws.store.snapshot():
                inside = explain.reached(ws, case["symbol_id"], out)
            found = explain.verdict(error_type, out, inside)
            # An inconclusive run leaves the hypothesis as the deciding run left it; the job result has it.
            # `decided` is false too when a check asked for later has decided, or the hypothesis is gone.
            decided = bool(found) and ws.store.set_hypothesis_check(
                hypothesis_id, str(found), str(out.get("status")), ctx.job_id, started
            )
            if decided:
                self.bus.publish("hypothesis.checked", ws.id, error=error_id, hypothesis=hypothesis_id, verdict=found)
            return {"hypothesis_id": hypothesis_id, "verdict": found or "inconclusive", "decided": decided, "run": out}

        params = {"error_id": error_id, "hypothesis_id": hypothesis_id, **case}
        return {"job_id": self.jobs.submit(ws.id, ws.store, "hypothesis.check", run, params, "user", exclusive=False)}

    def suggest_calls(self, wid: str, symbol_id: str) -> dict[str, Any]:
        """Ask the LLM the user set up which function each of a symbol's low-confidence or unresolved calls
        reaches, as a ``suggest_calls`` job (TRACE-09, ADR-78). On the user's request only: the model gets
        the symbol's redacted code and, per call, the indexed candidates of that name. Its picks are stored
        as suggestions apart from the graph; no edge is added or changed."""
        ws = self.workspaces.get(wid)
        ws.require_trust("Suggesting call targets", self._LLM_TRUST)
        with ws.store.snapshot():
            if ws.store.get_symbol(symbol_id) is None:
                raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
        cfg, key = self._llm()
        with ws.store.snapshot():
            context = call_suggest.context(ws, symbol_id)

        def run(ctx: JobContext) -> dict[str, Any]:
            answer = self._ask_llm(cfg, key, *call_suggest.prompt(context), ctx)
            if answer is None:
                return {"symbol_id": symbol_id}
            items = call_suggest.parse(answer, context)
            out: dict[str, Any] = {"symbol_id": symbol_id, "calls": len(context["calls"]), "model": cfg.model}
            if items:
                author = f"{cfg.provider or 'local'}:{cfg.model}"
                out["batch"] = call_suggest.save(ws, symbol_id, items, author, cfg.route)
                self.bus.publish("calls.suggested", ws.id, symbol=symbol_id, batch=out["batch"])
            return {**out, "suggestions": len(items)}

        return self._submit_llm(ws, "suggest_calls", symbol_id, run, "user")

    def call_suggestions(self, wid: str, symbol_id: str, limit: int = 100) -> dict[str, Any]:
        """A symbol's suggested call targets from the LLM, newest answer first; each a suggestion (TRACE-09)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return call_suggest.listing(ws, symbol_id, limit)

    def error_hypotheses(self, wid: str, error_id: str, limit: int = 100) -> dict[str, Any]:
        """An error's hypotheses from the LLM, newest explanation first; each a suggestion (TRACE-06)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return explain.listing(ws, error_id, limit)

    def agent_save_summary(
        self, wid: str, path: str, markdown: str, approval_id: str | None = None, client: str = "mcp"
    ) -> dict[str, Any]:
        """An agent's summary draft (MCP save_summary) under the folder's agent policy (ADR-73): saved at
        once (``allow``), refused (``deny``), or pending until the user allows the exact draft (``ask``, the
        default). A saved draft still waits for the user to accept it before anything is written."""
        ws = self.workspaces.get(wid)
        approvals.refuse_if_denied(ws, client, "save_summary", {"path": path, "markdown": markdown})
        with ws.store.snapshot():
            request = {"path": summaries.scope(ws, path), "markdown": summaries.check_markdown(markdown)}
            summaries.check_doc(ws, request["path"])  # never ask the user about a draft that cannot be saved
        go = approvals.gate(ws, self.bus, client, "save_summary", request, lambda: request, approval_id)
        if not isinstance(go, approvals.Go):
            return {"state": "pending", "approval_id": go["id"], "detail": "waiting for the user to allow it"}
        args = go.arguments
        try:
            draft = summaries.save(ws, args["path"], args["markdown"], client, "agent")
        except Exception as e:  # no draft was saved
            stale = isinstance(e, CodeIthaxError) and e.code in {"not_found", "bad_request", "conflict"}
            if not stale:  # a retry may save it: the user's yes is given back
                approvals.restore(ws, go)
            elif go.approval_id and isinstance(e, CodeIthaxError):  # the allowed draft can never be saved
                e.detail = f"{e.detail}; ask again without approval_id"
            why = e.code if isinstance(e, CodeIthaxError) else type(e).__name__
            ws.store.log_agent_activity(client, "save_summary", json.dumps(args, sort_keys=True), f"not saved: {why}")
            raise
        self.bus.publish("summary.updated", ws.id, summaries=[draft["id"]])
        how = f" with approval {go.approval_id}" if go.approval_id else ""
        ws.store.log_agent_activity(
            client, "save_summary", json.dumps(args, sort_keys=True), f"summary {draft['id']}{how}"
        )
        return {"state": "saved", "summary": draft}

    def list_approvals(self, wid: str, state: str | None = None, limit: int = 100) -> dict[str, Any]:
        """Agent requests waiting for, or given, the user's answer (ADR-37), newest first."""
        return approvals.listing(self.workspaces.get(wid), state, limit)

    def decide_approval(self, wid: str, approval_id: str, decision: str) -> dict[str, Any]:
        """The user allows or denies one pending agent request (ADR-37)."""
        return approvals.decide(self.workspaces.get(wid), self.bus, approval_id, decision)

    def test_coverage(self, wid: str, test_id: str) -> dict[str, Any]:
        """The lines one test ran in each symbol, from its last coverage run (TEST-03)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.coverage_of(ws, test_id)

    def start_history_walk(self, wid: str, limit: int | None = None, started_by: str = "user") -> dict[str, Any]:
        """Read the workspace's git history into per-symbol changes, as a history.walk job (HIST-01). It
        reads git objects only and runs no project code, so it needs no trust (ADR-38)."""
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        n = history.check_limit(limit)

        def run(ctx: JobContext) -> dict[str, Any]:
            return history.walk_history(ws, ctx, n)

        return {"job_id": self.jobs.submit(ws.id, ws.store, "history.walk", run, {"limit": n}, started_by)}

    def get_history(self, wid: str, symbol_id: str, limit: int = 200) -> dict[str, Any]:
        """One symbol's changes, newest first, followed back past renames and moves (HIST-04)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return history.timeline(ws, symbol_id, limit)

    def hotspots(self, wid: str, commits: int = 500, path_prefix: str = "", limit: int = 50) -> dict[str, Any]:
        """Symbols that change often and are large, from the walked history (HIST-05, ADR-55)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return history.hotspots(ws, commits, path_prefix, limit)

    def graph_changes(
        self,
        wid: str,
        from_rev: str = "HEAD~1",
        to_rev: str = "HEAD",
        path_prefix: str = "",
        limit: int = 1000,
        include_outside: bool = False,
    ) -> dict[str, Any]:
        """Edges added and removed between two versions (HIST-06, ADR-56); ``to_rev`` "working" is the
        working folder; uses of names outside the project only with ``include_outside``."""
        # no snapshot around it: the git reads and parsing would hold the store's read lock (#208 review)
        return history.graph_changes(self.workspaces.get(wid), from_rev, to_rev, path_prefix, limit, include_outside)

    def uncommitted_changes(self, wid: str, path_prefix: str = "", limit: int = 1000) -> dict[str, Any]:
        """What the working folder changed against HEAD, per symbol (HIST-02, ADR-54)."""
        return history.uncommitted(self.workspaces.get(wid), path_prefix, limit)

    def diff_symbol(
        self,
        wid: str,
        symbol_id: str,
        from_rev: str = "HEAD",
        to_rev: str | None = None,
        old_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """A symbol's text at two versions and the diff between them (HIST-03, ADR-54); ``old_ids`` are
        more IDs to look for, after its own and before those its timeline had."""
        ws = self.workspaces.get(wid)
        return history.diff(ws, symbol_id, from_rev, to_rev, old_ids or [])

    def _for_tests(self, wid: str, started_by: str, action: str) -> Workspace:
        if started_by not in {"user", "agent"}:
            raise CodeIthaxError("bad_request", "started_by must be user or agent")
        ws = self.workspaces.get(wid)
        ws.require_trust(action)
        return ws

    def list_tests(self, wid: str, last: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Discovered tests with their last result; ``last`` keeps one result (``none``: never ran)."""
        return testing.listing(self.workspaces.get(wid), last, limit, offset)

    def test_status(self, wid: str) -> dict[str, Any]:
        """Test status per code symbol that a test is linked to (TEST-02, VIEW-05); the rest are untested."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.status_map(ws)

    def test_links(self, wid: str, test_id: str) -> dict[str, Any]:
        """The code symbols one discovered test is linked to, with each link's best confidence (TEST-02)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.links_of(ws, test_id)

    def test_summary(self, wid: str, path_prefix: str = "", group_by: str | None = None) -> dict[str, Any]:
        """Test stats under a folder or file: tests by state, last result and flaky, optionally per
        framework, language or folder; tested function share and line share where coverage was measured
        (STATS-04, STATS-05)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.summary(ws, path_prefix, group_by)

    def stats_trend(self, wid: str, limit: int = 100) -> dict[str, Any]:
        """Stats snapshots, one per commit, oldest first (STATS-08, ADR-42)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return trend.trend(ws, limit)

    def project_health(self, wid: str, path_prefix: str = "", limit: int = 20) -> dict[str, Any]:
        """Health counts under a folder or file: import cycles, functions nothing uses, files that failed
        to index or parsed with errors, notes waiting for review (STATS-07, ADR-44), and what breaks each folder
        rule (STATS-10, ADR-94)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return health.health(ws, path_prefix, limit)

    def add_rule(self, wid: str, folder: str, kind: str, to: list[str], why: str = "") -> dict[str, Any]:
        """Save which folders a folder may not use, or may only use, in `.codeithax/rules.json`."""
        ws = self.workspaces.get(wid)
        with ws.notes_lock:  # one writer of the project's .codeithax folder at a time
            rule = rules.add(ws, folder, kind, to, why)
        self.bus.publish("rules.changed", ws.id, rule=rule["id"])
        return rule

    def delete_rule(self, wid: str, rule_id: str) -> None:
        ws = self.workspaces.get(wid)
        with ws.notes_lock:
            rules.delete(ws, rule_id)
        self.bus.publish("rules.changed", ws.id, rule=rule_id)

    # -- notes (NOTE-01 to NOTE-03, NOTE-06; ADR-45) ----------------------------------------------------

    def list_notes(
        self,
        wid: str,
        symbol_id: str = "",
        status: str = "",
        state: str = "",
        author: str = "",
        tag: str = "",
        path_prefix: str = "",
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Notes, newest first, narrowed by symbol, status, anchor state, author, tag and folder; one page
        with limit and offset (limit 0 gives the total alone)."""
        return notes.listing(
            self.workspaces.get(wid), symbol_id, status, state, author, tag, path_prefix, limit, offset
        )

    def add_note(
        self, wid: str, symbol_id: str, body: str, tags: list[str] | None = None, author: str = "",
        author_kind: str = "human",
    ) -> dict[str, Any]:  # fmt: skip
        """A new open note on a symbol."""
        self._check_id(symbol_id)
        ws = self.workspaces.get(wid)
        with ws.notes_lock:
            note = notes.add(ws, symbol_id, body, tags or [], author, author_kind)
            notes_share.export(ws, note["id"])
        self.bus.publish("note.updated", ws.id, notes=[note["id"]])  # open editors show it (VSC-05)
        return note

    def symbol_blocks(self, wid: str, symbol_id: str) -> dict[str, Any]:
        """A symbol's inner blocks with their paths, kinds and lines, for notes on blocks (ADR-49)."""
        self._check_id(symbol_id)
        return notes.symbol_blocks(self.workspaces.get(wid), symbol_id)

    def get_note(self, wid: str, note_id: str) -> dict[str, Any]:
        return notes.get(self.workspaces.get(wid), note_id)

    def update_note(
        self, wid: str, note_id: str, body: str | None = None, tags: list[str] | None = None,
        status: str | None = None, symbol_id: str | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Change a note's text, tags or status, or move it to another symbol (which ends its review)."""
        if symbol_id is not None:
            self._check_id(symbol_id)
        ws = self.workspaces.get(wid)
        with ws.notes_lock:
            note = notes.update(ws, note_id, body, tags, status, symbol_id)
            notes_share.export(ws, note_id)
        if symbol_id is not None:
            self.bus.publish("note.anchor_changed", ws.id, notes=[note_id])
        else:
            self.bus.publish("note.updated", ws.id, notes=[note_id])
        return note

    def delete_note(self, wid: str, note_id: str) -> None:
        ws = self.workspaces.get(wid)
        with ws.notes_lock:
            notes.delete(ws, note_id)
            notes_share.export(ws, note_id)  # removes its file
        self.bus.publish("note.deleted", ws.id, notes=[note_id])

    def notes_sharing(self, wid: str) -> dict[str, Any]:
        """Whether notes are shared through git as `.codeithax/notes/<id>.json` files (NOTE-04, ADR-46), and
        whether git ignores that folder."""
        return notes_share.state(self.workspaces.get(wid))

    def set_notes_sharing(self, wid: str, enabled: bool) -> dict[str, Any]:
        """Turn sharing through git on (writing and reading the files at once) or off."""
        ws = self.workspaces.get(wid)
        with ws.index_lock, ws.notes_lock:
            got, came = notes_share.set_enabled(ws, enabled)
        if came:
            self.bus.publish("note.updated", ws.id, notes=came)
        return got

    def sync_notes(self, wid: str) -> dict[str, Any]:
        """Read and write `.codeithax/notes` now, as after a pull; then place the notes that came in."""
        ws = self.workspaces.get(wid)
        with ws.index_lock, ws.notes_lock:
            counts, gone, came = notes_share.sync(ws, deletions=True)
            changed = notes.reanchor(ws)
            came += notes_share.sync(ws)[2]
        if came:
            self.bus.publish("note.updated", ws.id, notes=sorted(set(came)))
        if gone:
            self.bus.publish("note.deleted", ws.id, notes=gone)
        if changed:
            self.bus.publish("note.anchor_changed", ws.id, notes=changed)
        return {"enabled": notes_share.enabled(ws), **counts}

    # -- bookmarks and node styles (ADPT-07, ADPT-08; ADR-48) ---------------------------------------------

    def list_bookmarks(
        self, wid: str, symbol_id: str = "", category: str = "", state: str = "", path_prefix: str = ""
    ) -> dict[str, Any]:
        """Bookmarks, newest first, narrowed by symbol, category, anchor state and folder."""
        return bookmarks.listing(self.workspaces.get(wid), symbol_id, category, state, path_prefix)

    def add_bookmark(self, wid: str, symbol_id: str, category: str = "", comment: str = "") -> dict[str, Any]:
        self._check_id(symbol_id)
        return bookmarks.add(self.workspaces.get(wid), symbol_id, category, comment)

    def update_bookmark(
        self, wid: str, mark_id: str, category: str | None = None, comment: str | None = None,
        symbol_id: str | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Change a bookmark's category or comment, or move it to another symbol (which ends its review)."""
        if symbol_id is not None:
            self._check_id(symbol_id)
        ws = self.workspaces.get(wid)
        mark = bookmarks.update(ws, mark_id, category, comment, symbol_id)
        if symbol_id is not None:
            self.bus.publish("bookmark.anchor_changed", ws.id, bookmarks=[mark_id])
        return mark

    def delete_bookmark(self, wid: str, mark_id: str) -> None:
        bookmarks.delete(self.workspaces.get(wid), mark_id)

    def trace_error(self, wid: str, trace: str, source: str = "paste") -> dict[str, Any]:
        """Parse a pasted stack trace, map its frames to symbols and store it, or count a repeat (ADR-50)."""
        ws = self.workspaces.get(wid)
        err = errors.trace(ws, trace, source)
        edited = suspects.edits(ws, err["id"])
        with ws.store.snapshot():
            err["suspects"] = suspects.suspects(ws, err["id"], edited, TRACED_SUSPECTS)["items"]
        self.bus.publish("error.traced", ws.id, error=err["id"], repeated=err["repeated"])
        return err

    def error_suspects(self, wid: str, error_id: str, limit: int = 20) -> dict[str, Any]:
        """An error's suspects, ranked from the index, the tests' last results and the history as they are
        now (TRACE-05, ADR-52)."""
        ws = self.workspaces.get(wid)
        edited = suspects.edits(ws, error_id)
        with ws.store.snapshot():
            return suspects.suspects(ws, error_id, edited, limit)

    def error_graph(
        self, wid: str, error_id: str, around: int = 5, min_confidence: str = "low", include_disputed: bool = False
    ) -> dict[str, Any]:
        """An error's path on the graph, from where the trace enters the project to the symbol that raised
        it, with up to ``around`` callers, data and tests beside each path symbol (TRACE-04, ADR-53)."""
        floor = self._confidence(min_confidence)
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return error_graph.graph(ws, error_id, around, floor, include_disputed)

    def list_errors(self, wid: str, limit: int = 100, offset: int = 0, test_id: str = "") -> dict[str, Any]:
        return errors.listing(self.workspaces.get(wid), limit, offset, test_id)

    def get_error(self, wid: str, error_id: str) -> dict[str, Any]:
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return errors.get(ws, error_id)

    def delete_error(self, wid: str, error_id: str) -> None:
        errors.delete(self.workspaces.get(wid), error_id)

    def list_views(self, wid: str) -> dict[str, Any]:
        """The named views saved in the project as `.codeithax/views/<id>.json` files (VIEW-09, ADR-85)."""
        return views.listing(self.workspaces.get(wid))

    def save_view(
        self, wid: str, name: str, screen: str, state: dict[str, Any], replace: bool = False
    ) -> dict[str, Any]:
        ws = self.workspaces.get(wid)
        with ws.notes_lock:  # one writer of the project's .codeithax folder at a time
            view = views.save(ws, name, screen, state, replace)
        self.bus.publish("view.changed", ws.id, view=view["id"])
        return view

    def delete_view(self, wid: str, view_id: str) -> None:
        ws = self.workspaces.get(wid)
        with ws.notes_lock:
            views.delete(ws, view_id)
        self.bus.publish("view.changed", ws.id, view=view_id)

    def list_node_styles(self, wid: str) -> dict[str, Any]:
        """Every custom node label, colour and tooltip, by symbol ID."""
        return node_styles.listing(self.workspaces.get(wid))

    def put_node_style(
        self, wid: str, symbol_id: str, label: str | None = None, color: str | None = None,
        tooltip: str | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        """Set a symbol's label, colour and tooltip; one with none of them is removed."""
        self._check_id(symbol_id)
        ws = self.workspaces.get(wid)
        style = node_styles.put(ws, symbol_id, label, color, tooltip)
        self.bus.publish("node_style.changed", ws.id, symbols=[symbol_id])
        return style

    def delete_node_style(self, wid: str, symbol_id: str) -> None:
        ws = self.workspaces.get(wid)
        node_styles.delete(ws, symbol_id)
        self.bus.publish("node_style.changed", ws.id, symbols=[symbol_id])

    def test_history(self, wid: str, test_id: str, limit: int = 50) -> dict[str, Any]:
        """One test's runs, newest first, with the code each ran on, and whether it is flaky (TEST-06)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.history(ws, test_id, limit)

    def coverage_gaps(self, wid: str, path_prefix: str = "", limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Functions and methods no discovered test is linked to, under a folder or file (TEST-07)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.gaps(ws, path_prefix, limit, offset)

    def test_map(self, wid: str, path_prefix: str = "", limit: int = 200) -> dict[str, Any]:
        """Code symbols under a folder or file, the tests linked to them and the links between (Test map)."""
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.test_map(ws, path_prefix, limit)

    def tests_for(self, wid: str, symbol_id: str) -> dict[str, Any]:
        """The discovered tests linked to a symbol, statically or by name (TEST-02)."""
        self._check_id(symbol_id)
        ws = self.workspaces.get(wid)
        with ws.store.snapshot():
            return testing.tests_for(ws, symbol_id)

    # -- open in editor (NAV-03, ADR-30) ------------------------------------------------------------

    def _editor_target(self, symbol_id: str, path: str) -> None:
        if bool(symbol_id) == bool(path):
            raise CodeIthaxError("bad_request", "give exactly one of id and path")
        if symbol_id:
            self._check_id(symbol_id)
        else:
            self._relative(path)

    def editor_links(self, wid: str, symbol_id: str = "", path: str = "") -> dict[str, Any]:
        """Where a symbol (or an indexed file's first line) is on disk, and links that open it in
        VS Code or a JetBrains IDE."""
        self._editor_target(symbol_id, path)
        ws = self.workspaces.get(wid)
        return editor.links(ws.root, ws.store, symbol_id, path)

    def open_in_editor(self, wid: str, symbol_id: str = "", path: str = "") -> dict[str, Any]:
        """Run the user's editor command on a symbol's file and line, or on an indexed file."""
        self._editor_target(symbol_id, path)
        ws = self.workspaces.get(wid)
        return editor.open_symbol(ws.root, ws.store, symbol_id, path)

    def editor_command(self) -> dict[str, Any]:
        """The user's editor command, read only: the CLI sets it (ADR-30)."""
        return {"command": editor_config.load_command()}


def _subprojects(root: Path) -> list[dict[str, Any]]:
    """Projects the language adapters recognise at the root and in its top-level folders (a manifest such
    as pyproject.toml, package.json, tsconfig.json or CMakeLists.txt), by folder and kind."""
    rules = IgnoreRules(root)
    folders = [root]
    try:
        folders += sorted(
            d for d in root.iterdir() if d.is_dir() and not d.is_symlink() and not rules.match(d.name, is_dir=True)
        )
    except OSError:
        pass
    found: dict[tuple[str, str], set[str]] = {}
    for adapter in default_adapters():
        for folder in folders:
            for sp in adapter.detect_projects(folder):
                rel = sp.root.relative_to(root).as_posix() if sp.root != root else "."
                found.setdefault((rel, sp.kind), set()).add(adapter.lang_id)
    return [{"root": r, "kind": k, "langs": sorted(langs)} for (r, k), langs in sorted(found.items())]


def _git_branch(root: Path) -> str | None:
    """The checked-out branch, read from HEAD without running git; None when detached or not a repository."""
    dot = root / ".git"
    try:
        if dot.is_file():  # a worktree or submodule: "gitdir: <path>"
            text = dot.read_text("utf-8").strip()
            if not text.startswith("gitdir:"):
                return None
            dot = (root / text[len("gitdir:") :].strip()).resolve()
        head = (dot / "HEAD").read_text("utf-8").strip()
    except OSError:
        return None
    return head[len("ref: refs/heads/") :] if head.startswith("ref: refs/heads/") else None
