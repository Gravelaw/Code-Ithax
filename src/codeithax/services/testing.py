"""Tests (TEST-01, TEST-04, TEST-05, TEST-08): discover and run pytest tests in the project's own
environment, store what was found and each result, and stream results as ``tests.result`` events.

The workspace must be trusted (ADR-18): discovery imports the project's test modules. One sub-project
for now, the workspace folder; sub-projects and the other frameworks come with their adapters.
"""

from __future__ import annotations

from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.ids import SymbolIdError, make_id
from codeithax.lang.base import RunOptions, SubProject, TestCase
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import TestInfo, TestRow, now
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter
from codeithax.tests_sub.python_env import find_python

FRAMEWORK = "pytest"
SUBPROJECT = "."
LAST = ("passed", "failed", "skipped", "error", "none")


def symbol_for(nodeid: str) -> str | None:
    """The Python symbol a pytest node id names: ``tests/t.py::TestA::test_b[1]`` is
    ``py:tests/t.py:TestA.test_b``. A file on its own names no symbol."""
    file, _, rest = nodeid.partition("::")
    if rest.endswith("]") and "[" in rest:  # parameters may hold anything, "::" included
        rest = rest[: rest.index("[")]
    if not rest or not file.endswith(".py"):
        return None
    try:
        return make_id("py", file, rest.replace("::", "."))
    except SymbolIdError:  # a test outside the project folder (testpaths=../shared, say)
        return None


def _adapter(ws: Workspace) -> tuple[PytestAdapter, SubProject, str]:
    env = find_python(ws.root)
    if env is None:
        raise JobFailed("no Python environment found for this project (.venv, venv, conda or python3)", "environment")
    return PytestAdapter(env.python), SubProject(ws.root, SUBPROJECT, "python"), f"{env.python} ({env.how})"


def _check_trust(ws: Workspace) -> None:
    if not ws.trusted:  # trust may have been withdrawn since the job was queued
        raise JobFailed("the workspace is no longer trusted", "untrusted")


def discover(ws: Workspace, ctx: JobContext) -> dict[str, Any]:
    _check_trust(ws)
    adapter, project, python = _adapter(ws)
    cases: list[TestCase] = []
    if adapter.detect(project):
        try:
            cases = adapter.discover(project, RunOptions(timeout_s=300, cancelled=ctx.cancelled))
        except RuntimeError as e:
            raise JobFailed(str(e), "user_code") from e
    rows = [
        TestRow(
            f"{FRAMEWORK}:{c.id}",
            symbol_for(c.id),
            c.id,
            c.file,
            c.line,
            c.params,
            "broken" if c.error else "runnable",
            c.error,
        )
        for c in cases
    ]
    ws.store.replace_tests(FRAMEWORK, SUBPROJECT, rows)
    broken = sum(r.state == "broken" for r in rows)
    return {"framework": FRAMEWORK, "python": python, "tests": len(rows) - broken, "broken": broken}


def run(ws: Workspace, ctx: JobContext, bus: EventBus, test_ids: list[str] | None) -> dict[str, Any]:
    """Run the given tests, or all when ``test_ids`` is None; each result is stored and published as it
    comes. The run id is the job id."""
    _check_trust(ws)
    adapter, project, python = _adapter(ws)
    chosen: list[TestCase] = []
    if test_ids is not None:
        found, _ = ws.store.tests(FRAMEWORK, ids=test_ids, limit=max(len(test_ids), 1))
        chosen = [TestCase(t.runner_id, FRAMEWORK, t.file or "") for t in found if t.state == "runnable"]
        if not chosen:
            return {"framework": FRAMEWORK, "python": python, "counts": {}}
    expected = len(chosen) if chosen else max(ws.store.tests(FRAMEWORK, limit=1)[1], 1)
    started, counts = now(), dict.fromkeys(LAST[:4], 0)
    opts = RunOptions(timeout_s=3600, cancelled=ctx.cancelled)
    try:
        for done, r in enumerate(adapter.run(project, chosen, opts), 1):
            test_id = f"{FRAMEWORK}:{r.test_id}"
            ws.store.record_test_result(ctx.job_id, test_id, r.status, r.duration_ms, r.message, r.stack, started)
            counts[r.status] = counts.get(r.status, 0) + 1
            bus.publish(
                "tests.result", ws.id, run_id=ctx.job_id, test_id=test_id, status=r.status, duration_ms=r.duration_ms
            )
            ctx.progress(min(done / expected, 0.99), f"{done} tests finished")
    except RuntimeError as e:  # the run failed as a whole: no interpreter, no pytest, a broken conftest
        raise JobFailed(str(e), "user_code") from e
    return {"framework": FRAMEWORK, "python": python, "counts": counts}


def check_ids(ws: Workspace, test_ids: list[str]) -> None:
    if not 1 <= len(test_ids) <= 1000:
        raise CodeIthaxError("bad_request", "give 1 to 1000 test ids, or none to run every test")
    found, _ = ws.store.tests(FRAMEWORK, ids=test_ids, limit=len(test_ids))
    missing = set(test_ids) - {t.id for t in found}
    if missing:
        raise CodeIthaxError("not_found", f"unknown test ids: {', '.join(sorted(missing)[:5])}")


def listing(ws: Workspace, last: str | None, limit: int, offset: int) -> dict[str, Any]:
    if last is not None and last not in LAST:
        raise CodeIthaxError("bad_request", f"last must be one of {', '.join(LAST)}")
    if not 1 <= limit <= 1000 or offset < 0:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000 and offset 0 or more")
    items, total = ws.store.tests(FRAMEWORK, last=last, limit=limit, offset=offset)
    return {"total": total, "offset": offset, "items": [_item(t) for t in items]}


def _item(t: TestInfo) -> dict[str, Any]:
    return {
        "id": t.id, "symbol_id": t.symbol_id, "framework": t.framework, "file": t.file, "line": t.line,
        "params": t.params, "state": t.state, "collect_error": t.collect_error, "last_status": t.last_status,
        "last_duration_ms": t.last_duration_ms, "last_message": t.last_message, "last_run_at": t.last_run_at,
    }  # fmt: skip
