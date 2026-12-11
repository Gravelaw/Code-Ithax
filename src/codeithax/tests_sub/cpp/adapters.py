"""GoogleTest, Catch2 and CTest as TestAdapters (TEST-01, TEST-03, TEST-05; ADR-32).

The tests come from the CMake build folder, the one that holds ``compile_commands.json``: CTest
lists every test and the command that runs it. An executable inside the project that a CTest test
runs is a GoogleTest one when it answers ``--gtest_list_tests`` with a report (or cannot list, is no
``#!`` script, and every CTest command for it passes ``--gtest_*`` options), and a Catch2 one when it
answers ``--list-tests --reporter json``; its tests are then run by name, and every other CTest
test is run through ``ctest``. Nothing is built here: an executable that is not built yet is left
out (CTest reports its test as not run).
An executable is left to CTest too when its CTest tests run it in more than one way (other working
folders or environments), in a working folder outside the project (ADR-18: only ``ctest`` starts it
there), or with arguments that do more than pick tests (a custom ``main``'s data path, a GoogleTest
filter with wildcards), or with properties that change how a test runs or is judged (for example
``WILL_FAIL``, pass or fail expressions, fixtures, ``TIMEOUT``; the list is ``formats.CTEST_SPECIAL``,
with ``DISABLED`` and skip rules the framework does not report itself): only CTest knows how to run it.

Every command goes through ``run_limited`` (an allowlisted environment, time and memory limits,
``opts.cancelled`` to stop the whole process tree). The reports come when a run ends, so results
arrive once per executable. An adapter returns facts and never touches the store; the caller
checks workspace trust first (ADR-18).

Per-test coverage runs one test alone with ``LLVM_PROFILE_FILE`` in a scratch folder, then
``llvm-profdata merge`` and ``llvm-cov export -format=lcov``; a gcc build writes its ``.gcda`` files
under ``GCOV_PREFIX`` in the same scratch folder instead, read with ``gcov --json-format`` next to
copies of their ``.gcno`` files, so a GoogleTest or Catch2 coverage run never writes to the
project's build folder (a run through ``ctest`` leaves CTest's own logs there, as ctest always does).
GoogleTest and Catch2 executables run in the working folder and with the environment that their
CTest tests give them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from codeithax.core.logging import get_logger
from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.limits import Limits, RunResult, run_limited
from codeithax.tests_sub.cpp import formats as fmt
from codeithax.tests_sub.cpp.build import test_folder

log = get_logger(__name__)

PROBE_TIMEOUT_S = 30.0
LCOV_MAX_BYTES = 200_000_000  # llvm-cov's LCOV for one program; a fuller answer was cut short
_Place = tuple[Path, tuple[tuple[str, str], ...]]  # working folder, sorted environment
_PROBES: dict[tuple[str, int, int, _Place], str | None] = {}  # (executable, mtime, size, place) -> framework


def build_folder(project: SubProject) -> Path | None:
    """The CMake build folder with tests (``build.test_folder``, which the default build builds too)."""
    return test_folder(project.root)


def _tool(name: str) -> str | None:
    """An LLVM tool by its plain name, else by a versioned one (``llvm-cov-18``) as distributions name them."""
    found = shutil.which(name)
    for v in range(22, 13, -1):
        found = found or shutil.which(f"{name}-{v}")
    return found


class CppAdapter:
    framework: str

    def __init__(self, top: Path | None = None) -> None:
        self.top = top
        self._known: dict[Path, list[TestCase]] = {}
        self._places: dict[str, tuple[Path, dict[str, str]]] = {}  # executable -> CTest's cwd and env
        self._cut: set[str] = set()
        self._statements: dict[str, set[int]] = {}  # lines the coverage runs listed, run or not (ADR-39)

    def detect(self, project: SubProject) -> bool:
        raise NotImplementedError

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        raise NotImplementedError

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        raise NotImplementedError

    # Shared plumbing ------------------------------------------------------------------------------

    def _exec(
        self, cmd: list[str], cwd: Path, opts: RunOptions, env: dict[str, str] | None = None, out: int = 0
    ) -> RunResult:
        limits = Limits(timeout_s=opts.timeout_s)
        if out:
            limits.max_output_bytes = out
        return run_limited(cmd, cwd, limits, env, stop=opts.cancelled)

    def _ctest(self, project: SubProject, build: Path, opts: RunOptions) -> list[fmt.CTestEntry]:
        res = self._exec(["ctest", *fmt.ctest_list_args()], build, opts)
        try:
            return fmt.parse_ctest_list(res.stdout, project.root)
        except ValueError as e:
            raise RuntimeError(f"ctest could not list the tests ({_why(res)})") from e

    def _executables(
        self, project: SubProject, build: Path, opts: RunOptions, only: set[str] | None = None
    ) -> dict[str, str | None]:
        """Each built executable inside the project that a CTest test runs, with its framework: None
        for neither, and for one that only CTest knows how to run (module docstring). ``only``: the
        executables (by ``_key``) a run needs, so the others are not probed."""
        entries: dict[str, list[fmt.CTestEntry]] = {}
        spelled: dict[str, str] = {}  # one spelling of each program, however CTest's tests name it
        self._cut = set()  # executables whose probe hit a limit this time (keys)
        for e in self._read_places(project, build, opts):
            exe = _program(e, build)
            if only is not None and (exe is None or _key(project, exe) not in only):
                continue
            if exe is not None and fmt.rel(str(exe), project.root) is not None and exe.is_file():
                path = spelled.setdefault(_key(project, exe), str(exe))
                entries.setdefault(path, []).append(e)
        out: dict[str, str | None] = {}
        for path, es in entries.items():
            places = {_place(e, build) for e in es}
            cwd = next(iter(places))[0]
            if len(places) > 1 or not _inside(cwd, project.root):
                log.info("%s runs in more than one way or outside the project: left to ctest", path)
                out[path] = None
                continue
            if any(e.special for e in es):
                log.info("%s has CTest properties that change its results: left to ctest", path)
                out[path] = None
                continue
            kind = self._probe(project, Path(path), build, opts)
            if kind is None and all(any(a.startswith("--gtest_") for a in e.command[1:]) for e in es):
                kind = None if _script(Path(path)) else fmt.GTEST  # it would not list: a broken GoogleTest one
            if kind is not None and not all(_selects(kind, e.command[1:]) for e in es):
                log.info("%s gets arguments beyond picking tests: left to ctest", path)
                kind = None
            own_skip = 4 if kind == fmt.CATCH2 else None  # Catch2 exits 4 when all it ran skipped, and says so
            own_regex = fmt.GTEST_SKIP_REGEX if kind == fmt.GTEST else ()  # GoogleTest prints it, and reports it
            if kind is not None and any(
                (e.skip_code is not None and e.skip_code != own_skip) or e.skip_regex not in ((), own_regex) for e in es
            ):
                log.info("%s has skip rules its framework does not report: left to ctest", path)
                kind = None
            out[path] = kind
        return out

    def _read_places(self, project: SubProject, build: Path, opts: RunOptions) -> list[fmt.CTestEntry]:
        """CTest's tests, with where each program runs remembered afresh (the first test that runs it)."""
        entries = self._ctest(project, build, opts)
        self._places = {}
        for e in entries:
            exe = _program(e, build)
            if exe is not None:
                cwd, env = _place(e, build)
                self._places.setdefault(_key(project, exe), (cwd, dict(env)))
        return entries

    def _probe(self, project: SubProject, exe: Path, build: Path, opts: RunOptions) -> str | None:
        st = exe.stat()
        cwd, env = self._where(project, exe, build)
        key = (str(exe), st.st_mtime_ns, st.st_size, (cwd, tuple(sorted(env.items()))))  # an answer per place
        if key not in _PROBES:
            probe = RunOptions(timeout_s=min(opts.timeout_s, PROBE_TIMEOUT_S), cancelled=opts.cancelled)
            with tempfile.TemporaryDirectory(prefix="codeithax-probe-") as tmp:
                report = Path(tmp) / "list.json"
                res = self._exec([str(exe), *fmt.gtest_list_args(report)], cwd, probe, env)
                kind = fmt.GTEST if _parses(report.read_bytes() if report.is_file() else b"", "testsuites") else None
            cut = res.timed_out or res.killed_for_memory
            if kind is None and not cut:  # Catch2 rejects the GoogleTest options: asked second
                res = self._exec([str(exe), *fmt.catch_list_args()], cwd, probe, env)
                kind = fmt.CATCH2 if res.returncode == 0 and _parses(res.stdout, "listings") else None
                cut = res.timed_out or res.killed_for_memory
            if kind is None and cut:  # stopped, too slow or too big: no answer, asked again next time
                self._cut.add(_key(project, exe))
                return None
            _PROBES[key] = kind
        return _PROBES[key]

    def _where(self, project: SubProject, exe: Path, build: Path) -> tuple[Path, dict[str, str]]:
        """The working folder and environment the CTest test running ``exe`` gives it."""
        return self._places.get(_key(project, exe), (build, {}))

    def _rel_exe(self, project: SubProject, exe: str) -> str:
        return fmt.rel(exe, project.root) or exe

    def _discovered(self, project: SubProject, opts: RunOptions) -> list[TestCase]:
        if project.root not in self._known:
            self.discover(project, opts)
        return self._known[project.root]

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        raise NotImplementedError

    def coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """``run_with_coverage`` under the name the JS adapters had before ADR-32 amendment 2: both
        answer the same."""
        return self.run_with_coverage(project, test, opts)

    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None:
        return None  # one process per test (architecture, per-framework commands)

    def executable_lines(self, project: SubProject) -> CoverageData:
        """The lines this adapter's coverage runs listed as code, run or not (LCOV ``DA``, gcov lines),
        per file (TEST-07, ADR-39)."""
        return {path: sorted(lines) for path, lines in sorted(self._statements.items()) if path}

    def _coverage_env(self, tmp: Path) -> dict[str, str]:
        return {
            "LLVM_PROFILE_FILE": str(tmp / "prof-%p.profraw"),
            "GCOV_PREFIX": str(tmp / "gcov"),
            "GCOV_PREFIX_STRIP": "0",
        }

    def _collect(
        self, tmp: Path, exe: Path, project: SubProject, build: Path, drop: set[str], opts: RunOptions
    ) -> CoverageData | None:
        """What the coverage run in ``tmp`` wrote: LLVM profiles, else gcov data files; None if neither."""
        raws = sorted(tmp.glob("prof-*.profraw"))
        profdata, cov = _tool("llvm-profdata"), _tool("llvm-cov")
        if raws and profdata and cov:
            merged = tmp / "all.profdata"
            res = self._exec([profdata, "merge", "-sparse", *map(str, raws), "-o", str(merged)], build, opts)
            if res.returncode != 0:
                return None
            export = [cov, "export", "-format=lcov", f"-instr-profile={merged}", str(exe)]
            res = self._exec(export, build, opts, out=LCOV_MAX_BYTES)
            if res.returncode != 0 or len(res.stdout) >= LCOV_MAX_BYTES:  # failed, or cut short: no partial lines
                return None
            return fmt.parse_lcov(res.stdout.decode("utf-8", "replace"), project.root, drop, self._statements)
        gcov = shutil.which("gcov") if os.name != "nt" else None  # GCOV_PREFIX mirrors POSIX paths
        datas = sorted((tmp / "gcov").rglob("*.gcda"))
        if not datas or gcov is None:
            return None
        docs: list[bytes] = []
        for data in datas:
            real = Path("/") / data.relative_to(tmp / "gcov")
            note = real.with_suffix(".gcno")
            if not note.is_file():
                continue
            shutil.copyfile(note, data.with_suffix(".gcno"))
            res = self._exec([gcov, "--json-format", "--stdout", str(data)], build, opts)
            if res.returncode == 0:
                docs.append(res.stdout)
        try:
            return fmt.parse_gcov(b"\n".join(docs), project.root, drop, self._statements) if docs else None
        except ValueError:
            return None


class _ExecutableAdapter(CppAdapter):
    """GoogleTest and Catch2: tests listed and run by name, executable by executable."""

    def detect(self, project: SubProject) -> bool:
        return project.kind == "cmake" and build_folder(project) is not None

    def _list(self, exe: Path, build: Path, project: SubProject, opts: RunOptions) -> list[TestCase]:
        raise NotImplementedError

    def _run_args(self, cases: list[TestCase], report: Path) -> list[str]:
        raise NotImplementedError

    def _results(self, raw: bytes, cases: list[TestCase]) -> list[TestResult]:
        raise NotImplementedError

    def _alone(self, raw: bytes, case: TestCase) -> bool:
        raise NotImplementedError

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        opts = opts or RunOptions(timeout_s=120)
        build = build_folder(project)
        if build is None:
            raise RuntimeError("no CMake build folder with tests (compile_commands.json and CTestTestfile.cmake)")
        cases: list[TestCase] = []
        for exe, kind in self._executables(project, build, opts).items():
            if kind == self.framework:
                cases += self._list(Path(exe), build, project, opts)
        self._known[project.root] = cases
        return cases

    def _exe(self, project: SubProject, case: TestCase) -> Path:
        exe = Path(case.params.get("executable", ""))
        return exe if exe.is_absolute() else project.root / exe

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        """Run ``tests``, or every test when the list is empty (discovered afresh first). Each asked
        test yields one result; a test its executable did not report is an ``error``, and so is one
        whose executable CTest no longer runs as this framework's, in one place inside the project
        (stored tests are checked again: the build may have changed since they were found)."""
        cases = [_named(c) for c in tests] or self.discover(project, opts)
        build = build_folder(project) or project.root
        yield from (TestResult(c.id, "error", 0, c.error) for c in cases if c.error)
        by_exe: dict[Path, list[TestCase]] = {}
        for c in (c for c in cases if not c.error):
            by_exe.setdefault(self._exe(project, c), []).append(c)
        needed = {_key(project, exe) for exe in by_exe}
        kinds = self._executables(project, build, opts, needed) if build_folder(project) is not None else {}
        for exe, group in by_exe.items():
            if _kind(project, kinds, exe) != self.framework:
                name = self._rel_exe(project, str(exe))
                why = (
                    f"No result: asking {name} for its tests was cut short by the time or memory limit."
                    if _key(project, exe) in self._cut
                    else f"No result: ctest no longer runs {name} as {self.framework} tests here; discover again."
                )
                yield from (TestResult(c.id, "error", 0, why) for c in group)
                continue
            with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-") as tmp:
                report = Path(tmp) / "report.json"
                cwd, env = self._where(project, exe, build)
                res = self._exec([str(exe), *self._run_args(group if tests else [], report)], cwd, opts, env)
                raw = report.read_bytes() if report.is_file() else None
            try:
                yield from self._results(raw, group) if raw is not None else _no_report(group, res)
            except ValueError:
                yield from _no_report(group, res)

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """Lines ``test`` covers, from one run of it alone (TEST-03); None when the build has no
        coverage instrumentation or the run also ran another test. Test sources are left out."""
        build = build_folder(project)
        if build is None:
            return None
        test = _named(test)
        exe = self._exe(project, test)
        drop = {c.file for c in self._discovered(project, opts)} | {test.file}
        if _kind(project, self._executables(project, build, opts, {_key(project, exe)}), exe) != self.framework:
            why = "its probe was cut short" if _key(project, exe) in self._cut else "ctest runs it otherwise now"
            log.info("no coverage for %s: %s", test.id, why)
            return None
        with tempfile.TemporaryDirectory(prefix=f"codeithax-{self.framework}-cov-") as name:
            tmp = Path(name)
            report = tmp / "report.json"
            cwd, env = self._where(project, exe, build)
            res = self._exec([str(exe), *self._run_args([test], report)], cwd, opts, {**env, **self._coverage_env(tmp)})
            if res.timed_out or not report.is_file():
                return None
            try:
                if not self._alone(report.read_bytes(), test):
                    return None
            except ValueError:
                return None
            return self._collect(tmp, exe, project, build, drop, opts)


class GoogleTestAdapter(_ExecutableAdapter):
    framework = fmt.GTEST

    def _list(self, exe: Path, build: Path, project: SubProject, opts: RunOptions) -> list[TestCase]:
        with tempfile.TemporaryDirectory(prefix="codeithax-gtest-") as tmp:
            report = Path(tmp) / "list.json"
            cwd, env = self._where(project, exe, build)
            res = self._exec([str(exe), *fmt.gtest_list_args(report)], cwd, opts, env)
            raw = report.read_bytes() if report.is_file() else None
        try:
            if raw is not None:
                return fmt.parse_gtest_list(raw, project.root, self._rel_exe(project, str(exe)), build)
        except ValueError:
            pass
        return [_broken(self.framework, self._rel_exe(project, str(exe)), res)]

    def _run_args(self, cases: list[TestCase], report: Path) -> list[str]:
        return fmt.gtest_run_args(cases, report)

    def _results(self, raw: bytes, cases: list[TestCase]) -> list[TestResult]:
        return fmt.parse_gtest_results(raw, cases)

    def _alone(self, raw: bytes, case: TestCase) -> bool:
        ran = [n for n, item in fmt.gtest_items(json.loads(raw)) if item.get("status") == "RUN"]
        return ran == [case.name]


class Catch2Adapter(_ExecutableAdapter):
    framework = fmt.CATCH2

    def _list(self, exe: Path, build: Path, project: SubProject, opts: RunOptions) -> list[TestCase]:
        cwd, env = self._where(project, exe, build)
        res = self._exec([str(exe), *fmt.catch_list_args()], cwd, opts, env)
        try:
            return fmt.parse_catch_list(res.stdout, project.root, self._rel_exe(project, str(exe)), build)
        except ValueError:
            return [_broken(self.framework, self._rel_exe(project, str(exe)), res)]

    def _run_args(self, cases: list[TestCase], report: Path) -> list[str]:
        return fmt.catch_run_args(cases, report)

    def _results(self, raw: bytes, cases: list[TestCase]) -> list[TestResult]:
        return fmt.parse_catch_results(raw, cases)

    def _alone(self, raw: bytes, case: TestCase) -> bool:
        """Catch2 matches names without regard to case: another test may have run too."""
        return fmt.catch_ran(raw) == [case.name]


class CTestAdapter(CppAdapter):
    """The CTest tests whose executables are neither GoogleTest nor Catch2 ones, run through ctest."""

    framework = fmt.CTEST

    def detect(self, project: SubProject) -> bool:
        return project.kind == "cmake" and build_folder(project) is not None

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        opts = opts or RunOptions(timeout_s=120)
        build = build_folder(project)
        if build is None:
            raise RuntimeError("no CMake build folder with tests (compile_commands.json and CTestTestfile.cmake)")
        owned = {_key(project, Path(x)) for x, kind in self._executables(project, build, opts).items() if kind}
        cases = []
        for e in self._ctest(project, build, opts):
            program = _program(e, build)
            if program is None or _key(project, program) not in owned:
                cases.append(fmt.ctest_case(e))
        self._known[project.root] = cases
        return cases

    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]:
        cases = [_named(c) for c in tests] or self.discover(project, opts)
        if not cases:  # no -R would run every test, those of the other two adapters too
            return
        build = build_folder(project) or project.root
        with tempfile.TemporaryDirectory(prefix="codeithax-ctest-") as tmp:
            report = Path(tmp) / "junit.xml"
            res = self._exec(["ctest", *fmt.ctest_run_args([c.name for c in cases], report)], build, opts)
            raw = report.read_bytes() if report.is_file() else None
        try:
            yield from fmt.parse_junit(raw, cases) if raw is not None else _no_report(cases, res)
        except ValueError:
            yield from _no_report(cases, res)

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """One CTest test run alone with the coverage environment, read against its executable."""
        build = build_folder(project)
        if build is None:
            return None
        test = _named(test)
        entry = next((e for e in self._ctest(project, build, opts) if e.name == test.name), None)
        exe = _program(entry, build) if entry is not None else None
        if exe is None or fmt.rel(str(exe), project.root) is None:  # a tool outside the project: no coverage to read
            return None
        # CTest does not say which of a plain program's sources are tests: they stay in its coverage.
        drop: set[str] = set()
        with tempfile.TemporaryDirectory(prefix="codeithax-ctest-cov-") as name:
            tmp = Path(name)
            report = tmp / "junit.xml"
            env = self._coverage_env(tmp)
            res = self._exec(["ctest", *fmt.ctest_run_args([test.name], report)], build, opts, env)
            if res.timed_out or not report.is_file():
                return None
            return self._collect(tmp, exe, project, build, drop, opts)


def _named(case: TestCase) -> TestCase:
    """``case`` with the name it runs by. A stored test comes back without one (the store keeps its ID,
    not its name), and the name is the ID after its executable's ``::`` (``ctest::`` for CTest)."""
    if case.name:
        return case
    prefix = f"{case.params.get('executable') or fmt.CTEST}::"
    return replace(case, name=case.id[len(prefix) :]) if case.id.startswith(prefix) else case


def _program(entry: fmt.CTestEntry, build: Path) -> Path | None:
    """The program a CTest test starts, None when it is not available in this configuration."""
    if not entry.command:
        return None
    first = Path(entry.command[0])
    return first if first.is_absolute() else build / first


def _key(project: SubProject, exe: Path) -> str:
    """One spelling of an executable's path, however CTest or a stored test wrote it."""
    return fmt.rel(str(exe), project.root) or str(exe)


def _kind(project: SubProject, kinds: dict[str, str | None], exe: Path) -> str | None:
    return {_key(project, Path(k)): v for k, v in kinds.items()}.get(_key(project, exe))


def _inside(folder: Path, root: Path) -> bool:
    """Whether ``folder`` is ``root`` or lies under it (``fmt.rel`` is for files: the root is not one)."""
    return fmt.rel(str(folder / "x"), root) is not None


_CATCH_FILTER = re.compile(r"(?<!\\)[\[\]*~,]")  # an unescaped tag, wildcard, exclusion or list


def _script(path: Path) -> bool:
    """A program that starts with ``#!``: a wrapper, whose options say nothing of what it runs."""
    try:
        with path.open("rb") as f:
            return f.read(2) == b"#!"
    except OSError:  # execute-only: not a script a shell could read either
        return False


def _place(entry: fmt.CTestEntry, build: Path) -> tuple[Path, tuple[tuple[str, str], ...]]:
    """The working folder and environment CTest gives a test (pairs, sorted, so places compare)."""
    env = sorted(tuple(v.split("=", 1)) for v in entry.env if "=" in v)
    return (Path(entry.cwd) if entry.cwd else build, tuple((k, v) for k, v in env))


_GTEST_KEEP = ("--gtest_also_run_disabled_tests", "--gtest_color=", "--gtest_brief", "--gtest_output=")
_CATCH_VALUED = ("--reporter", "-r", "--out", "-o")


def _selects(kind: str, args: list[str]) -> bool:
    """Whether a CTest command's arguments only pick the executable's tests (as gtest_discover_tests
    and catch_discover_tests write them), so running its tests by name runs them as CTest would."""
    if kind == fmt.GTEST:
        return all(
            a.startswith(_GTEST_KEEP)
            or (a.startswith("--gtest_filter=") and not any(c in a[len("--gtest_filter=") :] for c in "*?:-"))
            for a in args
        )
    i = 0
    while i < len(args):
        a = args[i]
        if a in _CATCH_VALUED:
            i += 1  # its value
        elif not a.startswith("-") and _CATCH_FILTER.search(a):
            return False  # picks some tests by tag or pattern, or leaves some out: CTest's choice
        elif " " in a and a.split(" ", 1)[0] in _CATCH_VALUED:
            pass  # "--reporter junit", "--out dir/file": one argument each, as catch_discover_tests passes them
        elif a.startswith("-") and not a.startswith(tuple(f"{o}=" for o in _CATCH_VALUED if o.startswith("--"))):
            return False
        i += 1
    return True


def _parses(raw: bytes, key: str) -> bool:
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    return isinstance(data, dict) and key in data


def _why(res: RunResult) -> str:
    text = (res.stderr + b"\n" + res.stdout).decode("utf-8", "replace").strip()
    head = "it timed out or was stopped" if res.timed_out else f"exit {res.returncode}"
    return f"{head}: {text[-2000:]}" if text else head


def _broken(framework: str, exe: str, res: RunResult) -> TestCase:
    """An executable that could not list its tests: one broken test named after it (ADR-32)."""
    return TestCase(exe, framework, exe, None, exe, {"executable": exe}, f"listing failed ({_why(res)})")


def _no_report(cases: list[TestCase], res: RunResult) -> Iterator[TestResult]:
    why = "the run was stopped or timed out" if res.timed_out else f"the executable wrote no report ({_why(res)})"
    for c in cases:
        yield TestResult(c.id, "error", 0, f"No result: {why}.")


__all__ = ["CTestAdapter", "Catch2Adapter", "CppAdapter", "GoogleTestAdapter", "build_folder"]
