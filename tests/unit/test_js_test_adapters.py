"""Vitest, Jest and Mocha TestAdapters (TEST-01, TEST-03, TEST-05, TEST-08; ADR-32).

`run_limited` is replaced by a fake that writes a real runner report (tests/fixtures/js_tests/
reports, project path /work/proj) where the command asks for it, and records the call.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestAdapter as Contract
from codeithax.lang.base import TestCase as Case
from codeithax.runner.limits import RunResult
from codeithax.tests_sub.js import ADAPTERS, JestAdapter, MochaAdapter, RunnerMissing, VitestAdapter, adapters, runners

REPORTS = Path(__file__).parent.parent / "fixtures" / "js_tests" / "reports"
PROJ = SubProject(Path("/work/proj"), "proj", "node")
F = "test/geometry.test.js"


class Fake:
    """Stands in for run_limited: writes `reports` (report name -> fixture) and records calls."""

    def __init__(self, report: str | None = None, coverage: str | None = None, result: RunResult | None = None):
        self.report, self.coverage = report, coverage
        self.result = result or RunResult(0, b"", b"")
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, cmd: list[str], cwd: Path, limits: Any = None, env: Any = None, stop: Callable[[], bool] | None = None
    ) -> RunResult:
        self.calls.append({"cmd": cmd, "cwd": cwd, "env": env, "stop": stop, "timeout": limits.timeout_s})
        for a in cmd:
            for flag in ("--outputFile=", "--json=", "output="):
                if a.startswith(flag) and self.report:
                    Path(a[len(flag) :]).write_bytes((REPORTS / self.report).read_bytes())
            for flag in ("--coverage.reportsDirectory=", "--coverageDirectory=", "--report-dir="):
                if a.startswith(flag) and self.coverage:
                    Path(a[len(flag) :]).mkdir(parents=True, exist_ok=True)
                    Path(a[len(flag) :], "coverage-final.json").write_bytes((REPORTS / self.coverage).read_bytes())
        return self.result


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Fake]:
    monkeypatch.setattr(runners, "bin_argv", lambda root, package, top=None: ["node", f"/nm/{package}.js"])

    def make(*args: Any, **kw: Any) -> Fake:
        f = Fake(*args, **kw)
        monkeypatch.setattr(adapters, "run_limited", f)
        return f

    return make


def test_the_adapters_meet_the_contract() -> None:
    assert [a().framework for a in ADAPTERS] == ["vitest", "jest", "mocha"]
    assert all(isinstance(a(), Contract) for a in ADAPTERS)


def test_discover_runs_the_runner_with_limits_and_the_projects_path(fake: Callable[..., Fake]) -> None:
    f = fake("vitest-list.json")
    stop = lambda: False  # noqa: E731
    cases = VitestAdapter().discover(PROJ, RunOptions(timeout_s=7, cancelled=stop))
    assert [c.line for c in cases] == [4, 9, 13, 19]
    (call,) = f.calls
    assert call["cmd"][:3] == ["node", "/nm/vitest.js", "list"] and call["cwd"] == PROJ.root
    assert call["stop"] is stop and call["timeout"] == 7
    assert call["env"]["CI"] == "true"


def test_path_puts_the_projects_bins_first_up_to_the_workspace(tmp_path: Path, fake: Callable[..., Fake]) -> None:
    ws = tmp_path / "ws"
    app = ws / "packages" / "app"
    for d in (app, ws, tmp_path):
        (d / "node_modules" / ".bin").mkdir(parents=True)
    f = fake("vitest-list.json")
    VitestAdapter(top=ws).discover(SubProject(app, "app", "node"))
    parts = f.calls[0]["env"]["PATH"].split(os.pathsep)
    assert parts[:2] == [str(app / "node_modules" / ".bin"), str(ws / "node_modules" / ".bin")]
    assert str(tmp_path / "node_modules" / ".bin") not in parts  # above the workspace


def test_jest_discovery_marks_a_file_that_failed_to_load_broken(fake: Callable[..., Fake], tmp_path: Path) -> None:
    data = json.loads((REPORTS / "jest-discover.json").read_bytes())
    data["testResults"].append(
        {
            "name": "/work/proj/test/broken.test.js",
            "status": "failed",
            "assertionResults": [],
            "message": "  SyntaxError",
        }
    )
    (tmp_path / "r.json").write_text(json.dumps(data))
    fake(str(tmp_path / "r.json"))
    broken = [c for c in JestAdapter().discover(PROJ) if c.error]
    assert [(c.id, c.file, c.error) for c in broken] == [("test/broken.test.js", "test/broken.test.js", "SyntaxError")]


def test_discovery_without_a_report_raises_with_the_runners_output(fake: Callable[..., Fake]) -> None:
    fake(None, result=RunResult(1, b"", b"Error: Failed to parse source\n  File: test/broken.test.js:1:0"))
    with pytest.raises(RuntimeError, match=r"vitest could not list the tests \(exit 1\): Error: Failed to parse"):
        VitestAdapter().discover(PROJ)


def test_run_yields_the_asked_tests_and_marks_the_unreported(fake: Callable[..., Fake]) -> None:
    fake("jest-discover.json")
    a = JestAdapter()
    cases = a.discover(PROJ)
    fake("jest-run.json")
    ghost = Case(id=f"{F}::nope", framework="jest", file=F, name="nope")
    got = list(a.run(PROJ, [cases[3], ghost], RunOptions()))
    assert [(r.test_id, r.status) for r in got] == [(cases[3].id, "failed"), (ghost.id, "error")]


def test_run_of_everything_yields_every_reported_test(fake: Callable[..., Fake]) -> None:
    f = fake("mocha-run.json")
    got = list(MochaAdapter().run(PROJ, [], RunOptions()))
    assert "--grep" not in f.calls[0]["cmd"]
    assert sorted(r.status for r in got) == ["failed", "passed", "passed", "skipped"]


def test_a_run_that_wrote_no_report(fake: Callable[..., Fake]) -> None:
    case = Case(id=f"{F}::geometry > computes area", framework="vitest", file=F, name="computes area")
    fake(None, result=RunResult(None, b"", b"", timed_out=True))
    (res,) = VitestAdapter().run(PROJ, [case], RunOptions())
    assert (res.status, res.message) == ("error", "No result: the run was stopped or timed out.")
    fake(None, result=RunResult(1, b"", b"Cannot find module"))
    with pytest.raises(RuntimeError, match="Cannot find module"):
        list(VitestAdapter().run(PROJ, [case], RunOptions()))


def test_a_template_run_uses_the_last_discovery_to_keep_siblings_out(fake: Callable[..., Fake]) -> None:
    fake("vitest-each-list.json")
    a = VitestAdapter()
    template, _sibling = a.discover(PROJ)
    fake("vitest-each-run.json")
    (res,) = a.run(PROJ, [template], RunOptions())
    assert res.status == "passed"  # the failing sibling is not one of its rows


def test_coverage_of_one_test(fake: Callable[..., Fake], tmp_path: Path) -> None:
    fake("vitest-list.json")
    a = VitestAdapter()
    cases = a.discover(PROJ)
    # A run where only "computes area" ran.
    data = json.loads((REPORTS / "vitest-run.json").read_bytes())
    for row in data["testResults"][0]["assertionResults"]:
        if row["title"] != "computes area":
            row["status"] = "skipped"
    (tmp_path / "alone.json").write_text(json.dumps(data))
    fake(str(tmp_path / "alone.json"), coverage="coverage-vitest.json")
    assert a.coverage(PROJ, cases[0], RunOptions()) == {"src/geometry.js": [2, 13]}
    # Another test ran too: the coverage is not this test's alone.
    fake("vitest-run.json", coverage="coverage-vitest.json")
    assert a.coverage(PROJ, cases[0], RunOptions()) is None
    # No coverage written.
    fake(str(tmp_path / "alone.json"))
    assert a.coverage(PROJ, cases[0], RunOptions()) is None


def test_mocha_coverage_drops_the_discovered_test_files(fake: Callable[..., Fake], tmp_path: Path) -> None:
    fake("mocha-dry.json")
    a = MochaAdapter()
    cases = a.discover(PROJ)
    data = json.loads((REPORTS / "mocha-run.json").read_bytes())
    data["passes"] = [t for t in data["passes"] if t["fullTitle"] == "geometry computes area"]
    data["failures"] = data["pending"] = []
    (tmp_path / "one.json").write_text(json.dumps(data))
    fake(str(tmp_path / "one.json"), coverage="coverage-c8.json")
    cov = a.coverage(PROJ, cases[0], RunOptions())
    assert cov is not None and list(cov) == ["src/geometry.js"]


def test_a_missing_runner_is_a_runtime_error(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="jest is not installed"):
        JestAdapter(top=tmp_path).discover(SubProject(tmp_path, "p", "node"))
    assert issubclass(RunnerMissing, RuntimeError)
