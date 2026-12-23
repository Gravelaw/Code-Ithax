"""pytest discovery and runs in the project's own environment (TEST-01, TEST-04, TEST-05, TEST-08)."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.core.trust import set_trusted
from codeithax.lang.base import TestResult as Result
from codeithax.services.core import Services
from codeithax.services.testing import symbol_for
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter
from conftest import make_venv


def venv_python(root: Path) -> Path:
    return root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


CALC = "def add(a, b):\n    return a + b\n"
TESTS = """import pytest
from calc import add


def test_add():
    assert add(1, 2) == 3


def test_fail():
    assert add(1, 1) == 3, "one and one"


@pytest.mark.parametrize("n", [1, 2])
def test_param(n):
    assert add(n, 0) == n


class TestCalc:
    def test_zero(self):
        assert add(0, 0) == 0

    @pytest.mark.skip(reason="later")
    def test_later(self):
        pass
"""


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text(CALC)
    (root / "test_calc.py").write_text(TESTS)
    (root / "test_broken.py").write_text("def test_x(:\n")
    (root / "conftest.py").write_text("")
    make_venv(root)
    return root


def test_symbol_for_maps_node_ids_to_python_symbols() -> None:
    assert symbol_for("t/test_a.py::test_b") == "py:t/test_a.py:test_b"
    assert symbol_for("t/test_a.py::TestA::test_b[1-x]") == "py:t/test_a.py:TestA.test_b"
    assert symbol_for("t/test_a.py") is None
    assert symbol_for("t/a.txt::x") is None
    assert symbol_for("t/test_a.py::test_b[a::b]") == "py:t/test_a.py:test_b"  # "::" inside parameters
    assert symbol_for("../shared/test_a.py::test_b") is None  # outside the project folder


def test_discover_and_run_store_each_result(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    with pytest.raises(CodeIthaxError) as e:
        services.start_test_discovery(wid)
    assert e.value.code == "untrusted_workspace"
    set_trusted(project, True)

    job = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    found = services.job_status(wid, job)
    assert found["state"] == "done", found
    assert found["result"]["tests"] == 6 and found["result"]["broken"] == 1
    listed = {t["id"]: t for t in services.list_tests(wid, limit=100)["items"]}
    add = listed["pytest:test_calc.py::test_add"]
    assert add["symbol_id"] == "py:test_calc.py:test_add" and add["line"] == 5 and add["state"] == "runnable"
    assert listed["pytest:test_calc.py::test_param[1]"]["params"] == {"n": "1"}
    assert listed["pytest:test_calc.py::TestCalc::test_zero"]["symbol_id"] == "py:test_calc.py:TestCalc.test_zero"
    broken = listed["pytest:test_broken.py"]
    assert broken["state"] == "broken" and "SyntaxError" in (broken["collect_error"] or "")
    assert all(t["last_status"] is None for t in listed.values())
    assert not (project / ".pytest_cache").exists()

    mark = services.bus.seq
    run = services.start_test_run(wid)["job_id"]
    services.jobs.wait(run, timeout=120)
    seen = [(e.data["test_id"], e.data["status"]) for e in services.bus.since(mark) or [] if e.type == "tests.result"]
    assert services.job_status(wid, run)["result"]["counts"] == {"passed": 4, "failed": 1, "skipped": 1, "error": 0}
    assert ("pytest:test_calc.py::test_fail", "failed") in seen and len(seen) == 6
    failed = services.list_tests(wid, last="failed")["items"]
    assert [t["id"] for t in failed] == ["pytest:test_calc.py::test_fail"]
    assert "one and one" in failed[0]["last_message"]
    assert services.list_tests(wid, last="none")["total"] == 1  # the broken file never runs

    (project / "calc.py").write_text("def add(a, b):\n    return 3\n")  # now test_fail passes, test_add too
    one = services.start_test_run(wid, ["pytest:test_calc.py::test_fail"])["job_id"]
    services.jobs.wait(one, timeout=60)
    assert services.job_status(wid, one)["result"]["counts"]["passed"] == 1
    assert services.list_tests(wid, last="failed")["total"] == 0  # the last result wins
    with pytest.raises(CodeIthaxError) as e:
        services.start_test_run(wid, ["pytest:nope"])
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError, match="last must be"):
        services.list_tests(wid, last="green")


def test_a_run_reports_tests_that_never_finished(project: Path, services: Services) -> None:
    (project / "test_slow.py").write_text("import time\n\n\ndef test_slow():\n    time.sleep(60)\n")
    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_test_discovery(wid)["job_id"], timeout=60)
    run = services.start_test_run(wid, ["pytest:test_slow.py::test_slow"])["job_id"]
    time.sleep(1.5)
    services.jobs.cancel(run)
    services.jobs.wait(run, timeout=30)
    last = services.list_tests(wid, last="error")["items"]
    assert [t["id"] for t in last] == ["pytest:test_slow.py::test_slow"]
    assert "stopped or timed out" in last[0]["last_message"]


def test_rest_routes_for_tests(project: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    port, token = 47125, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        wid = c.post("/api/v1/ws", json={"root": str(project)}).json()["id"]
        assert c.get(f"/api/v1/ws/{wid}/tests").json() == {"total": 0, "offset": 0, "items": []}
        r = c.post(f"/api/v1/ws/{wid}/tests/discover")
        assert r.status_code >= 400 and r.json()["code"] == "untrusted_workspace"
        set_trusted(project, True)
        r = c.post(f"/api/v1/ws/{wid}/tests/run", json={"test_ids": ["pytest:nope"]})
        assert r.status_code == 404 and r.json()["code"] == "not_found"
        assert c.get(f"/api/v1/ws/{wid}/tests", params={"last": "green"}).status_code == 400
        assert "tests.run" in c.get("/api/v1/hello").json()["capabilities"]


def test_a_run_that_fails_as_a_whole_fails_the_job(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    (project / "conftest.py").write_text("import not_a_module_anywhere\n")
    run = services.start_test_run(wid)["job_id"]
    services.jobs.wait(run, timeout=60)
    job = services.job_status(wid, run)
    assert job["state"] == "failed" and "not_a_module_anywhere" in job["result"]["error"]


def test_the_last_result_is_the_last_one_written(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    store = services.workspaces.get(wid).store
    from codeithax.store.repo import TestRow

    store.replace_tests("pytest", ".", [TestRow("pytest:t.py::a", None, "t.py::a", "t.py", 1, {}, "runnable")])
    store.record_test_result("run-b", "pytest:t.py::a", "passed", 1, None, None, "2026-12-11T00:00:02")
    store.record_test_result("run-a", "pytest:t.py::a", "failed", 1, "late", None, "2026-12-11T00:00:01")
    (only,) = services.list_tests(wid)["items"]
    assert only["last_status"] == "failed"  # run A started first but finished last


def test_a_chosen_run_that_fails_stores_the_output_per_test(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_test_discovery(wid)["job_id"], timeout=60)
    (project / "conftest.py").write_text("import not_a_module_anywhere\n")
    run = services.start_test_run(wid, ["pytest:test_calc.py::test_add"])["job_id"]
    services.jobs.wait(run, timeout=60)
    assert services.job_status(wid, run)["state"] == "done"
    (row,) = services.list_tests(wid, last="error")["items"]
    assert row["id"] == "pytest:test_calc.py::test_add" and row["last_message"].startswith("No result")


def test_a_queued_job_checks_trust_again_when_it_starts(project: Path, services: Services) -> None:
    from types import SimpleNamespace

    from codeithax.runner.jobs import JobFailed
    from codeithax.services import testing

    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    ws = services.workspaces.get(wid)
    set_trusted(project, False)  # withdrawn after the job was asked for
    ctx = SimpleNamespace(job_id="j", cancelled=lambda: False, progress=lambda *a, **k: None)
    for start in (lambda: testing.discover(ws, ctx), lambda: testing.run(ws, ctx, services.bus, None)):  # type: ignore[arg-type]
        with pytest.raises(JobFailed) as e:
            start()
        assert e.value.cause == "untrusted"


def test_failing_tests_errors_are_captured_with_their_calls(project: Path, services: Services) -> None:
    (project / "test_err.py").write_text(
        "from calc import add\n\n\ndef boom():\n    return add(1, None)\n\n\ndef test_boom():\n    assert boom() == 1\n"
    )
    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    services.jobs.wait(services.start_test_discovery(wid)["job_id"], timeout=60)
    mark = services.bus.seq
    run = services.start_test_run(wid)["job_id"]
    services.jobs.wait(run, timeout=120)
    assert services.job_status(wid, run)["result"]["errors"] == 2  # test_boom and test_fail
    traced = [e.data["error"] for e in services.bus.since(mark) or [] if e.type == "error.traced"]
    listed = {e["test_id"]: e for e in services.list_errors(wid)["items"]}
    assert sorted(listed) == ["pytest:test_calc.py::test_fail", "pytest:test_err.py::test_boom"]
    assert sorted(traced) == sorted(e["id"] for e in listed.values())
    boom = services.get_error(wid, listed["pytest:test_err.py::test_boom"]["id"])
    assert (boom["source"], boom["run_id"], boom["error_type"]) == ("test", run, "TypeError")
    assert [f["symbol_id"] for f in boom["frames"]] == [
        "py:test_err.py:test_boom", "py:test_err.py:boom", "py:calc.py:add"
    ]  # fmt: skip
    fail = services.get_error(wid, listed["pytest:test_calc.py::test_fail"]["id"])
    assert fail["error_type"] == "AssertionError" and "one and one" in (fail["message"] or "")
    # the calls the failure shows are runtime evidence, as a pasted trace's are
    ws = services.workspaces.get(wid)
    out = ws.store.edges_of(["py:test_err.py:boom"], "out", [EdgeKind.CALLS], Confidence.LOW, True)
    assert [(e.other_id, e.resolver, e.confidence) for _, e in out] == [("py:calc.py:add", "runtime", "high")]
    # the same failure in a later run is a repeat that names that run
    again = services.start_test_run(wid, ["pytest:test_err.py::test_boom"])["job_id"]
    services.jobs.wait(again, timeout=60)
    assert services.job_status(wid, again)["result"]["errors"] == 1
    boom = services.get_error(wid, boom["id"])
    assert (boom["count"], boom["run_id"], boom["test_status"]) == (2, again, "failed")
    assert services.list_errors(wid)["total"] == 2
    # one test's errors; once the test passes again, its error says so and the other test's does not
    only = services.list_errors(wid, test_id=boom["test_id"])
    assert (only["total"], [e["id"] for e in only["items"]]) == (1, [boom["id"]])
    # A later failure no trace is kept for: its earlier error is not this one's.
    ws.store.record_test_result("later", boom["test_id"], "failed", 1, "no trace", None, "2026-12-23T12:00:00Z")
    assert services.list_errors(wid, test_id=boom["test_id"])["items"] == []
    (project / "test_err.py").write_text("def test_boom():\n    assert True\n")
    services.jobs.wait(services.start_test_run(wid, [boom["test_id"]])["job_id"], timeout=60)
    status = {e["test_id"]: e["test_status"] for e in services.list_errors(wid)["items"]}
    assert status == {"pytest:test_calc.py::test_fail": "failed", "pytest:test_err.py::test_boom": "passed"}


def test_made_up_results_and_unreadable_stacks_store_no_error(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    trace = 'Traceback (most recent call last):\n  File "calc.py", line 2, in add\n    pass\nTypeError: boom\n'

    def run(self: PytestAdapter, project: object, tests: object, opts: object) -> Iterator[Result]:
        yield Result("test_calc.py::test_add", "error", 0, "No result: stopped or timed out.", trace)
        yield Result("test_calc.py::test_fail", "failed", 1, "assert 2 == 3", "no frames here")

    monkeypatch.setattr(PytestAdapter, "run", run)
    set_trusted(project, True)
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_test_discovery(wid)["job_id"], timeout=60)
    mark = services.bus.seq
    job = services.start_test_run(wid, ["pytest:test_calc.py::test_add", "pytest:test_calc.py::test_fail"])["job_id"]
    services.jobs.wait(job, timeout=60)
    assert services.job_status(wid, job)["result"]["errors"] == 0
    assert services.list_errors(wid)["total"] == 0
    assert not [e for e in services.bus.since(mark) or [] if e.type == "error.traced"]
