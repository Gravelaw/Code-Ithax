"""Vitest, Jest and Mocha as TestAdapters (TEST-01, TEST-03, TEST-05, TEST-08; ADR-32).

Each adapter runs its runner's commands (runners.py) through `run_limited`: an allowlisted
environment with the project's own node_modules/.bin first on PATH, time and memory limits, and
`opts.cancelled` to stop the whole process tree. A run streams its results (TEST-05): a small
reporter per runner (live/) appends a line per finished test to a file the adapter reads as the
run goes, and the runner's JSON report, written when the run ends, gives the results the lines
could not (test.each rows, tests a hook stopped, files that failed to load). An adapter returns
facts and never touches the store; the caller checks workspace trust first (ADR-18).
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time
from collections.abc import Collection, Iterator
from pathlib import Path

from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.limits import Limits, RunResult, run_limited
from codeithax.tests_sub.js.common import Command, RunnerMissing, failing_files
from codeithax.tests_sub.js.runners import Jest, JsRunner, Mocha, Vitest


class JsAdapter:
    runner_class: type[JsRunner]

    def __init__(self, top: Path | None = None) -> None:
        self.top = top  # the workspace root: node_modules/.bin is searched up to here, no further
        self.runner = self.runner_class(top)
        self.framework = self.runner.framework
        self._known: dict[Path, list[TestCase]] = {}  # the last discovery, per project
        self._statements: dict[str, set[int]] = {}  # statement lines seen by this adapter's coverage runs

    def detect(self, project: SubProject) -> bool:
        return self.runner.detect(project)

    def installed(self, project: SubProject) -> bool:
        """Whether the project has its own copy of the runner; Code-Ithax never installs one."""
        try:
            return bool(self.runner.bin(project))
        except RunnerMissing:
            return False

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
        such file, so the file their output names is left out and the listing run again. When
        the named file is a source module a test file imports, leaving it out changes nothing
        and the output names it again: then the next project file down the stack, the test file
        that loaded it, is left out instead, and the source module is not reported."""
        opts = opts or RunOptions(timeout_s=120)
        excluded: dict[str, str] = {}  # file -> the output that named it
        useless: set[str] = set()  # left out, yet named again: not a test file
        while True:
            with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
                cmd = self._without(self.runner.discover_command(project, Path(tmp)), excluded)
                res, report = self._exec(project, cmd, opts)
            try:
                cases = self.runner.parse_discovery(report, project) if report is not None else None
            except ValueError:
                cases = None
            if cases is not None:
                break
            output = _output(res)
            named = [] if res.timed_out else failing_files(output, project.root)
            if named and named[0] in excluded:
                useless.add(named[0])
            bad = next((f for f in named if f not in excluded), None)
            if bad is None or len(excluded) >= self.MAX_BROKEN:
                raise self._fail("list the tests", res)
            excluded[bad] = output[:2000]
        broken = {f: why for f, why in excluded.items() if f not in useless}
        cases += [TestCase(id=f, framework=self.framework, file=f, name=f, error=why) for f, why in broken.items()]
        self._known[project.root] = cases
        return cases

    def _without(self, cmd: Command, files: Collection[str]) -> Command:
        """`cmd` with `files` left out (a no-op for Jest)."""
        argv = [*cmd.argv, *self.runner.exclude_args(files, cmd.cwd)]
        return Command(argv, cmd.cwd, cmd.report, cmd.coverage_dir, cmd.env)

    def remember(self, project: SubProject, cases: list[TestCase]) -> None:
        """Take `cases` as the project's last discovery (the tests the service stored), so a run of
        chosen tests by a fresh adapter still leaves broken files out and knows every test id."""
        self._known[project.root] = list(cases)

    def _discovered(self, project: SubProject, opts: RunOptions) -> list[TestCase]:
        if project.root not in self._known:
            self.discover(project, opts)
        return self._known[project.root]

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """Run `tests`, or every test when the list is empty (discovered afresh first, so tests
        added or fixed since the last discovery count). Each asked test yields one result: a test.each
        template folds its rows, a test that never reported yields `error`, and so does a broken
        test, which is left out of the run. A run that wrote no report raises RuntimeError when
        it gave no live result; after some, it keeps them and yields `error` for the rest."""
        cases = tests or self.discover(project, opts)  # afresh: tests added or fixed since count
        known = {c.id for c in self._known.get(project.root, [])} | {t.id for t in cases}
        broken = [c for c in cases if c.error]
        runnable = [c for c in cases if not c.error]
        yield from (TestResult(c.id, "error", 0, c.error) for c in broken)
        if not runnable:
            return
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
            cmd = self.runner.run_command(project, runnable if tests else [], Path(tmp))
            # Broken files stay out of every run: Mocha's rc `spec` would load them again.
            cmd = self._without(cmd, {c.file for c in [*broken, *self._known.get(project.root, [])] if c.error})
            given: set[str] = set()
            ended: list[tuple[RunResult, bytes | None]] = []
            for item in self._live(project, cmd, opts, {c.id for c in runnable}, Path(tmp) / "live.jsonl"):
                if isinstance(item, TestResult):
                    given.add(item.test_id)
                    yield item
                else:
                    ended.append(item)
        res, report = ended[0]
        try:
            results = self.runner.parse_results(report, project, runnable, known) if report is not None else None
        except ValueError:
            results = None
        if results is None:
            if not res.timed_out and not given:
                raise self._fail("run the tests", res)
            why = "the run was stopped or timed out" if res.timed_out else str(self._fail("write its report", res))
            results = [TestResult(c.id, "error", 0, f"No result: {why}.") for c in runnable]
        yield from (r for r in results if r.test_id not in given)

    def _live(
        self, project: SubProject, cmd: Command, opts: RunOptions, wanted: set[str], live: Path
    ) -> Iterator[TestResult | tuple[RunResult, bytes | None]]:
        """Run `cmd` on a thread and yield the results of `wanted` as the run goes, then the run's
        end (its result and report). A file's results are given when it ends (`file_end`), as a
        later line may still fold into one. Mocha gives no such line, but once the root-level
        tests of every file have run it runs each file's suites in turn, so a line from another
        file ends the file's results so far; a failed Mocha `after` hook comes right after its
        suite's tests and folds into one of them. A caller that stops iterating stops the run."""
        live.touch()
        cmd = Command(cmd.argv, cmd.cwd, cmd.report, cmd.coverage_dir, {**cmd.env, "CODEITHAX_JS_LIVE": str(live)})
        closed = threading.Event()
        user_stop = opts.cancelled
        run_opts = RunOptions(
            opts.timeout_s, opts.with_coverage, lambda: closed.is_set() or bool(user_stop and user_stop())
        )
        ended: list[tuple[RunResult, bytes | None]] = []
        failed: list[BaseException] = []

        def work() -> None:
            try:
                ended.append(self._exec(project, cmd, run_opts))
            except Exception as e:  # node is missing, say: raised below, after the lines so far
                failed.append(e)

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        held: dict[str, dict[str, TestResult]] = {}  # per file, until it ends: results may still fold
        given: set[str] = set()
        ran: list[str] = []  # IDs of the tests that ran so far, in order (Mocha hooks need them)
        listed: list[str] = []  # every ID reported so far, skipped tests and hooks too
        buf = b""

        def flush(files: Collection[str]) -> Iterator[TestResult]:
            for f in [f for f in held if f in files]:
                given.update(held[f])
                yield from held.pop(f).values()

        try:
            with live.open("rb") as fh:
                while True:
                    finished = not worker.is_alive()
                    *lines, buf = (buf + fh.read()).split(b"\n")  # the last piece may be half written
                    for line in lines:
                        try:
                            done = self.runner.file_end(line, project)
                            rows = [] if done is not None else self.runner.live_results(line, project, ran, listed)
                            started = [] if done is not None else self.runner.ran(line, project)
                        except (ValueError, KeyError, TypeError):
                            continue
                        if done is not None:
                            yield from flush([done])
                        ran.extend(started)
                        listed.extend(r.test_id for r in rows)
                        for r in rows:
                            if r.test_id not in wanted or r.test_id in given:
                                continue  # a hook, a test.each row, another test; or too late
                            file = r.test_id.partition("::")[0]
                            if self.runner.files_in_order:  # a line from the next file: the last one ended
                                yield from flush([f for f in held if f != file])
                            bucket = held.setdefault(file, {})
                            old = bucket.get(r.test_id)
                            bucket[r.test_id] = r if old is None else self.runner.merge_live(old, r)
                    if finished:
                        break
                    time.sleep(0.05)
            yield from flush(list(held))
        finally:
            closed.set()  # a no-op once the run has ended
            worker.join()
        if failed:
            raise failed[0]
        yield ended[0]

    def run_with_coverage(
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
            cmd = self._without(self.runner.coverage_command(project, test, Path(tmp)), broken)
            res, report = self._exec(project, cmd, opts)
            final = cmd.coverage_dir / "coverage-final.json" if cmd.coverage_dir is not None else None
            raw = final.read_bytes() if final is not None and final.is_file() else None
        if report is None or raw is None or res.timed_out:
            return None
        try:
            if not self.runner.ran_alone(report, project, test, known):
                return None
            covered = self.runner.parse_coverage(raw, project, {*test_files, test.file})
            for path, lines in self.runner.parse_statements(raw, project, {*test_files, test.file}).items():
                self._statements.setdefault(path, set()).update(lines)
            return covered
        except ValueError:
            return None

    def executable_lines(self, project: SubProject) -> CoverageData:
        """The statement lines of each file this adapter's coverage runs measured, run or not (TEST-07,
        ADR-39); each test runs alone, so module-level code is in every test's coverage."""
        return {path: sorted(lines) for path, lines in sorted(self._statements.items())}

    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None:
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
