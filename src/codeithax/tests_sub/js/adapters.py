"""Vitest, Jest and Mocha as TestAdapters (TEST-01, TEST-03, TEST-05, TEST-08; ADR-32).

Each adapter runs its runner's commands (runners.py) through `run_limited`: an allowlisted
environment with the project's own node_modules/.bin first on PATH, time and memory limits, and
`opts.cancelled` to stop the whole process tree. The JSON reporters write their report when the
run ends, so a run's results are yielded together at its end. An adapter returns facts and never
touches the store; the caller checks workspace trust first (ADR-18).
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Collection, Iterator
from pathlib import Path

from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.limits import Limits, RunResult, run_limited
from codeithax.tests_sub.js.common import Command, failing_file
from codeithax.tests_sub.js.runners import Jest, JsRunner, Mocha, Vitest


class JsAdapter:
    runner_class: type[JsRunner]

    def __init__(self, top: Path | None = None) -> None:
        self.top = top  # the workspace root: node_modules/.bin is searched up to here, no further
        self.runner = self.runner_class(top)
        self.framework = self.runner.framework
        self._known: dict[Path, list[TestCase]] = {}  # the last discovery, per project

    def detect(self, project: SubProject) -> bool:
        return self.runner.detect(project)

    def _env(self, project: SubProject, cmd: Command) -> dict[str, str]:
        """PATH starts with the project's node_modules/.bin folders, nearest first, so a runner
        that starts tools by name finds the project's copies (TEST-08)."""
        bins = [project.root, *(p for p in project.root.parents if self.top is not None and p.is_relative_to(self.top))]
        found = [str(d / "node_modules" / ".bin") for d in bins if (d / "node_modules" / ".bin").is_dir()]
        path = os.pathsep.join([*found, *([os.environ["PATH"]] if os.environ.get("PATH") else [])])
        return {**cmd.env, "PATH": path}

    def _exec(self, project: SubProject, cmd: Command, opts: RunOptions) -> tuple[RunResult, bytes | None]:
        res = run_limited(
            cmd.argv, cmd.cwd, Limits(timeout_s=opts.timeout_s), self._env(project, cmd), stop=opts.cancelled
        )
        report = cmd.report.read_bytes() if cmd.report is not None and cmd.report.is_file() else None
        return res, report

    def _fail(self, what: str, res: RunResult) -> RuntimeError:
        why = "it timed out or was stopped" if res.timed_out else f"exit {res.returncode}"
        return RuntimeError(f"{self.framework} could not {what} ({why}): {_output(res)[-2000:]}")

    MAX_BROKEN = 50  # listings retried after leaving out a file that failed to load

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        """Every test of the project. A test file that fails to load is a broken test (`error`
        set, ADR-32) and the rest are still found: Vitest and Mocha abort a whole listing on one
        such file, so the file their output names is left out and the listing run again."""
        opts = opts or RunOptions(timeout_s=120)
        broken: dict[str, str] = {}
        while True:
            with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
                cmd = self.runner.discover_command(project, Path(tmp))
                cmd = Command(
                    [*cmd.argv, *self.runner.exclude_args(broken)], cmd.cwd, cmd.report, cmd.coverage_dir, cmd.env
                )
                res, report = self._exec(project, cmd, opts)
            try:
                cases = self.runner.parse_discovery(report, project) if report is not None else None
            except ValueError:
                cases = None
            if cases is not None:
                break
            output = _output(res)
            bad = None if res.timed_out else failing_file(output, project.root)
            if bad is None or bad in broken or len(broken) >= self.MAX_BROKEN:
                raise self._fail("list the tests", res)
            broken[bad] = output[:2000]
        cases += [TestCase(id=f, framework=self.framework, file=f, name=f, error=why) for f, why in broken.items()]
        self._known[project.root] = cases
        return cases

    def _discovered(self, project: SubProject, opts: RunOptions) -> list[TestCase]:
        if project.root not in self._known:
            self.discover(project, opts)
        return self._known[project.root]

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """Run `tests`, or every test when the list is empty (the tests of the last discovery,
        discovering first if there was none). Each asked test yields one result: a test.each
        template folds its rows, a test that never reported yields `error`, and so does a broken
        test, which is left out of the run. A run that wrote no report raises RuntimeError."""
        cases = tests or self._discovered(project, opts)
        known = {c.id for c in self._known.get(project.root, [])} | {t.id for t in cases}
        broken = [c for c in cases if c.error]
        runnable = [c for c in cases if not c.error]
        yield from (TestResult(c.id, "error", 0, c.error) for c in broken)
        if not runnable:
            return
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            cmd = self.runner.run_command(project, runnable if tests else [], Path(tmp))
            if not tests:
                skip = {c.file for c in broken}
                cmd = Command(
                    [*cmd.argv, *self.runner.exclude_args(skip)], cmd.cwd, cmd.report, cmd.coverage_dir, cmd.env
                )
            res, report = self._exec(project, cmd, opts)
        try:
            results = self.runner.parse_results(report, project, runnable, known) if report is not None else None
        except ValueError:
            results = None
        if results is None:
            if res.timed_out:
                yield from (
                    TestResult(c.id, "error", 0, "No result: the run was stopped or timed out.") for c in runnable
                )
                return
            raise self._fail("run the tests", res)
        yield from results

    def coverage(
        self,
        project: SubProject,
        test: TestCase,
        opts: RunOptions,
        known: Collection[str] = (),
        test_files: Collection[str] = (),
    ) -> CoverageData | None:
        """Lines `test` covers, from one run of it alone (TEST-03); None when the run wrote no
        coverage or also ran another test, so the coverage would not be this test's. `known` and
        `test_files` are the discovered test IDs and files; without them the project is
        discovered (once per adapter). The test's own file is never in its coverage, and files that
        failed to load are left out of the run, as Mocha's rc `spec` would load them."""
        found = self._known.get(project.root)
        if found is None and (not known or not test_files):
            found = self._discovered(project, opts)
        known = known or {c.id for c in found or []}
        test_files = test_files or {c.file for c in found or []}
        broken = {c.file for c in found or [] if c.error}
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            cmd = self.runner.coverage_command(project, test, Path(tmp))
            cmd = Command(
                [*cmd.argv, *self.runner.exclude_args(broken)], cmd.cwd, cmd.report, cmd.coverage_dir, cmd.env
            )
            res, report = self._exec(project, cmd, opts)
            final = cmd.coverage_dir / "coverage-final.json" if cmd.coverage_dir is not None else None
            raw = final.read_bytes() if final is not None and final.is_file() else None
        if report is None or raw is None or res.timed_out:
            return None
        try:
            if not self.runner.ran_alone(report, project, test, known):
                return None
            return self.runner.parse_coverage(raw, project, {*test_files, test.file})
        except ValueError:
            return None

    def run_with_coverage(self, test: TestCase) -> CoverageData:
        raise NotImplementedError("use coverage(project, test, opts): the coverage linker passes the project")

    def batch_coverage(self, tests: list[TestCase]) -> dict[str, CoverageData] | None:
        return None  # one process per test (architecture, per-framework commands)


class VitestAdapter(JsAdapter):
    runner_class = Vitest


class JestAdapter(JsAdapter):
    runner_class = Jest


class MochaAdapter(JsAdapter):
    runner_class = Mocha


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _output(res: RunResult) -> str:
    """The runner's output, colour codes removed (a runner may colour it whatever the env says)."""
    return _ANSI.sub("", (res.stderr + b"\n" + res.stdout).decode("utf-8", "replace")).strip()
