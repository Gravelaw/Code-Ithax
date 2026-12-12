"""Every framework a project uses is discovered and run (TEST-01, TEST-04, TEST-05; ADR-32), and tests
found before the index still count for test status (TEST-02, ADR-33).

The JS and C++ adapters here are stand-ins with the TestAdapter shape; the real Vitest, Jest, Mocha,
GoogleTest, Catch2 and CTest adapters have their own tests (test_js_test_adapters.py,
test_cpp_test_adapters.py)."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import pytest

from codeithax.core.build_config import save_command
from codeithax.core.trust import set_trusted
from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestCase as Case
from codeithax.lang.base import TestResult as Result
from codeithax.services import testing
from codeithax.services.core import Services
from conftest import make_venv


class FakeVitest:
    """Finds two tests in a project with a package.json; `test/b.test.ts` fails."""

    framework = "vitest"
    broken: ClassVar[bool] = False  # discovery and runs fail as a whole
    missing: ClassVar[bool] = False  # node cannot start
    runs: ClassVar[list[list[str]]] = []
    remembered: ClassVar[list[list[str]]] = []
    timeouts: ClassVar[list[float]] = []

    def __init__(self, top: Path | None = None) -> None:
        self.top = top

    def detect(self, project: SubProject) -> bool:
        return project.kind == "node" and (project.root / "package.json").is_file()

    def remember(self, project: SubProject, cases: list[Case]) -> None:
        FakeVitest.remembered.append(sorted(f"{c.id} {c.error}" for c in cases))

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[Case]:
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory", "node")
        if self.broken:
            raise RuntimeError("vitest could not list the tests (exit 1): config is broken")
        return [
            Case("test/a.test.ts::adds", "vitest", "test/a.test.ts", 3, "adds"),
            Case("test/b.test.ts::subtracts", "vitest", "test/b.test.ts", 5, "subtracts"),
        ]

    def run(self, project: SubProject, tests: list[Case], opts: RunOptions) -> Iterator[Result]:
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory", "node")
        if self.broken:
            raise RuntimeError("vitest could not run the tests (exit 1): config is broken")
        FakeVitest.runs.append([t.id for t in tests])
        FakeVitest.timeouts.append(opts.timeout_s)
        for c in tests or self.discover(project, opts):
            yield Result(c.id, "failed" if c.file == "test/b.test.ts" else "passed", 2)


class FakeMocha(FakeVitest):
    framework = "mocha"

    def detect(self, project: SubProject) -> bool:
        return False


class FakeGoogleTest:
    """Two GoogleTest tests of a CMake project, named by executable as the real adapter names them, and
    one with no file (a test its listing gives no place for); `Calc.Subs` fails."""

    framework = "googletest"
    runs: ClassVar[list[list[tuple[str, str]]]] = []

    def __init__(self, top: Path | None = None) -> None:
        self.top = top

    def detect(self, project: SubProject) -> bool:
        return project.kind == "cmake" and (project.root / "calc_test.cpp").is_file()

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[Case]:
        exe = {"executable": "build/calc_test"}
        return [
            Case("build/calc_test::Calc.Adds", "googletest", "calc_test.cpp", 2, "Calc.Adds", params=exe),
            Case("build/calc_test::Calc.Subs", "googletest", "calc_test.cpp", 6, "Calc.Subs", params=exe),
            Case("build/calc_test::Calc.Odd", "googletest", "", None, "Calc.Odd", params=exe),
        ]

    def run(self, project: SubProject, tests: list[Case], opts: RunOptions) -> Iterator[Result]:
        FakeGoogleTest.runs.append([(t.id, t.params.get("executable", "")) for t in tests])
        for c in tests or self.discover(project, opts):
            yield Result(c.id, "failed" if c.id.endswith("Subs") else "passed", 1)


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(testing, "JS_ADAPTERS", (FakeVitest, FakeMocha))
    monkeypatch.setattr(testing, "CPP_ADAPTERS", (FakeGoogleTest,))
    monkeypatch.setattr(FakeGoogleTest, "runs", [])
    monkeypatch.setattr(FakeVitest, "broken", False)
    monkeypatch.setattr(FakeVitest, "runs", [])
    monkeypatch.setattr(FakeVitest, "remembered", [])
    monkeypatch.setattr(FakeVitest, "timeouts", [])
    monkeypatch.setattr(FakeVitest, "missing", False)
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    (root / "package.json").write_text('{"devDependencies": {"vitest": "^4.0.0"}}\n')
    make_venv(root)
    set_trusted(root, True)
    return root


def _done(services: Services, wid: str, job: str) -> dict[str, object]:
    services.jobs.wait(job, timeout=120)
    found = services.job_status(wid, job)
    assert found["state"] == "done", found
    result = found["result"]
    assert isinstance(result, dict)
    return result


def test_every_framework_the_project_uses_is_discovered_and_run(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert found["frameworks"] == {"pytest": {"tests": 1, "broken": 0}, "vitest": {"tests": 2, "broken": 0}}
    assert found["tests"] == 3 and found["broken"] == 0  # mocha is not used: not listed
    listed = {t["id"]: t for t in services.list_tests(wid, limit=100)["items"]}
    assert set(listed) == {
        "pytest:test_calc.py::test_add",
        "vitest:test/a.test.ts::adds",
        "vitest:test/b.test.ts::subtracts",
    }
    js = listed["vitest:test/a.test.ts::adds"]
    assert js["framework"] == "vitest" and js["symbol_id"] is None and js["line"] == 3

    mark = services.bus.seq
    ran = _done(services, wid, services.start_test_run(wid)["job_id"])
    assert ran["frameworks"] == ["pytest", "vitest"]
    assert ran["counts"] == {"passed": 2, "failed": 1, "skipped": 0, "error": 0}
    seen = {e.data["test_id"] for e in services.bus.since(mark) or [] if e.type == "tests.result"}
    assert seen == set(listed)
    assert FakeVitest.runs == [[]]  # everything: the adapter discovers afresh

    chosen = ["vitest:test/b.test.ts::subtracts", "pytest:test_calc.py::test_add"]
    one = _done(services, wid, services.start_test_run(wid, chosen)["job_id"])
    assert one["frameworks"] == ["pytest", "vitest"] and one["counts"]["failed"] == 1
    assert FakeVitest.runs[-1] == ["test/b.test.ts::subtracts"]  # each framework gets only its own tests
    # A fresh adapter is told the stored discovery first (broken files to leave out, every test id).
    assert FakeVitest.remembered == [["test/a.test.ts::adds None", "test/b.test.ts::subtracts None"]]
    assert [t["id"] for t in services.list_tests(wid, last="failed")["items"]] == ["vitest:test/b.test.ts::subtracts"]


def test_a_framework_the_project_stops_using_loses_its_tests(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    (project / "package.json").unlink()
    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert found["frameworks"] == {"pytest": {"tests": 1, "broken": 0}}
    assert [t["id"] for t in services.list_tests(wid)["items"]] == ["pytest:test_calc.py::test_add"]


def test_a_framework_that_fails_fails_the_job_after_the_others(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    (project / "test_more.py").write_text("def test_more():\n    pass\n")
    monkeypatch.setattr(FakeVitest, "broken", True)

    job = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and failed["result"]["error"].startswith("vitest: vitest could not list")
    ids = {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    assert "pytest:test_more.py::test_more" in ids  # pytest's tests are stored all the same
    assert "vitest:test/a.test.ts::adds" in ids  # vitest keeps what it found last

    run = services.start_test_run(wid)["job_id"]
    services.jobs.wait(run, timeout=120)
    whole = services.job_status(wid, run)
    assert whole["state"] == "failed" and "vitest could not run" in whole["result"]["error"]
    assert services.list_tests(wid, last="passed")["total"] == 2  # pytest ran first and its results stay


def test_tests_discovered_before_the_index_count_for_status(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])  # nothing is indexed yet
    (row,) = [t for t in services.list_tests(wid)["items"] if t["framework"] == "pytest"]
    assert row["symbol_id"] is None  # the index had no such symbol when it was stored
    _done(services, wid, services.start_test_run(wid, ["pytest:test_calc.py::test_add"])["job_id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert services.test_status(wid)["symbols"]["py:calc.py:add"] == "passing"
    (linked,) = services.tests_for(wid, "py:calc.py:add")["items"]
    assert linked["id"] == "pytest:test_calc.py::test_add"


def test_without_a_python_environment_the_other_frameworks_still_run(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    monkeypatch.setattr(testing, "find_python", lambda _root: None)

    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert found["python"] is None and found["frameworks"] == {"vitest": {"tests": 2, "broken": 0}}
    assert services.list_tests(wid, limit=100)["total"] == 3  # what pytest found last stays
    ran = _done(services, wid, services.start_test_run(wid)["job_id"])
    assert ran["frameworks"] == ["vitest"] and ran["counts"]["passed"] == 1

    chosen = ["pytest:test_calc.py::test_add", "vitest:test/a.test.ts::adds"]
    both = _done(services, wid, services.start_test_run(wid, chosen)["job_id"])
    assert both["counts"] == {"passed": 1, "failed": 0, "skipped": 0, "error": 1}  # vitest's test still ran
    (row,) = services.list_tests(wid, last="error")["items"]
    assert row["id"] == "pytest:test_calc.py::test_add" and row["last_message"] == "No result: pytest could not run."

    (project / "package.json").unlink()  # now no framework can run at all
    for start in (services.start_test_discovery, services.start_test_run):
        job = start(wid)["job_id"]
        services.jobs.wait(job, timeout=60)
        failed = services.job_status(wid, job)
        assert failed["state"] == "failed" and failed["result"]["cause"] == "environment", failed


def test_chosen_tests_of_a_framework_that_cannot_run_are_errors(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    from codeithax.store.repo import TestRow

    services.workspaces.get(wid).store.replace_tests(
        "nose", ".", [TestRow("nose:t.py:a", None, "t.py:a", "t.py", 1, {}, "runnable")]
    )  # stored by a framework this version does not drive
    monkeypatch.setattr(FakeVitest, "broken", True)
    chosen = ["nose:t.py:a", "vitest:test/a.test.ts::adds", "pytest:test_calc.py::test_add"]
    ran = _done(services, wid, services.start_test_run(wid, chosen)["job_id"])
    assert ran["counts"] == {"passed": 1, "failed": 0, "skipped": 0, "error": 2}
    errors = {t["id"]: t for t in services.list_tests(wid, last="error", limit=100)["items"]}
    assert set(errors) == {"nose:t.py:a", "vitest:test/a.test.ts::adds"}
    assert errors["vitest:test/a.test.ts::adds"]["last_message"] == "No result: vitest could not run."
    detail = services.workspaces.get(wid).store.tests(ids=["nose:t.py:a"])[0][0]
    assert detail.last_status == "error"


def test_a_runner_that_cannot_start_fails_only_its_framework(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    monkeypatch.setattr(FakeVitest, "missing", True)
    (project / "test_more.py").write_text("def test_more():\n    pass\n")
    job = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and failed["result"]["error"].startswith("vitest: ")
    assert "pytest:test_more.py::test_more" in {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    ran = _done(services, wid, services.start_test_run(wid, ["vitest:test/a.test.ts::adds"])["job_id"])
    assert ran["counts"]["error"] == 1  # the chosen test gets the reason, the job ends


def test_a_cancelled_discovery_keeps_every_frameworks_tests(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    before = {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    stopped: list[bool] = []

    def stop_then_fail(self: FakeVitest, project: SubProject, opts: RunOptions | None = None) -> list[Case]:
        stopped.append(True)  # the job is cancelled while vitest lists, and the listing fails
        raise RuntimeError("vitest could not list the tests: it was stopped")

    monkeypatch.setattr(FakeVitest, "discover", stop_then_fail)
    later: list[str] = []
    monkeypatch.setattr(FakeMocha, "detect", lambda self, p: True)
    monkeypatch.setattr(FakeMocha, "discover", lambda self, p, o=None: later.append("mocha") or [])
    (project / "test_more.py").write_text("def test_more():\n    pass\n")
    ctx = SimpleNamespace(job_id="j", cancelled=lambda: bool(stopped), progress=lambda *a, **k: None)
    got = testing.discover(services.workspaces.get(wid), ctx)  # type: ignore[arg-type]
    assert "vitest" not in got["frameworks"]  # not failed: cancelled
    after = {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    assert before <= after  # vitest keeps its tests; pytest listed before the cancel
    assert later == []  # the runners after the cancel never start


def test_cpp_tests_are_discovered_run_and_linked_through_their_test_macros(project: Path, services: Services) -> None:
    (project / "calc.h").write_text("int add(int, int);\n")
    (project / "calc.cpp").write_text('#include "calc.h"\nint add(int a, int b) { return a + b; }\n')
    (project / "calc_test.cpp").write_text(
        '#include "calc.h"\nTEST(Calc, Adds) {\n  EXPECT_EQ(add(1, 2), 3);\n}\n\n'
        "TEST(Calc, Subs) {\n  EXPECT_EQ(add(1, -1), 1);\n}\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert found["frameworks"]["googletest"] == {"tests": 3, "broken": 0}
    subs = "googletest:build/calc_test::Calc.Subs"
    _done(services, wid, services.start_test_run(wid, [subs])["job_id"])
    # A chosen C++ test reaches its adapter with the executable it was discovered in.
    assert FakeGoogleTest.runs == [[("build/calc_test::Calc.Subs", "build/calc_test")]]

    ws = services.workspaces.get(wid)
    (add,) = [s for s, _, _ in ws.store.symbol_spans(["calc.cpp"])["calc.cpp"] if ":add" in s]
    # Each test is the TEST symbol at its line, which calls add: both are linked to it, and the
    # failing one makes add failing. The test with no file stands for no symbol.
    linked = {t["id"]: t["link_types"] for t in services.tests_for(wid, add)["items"]}
    assert linked == {"googletest:build/calc_test::Calc.Adds": ["static"], subs: ["static"]}
    assert services.test_status(wid)["symbols"][add] == "failing"
    links = {i["id"]: i["link_types"] for i in services.test_links(wid, subs)["items"]}
    assert links[add] == ["static"]  # and the naming links of its file's module


def test_coverage_of_a_test_with_no_file_counts_on_both_sides(project: Path, services: Services) -> None:
    (project / "calc_test.cpp").write_text("TEST(Calc, Odd) {}\n")
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    ws = services.workspaces.get(wid)
    odd = "googletest:build/calc_test::Calc.Odd"
    ws.store.replace_coverage(odd, "r1", [("py:calc.py:add", [2], 1.0)])
    # links_of reads the test's own coverage rows; tests_for and the status must find the same test.
    assert [i["id"] for i in services.test_links(wid, odd)["items"]] == ["py:calc.py:add"]
    assert odd in {t["id"] for t in services.tests_for(wid, "py:calc.py:add")["items"]}
    assert "py:calc.py:add" in services.test_status(wid)["symbols"]


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell stand-in for cmake")
def test_the_project_is_built_before_its_cpp_tests_and_a_failed_build_keeps_them(
    project: Path, services: Services, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "CMakeLists.txt").write_text("project(calc CXX)\nenable_testing()\n")
    (project / "calc_test.cpp").write_text("TEST(Calc, Adds) {}\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cmake, log = bin_dir / "cmake", tmp_path / "cmake.log"
    cmake.write_text(f'#!/bin/sh\necho "$*" >> {log}\n[ -f {tmp_path}/fail ] && echo "error: boom" && exit 1\nexit 0\n')
    cmake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    wid = str(services.open_workspace(project)["id"])

    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert found["frameworks"]["googletest"] == {"tests": 3, "broken": 0}
    assert log.read_text().splitlines() == ["-S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON", "--build build"]

    (tmp_path / "fail").write_text("")
    job = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and failed["result"]["error"].startswith("build: build failed (cmake -S . ")
    assert "error: boom" in failed["result"]["error"] and failed["result"]["cause"] == "user_code"
    ids = {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    assert "googletest:build/calc_test::Calc.Adds" in ids and "vitest:test/a.test.ts::adds" in ids

    run = services.start_test_run(wid)["job_id"]  # the others still run; the build fails the job once
    services.jobs.wait(run, timeout=120)
    whole = services.job_status(wid, run)
    assert whole["state"] == "failed" and whole["result"]["error"].startswith("build: build failed")
    assert services.list_tests(wid, last="passed")["total"] == 2 and FakeGoogleTest.runs == []

    chosen = "googletest:build/calc_test::Calc.Adds"
    _done(services, wid, services.start_test_run(wid, [chosen, "pytest:test_calc.py::test_add"])["job_id"])
    (row,) = [t for t in services.list_tests(wid, limit=100)["items"] if t["id"] == chosen]
    assert row["last_status"] == "error" and row["last_message"] == "No result: googletest could not run."
    assert FakeGoogleTest.runs == []  # the chosen C++ test was not run on a stale build

    job = services.start_test_coverage(wid, [chosen])["job_id"]
    services.jobs.wait(job, timeout=60)
    cov = services.job_status(wid, job)
    assert cov["state"] == "failed" and cov["result"]["error"].startswith("build: build failed")

    # The user's own build program is not there: the environment's fault, not the project's code.
    save_command(project, ["no-such-build-tool"])
    job = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    missing = services.job_status(wid, job)
    assert missing["result"]["cause"] == "environment", missing
    assert missing["result"]["error"].startswith("build: build command cannot start: 'no-such-build-tool'")
    gone = str(tmp_path / "gone" / "tool")  # an absolute path that is not there
    save_command(project, [gone])
    mark = services.bus.seq
    run = services.start_test_run(wid)["job_id"]
    services.jobs.wait(run, timeout=120)
    missing = services.job_status(wid, run)
    assert missing["result"]["cause"] == "environment", missing
    assert missing["result"]["error"].startswith("build: build command cannot start")
    seen = {e.data["test_id"].split(":")[0] for e in services.bus.since(mark) or [] if e.type == "tests.result"}
    assert seen == {"pytest", "vitest"}  # the other frameworks still ran


def test_a_test_run_gets_the_workspaces_time_limit(project: Path, services: Services) -> None:
    """The test_run_timeout_s setting (ADR-71) is the limit each framework's run is given."""
    wid = str(services.open_workspace(project)["id"])
    _done(services, wid, services.start_test_run(wid)["job_id"])
    services.put_workspace_settings(wid, test_run_timeout_s=120)
    _done(services, wid, services.start_test_run(wid)["job_id"])
    assert FakeVitest.timeouts == [3600, 120]
