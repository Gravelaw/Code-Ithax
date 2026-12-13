"""Background jobs: one worker pool per server, state kept in state.db, progress as events."""

from __future__ import annotations

import contextvars
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from codeithax.core import logging as clog
from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.store.repo import Store, now

log = clog.get_logger("jobs")

# The attempt a job created in this context is (ADR-62): 1, or more inside ``JobManager.attempt``, which a
# retry sets around the service call that starts the job again.
_attempt: contextvars.ContextVar[int] = contextvars.ContextVar("codeithax_job_attempt", default=1)
# The jobs ``submit`` created inside ``JobManager.attempt``, so a retry can tell its own job from one handed back.
_created: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("codeithax_jobs_created", default=None)


@dataclass
class JobContext:
    job_id: str
    workspace: str
    store: Store
    bus: EventBus
    _cancel: threading.Event = field(default_factory=threading.Event)
    _asked: bool = False  # someone asked to cancel this job (not a workspace stop that may be taken back)

    def progress(self, fraction: float, detail: str = "") -> None:
        self.store.update_job(self.job_id, progress=round(fraction, 4), detail=detail)
        self.bus.publish("job.progress", self.workspace, id=self.job_id, progress=fraction, detail=detail)

    def cancelled(self) -> bool:
        return self._cancel.is_set()


class JobFailed(Exception):
    """Raise with cause user_code | environment | internal."""

    def __init__(self, message: str, cause: str = "internal") -> None:
        super().__init__(message)
        self.cause = cause


JobFn = Callable[[JobContext], dict[str, Any] | None]


class JobManager:
    def __init__(self, bus: EventBus, workers: int = 2) -> None:
        self._bus = bus
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="codeithax-job")
        self._running: dict[str, tuple[JobContext, Future[None]]] = {}
        self._exclusive: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()
        self._stopped: set[str] = set()  # workspaces being forgotten: no job of theirs starts

    def submit(
        self,
        workspace: str,
        store: Store,
        job_type: str,
        fn: JobFn,
        params: dict[str, Any] | None = None,
        started_by: str = "user",
        exclusive: bool = True,
    ) -> str:
        """Start a job. With ``exclusive``, a second job of the same type in a workspace returns the first one's id."""
        with self._lock:
            if workspace in self._stopped:
                raise CodeIthaxError("not_found", f"no open workspace {workspace!r}")
            key = (workspace, job_type)
            if exclusive and key in self._exclusive:
                return self._exclusive[key]
            job_id = uuid.uuid4().hex[:12]
            store.create_job(job_id, job_type, params or {}, started_by, _attempt.get())
            if (created := _created.get()) is not None:
                created.append(job_id)
            ctx = JobContext(job_id, workspace, store, self._bus)
            if exclusive:
                self._exclusive[key] = job_id
            fut = self._pool.submit(self._run, ctx, job_type, fn, key if exclusive else None)
            self._running[job_id] = (ctx, fut)
        self._bus.publish("job.created", workspace, id=job_id, type=job_type, started_by=started_by)
        return job_id

    def _run(self, ctx: JobContext, job_type: str, fn: JobFn, key: tuple[str, str] | None) -> None:
        token = clog.job_id.set(ctx.job_id)
        try:
            ctx.store.update_job(ctx.job_id, state="running", started_at=now())
            ctx.bus.publish("job.started", ctx.workspace, id=ctx.job_id, type=job_type)
            result = fn(ctx) or {}
            state = "cancelled" if ctx.cancelled() else "done"
            ctx.store.update_job(ctx.job_id, state=state, progress=1.0, finished_at=now(), result=result)
            ctx.bus.publish(f"job.{state}", ctx.workspace, id=ctx.job_id, type=job_type, result=result)
        except Exception as e:
            cause = e.cause if isinstance(e, JobFailed) else "internal"
            log.exception("job %s failed", ctx.job_id)
            ctx.store.update_job(
                ctx.job_id,
                state="failed",
                finished_at=now(),
                result={
                    "error": str(e),
                    "cause": cause,
                    "trace": traceback.format_exc()[-4000:] if cause == "internal" else None,
                },
            )
            ctx.bus.publish("job.failed", ctx.workspace, id=ctx.job_id, type=job_type, error=str(e), cause=cause)
        finally:
            clog.job_id.reset(token)
            with self._lock:
                self._running.pop(ctx.job_id, None)
                if key is not None and self._exclusive.get(key) == ctx.job_id:
                    del self._exclusive[key]

    @staticmethod
    @contextmanager
    def attempt(n: int) -> Iterator[list[str]]:
        """Jobs created inside this block, in this context, are attempt ``n`` (a retry, ADR-62); it yields the
        list of their ids. A job that ``submit`` hands back because one of its type is already running keeps
        its own attempt and is not in the list."""
        ids: list[str] = []
        token, listed = _attempt.set(n), _created.set(ids)
        try:
            yield ids
        finally:
            _created.reset(listed)
            _attempt.reset(token)

    def cancel(self, job_id: str) -> bool:
        with self._lock:  # under the lock, so a stop_workspace giving up sees it
            entry = self._running.get(job_id)
            if entry is None:
                return False
            entry[0]._asked = True
            entry[0]._cancel.set()
        return True

    def active(self, job_id: str) -> bool:
        """True while the job is queued or running."""
        with self._lock:
            return job_id in self._running

    def wait(self, job_id: str, timeout: float | None = None) -> None:
        with self._lock:
            entry = self._running.get(job_id)
        if entry is not None:
            entry[1].result(timeout=timeout)

    def stop_workspace(self, workspace: str, timeout: float = 30.0) -> bool:
        """Cancel every job of one workspace: a queued one never starts, a running one is asked to stop
        and waited for. False when one is still running after ``timeout`` seconds."""
        with self._lock:
            self._stopped.add(workspace)
            mine = [(ctx, fut) for ctx, fut in self._running.values() if ctx.workspace == workspace]
            for ctx, _ in mine:
                ctx._cancel.set()
        deadline = time.monotonic() + timeout
        for ctx, fut in mine:
            if fut.cancel():  # still queued: record it, as shutdown does
                with self._lock:
                    self._running.pop(ctx.job_id, None)
                    for key, jid in list(self._exclusive.items()):
                        if jid == ctx.job_id:
                            del self._exclusive[key]
                ctx.store.update_job(ctx.job_id, state="cancelled", finished_at=now())
                job = ctx.store.get_job(ctx.job_id)
                self._bus.publish("job.cancelled", ctx.workspace, id=ctx.job_id, type=job.type if job else None)
                continue
            try:
                fut.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeout:
                # Giving up: the workspace stays open, so a job not yet ended is not asked to stop,
                # unless someone cancelled it, before or during the wait.
                with self._lock:
                    for other, other_fut in mine:
                        if not other_fut.done() and not other._asked:
                            other._cancel.clear()
                return False
            except Exception:  # noqa: S110 - _run records every failure itself
                pass
        return True

    def resume_workspace(self, workspace: str) -> None:
        """Let jobs of a workspace start again (it was opened again, or forgetting it failed)."""
        with self._lock:
            self._stopped.discard(workspace)

    def shutdown(self) -> None:
        with self._lock:
            for ctx, _ in self._running.values():
                ctx._cancel.set()
            pending = list(self._running.values())
        self._pool.shutdown(wait=True, cancel_futures=True)
        # Jobs that never started were dropped from the queue; record that instead of leaving "queued".
        for ctx, fut in pending:
            if fut.cancelled():
                ctx.store.update_job(ctx.job_id, state="cancelled", finished_at=now())
                job = ctx.store.get_job(ctx.job_id)
                self._bus.publish("job.cancelled", ctx.workspace, id=ctx.job_id, type=job.type if job else None)
