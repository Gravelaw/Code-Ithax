"""Vitest, Jest and Mocha as TestAdapters (TEST-01, TEST-03, TEST-05, TEST-08; ADR-32).

Each adapter runs its runner's commands (runners.py) through `run_limited`: an allowlisted
environment with the project's own node_modules/.bin first on PATH, time and memory limits, and
`opts.cancelled` to stop the whole process tree. The JSON reporters write their report when the
run ends, so a run's results are yielded together at its end. An adapter returns facts and never
touches the store; the caller checks workspace trust first (ADR-18).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Collection, Iterator
from pathlib import Path

from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.limits import Limits, RunResult, run_limited
from codeithax.tests_sub.js.common import Command, load_json
from codeithax.tests_sub.js.runners import Jest, JsRunner, Mocha, Vitest


class JsAdapter:
    runner_class: type[JsRunner]

    def __init__(self, top: Path | None = None) -> None:
        self.top = top  # the workspace root: node_modules/.bin is searched up to here, no further
        self.runner = self.runner_class(top)
        self.framework = self.runner.framework
        self._known: dict[Path, set[str]] = {}  # the IDs the last discovery found, per project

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
        tail = (res.stderr or res.stdout).decode("utf-8", "replace").strip()[-2000:]
        return RuntimeError(f"{self.framework} could not {what} ({why}): {tail}")

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        opts = opts or RunOptions(timeout_s=120)
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            res, report = self._exec(project, self.runner.discover_command(project, Path(tmp)), opts)
        try:
            cases = self.runner.parse_discovery(report, project) if report is not None else None
        except ValueError:
            cases = None
        if cases is None:
            raise self._fail("list the tests", res)
        self._known[project.root] = {c.id for c in cases}
        return cases

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """Run `tests`, or every test when the list is empty. A test that never reported yields
        `error`; a run that wrote no report at all raises RuntimeError with the runner's output."""
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            res, report = self._exec(project, self.runner.run_command(project, tests, Path(tmp)), opts)
        if report is None:
            if res.timed_out and tests:
                yield from (TestResult(t.id, "error", 0, "No result: the run was stopped or timed out.") for t in tests)
                return
            raise self._fail("run the tests", res)
        try:
            data = load_json(report)
        except ValueError:
            raise self._fail("run the tests", res) from None
        if tests:
            known = self._known.get(project.root, set()) | {t.id for t in tests}
            yield from self.runner.parse_results(report, project, tests, known)
        else:
            yield from self.runner.all_results(data, project)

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
        `test_files` are the discovered test IDs and files (default: from the last discovery)."""
        found = self._known.get(project.root, set())
        known = known or found
        test_files = test_files or {i.split("::", 1)[0] for i in found}
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            cmd = self.runner.coverage_command(project, test, Path(tmp))
            res, report = self._exec(project, cmd, opts)
            final = cmd.coverage_dir / "coverage-final.json" if cmd.coverage_dir is not None else None
            raw = final.read_bytes() if final is not None and final.is_file() else None
        if report is None or raw is None or res.timed_out:
            return None
        try:
            if not self.runner.ran_alone(report, project, test, known):
                return None
            return self.runner.parse_coverage(raw, project, test_files)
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
