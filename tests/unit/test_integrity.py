"""Index integrity: cancel, rollback, nested definitions and interrupted jobs (IDX-02, IDX-06,
job runner)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.index.indexer import index_workspace
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.runner.jobs import JobContext, JobManager
from codeithax.services.core import Services
from codeithax.store.repo import Store


def _project(root: Path, n: int) -> Path:
    root.mkdir(parents=True)
    for i in range(n):
        (root / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n")
    return root


def test_cancelled_index_keeps_files_it_did_not_reach(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", 10)
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    assert store.counts()["files"] == 10
    checks = iter(range(100))
    report = index_workspace(root, store, cancelled=lambda: next(checks) >= 3)
    assert report.cancelled and report.removed == 0
    assert store.counts()["files"] == 10
    # A complete run still removes a file that is really gone.
    (root / "m9.py").unlink()
    report = index_workspace(root, store)
    assert not report.cancelled and report.removed == 1 and store.counts()["files"] == 9
    store.close()


def test_rollback_forgets_interned_strings(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    with pytest.raises(RuntimeError), store.tx() as c:
        store._intern(c, "ghost-string")
        raise RuntimeError("roll back")
    with store.tx() as c:
        other = store._intern(c, "other-string")
        ghost = store._intern(c, "ghost-string")
    assert ghost != other
    assert store._sid("ghost-string") == ghost and store._sid("other-string") == other
    store.close()


NESTED = b"""\
try:
    import fast
except ImportError:
    def from_except():
        pass
else:
    def from_try_else():
        pass
finally:
    def from_finally():
        pass

if ready():
    pass
elif check_elif():
    def from_elif():
        pass
else:
    def from_else():
        pass

for x in items():
    pass
else:
    def from_for_else():
        pass

match subject():
    case 1:
        def from_case():
            pass
    case _:
        class FromDefaultCase:
            pass
"""


def test_definitions_in_every_clause_are_extracted() -> None:
    facts = PythonAdapter().extract("nested.py", NESTED)
    names = {d.qualname for d in facts.definitions}
    assert {
        "from_except",
        "from_try_else",
        "from_finally",
        "from_elif",
        "from_else",
        "from_for_else",
        "from_case",
        "FromDefaultCase",
    } <= names
    # Calls in clause headers (an elif condition, a match subject, a for iterable) are module references.
    called = {r.name for r in facts.references if r.src_qualname == "<module>"}
    assert {"ready", "check_elif", "items", "subject"} <= called


def test_shutdown_records_jobs_that_never_started(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    bus = EventBus()
    jobs = JobManager(bus, workers=1)
    started, release = threading.Event(), threading.Event()

    def blocker(ctx: JobContext) -> None:
        started.set()
        release.wait(5)

    first = jobs.submit("w", store, "a", blocker)
    queued = jobs.submit("w", store, "b", lambda ctx: None)
    assert started.wait(5)
    threading.Timer(0.2, release.set).start()
    jobs.shutdown()
    first_job, queued_job = store.get_job(first), store.get_job(queued)
    assert first_job is not None and first_job.state == "cancelled"
    assert queued_job is not None and queued_job.state == "cancelled"
    events = bus.since(0) or []
    assert any(e.type == "job.cancelled" and e.data.get("id") == queued for e in events)
    store.close()


def test_jobs_left_by_a_stopped_server_are_marked_failed(py_small: Path) -> None:
    services = Services(workers=1)
    wid = services.open_workspace(py_small)["id"]
    store = services.workspaces.get(wid).store
    store.create_job("left-queued", "index", {}, "user")
    store.create_job("left-running", "index", {}, "user")
    store.update_job("left-running", state="running")
    services.close()

    services = Services(workers=1)
    store = services.workspaces.get(services.open_workspace(py_small)["id"]).store
    for job_id in ("left-queued", "left-running"):
        job = store.get_job(job_id)
        assert job is not None and job.state == "failed"
        assert job.result is not None and job.result["cause"] == "interrupted"
    services.close()


def test_start_index_checks_started_by(py_small: Path) -> None:
    services = Services(workers=1)
    wid = services.open_workspace(py_small)["id"]
    with pytest.raises(CodeIthaxError, match="started_by") as e:
        services.start_index(wid, started_by="robot")
    assert e.value.code == "bad_request"
    services.close()
