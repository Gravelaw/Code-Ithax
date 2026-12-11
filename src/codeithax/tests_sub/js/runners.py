"""Vitest, Jest and Mocha: the commands to discover, run and cover tests, and parsers for what they
write (TEST-01, TEST-03, TEST-05, TEST-08). Each runner writes its report to a file in a scratch
folder the caller owns, never to stdout, so project output cannot corrupt it.

Per-test coverage is one run per test (architecture, per-framework commands): Vitest and Jest with
their V8 provider, Mocha under c8. All three write Istanbul's coverage-final.json.
"""

from __future__ import annotations

import glob
import re
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path
from typing import Any, ClassVar

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Parser

from codeithax.lang.base import CoverageData, SubProject, TestCase, TestResult
from codeithax.tests_sub.js.common import (
    TITLE_SEP,
    Command,
    RunnerMissing,
    assertion_results,
    bin_argv,
    fold,
    istanbul_lines,
    istanbul_statements,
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
# `hook in "<suite>"`; a named hook function adds `: <name>` after `hook`). A root hook has no
# suite part.
_HOOK = re.compile(
    r'^(?:(.*?) )?"(before|after) (?:each|all)" hook(?:: .*?)?(?: for "(.*)"| in ".*")?$', re.DOTALL
)  # DOTALL: Mocha keeps a newline in a title
# Mocha reads --ignore as a glob (minimatch). A character class makes `[ ] ( ) * ?` literal on
# every platform. `!` is literal except at the start, and braces are literal unless a group
# holds `,` or `..` (checked against Mocha 12); those cannot go in a class, so they become `?`
# (one character, any), and `_matches_another` checks that `?` hits nothing else.
_GLOB_CLASS = frozenset("[]()*?")
_BRACE_GROUP = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")


def glob_literal(path: str) -> str:
    """`path` as a glob that matches it: `t/[id].spec.js` -> `t/[[]id[]].spec.js`."""
    expands = {i for m in _BRACE_GROUP.finditer(path) for i in (m.start(), m.end() - 1)}
    out = []
    for i, c in enumerate(path):
        if c in _GLOB_CLASS:
            out.append(f"[{c}]")
        elif (c == "!" and i == 0) or (c in "{}" and i in expands):
            out.append("?")
        else:
            out.append(c)
    return "".join(out)


def _matches_another(root: Path, file: str, pattern: str) -> bool:
    """True when `pattern` (from `glob_literal(file)`) also matches another path under `root`.
    Only `?` can do that, in the file's name or in any folder name on its way."""
    if "?" not in pattern.replace("[?]", ""):
        return False
    try:
        found = glob.glob(pattern, root_dir=root)
    except OSError:
        return False
    return any(Path(f).as_posix() != file for f in found)


COVERAGE = "coverage"
LIVE = Path(__file__).parent / "live"  # the live reporters, one per runner (TEST-05)


class JsRunner:
    framework: ClassVar[str]
    package: ClassVar[str]
    configs: ClassVar[tuple[str, ...]]
    # True when the runner runs files one at a time and gives no line when a file ends (Mocha):
    # the adapter then holds a file's results until a line from another file arrives.
    files_in_order: ClassVar[bool] = False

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

    def parse_statements(self, raw: bytes | str, project: SubProject, test_files: Iterable[str] = ()) -> CoverageData:
        """Statement lines per file, run or not, without `test_files` (ADR-39)."""
        data = load_json(raw)
        lines = istanbul_statements(data, project.root) if isinstance(data, dict) else {}
        for f in test_files:
            lines.pop(f, None)
        return lines

    def all_results(self, data: Any, project: SubProject) -> list[TestResult]:
        """Every test the report names, before `select` keeps the ones asked for."""
        raise NotImplementedError

    def live_results(
        self, line: bytes | str, project: SubProject, ran: Sequence[str] = (), listed: Sequence[str] = ()
    ) -> list[TestResult]:
        """The results in one line of the live reporter: a file entry of the JSON report with the
        one test that just finished. `ran` and `listed` are the IDs so far, in order, of the
        tests that ran and of every test reported (Mocha's hooks use them)."""
        data = load_json(line)
        return [] if "fileEnd" in data else self.all_results({"testResults": [data]}, project)

    def file_end(self, line: bytes | str, project: SubProject) -> str | None:
        """The file a live line says has finished (`{"fileEnd": path}`), else None. Until then a
        file's results are held: a test.each without placeholders, or two tests with one name,
        give one ID several results, which fold into the worst (`fold`)."""
        data = load_json(line)
        return rel_path(str(data["fileEnd"]), project.root) if isinstance(data, dict) and "fileEnd" in data else None

    def merge_live(self, given: TestResult, later: TestResult) -> TestResult:
        """A test's held result and a later line with its ID."""
        return fold(given, later)

    def ran(self, line: bytes | str, project: SubProject) -> list[str]:
        """The IDs in a live line of tests that ran, for `live_results`' `ran` (Mocha's only)."""
        return []

    def discover_command(self, project: SubProject, scratch: Path) -> Command:
        raise NotImplementedError

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        raise NotImplementedError

    def run_command(self, project: SubProject, tests: list[TestCase], scratch: Path) -> Command:
        """The command for `tests`, or for every test of the project when the list is empty."""
        raise NotImplementedError

    def coverage_command(self, project: SubProject, test: TestCase, scratch: Path) -> Command:
        raise NotImplementedError

    def exclude_args(self, files: Collection[str], root: Path | None = None) -> list[str]:
        """Arguments that leave `files` (broken test files, relative to `root`) out of a listing or
        a full run. Jest needs none: it reports a file that fails to load and carries on."""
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

    def exclude_args(self, files: Collection[str], root: Path | None = None) -> list[str]:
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


_MOCHA_TESTS = frozenset({"it", "test", "specify", "xit", "xtest", "xspecify"})
_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_ESCAPE = re.compile(r"\\(?:u\{([0-9a-fA-F]{1,6})\}|u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|(\r\n|.))", re.DOTALL)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0", "\n": "", "\r\n": "", "\r": ""}
_MAX_SOURCE = 2_000_000
_GRAMMARS = {".ts": "ts", ".mts": "ts", ".cts": "ts", ".tsx": "tsx"}


def _unescape(raw: str) -> str | None:
    """A JS string literal's text, or None when it holds an escape read here as something else
    (`\\u` without four hex digits, a lone surrogate)."""

    def one(m: re.Match[str]) -> str:
        code = m.group(1) or m.group(2) or m.group(3)
        if code is not None:
            return chr(int(code, 16))
        c = m.group(4)
        if c in "ux":
            raise ValueError(c)
        return _ESCAPES.get(c, c)

    try:
        text = _ESCAPE.sub(one, raw)
        text.encode("utf-8")
    except (ValueError, UnicodeEncodeError):
        return None
    return text


def mocha_lines(source: str, grammar: str = "js") -> dict[str, int | None]:
    """The line of each test title written once as a literal in `source`; None for a title
    written more than once (two suites with one test name), which a title alone cannot place.
    The file is parsed (tree-sitter), so a call in a comment, a string or a regex is not a test,
    and neither is a member call (`/re/.test("x")`); `it.only(`, `xit(` and the like are.
    `grammar` is "js", "ts" or "tsx", from the file's suffix."""
    parser = Parser({"ts": _TS, "tsx": _TSX}.get(grammar, _JS))
    out: dict[str, int | None] = {}
    stack = [parser.parse(source.encode("utf-8", "surrogatepass")).root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.named_children))
        if node.type != "call_expression":
            continue
        callee, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
        if callee is not None and callee.type == "member_expression":
            prop = callee.child_by_field_name("property")
            if prop is None or prop.text not in (b"only", b"skip"):
                continue
            callee = callee.child_by_field_name("object")
        if callee is None or callee.type != "identifier" or (callee.text or b"").decode() not in _MOCHA_TESTS:
            continue
        first = args.named_children[0] if args is not None and args.named_children else None
        if first is None or first.type not in ("string", "template_string"):
            continue
        if any(c.type == "template_substitution" for c in first.named_children):
            continue
        title = _unescape((first.text or b"").decode("utf-8", "surrogatepass")[1:-1])
        if title is not None:
            out[title] = None if title in out else node.start_point.row + 1  # the call, as Vitest and Jest give
    return out


class Mocha(JsRunner):
    """Mocha's JSON names a test only by its full title (titles joined by spaces) and gives no
    line, so a Mocha test ID is `file::full title`, and its line is where the file writes its own
    title as a literal, when it does so once (`mocha_lines`)."""

    files_in_order = True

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

    def exclude_args(self, files: Collection[str], root: Path | None = None) -> list[str]:
        """`--ignore` for each file, as a glob that matches it. Where `?` stands for `{ } !` it
        could match a healthy neighbour too (`t/a?.spec.js` for `t/a!.spec.js` and `t/ab.spec.js`):
        such a file is not left out, so its listing still fails, rather than the neighbour's tests
        silently going missing."""
        args = []
        for f in sorted(files):
            pattern = glob_literal(f)
            if root is not None and _matches_another(root, f, pattern):
                continue
            args += ["--ignore", pattern]
        return args

    def _tests(self, data: Any, project: SubProject, key: str) -> list[tuple[str, dict[str, Any]]]:
        out = []
        for t in data.get(key, []) if isinstance(data, dict) else []:
            file = rel_path(str(t.get("file") or ""), project.root)
            if file is not None and t.get("fullTitle"):
                out.append((file, t))
        return out

    def parse_discovery(self, raw: bytes | str, project: SubProject) -> list[TestCase]:
        lines: dict[str, dict[str, int | None]] = {}
        cases = []
        for f, t in self._tests(load_json(raw), project, "tests"):
            if f not in lines:
                lines[f] = self._lines(project.root / f)
            title = t.get("title")
            line = lines[f].get(title) if isinstance(title, str) else None
            cases.append(make_case(self.framework, f, [t["fullTitle"]], line))
        return cases

    @staticmethod
    def _lines(path: Path) -> dict[str, int | None]:
        try:
            if path.stat().st_size > _MAX_SOURCE:
                return {}
            return mocha_lines(path.read_text(encoding="utf-8", errors="replace"), _GRAMMARS.get(path.suffix, "js"))
        except OSError:
            return {}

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
            # Without --no-cache nyc keeps instrumented copies in the project's node_modules/.cache.
            tool = [*nyc, "--no-cache", "--reporter=json", f"--report-dir={cov}", f"--temp-dir={scratch / 'nyc'}"]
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
                    # The whole err.stack, as Node printed it: its head names the error's type
                    # ("TypeError: x"), which err.message never does (TRACE-01).
                    whole = str(err.get("stack") or "").rstrip() if stack else ""
                    res.message, res.stack = str(err.get("message") or msg), whole or stack
                results.append(res)
        return results

    def live_results(
        self, line: bytes | str, project: SubProject, ran: Sequence[str] = (), listed: Sequence[str] = ()
    ) -> list[TestResult]:
        """A live line is `{"passes"|"failures"|"pending": [test]}`. A failed `after` hook also
        gives the test it ran after (`_teardown`), as a `Teardown` that `merge_live` folds in."""
        results = self.all_results(load_json(line), project)
        seen = [*ran, *self.ran(line, project)]
        every = [*listed, *(r.test_id for r in results)]
        return [t for r in results for t in [r, _teardown(r, seen, every)] if t is not None]

    def merge_live(self, given: TestResult, later: TestResult) -> TestResult:
        return with_teardown(given, later) if isinstance(later, Teardown) else fold(given, later)

    def ran(self, line: bytes | str, project: SubProject) -> list[str]:
        """The tests in a live line that ran: passed, failed, or skipped while running
        (`this.skip()`, after which the `afterEach` hooks still run). A test skipped before it
        started (`it.skip`) has no duration and never ran; nor did a hook."""
        return self._ran(load_json(line), project, ("passes", "failures", "pending"))

    def _ran(self, data: Any, project: SubProject, keys: tuple[str, ...]) -> list[str]:
        out = []
        for key in keys:
            for file, t in self._tests(data, project, key):
                if (key != "pending" or "duration" in t) and not _HOOK.match(str(t["fullTitle"])):
                    out.append(f"{file}::{t['fullTitle']}")
        return out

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
        data = load_json(raw)
        results = self.all_results(data, project)
        # Run order; `ran` leaves out tests skipped before they started.
        pending = {f"{file}::{t['fullTitle']}" for file, t in self._tests(data, project, "pending")}
        pending -= set(self._ran(data, project, ("pending",)))
        listed = [f"{file}::{t['fullTitle']}" for file, t in self._tests(data, project, "tests")]
        ran = [t for t in listed if t not in pending]
        hooks = []
        for r in results:
            file, _, title = r.test_id.partition("::")
            m = _HOOK.match(title)
            if m and r.status == "failed":
                hooks.append((file, m.group(1) or "", title, r))
                teardown = _teardown(r, ran, listed)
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


class Teardown(TestResult):
    """A failed Mocha `after` hook, given as the test it ran after (see `with_teardown`)."""

    __slots__ = ()


def _teardown(hook: TestResult, ran: Sequence[str], listed: Sequence[str] = ()) -> Teardown | None:
    """For a failed Mocha `after each`/`after all` hook, the test it ran after, as a `Teardown`
    with the hook's error. `ran` is the IDs of the tests that ran, in order; `listed` is every
    test reported, skipped ones too.

    An `after each` runs after the test its title names, which may sit in a nested suite (an
    inherited `afterEach`): the last test reported inside the hook's suite with that name. A
    test skipped by `this.skip()` in a `beforeEach` has no duration yet still has its
    `afterEach` run, and `it.skip` tests run no hooks, so every reported test counts here. An
    `after all` runs after its suite's last test, nested suites included: the last test that
    ran inside the suite (its title names the suite's last direct test, which may have run
    earlier, or not at all). A root `after all`, outside any suite, has no file in Mocha's output
    and is not given to a test.

    The live lines stop at the hook. From the report alone they hold the whole run, and a title
    prefix cannot tell a nested suite from a later sibling ("S b" after "S"): the later one
    wins, which is right for a nested suite and wrong for such a sibling (a known limit of the
    report-only path; the live lines are exact)."""
    file, _, title = hook.test_id.partition("::")
    m = _HOOK.match(title)
    if hook.status != "failed" or m is None or m.group(2) != "after":
        return None
    suite = m.group(1) or ""
    prefix = f"{file}::{suite} " if suite else f"{file}::"

    def within(ids: Sequence[str]) -> list[str]:
        return [t for t in ids if t.startswith(prefix) and not _HOOK.match(t.partition("::")[2])]

    name = m.group(3)
    each = '"after each"' in title
    if each and name is not None:
        named = [t for t in within(listed or ran) if t == prefix + name or t.endswith(" " + name)]
        if named:
            return Teardown(named[-1], "error", 0, f"{title}: {hook.message}", hook.stack)
    # An `after each` without a usable name ran after the last test reported in its suite (a
    # test skipped in a beforeEach included); an `after all` after the last one that ran.
    # (When nothing in the suite ran, every test skipped before it started, the hook still ran
    # and failed: it goes to the last test reported, so the failure is never lost.)
    candidates = within(listed or ran) if each else (within(ran) or within(listed))
    if not candidates:
        return None
    return Teardown(candidates[-1], "error", 0, f"{title}: {hook.message}", hook.stack)
