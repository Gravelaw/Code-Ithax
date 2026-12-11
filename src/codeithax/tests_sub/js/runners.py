"""Vitest, Jest and Mocha: the commands to discover, run and cover tests, and parsers for what they
write (TEST-01, TEST-03, TEST-05, TEST-08). Each runner writes its report to a file in a scratch
folder the caller owns, never to stdout, so project output cannot corrupt it.

Per-test coverage is one run per test (architecture, per-framework commands): Vitest and Jest with
their V8 provider, Mocha under c8. All three write Istanbul's coverage-final.json.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any, ClassVar

from codeithax.lang.base import CoverageData, SubProject, TestCase, TestResult
from codeithax.tests_sub.js.common import (
    TITLE_SEP,
    Command,
    RunnerMissing,
    assertion_results,
    bin_argv,
    istanbul_lines,
    load_json,
    make_case,
    matches,
    name_pattern,
    rel_path,
    select,
    split_failure,
    uses,
)

REPORT = "report.json"
# A Mocha hook's full title: `<suite titles> "before each" hook for "<test>"` (or after/all, or
# `hook in "<suite>"`). A root hook has no suite part.
_HOOK = re.compile(r'^(?:(.*?) )?"(before|after) (?:each|all)" hook(?: for "(.*)")?')
# Mocha reads --ignore as a glob. A character class makes these literal on every platform;
# braces and "!" cannot be put in a class, so they become "?" (one character, any).
_GLOB_CLASS = frozenset("[]()*?")
_GLOB_ANY = frozenset("{}!")


def glob_literal(path: str) -> str:
    """`path` as a glob that matches it: `t/[id].spec.js` -> `t/[[]id[]].spec.js`."""
    return "".join(f"[{c}]" if c in _GLOB_CLASS else "?" if c in _GLOB_ANY else c for c in path)


COVERAGE = "coverage"
LIVE = Path(__file__).parent / "live"  # the live reporters, one per runner (TEST-05)


class JsRunner:
    framework: ClassVar[str]
    package: ClassVar[str]
    configs: ClassVar[tuple[str, ...]]
    # True when a later live line can give a test again, as its failed teardown: the adapter
    # then holds a file's results until a line from another file (or the end) arrives.
    late_teardowns: ClassVar[bool] = False

    def __init__(self, top: Path | None = None) -> None:
        self.top = top  # workspace root: where to stop looking for node_modules/.bin

    def detect(self, project: SubProject) -> bool:
        return project.kind == "node" and uses(project.root, self.package, self.configs)

    def bin(self, project: SubProject) -> list[str]:
        return bin_argv(project.root, self.package, self.top)

    def parse_coverage(self, raw: bytes | str, project: SubProject, test_files: Iterable[str] = ()) -> CoverageData:
        """Covered lines per file, without `test_files` (the discovered test files): c8 covers
        the spec file that ran, and its registration lines are no code under test."""
        data = load_json(raw)
        cov = istanbul_lines(data, project.root) if isinstance(data, dict) else {}
        for f in test_files:
            cov.pop(f, None)
        return cov

    def all_results(self, data: Any, project: SubProject) -> list[TestResult]:
        """Every test the report names, before `select` keeps the ones asked for."""
        raise NotImplementedError

    def live_results(self, line: bytes | str, project: SubProject) -> list[TestResult]:
        """The results in one line of the live reporter: a file entry of the JSON report with the
        one test that just finished. A result for a test given before replaces it."""
        return self.all_results({"testResults": [load_json(line)]}, project)

    def discover_command(self, project: SubProject, scratch: Path) -> Command:
        raise NotImplementedError

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        raise NotImplementedError

    def run_command(self, project: SubProject, tests: list[TestCase], scratch: Path) -> Command:
        """The command for `tests`, or for every test of the project when the list is empty."""
        raise NotImplementedError

    def coverage_command(self, project: SubProject, test: TestCase, scratch: Path) -> Command:
        raise NotImplementedError

    def exclude_args(self, files: Collection[str]) -> list[str]:
        """Arguments that leave `files` (broken test files) out of a listing or a full run. Jest
        needs none: it reports a file that fails to load and carries on."""
        return []

    def parse_results(
        self, raw: bytes | str, project: SubProject, tests: list[TestCase], known: Collection[str] = ()
    ) -> list[TestResult]:
        """Results for `tests`. `known` holds every discovered test ID, so that a test.each
        template never takes a sibling test's result as one of its rows."""
        return select(self.all_results(load_json(raw), project), tests, known)

    def ran_alone(self, raw: bytes | str, project: SubProject, test: TestCase, known: Collection[str] = ()) -> bool:
        """Whether a coverage run ran only `test`, so its coverage is this test's alone. A run
        can select more than asked in every runner: Vitest matches a file filter as a substring
        of the path (`test/a.test.ts` also selects `xtest/a.test.ts`), Mocha adds the files to
        the `spec` of its rc file, and Jest matches `-t` ignoring case, with a space that may be
        a title's own. A coverage run whose report ran another test is not this test's."""
        results = self.all_results(load_json(raw), project)
        return not any(r.status in ("passed", "failed") and not matches(test, r.test_id, known) for r in results)

    @staticmethod
    def files(tests: list[TestCase]) -> list[str]:
        return sorted({t.file for t in tests})


class Vitest(JsRunner):
    framework = "vitest"
    package = "vitest"
    configs = tuple(
        f"vitest.{k}.{e}" for k in ("config", "workspace") for e in ("ts", "mts", "cts", "js", "mjs", "cjs")
    )

    def discover_command(self, project: SubProject, scratch: Path) -> Command:
        out = scratch / REPORT
        return Command([*self.bin(project), "list", f"--json={out}"], project.root, report=out)

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        """`vitest list --json`: a list of {name: "a > b > c", file, location: {line}}. A test.each
        row set comes as one test with its template name; a skipped test is left out."""
        cases: list[TestCase] = []
        data = load_json(raw)
        for item in data if isinstance(data, list) else []:
            file = rel_path(str(item.get("file", "")), project.root)
            if file is None or not item.get("name"):
                continue
            line = (item.get("location") or {}).get("line")
            cases.append(make_case(self.framework, file, str(item["name"]).split(TITLE_SEP), line))
        return cases

    def run_command(self, project: SubProject, tests: list[TestCase], scratch: Path) -> Command:
        out = scratch / REPORT
        argv = [
            *self.bin(project),
            "run",
            "--reporter=json",
            f"--outputFile={out}",
            f"--reporter={LIVE / 'vitest.mjs'}",
            "--includeTaskLocation",
            *(["-t", name_pattern(tests), *self.files(tests)] if tests else []),
        ]
        return Command(argv, project.root, report=out)

    def coverage_command(self, project: SubProject, test: TestCase, scratch: Path) -> Command:
        cmd = self.run_command(project, [test], scratch)
        cov = scratch / COVERAGE
        argv = [
            *cmd.argv[:-1],
            "--coverage.enabled",
            "--coverage.provider=v8",
            "--coverage.reporter=json",
            "--coverage.reportOnFailure",  # off by default: a failing test would leave no coverage
            f"--coverage.reportsDirectory={cov}",
            test.file,
        ]
        return Command(argv, project.root, report=cmd.report, coverage_dir=cov)

    def all_results(self, data: Any, project: SubProject) -> list[TestResult]:
        return assertion_results(data, project.root) if isinstance(data, dict) else []

    def exclude_args(self, files: Collection[str]) -> list[str]:
        return [a for f in sorted(files) for a in ("--exclude", f)]


class Jest(JsRunner):
    framework = "jest"
    package = "jest"
    configs = tuple(f"jest.config.{e}" for e in ("ts", "mts", "cts", "js", "mjs", "cjs", "json"))

    def _base(self, project: SubProject, out: Path) -> list[str]:
        return [*self.bin(project), "--json", f"--outputFile={out}", "--testLocationInResults", "--ci"]

    def discover_command(self, project: SubProject, scratch: Path) -> Command:
        """Jest has no dry run: a name filter that matches nothing loads every test file and
        reports each test as pending, with its location (test.each rows already expanded)."""
        out = scratch / REPORT
        argv = [*self._base(project, out), "--passWithNoTests", "--testNamePattern=(?!)"]
        return Command(argv, project.root, report=out)

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        data = load_json(raw)
        cases: list[TestCase] = []
        for suite in data.get("testResults", []) if isinstance(data, dict) else []:
            file = rel_path(str(suite.get("name", "")), project.root)
            if file is None:
                continue
            asserts = suite.get("assertionResults") or []
            if not asserts and suite.get("status") == "failed":  # the file failed to load: broken
                msg = str(suite.get("message") or "test file failed to load").strip()
                cases.append(TestCase(id=file, framework=self.framework, file=file, name=file, error=msg))
            for a in asserts:
                titles = [*a.get("ancestorTitles", []), a.get("title", "")]
                cases.append(make_case(self.framework, file, titles, (a.get("location") or {}).get("line")))
        return cases

    def run_command(self, project: SubProject, tests: list[TestCase], scratch: Path) -> Command:
        out = scratch / REPORT
        base = [*self._base(project, out), "--reporters=default", f"--reporters={LIVE / 'jest.cjs'}"]
        if not tests:  # every test of the project
            return Command(base, project.root, report=out)
        argv = [*base, "-t", name_pattern(tests), "--runTestsByPath"]
        return Command([*argv, *self.files(tests)], project.root, report=out)

    def coverage_command(self, project: SubProject, test: TestCase, scratch: Path) -> Command:
        cmd = self.run_command(project, [test], scratch)
        cov = scratch / COVERAGE
        extra = ["--coverage", "--coverageProvider=v8", "--coverageReporters=json", f"--coverageDirectory={cov}"]
        idx = cmd.argv.index("--runTestsByPath")
        return Command([*cmd.argv[:idx], *extra, *cmd.argv[idx:]], project.root, report=cmd.report, coverage_dir=cov)

    def all_results(self, data: Any, project: SubProject) -> list[TestResult]:
        return assertion_results(data, project.root) if isinstance(data, dict) else []


class Mocha(JsRunner):
    """Mocha's JSON names a test only by its full title (titles joined by spaces) and gives no
    line, so a Mocha test ID is `file::full title` and its line is left to the static linker."""

    late_teardowns = True

    framework = "mocha"
    package = "mocha"
    configs = (
        ".mocharc.js",
        ".mocharc.cjs",
        ".mocharc.mjs",
        ".mocharc.json",
        ".mocharc.jsonc",
        ".mocharc.yaml",
        ".mocharc.yml",
    )

    def _base(self, project: SubProject, out: Path) -> list[str]:
        return [*self.bin(project), "--reporter", "json", "--reporter-option", f"output={out}"]

    def discover_command(self, project: SubProject, scratch: Path) -> Command:
        out = scratch / REPORT
        return Command([*self._base(project, out), "--dry-run"], project.root, report=out)

    def exclude_args(self, files: Collection[str]) -> list[str]:
        return [a for f in sorted(files) for a in ("--ignore", glob_literal(f))]

    def _tests(self, data: Any, project: SubProject, key: str) -> list[tuple[str, dict[str, Any]]]:
        out = []
        for t in data.get(key, []) if isinstance(data, dict) else []:
            file = rel_path(str(t.get("file") or ""), project.root)
            if file is not None and t.get("fullTitle"):
                out.append((file, t))
        return out

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        return [
            make_case(self.framework, f, [t["fullTitle"]], None)
            for f, t in self._tests(load_json(raw), project, "tests")
        ]

    def run_command(self, project: SubProject, tests: list[TestCase], scratch: Path) -> Command:
        out = scratch / REPORT
        select = ["--grep", name_pattern(tests), *self.files(tests)] if tests else []
        # Mocha takes one reporter: the live one is its JSON reporter plus a line per test.
        live = ["--reporter", str(LIVE / "mocha.cjs"), "--reporter-option", f"output={out}"]
        return Command([*self.bin(project), *live, *select], project.root, report=out)

    def coverage_command(self, project: SubProject, test: TestCase, scratch: Path) -> Command:
        cmd = self.run_command(project, [test], scratch)
        cov = scratch / COVERAGE
        try:
            tool = [*bin_argv(project.root, "c8", self.top), "--reporter=json", f"--report-dir={cov}"]
        except RunnerMissing:  # nyc instead, when that is what the project has
            try:
                nyc = bin_argv(project.root, "nyc", self.top)
            except RunnerMissing:
                raise RunnerMissing(
                    "neither c8 nor nyc is installed in this project, so Mocha has no coverage"
                ) from None
            tool = [*nyc, "--reporter=json", f"--report-dir={cov}", f"--temp-dir={scratch / 'nyc'}"]
        return Command([*tool, *cmd.argv], project.root, report=cmd.report, coverage_dir=cov)

    def all_results(self, data: Any, project: SubProject) -> list[TestResult]:
        status = {"passes": "passed", "pending": "skipped", "failures": "failed"}
        results: list[TestResult] = []
        for key, st in status.items():
            for file, t in self._tests(data, project, key):
                res = TestResult(f"{file}::{t['fullTitle']}", st, round(t.get("duration") or 0))
                err = t.get("err") or {}
                if err:
                    msg, stack = split_failure(str(err.get("stack") or err.get("message") or ""))
                    res.message, res.stack = str(err.get("message") or msg), stack
                results.append(res)
        return results

    def live_results(self, line: bytes | str, project: SubProject) -> list[TestResult]:
        """A live line is `{"passes"|"failures"|"pending": [test]}`. A failed `after` hook gives
        the test it ran after again, as the teardown (`with_teardown` folds it into that test's
        result). An `after all` hook names its suite's last direct test, which may have run
        before a nested suite's tests, so the adapter holds a file's results until the next file."""
        results = self.all_results(load_json(line), project)
        return [t for r in results for t in [r, _teardown(r)] if t is not None]

    def parse_results(
        self, raw: bytes | str, project: SubProject, tests: list[TestCase], known: Collection[str] = ()
    ) -> list[TestResult]:
        """As for every runner, plus hook failures. When a `before` hook throws, Mocha reports
        only the hook (`suite "before each" hook for "t"`) and skips the rest of its suite: each
        asked-for test that went unreported in that suite (any suite, for a root hook) gets the
        hook's error, so the cause shows instead of "did not report". When an `after` hook
        throws, the test it ran after (`... hook for "t"`) has already been reported: its result
        turns into `error` (`with_teardown`), and the tests Mocha then skipped get the error as
        above."""
        results = self.all_results(load_json(raw), project)
        hooks = []
        for r in results:
            file, _, title = r.test_id.partition("::")
            m = _HOOK.match(title)
            if m and r.status == "failed":
                hooks.append((file, m.group(1) or "", title, r))
                teardown = _teardown(r)
                results = [
                    with_teardown(t, teardown) if teardown is not None and t.test_id == teardown.test_id else t
                    for t in results
                ]
        blocked: list[TestResult] = []
        for case in tests:
            if any(matches(case, r.test_id, known) for r in results):
                continue
            title = case.id.partition("::")[2]
            for file, suite, hook_title, r in hooks:
                if not suite or (file == case.file and title.startswith(suite + " ")):
                    blocked.append(TestResult(case.id, "error", 0, f"{hook_title}: {r.message}", r.stack))
                    break
        return select(results + blocked, tests, known)


def with_teardown(test: TestResult, teardown: TestResult) -> TestResult:
    """`test` after a failing teardown (ADR-32): `error`, keeping the test's own failure first
    when it had one, with the teardown's error after it."""
    if test.status == "failed" and test.message:
        message = f"{test.message}\n{teardown.message}"
        return TestResult(test.test_id, "error", test.duration_ms, message, test.stack or teardown.stack)
    return TestResult(test.test_id, "error", test.duration_ms, teardown.message, teardown.stack)


def _teardown(hook: TestResult) -> TestResult | None:
    """For a failed Mocha `after each`/`after all` hook, the test it ran after, as `error` with the
    hook's message (ADR-32: a failing teardown turns the test's result into error)."""
    file, _, title = hook.test_id.partition("::")
    m = _HOOK.match(title)
    if hook.status != "failed" or m is None or m.group(2) != "after" or m.group(3) is None:
        return None
    ran = f"{m.group(1)} {m.group(3)}" if m.group(1) else m.group(3)
    return TestResult(f"{file}::{ran}", "error", 0, f"{title}: {hook.message}", hook.stack)
