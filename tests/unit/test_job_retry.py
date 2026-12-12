"""Retrying a failed or cancelled job (NFR-06, ADR-62)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.trust import set_trusted
from codeithax.runner.jobs import JobContext, JobManager
from codeithax.services.core import Services
from codeithax.store.repo import Store
from conftest import make_venv


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


def _left(services: Services, wid: str, job_type: str, params: dict[str, object], state: str = "failed") -> str:
    """A job of ``job_type`` that ended in ``state``, as a stopped server or a crash leaves one."""
    store = services.workspaces.get(wid).store
    job_id = f"old-{job_type}-{state}"
    store.create_job(job_id, job_type, params, "system")
    store.update_job(job_id, state=state, result={"error": "boom", "cause": "internal"})
    return job_id


def test_attempt_counts_only_jobs_created_inside_it(tmp_path: Path) -> None:
    store = Store(tmp_path / "data")
    jobs = JobManager(EventBus(), workers=1)
    started, release = threading.Event(), threading.Event()

    def blocker(ctx: JobContext) -> None:
        started.set()
        release.wait(5)

    running = jobs.submit("w", store, "a", blocker)
    assert started.wait(5)
    with jobs.attempt(3):
        again = jobs.submit("w", store, "a", lambda ctx: None)  # one at a time: the running one comes back
        fresh = jobs.submit("w", store, "b", lambda ctx: None)
    after = jobs.submit("w", store, "c", lambda ctx: None)
    release.set()
    for job in (running, fresh, after):
        jobs.wait(job, timeout=10)
    assert again == running
    attempts = {j: store.get_job(j).attempt for j in (running, fresh, after)}  # type: ignore[union-attr]
    assert attempts == {running: 1, fresh: 3, after: 1}
    assert store.job_params("nope") is None
    jobs.shutdown()
    store.close()


def test_a_failed_job_starts_again_as_the_next_attempt(py_small: Path, services: Services) -> None:
    wid = services.open_workspace(py_small)["id"]
    old = _left(services, wid, "index", {"reason": "files changed"})
    got = services.retry_job(wid, old)
    assert got["retry_of"] == old and got["job_id"] != old
    services.jobs.wait(got["job_id"], timeout=60)
    new = services.job_status(wid, got["job_id"])
    assert (new["type"], new["state"], new["attempt"], new["started_by"]) == ("index", "done", 2, "user")
    assert services.job_status(wid, old)["state"] == "failed"  # the old job stays as it was

    again = services.retry_job(wid, _left(services, wid, "index", {}, "cancelled"))  # cancelled jobs too
    services.jobs.wait(again["job_id"], timeout=60)
    assert services.job_status(wid, again["job_id"])["attempt"] == 2

    # a retry of a retry counts on
    store = services.workspaces.get(wid).store
    store.update_job(got["job_id"], state="failed")
    third = services.retry_job(wid, got["job_id"])
    services.jobs.wait(third["job_id"], timeout=60)
    assert services.job_status(wid, third["job_id"])["attempt"] == 3

    # #222 review: a job is retried once; its result names the retry, and a second retry is refused
    assert store.get_job(old).result["retried_by"] == got["job_id"]  # type: ignore[union-attr]
    with pytest.raises(CodeIthaxError, match=f"retried already, as job {got['job_id']}") as e:
        services.retry_job(wid, old)
    assert e.value.code == "conflict"

    walk = services.retry_job(wid, _left(services, wid, "history.walk", {"limit": 7}))
    services.jobs.wait(walk["job_id"], timeout=60)
    assert store.job_params(walk["job_id"]) == {"limit": 7}


def test_only_failed_or_cancelled_jobs_of_known_types_are_retried(py_small: Path, services: Services) -> None:
    wid = services.open_workspace(py_small)["id"]
    done = services.start_index(wid)["job_id"]
    services.jobs.wait(done, timeout=60)
    with pytest.raises(CodeIthaxError) as e:
        services.retry_job(wid, done)
    assert e.value.code == "conflict"
    for state in ("queued", "running"):
        with pytest.raises(CodeIthaxError) as e:
            services.retry_job(wid, _left(services, wid, "index", {}, state))
        assert e.value.code == "conflict"
    with pytest.raises(CodeIthaxError) as e:
        services.retry_job(wid, "nope")
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError, match="cannot be retried") as e:
        services.retry_job(wid, _left(services, wid, "mystery", {}))
    assert e.value.code == "bad_request"
    # it starts the way the first one did, so the checks of that start hold again
    with pytest.raises(CodeIthaxError) as e:
        services.retry_job(wid, _left(services, wid, "tests.run", {"test_ids": ["pytest:gone.py::t"]}))
    assert e.value.code == "untrusted_workspace"
    with pytest.raises(CodeIthaxError) as e:
        services.retry_job(wid, _left(services, wid, "blocks.run", {"symbol_id": "py:a.py:f", "inputs": {}}))
    assert e.value.code == "untrusted_workspace"


def test_a_block_run_retries_with_the_inputs_and_limits_that_ran(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "slow.py").write_text("import time\n\n\ndef nap(s):\n    time.sleep(s)\n    return s\n")
    make_venv(root)
    set_trusted(root, True)
    wid = services.open_workspace(root)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    sid = "py:slow.py:nap"
    case = services.add_block_case(wid, sid, "short", {"args": [0]})
    first = services.start_block_run(wid, sid, case_id=case["id"], timeout_s=1)["job_id"]
    services.jobs.wait(first, timeout=60)
    services.workspaces.get(wid).store.update_job(first, state="failed")  # as if the server had crashed
    services.delete_block_case(wid, case["id"])  # the case is gone; the retry runs what ran

    again = services.retry_job(wid, first)["job_id"]
    services.jobs.wait(again, timeout=60)
    params = services.workspaces.get(wid).store.job_params(again)
    assert params is not None and params["inputs"] == {"args": [0]} and params["timeout_s"] == 1
    got = services.job_status(wid, again)
    assert got["state"] == "done" and got["result"]["value"]["json"] == 0 and got["attempt"] == 2


def test_retry_over_rest(py_small: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    port, token = 47126, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        wid = c.post("/api/v1/ws", json={"root": str(py_small)}).json()["id"]
        old = _left(services, wid, "index", {})
        r = c.post(f"/api/v1/ws/{wid}/jobs/{old}/retry")
        assert r.status_code == 200 and r.json()["retry_of"] == old
        services.jobs.wait(r.json()["job_id"], timeout=60)
        assert c.get(f"/api/v1/ws/{wid}/jobs/{r.json()['job_id']}").json()["attempt"] == 2
        r = c.post(f"/api/v1/ws/{wid}/jobs/{r.json()['job_id']}/retry")
        assert r.status_code == 409 and r.json()["code"] == "conflict"
        assert c.post(f"/api/v1/ws/{wid}/jobs/nope/retry").status_code == 404


def test_test_jobs_and_precise_retry_with_what_they_were_given(tmp_path: Path, services: Services) -> None:
    """#222 review: every restart branch, and chosen test ids kept rather than widened to every test."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\n"
        "def test_more():\n    assert add(2, 2) == 4\n"
    )
    make_venv(root)
    set_trusted(root, True)
    wid = services.open_workspace(root)["id"]
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    store = services.workspaces.get(wid).store
    for job_type in ("tests.discover", "precise"):
        got = services.retry_job(wid, _left(services, wid, job_type, {}))
        services.jobs.wait(got["job_id"], timeout=120)
        new = services.job_status(wid, got["job_id"])
        assert (new["type"], new["state"], new["attempt"]) == (job_type, "done", 2)
    chosen = ["pytest:test_calc.py::test_add"]
    for job_type in ("tests.run", "tests.coverage"):
        got = services.retry_job(wid, _left(services, wid, job_type, {"test_ids": chosen}))
        services.jobs.wait(got["job_id"], timeout=120)
        assert store.job_params(got["job_id"]) == {"test_ids": chosen}
        assert services.job_status(wid, got["job_id"])["state"] == "done"
    ran = {t["id"]: t["last_status"] for t in services.list_tests(wid)["items"]}
    assert ran == {"pytest:test_calc.py::test_add": "passed", "pytest:test_calc.py::test_more": None}
    every = services.retry_job(wid, _left(services, wid, "tests.run", {}, "cancelled"))  # no ids: every test
    services.jobs.wait(every["job_id"], timeout=120)
    assert store.job_params(every["job_id"]) == {}


def test_a_running_job_of_the_type_is_not_the_retry(py_small: Path, services: Services) -> None:
    """#222 reviews: a start that hands back a running job (other ids or limit, or the failed job itself
    while it ends) is refused, and the failed job stays retryable."""
    wid = services.open_workspace(py_small)["id"]
    store = services.workspaces.get(wid).store
    started, release = threading.Event(), threading.Event()

    def blocker(ctx: JobContext) -> None:
        started.set()
        release.wait(10)

    running = services.jobs.submit(wid, store, "history.walk", blocker, {"limit": 1})
    assert started.wait(5)
    old = _left(services, wid, "history.walk", {"limit": 7})
    with pytest.raises(CodeIthaxError, match=f"job {running}") as e:
        services.retry_job(wid, old)
    assert e.value.code == "conflict"
    assert "retried_by" not in (store.get_job(old).result or {})  # type: ignore[union-attr]
    # the failed job itself, still held as its type's running job while it ends
    store.update_job(running, state="failed")
    with pytest.raises(CodeIthaxError, match=f"job {running}"):
        services.retry_job(wid, running)
    assert "retried_by" not in (store.get_job(running).result or {})  # type: ignore[union-attr]
    release.set()
    services.jobs.wait(running, timeout=10)
    got = services.retry_job(wid, old)
    services.jobs.wait(got["job_id"], timeout=60)
    assert store.job_params(got["job_id"]) == {"limit": 7}


def test_a_precise_retry_while_one_runs_queues_nothing(py_small: Path, services: Services) -> None:
    """#227 review: a precise start hands a running precise job more work; a refused retry must not."""
    wid = services.open_workspace(py_small)["id"]
    ws = services.workspaces.get(wid)
    started, release = threading.Event(), threading.Event()

    def blocker(ctx: JobContext) -> None:
        started.set()
        release.wait(10)

    ws.precise_job = services.jobs.submit(wid, ws.store, "precise", blocker, {}, exclusive=False)
    assert started.wait(5)
    old = _left(services, wid, "precise", {})
    with pytest.raises(CodeIthaxError, match=f"job {ws.precise_job}") as e:
        services.retry_job(wid, old)
    assert e.value.code == "conflict" and not ws.precise_all and not ws.precise_paths
    release.set()
    services.jobs.wait(ws.precise_job, timeout=10)
    got = services.retry_job(wid, old)
    services.jobs.wait(got["job_id"], timeout=120)
    assert services.job_status(wid, got["job_id"])["attempt"] == 2
