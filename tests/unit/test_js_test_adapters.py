"""Vitest, Jest and Mocha TestAdapters (TEST-01, TEST-03, TEST-05, TEST-08; ADR-32).

`run_limited` is replaced by a fake that writes a real runner report (tests/fixtures/js_tests/
reports, project path /work/proj) where the command asks for it, and records the call.
"""

from __future__ import annotations

import json
import os
import threading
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

    def __init__(
        self,
        report: str | list[tuple[str | None, RunResult]] | None = None,
        coverage: str | None = None,
        result: RunResult | None = None,
        live: str | None = None,
        after_line: tuple[int, Callable[[], None]] | None = None,
    ):
        """`report` may be a list of (report, result) pairs, one per call, in order. `live` is a
        fixture of live lines, written where the command's env says before the report, with
        `after_line` = (n, f): f is called once line n (from 0) is written."""
        self.steps = report if isinstance(report, list) else None
        self.report, self.coverage = (None if isinstance(report, list) else report), coverage
        self.result = result or RunResult(0, b"", b"")
        self.live, self.after_line = live, after_line
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, cmd: list[str], cwd: Path, limits: Any = None, env: Any = None, stop: Callable[[], bool] | None = None
    ) -> RunResult:
        self.calls.append({"cmd": cmd, "cwd": cwd, "env": env, "stop": stop, "timeout": limits.timeout_s})
        if self.steps is not None:
            self.report, self.result = self.steps.pop(0)
        if self.live and env and env.get("CODEITHAX_JS_LIVE"):
            for i, line in enumerate((REPORTS / self.live).read_bytes().splitlines(keepends=True)):
                with open(env["CODEITHAX_JS_LIVE"], "ab") as fh:
                    fh.write(line)
                if self.after_line is not None and i == self.after_line[0]:
                    self.after_line[1]()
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
    assert (call["env"]["CI"], call["env"]["NO_COLOR"], call["env"]["FORCE_COLOR"]) == ("true", "1", "0")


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


def test_run_of_everything_discovers_first_and_yields_one_result_per_test(fake: Callable[..., Fake]) -> None:
    f = fake("mocha-run.json")
    got = list(MochaAdapter().run(PROJ, [], RunOptions()))
    assert len(f.calls) == 2 and "--dry-run" in f.calls[0]["cmd"] and "--grep" not in f.calls[1]["cmd"]
    assert sorted(r.status for r in got) == ["failed", "passed", "passed", "skipped"]


def test_run_of_everything_folds_templates_and_gives_hook_failures_to_their_tests(
    fake: Callable[..., Fake], tmp_path: Path
) -> None:
    ok = RunResult(0, b"", b"")
    fake([("vitest-each-list.json", ok)])
    template, sibling = VitestAdapter().discover(PROJ)
    f = fake([("vitest-each-list.json", ok), ("vitest-each-run.json", ok)])
    v = VitestAdapter()  # a fresh adapter: the full run discovers first
    assert [(r.test_id, r.status) for r in v.run(PROJ, [], RunOptions())] == [
        (template.id, "passed"),
        (sibling.id, "failed"),
    ]
    assert len(f.calls) == 2
    # Mocha (project/mh/hook.spec.js): a throwing beforeEach in "h" keeps "h t" and "h u" from
    # running; a full run still yields one result for each. Its dry run lists all three.
    dry = tmp_path / "dry.json"
    file = "/work/proj/mh/hook.spec.js"
    dry.write_text(json.dumps({"tests": [{"fullTitle": t, "file": file} for t in ("h t", "h u", "ok v")]}))
    fake([(str(dry), ok), ("mocha-hook.json", ok)])
    got = [(r.test_id.split("::")[1], r.status) for r in MochaAdapter().run(PROJ, [], RunOptions())]
    assert got == [("h t", "error"), ("h u", "error"), ("ok v", "passed")]


def test_a_file_that_fails_to_load_is_broken_and_the_rest_are_still_found(fake: Callable[..., Fake]) -> None:
    # Real Vitest 5.1 and Mocha 12 output: one bad file aborts the whole listing, no report.
    vite = (
        b"\x1b[31m\x1b[1mError\x1b[22m: Failed to parse source for import analysis\x1b[39m\n"
        b"  Plugin: vite:import-analysis\n"
        b"  File: \x1b[36m/work/proj/test/broken.test.js\x1b[39m:1:0"  # coloured, as on a terminal
    )
    f = fake([(None, RunResult(1, b"", vite)), ("vitest-list.json", RunResult(0, b"", b""))])
    cases = VitestAdapter().discover(PROJ)
    assert f.calls[1]["cmd"][-2:] == ["--exclude", "test/broken.test.js"]
    (broken,) = [c for c in cases if c.error]
    assert (broken.id, broken.file) == ("test/broken.test.js", "test/broken.test.js")
    assert broken.error is not None and "Failed to parse source" in broken.error
    assert len(cases) == 5
    mocha = (
        b"\n Exception during run: Error: load boom\n"
        b"    at Object.<anonymous> (/work/proj/mb/bad.spec.js:1:7)\n"
        b"    at Module._compile (node:internal/modules/cjs/loader:1781:14)"
    )
    ok = RunResult(0, b"", b"")
    f = fake([(None, RunResult(1, b"", mocha)), ("mocha-dry.json", ok)])
    m = MochaAdapter()
    cases = m.discover(PROJ)
    assert f.calls[1]["cmd"][-2:] == ["--ignore", "mb/bad.spec.js"]
    assert [c.id for c in cases if c.error] == ["mb/bad.spec.js"]
    # A run of chosen tests leaves the broken file out (Mocha's rc `spec` would load it).
    f = fake("mocha-run.json")
    assert [r.status for r in m.run(PROJ, [cases[0]], RunOptions())] == ["passed"]
    assert f.calls[0]["cmd"][-2:] == ["--ignore", "mb/bad.spec.js"]
    # So does a fresh adapter given the stored discovery (the service makes one per job).
    fresh = MochaAdapter()
    fresh.remember(PROJ, cases)
    f = fake("mocha-run.json")
    assert [r.status for r in fresh.run(PROJ, [cases[0]], RunOptions())] == ["passed"]
    assert f.calls[0]["cmd"][-2:] == ["--ignore", "mb/bad.spec.js"]
    # A full run discovers afresh, leaves the broken file out and reports it as an error.
    f = fake([(None, RunResult(1, b"", mocha)), ("mocha-dry.json", ok), ("mocha-run.json", ok)])
    got = {r.test_id: r.status for r in m.run(PROJ, [], RunOptions())}
    assert got["mb/bad.spec.js"] == "error" and f.calls[2]["cmd"][-2:] == ["--ignore", "mb/bad.spec.js"]
    # So does a coverage run (Mocha's rc `spec` would load it again).
    f = fake("mocha-run.json", coverage="coverage-c8.json")
    m.run_with_coverage(PROJ, cases[0], RunOptions())
    assert f.calls[0]["cmd"][-2:] == ["--ignore", "mb/bad.spec.js"]


def test_a_broken_source_module_marks_the_test_file_that_imported_it(fake: Callable[..., Fake]) -> None:
    # Real Mocha 12 output when t/a.spec.js requires src/util.js, which has a syntax error.
    out = (
        b"\n Exception during run: /work/proj/src/util.js:2\n\n\n\nSyntaxError: Unexpected end of input\n"
        b"    at wrapSafe (node:internal/modules/cjs/loader:1713:18)\n"
        b"    at require (node:internal/modules/helpers:147:16)\n"
        b"    at Object.<anonymous> (/work/proj/t/a.spec.js:1:11)\n"
    )
    ok = RunResult(0, b"", b"")
    fail = RunResult(1, b"", out)
    f = fake([(None, fail), (None, fail), ("mocha-dry.json", ok)])
    cases = MochaAdapter().discover(PROJ)
    assert f.calls[1]["cmd"][-2:] == ["--ignore", "src/util.js"]
    assert f.calls[2]["cmd"][-4:] == ["--ignore", "src/util.js", "--ignore", "t/a.spec.js"]
    # The test file is broken; the source module is no test, so it is not reported.
    assert [(c.id, (c.error or "").splitlines()[0]) for c in cases if c.error] == [
        ("t/a.spec.js", "Exception during run: /work/proj/src/util.js:2")
    ]


def test_a_listing_that_fails_without_naming_a_file_raises(fake: Callable[..., Fake]) -> None:
    # The same file again (the exclusion did not help) also ends the retries.
    out = b"  File: /work/proj/test/broken.test.js:1:0"
    fake([(None, RunResult(1, b"", out)), (None, RunResult(1, b"", out))])
    with pytest.raises(RuntimeError, match="could not list the tests"):
        VitestAdapter().discover(PROJ)
    fake(None, result=RunResult(1, b"", b"Error: config is broken"))
    with pytest.raises(RuntimeError, match="config is broken"):
        VitestAdapter().discover(PROJ)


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
    assert a.run_with_coverage(PROJ, cases[0], RunOptions()) == {"src/geometry.js": [2, 13]}
    assert a.executable_lines(PROJ) == {"src/geometry.js": [2, 6, 10, 13]}  # statements, run or not (ADR-39)
    # The TestAdapter name (ADR-32 amendment 2) gives the same; JS runs cannot batch tests.
    fake(str(tmp_path / "alone.json"), coverage="coverage-vitest.json")
    assert a.batch_coverage(PROJ, cases, RunOptions()) is None
    # Another test ran too: the coverage is not this test's alone, nor are its statement lines kept.
    b = VitestAdapter()
    b.discover(PROJ)
    fake("vitest-run.json", coverage="coverage-vitest.json")
    assert b.run_with_coverage(PROJ, cases[0], RunOptions()) is None and b.executable_lines(PROJ) == {}
    # No coverage written.
    fake(str(tmp_path / "alone.json"))
    assert a.run_with_coverage(PROJ, cases[0], RunOptions()) is None


def test_mocha_coverage_drops_the_discovered_test_files(fake: Callable[..., Fake], tmp_path: Path) -> None:
    fake("mocha-dry.json")
    a = MochaAdapter()
    cases = a.discover(PROJ)
    data = json.loads((REPORTS / "mocha-run.json").read_bytes())
    data["passes"] = [t for t in data["passes"] if t["fullTitle"] == "geometry computes area"]
    data["failures"] = data["pending"] = []
    (tmp_path / "one.json").write_text(json.dumps(data))
    fake(str(tmp_path / "one.json"), coverage="coverage-c8.json")
    cov = a.run_with_coverage(PROJ, cases[0], RunOptions())
    assert cov is not None and list(cov) == ["src/geometry.js"]


def test_coverage_on_a_fresh_adapter_discovers_and_never_covers_the_tests_own_file(
    fake: Callable[..., Fake], tmp_path: Path
) -> None:
    data = json.loads((REPORTS / "mocha-run.json").read_bytes())
    data["passes"] = [t for t in data["passes"] if t["fullTitle"] == "geometry computes area"]
    data["failures"] = data["pending"] = []
    (tmp_path / "one.json").write_text(json.dumps(data))
    case = Case(
        id=f"{'mtest/geometry.spec.js'}::geometry computes area", framework="mocha", file="mtest/geometry.spec.js"
    )
    f = fake(
        [("mocha-dry.json", RunResult(0, b"", b"")), (str(tmp_path / "one.json"), RunResult(0, b"", b""))],
        coverage="coverage-c8.json",
    )
    cov = MochaAdapter().run_with_coverage(PROJ, case, RunOptions())
    assert "--dry-run" in f.calls[0]["cmd"]  # it discovered first
    assert cov is not None and list(cov) == ["src/geometry.js"]
    # Given the IDs and files, it does not discover; the test's own file is still dropped.
    f = fake(str(tmp_path / "one.json"), coverage="coverage-c8.json")
    cov = MochaAdapter().run_with_coverage(PROJ, case, RunOptions(), known={case.id}, test_files={"other.spec.js"})
    assert len(f.calls) == 1 and cov is not None and list(cov) == ["src/geometry.js"]


def test_a_missing_runner_is_a_runtime_error(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="jest is not installed"):
        JestAdapter(top=tmp_path).discover(SubProject(tmp_path, "p", "node"))
    assert issubclass(RunnerMissing, RuntimeError)


def test_a_run_yields_each_result_as_its_live_line_arrives(fake: Callable[..., Fake]) -> None:
    # Real Jest 30 live lines (live/jest.cjs over test/geometry.test.js): one per test, then the
    # file's end. The fake run waits after that last line until a result has reached the caller,
    # so the results arrive while the run goes on.
    fake("jest-discover.json")
    a = JestAdapter()
    cases = a.discover(PROJ)
    first_seen = threading.Event()

    def wait() -> None:
        assert first_seen.wait(5), "the first result did not arrive while the run went on"

    f = fake("jest-run.json", live="live-jest.jsonl", after_line=(5, wait))
    got = []
    for r in a.run(PROJ, cases, RunOptions()):
        got.append((r.test_id.split("::")[1], r.status))
        first_seen.set()
    assert f.calls[0]["env"]["CODEITHAX_JS_LIVE"].endswith("live.jsonl")
    assert any(a.endswith("jest.cjs") for a in f.calls[0]["cmd"])
    # The live lines first, in order; then, from the report, the skipped test: Jest gives no
    # live line for it.
    assert got == [
        ("geometry > computes area", "passed"),
        ("geometry > perimeter > of a square", "passed"),
        ("geometry > perimeter > fails", "failed"),
        ("area(1, 1) = 1", "passed"),
        ("area(2, 3) = 6", "passed"),
        ("geometry > perimeter > skipped one", "skipped"),
    ]
    assert len(got) == len(cases)


def test_a_failing_mocha_teardown_replaces_the_live_result_it_followed(fake: Callable[..., Fake]) -> None:
    # Real Mocha 12 (project/mh/teardown.spec.js) through live/mocha.cjs: "h t" passes, then its
    # afterEach throws; "k w" passes, then the suite's `after` throws. Each yields once, as error.
    f = "mh/teardown.spec.js"
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in ("h t", "h u", "k v", "k w")]
    fake("mocha-teardown.json", live="live-mocha-teardown.jsonl")
    got = [(r.test_id.split("::")[1], r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())]
    assert got == [
        ("h t", "error", 'h "after each" hook for "t": teardown broke'),
        ("k v", "passed", None),
        ("k w", "error", 'k "after all" hook for "w": after all broke'),
        ("h u", "error", 'h "after each" hook for "t": teardown broke'),
    ]


def test_a_run_that_streamed_results_and_then_crashed_keeps_them(fake: Callable[..., Fake]) -> None:
    fake("jest-discover.json")
    a = JestAdapter()
    cases = a.discover(PROJ)
    fake(None, result=RunResult(1, b"", b"Segmentation fault"), live="live-jest.jsonl")
    got = {r.test_id.split("::")[1]: (r.status, r.message or "") for r in a.run(PROJ, cases, RunOptions())}
    assert got["geometry > perimeter > fails"] == ("failed", got["geometry > perimeter > fails"][1])
    assert got["geometry > computes area"][0] == "passed"
    assert got["geometry > perimeter > skipped one"][0] == "error"
    assert "Segmentation fault" in got["geometry > perimeter > skipped one"][1]
    assert len(got) == len(cases)


def test_test_each_rows_wait_for_the_report_to_fold_into_their_template(fake: Callable[..., Fake]) -> None:
    # Real Vitest 5.1 live lines (live/vitest.mjs): the rows "area(1, 1) = 1" and "area(2, 3) = 6"
    # match no discovered ID, so the template's one result comes from the report at the end.
    fake("vitest-list.json")
    a = VitestAdapter()
    cases = a.discover(PROJ)
    f = fake("vitest-run.json", live="live-vitest.jsonl")
    got = [(r.test_id.split("::")[1], r.status) for r in a.run(PROJ, cases, RunOptions())]
    assert any(x.endswith("vitest.mjs") for x in f.calls[0]["cmd"])
    assert got[-1] == ("area(%i, %i) = %i", "passed")
    assert len(got) == len(cases) == len(set(got))


def test_mocha_teardowns_after_a_nested_suite_or_a_failing_test_give_one_result_each(
    fake: Callable[..., Fake],
) -> None:
    # Real Mocha 12 (project/mh/nested.spec.js): B's `after` names its last direct test "B y",
    # but runs, and fails, after the nested "B C z", which gets it; "A x" fails, then its
    # afterEach fails too.
    f = "mh/nested.spec.js"
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in ("B y", "B C z", "A x")]
    fake("mocha-nested.json", live="live-mocha-nested.jsonl")
    got = {r.test_id.split("::")[1]: (r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())}
    a_x = ("error", 'own failure\nA "after each" hook for "x": teardown broke')
    b_hook = 'B "after all" hook for "y": after all broke'
    assert got == {"B y": ("passed", None), "B C z": ("error", b_hook), "A x": a_x}
    fake("mocha-nested.json")  # the report alone
    got = {r.test_id.split("::")[1]: (r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())}
    assert got == {"B y": ("passed", None), "B C z": ("error", b_hook), "A x": a_x}


@pytest.mark.parametrize("live", [True, False])
def test_a_mocha_after_all_skips_pending_tests_and_sibling_suites(fake: Callable[..., Fake], live: bool) -> None:
    # Real Mocha 12 (project/mh/edges.spec.js): P's `after` fails after "P a" and names the
    # skipped "P b"; S's `after` fails, and a later sibling suite "S b" shares its prefix; R's
    # afterEach fails after "R b", which ran and skipped itself (`this.skip()`), and a later
    # sibling suite "R x" has a "b" too; Q's beforeEach skips "Q b" (no duration), yet Q's
    # afterEach still runs for it, and fails; N is Q with a named afterEach (`hook: cleanup`);
    # in A (`before` skips), B (`it.skip`) and C (`beforeEach` skips) no test ran, yet the
    # failing `after` hook still runs and names the suite's last test.
    f = "mh/edges.spec.js"
    cases = [
        Case(id=f"{f}::{t}", framework="mocha", file=f, name=t)
        for t in ("P a", "P b", "S x", "S b q", "R a", "R b", "R x b", "Q a", "Q b", "N a", "N b", "A x", "B y", "C z")
    ]
    fake("mocha-edges.json", live="live-mocha-edges.jsonl" if live else None)
    got = {r.test_id.split("::")[1]: (r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())}
    want = {
        "P a": ("error", 'P "after all" hook for "b": p broke'),
        "P b": ("skipped", None),
        "S x": ("error", 'S "after all" hook for "x": s broke'),
        "S b q": ("passed", None),
        "R a": ("passed", None),
        "R b": ("error", 'R "after each" hook for "b": r broke'),
        "R x b": ("passed", None),
        "Q a": ("passed", None),
        "Q b": ("error", 'Q "after each" hook for "b": q broke'),
        "N a": ("passed", None),
        "N b": ("error", 'N "after each" hook: cleanup for "b": n broke'),
        "A x": ("error", 'A "after all" hook for "x": a broke'),
        "B y": ("error", 'B "after all" hook for "y": b broke'),
        "C z": ("error", 'C "after all" hook for "z": c broke'),
    }
    if not live:
        # From the report alone a title prefix cannot tell the later sibling suites "S b" and
        # "R x" from nested ones, so the later test takes the hook: a known limit of that path.
        want.update({"S x": ("passed", None), "S b q": want["S x"], "R b": ("skipped", None), "R x b": want["R b"]})
    assert got == want


class Stoppable:
    """A run_limited that writes one test's live line and its file's end, then waits for `stop()`
    like the real one."""

    def __init__(self) -> None:
        self.stopped = threading.Event()

    def __call__(
        self, cmd: list[str], cwd: Path, limits: Any = None, env: Any = None, stop: Callable[[], bool] | None = None
    ) -> RunResult:
        lines = (REPORTS / "live-jest.jsonl").read_bytes().splitlines(keepends=True)
        Path(env["CODEITHAX_JS_LIVE"]).write_bytes(lines[0] + lines[-1])  # one test, then its file ends
        for _ in range(500):
            if stop is not None and stop():
                self.stopped.set()
                return RunResult(None, b"", b"", timed_out=True)
            threading.Event().wait(0.01)
        return RunResult(0, b"", b"")


def test_closing_a_run_part_way_stops_the_runner(fake: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    fake("jest-discover.json")
    a = JestAdapter()
    cases = a.discover(PROJ)
    s = Stoppable()
    monkeypatch.setattr(adapters, "run_limited", s)
    g = a.run(PROJ, cases, RunOptions())
    assert next(g).status == "passed"
    g.close()  # the caller stopped iterating
    assert s.stopped.is_set()


def test_cancelling_a_run_stops_the_runner_and_the_rest_are_errors(
    fake: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake("jest-discover.json")
    a = JestAdapter()
    cases = a.discover(PROJ)
    s = Stoppable()
    monkeypatch.setattr(adapters, "run_limited", s)
    cancel = threading.Event()
    got = []
    for r in a.run(PROJ, cases, RunOptions(cancelled=cancel.is_set)):
        got.append(r)
        cancel.set()
    assert s.stopped.is_set()
    assert got[0].status == "passed" and len(got) == len(cases)
    assert {r.status for r in got[1:]} == {"error"}
    assert all(r.message == "No result: the run was stopped or timed out." for r in got[1:])


def test_live_lines_with_one_id_fold_into_the_worst_before_the_file_is_given(
    fake: Callable[..., Fake], tmp_path: Path
) -> None:
    # A test.each without placeholders (or two tests with one name) gives one ID two lines, the
    # second failing: the file is held until it ends, so the result is the failure, given once.
    row = {"name": "/work/proj/" + F, "assertionResults": [{"ancestorTitles": [], "title": "same name"}]}
    ok = json.loads(json.dumps(row))
    ok["assertionResults"][0].update(status="passed", duration=1, failureMessages=[])
    bad = json.loads(json.dumps(row))
    bad["assertionResults"][0].update(status="failed", duration=2, failureMessages=["Error: no\n    at x.js:1"])
    end = {"fileEnd": "/work/proj/" + F}
    (tmp_path / "live.jsonl").write_text("".join(json.dumps(x) + "\n" for x in (ok, bad, end)))
    case = Case(id=f"{F}::same name", framework="vitest", file=F, name="same name")
    fake(None, live=str(tmp_path / "live.jsonl"))
    (res,) = VitestAdapter().run(PROJ, [case], RunOptions())
    assert (res.status, res.duration_ms, res.message) == ("failed", 3, "Error: no")


@pytest.mark.parametrize("live", [True, False])
def test_a_mocha_after_hook_finds_the_test_that_ran_before_it(fake: Callable[..., Fake], live: bool) -> None:
    # Real Mocha 12 (project/mh/outer.spec.js). O's afterEach fails after the nested "O C z" and
    # names it only "z"; k's `after` names "w", its last test, even when a name filter ran only
    # "k v". Live and from the report alone, the teardown goes to the test that ran.
    f = "mh/outer.spec.js"
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in ("O y", "O C z", "k v", "k w")]
    fake("mocha-outer-all.json", live="live-mocha-outer-all.jsonl" if live else None)
    got = {r.test_id.split("::")[1]: (r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())}
    assert got == {
        "O y": ("passed", None),
        "O C z": ("error", 'O "after each" hook for "z": each broke'),
        "k v": ("passed", None),
        "k w": ("error", 'k "after all" hook for "w": all broke'),
    }
    fake("mocha-outer-kv.json", live="live-mocha-outer-kv.jsonl" if live else None)
    (res,) = MochaAdapter().run(PROJ, [cases[2]], RunOptions())
    assert (res.test_id, res.status, res.message) == (cases[2].id, "error", 'k "after all" hook for "w": all broke')


def test_a_broken_file_that_cannot_be_ignored_alone_fails_the_listing_with_its_error(
    fake: Callable[..., Fake], tmp_path: Path
) -> None:
    # "!b.spec.js" can only be ignored as "?b.spec.js", which would also hide the healthy
    # "ab.spec.js": the listing then fails with the broken file's error, never quietly
    # without the neighbour's tests.
    for name in ("!b.spec.js", "ab.spec.js"):
        (tmp_path / name).write_text("")
    project = SubProject(tmp_path, "proj", "node")
    err = f"Exception during run: {tmp_path / '!b.spec.js'}:1\nSyntaxError: Unexpected token".encode()
    broken = RunResult(1, b"", err)
    f = fake([(None, broken), (None, broken)])
    with pytest.raises(RuntimeError, match=r"!b\.spec\.js"):
        MochaAdapter().discover(project)
    assert len(f.calls) == 2 and "--ignore" not in f.calls[1]["cmd"]


@pytest.mark.parametrize("live", [True, False])
def test_a_mocha_teardown_for_a_test_whose_title_has_a_newline(fake: Callable[..., Fake], live: bool) -> None:
    # Real Mocha 12 (project/mh/lines.spec.js): Mocha keeps the newline in "a\nb", and in the
    # title of the `afterEach` that fails after it; the failure then skips "S c".
    f = "mh/lines.spec.js"
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in ("S a\nb", "S c")]
    fake("mocha-lines.json", live="live-mocha-lines.jsonl" if live else None)
    got = {r.test_id.split("::")[1]: (r.status, r.message) for r in MochaAdapter().run(PROJ, cases, RunOptions())}
    hook = 'S "after each" hook for "a\nb": s broke'
    assert got == {"S a\nb": ("error", hook), "S c": ("error", hook)}
