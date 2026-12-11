"""What GoogleTest, Catch2 and CTest write, and the commands that make them write it (TEST-01,
TEST-03, TEST-05; architecture "Per-framework commands").

Facts only: these functions build argument lists and parse reports. They never run anything, so
the caller decides trust (ADR-18) and limits (runner.limits). Paths in the reports are absolute;
a test or covered file outside the project root is left out.

Test IDs are what a test runs by (ADR-32): ``<executable>::<Suite.Name>`` for GoogleTest,
``<executable>::<test name>`` for Catch2 and ``ctest::<name>`` for CTest, with the executable
relative to the project root, so one test source built into two executables gives two tests. A case
also keeps the executable in ``params["executable"]``; its file and line are where the test is
defined (the executable when that source lies outside the root).
"""

from __future__ import annotations

import json
import posixpath
import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any

from codeithax.lang.base import CoverageData, TestCase, TestResult

GTEST, CATCH2, CTEST = "googletest", "catch2", "ctest"


def rel(path: str, root: PurePath) -> str | None:
    """``path`` relative to ``root`` in POSIX form, or None when it lies outside (any OS's paths)."""
    p, r = posixpath.normpath(path.replace("\\", "/")), root.as_posix().rstrip("/") + "/"
    if len(p) > 1 and p[1] == ":" and len(r) > 1 and r[1] == ":":  # drive letters in any case
        p, r = p[0].lower() + p[1:], r[0].lower() + r[1:]
    if not p.startswith(r):
        return None
    out = p[len(r) :]
    return out if out and ".." not in out.split("/") else None


def _place(path: str, root: PurePath, base: PurePath | None) -> str | None:
    """A source path from ``__FILE__``, which may be relative to the build folder ``base``."""
    p = path.replace("\\", "/")
    absolute = p.startswith("/") or (len(p) > 1 and p[1] == ":")
    return rel(p if absolute or base is None or not p else f"{base.as_posix()}/{p}", root)


def _load(raw: bytes | str) -> Any:
    """Parse a report. Raises ValueError when it is not the JSON object a runner writes."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("not a report")
    return data


# GoogleTest ---------------------------------------------------------------------------------------


def gtest_list_args(report: Path) -> list[str]:
    return ["--gtest_list_tests", f"--gtest_output=json:{report}"]


def gtest_run_args(cases: Iterable[TestCase], report: Path) -> list[str]:
    """Run ``cases`` (all when empty). A filter is ``Suite.Name`` patterns joined by ``:``; ``*``
    and ``?`` are wildcards there, and a name never holds them, nor ``:`` or ``-``."""
    names = [c.name for c in cases]
    if not names:
        return [f"--gtest_output=json:{report}"]
    return [f"--gtest_filter={':'.join(names)}", "--gtest_also_run_disabled_tests", f"--gtest_output=json:{report}"]


def gtest_items(data: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    for suite in data.get("testsuites") or []:
        for item in suite.get("testsuite") or []:  # a filtered listing leaves empty suites
            yield f"{suite.get('name', '')}.{item.get('name', '')}", item


def parse_gtest_list(raw: bytes | str, root: Path, executable: str, base: Path | None = None) -> list[TestCase]:
    """The tests of one GoogleTest executable, counted from the suites (the listing's total is
    wrong under a filter). A source path relative to ``base`` (the build folder) is resolved there;
    a test whose source lies outside the root keeps the executable as file."""
    cases = []
    for name, item in gtest_items(_load(raw)):
        file = _place(str(item.get("file") or ""), root, base)
        params = {"executable": executable}
        if "value_param" in item:
            params["value_param"] = str(item["value_param"])
        if "type_param" in item:
            params["type_param"] = str(item["type_param"])
        line = item.get("line") if file is not None and isinstance(item.get("line"), int) else None
        where = file or executable
        cases.append(TestCase(f"{executable}::{name}", GTEST, where, line, name, params))
    return cases


_GTEST_SECONDS = re.compile(r"^([0-9.]+)s$")


def parse_gtest_results(raw: bytes | str, wanted: Collection[TestCase]) -> list[TestResult]:
    """One result per wanted test. A disabled test that did not run is skipped; a test the report
    lacks (the executable crashed before writing it) is an error, so a crash never reads as a pass."""
    by_name = {c.name: c for c in wanted}
    out: dict[str, TestResult] = {}
    for name, item in gtest_items(_load(raw)):
        case = by_name.get(name)
        if case is None:
            continue
        m = _GTEST_SECONDS.match(str(item.get("time", "")))
        ms = round(float(m.group(1)) * 1000) if m else 0
        failures = [str(f.get("failure", "")) for f in item.get("failures") or []]
        if failures:
            text = "\n".join(failures).strip()
            out[name] = TestResult(case.id, "failed", ms, _gtest_message(text), text or None)
        elif item.get("result") in ("SKIPPED", "SUPPRESSED") or item.get("status") == "NOTRUN":
            out[name] = TestResult(case.id, "skipped", ms)
        else:
            out[name] = TestResult(case.id, "passed", ms)
    return [out.get(c.name) or _missing(c) for c in wanted]


_LOCATION = re.compile(r"^(?:.*:\d+|unknown file)$")


def _gtest_message(text: str) -> str | None:
    """The first line of a failure that is not its ``file:line`` (``Expected equality of these
    values:``, ``C++ exception with description ...``)."""
    return next((ln.strip() for ln in text.splitlines() if ln.strip() and not _LOCATION.match(ln.strip())), None)


def _missing(case: TestCase) -> TestResult:
    return TestResult(case.id, "error", 0, "No result: the test executable stopped before reporting it.")


# Catch2 -------------------------------------------------------------------------------------------


def catch_list_args() -> list[str]:
    """The JSON listing goes to stdout: ``--out`` would also work, but stdout keeps old versions,
    which reject the reporter, from writing a half file."""
    return ["--list-tests", "--reporter", "json", "--verbosity", "high"]


def catch_spec(name: str) -> str:
    """A test spec for one test name: ``,`` and ``[`` start other specs, and a leading ``~`` or a
    ``*`` would change the match, so all of them are escaped with ``\\``. Catch2 matches names
    without regard to case, so ``Adds`` also selects ``adds``: a run that must hold one test alone
    checks its report for others."""
    return re.sub(r"([\\,\[\]*~\"])", r"\\\1", name)


def catch_run_args(cases: Iterable[TestCase], report: Path) -> list[str]:
    names = [catch_spec(c.name) for c in cases]
    return [*([",".join(names)] if names else []), "--reporter", f"json::out={report}"]


def parse_catch_list(raw: bytes | str, root: Path, executable: str, base: Path | None = None) -> list[TestCase]:
    data = _load(raw)
    cases = []
    for item in (data.get("listings") or {}).get("tests") or []:
        name = str(item.get("name", ""))
        loc = item.get("source-location") or {}
        file = _place(str(loc.get("filename") or ""), root, base)
        line = loc.get("line") if file is not None and isinstance(loc.get("line"), int) else None
        where = file or executable
        params = {"executable": executable}
        if item.get("tags"):
            params["tags"] = ",".join(str(t) for t in item["tags"])
        cases.append(TestCase(f"{executable}::{name}", CATCH2, where, line, name, params))
    return cases


def _failed_at(node: dict[str, Any], sections: list[str]) -> list[str]:
    """Where the failed assertions of one run are, as ``file:line (section > section)``."""
    found = []
    for child in node.get("path") or []:
        if child.get("kind") == "section":
            found += _failed_at(child, [*sections, str(child.get("name", ""))])
        elif child.get("kind") == "assertion" and child.get("status") is False:
            loc = child.get("source-location") or {}
            where = f"{Path(str(loc.get('filename', '?'))).name}:{loc.get('line', '?')}"
            found.append(f"{where} ({' > '.join(sections[1:])})" if len(sections) > 1 else where)
    return found


def parse_catch_results(raw: bytes | str, wanted: Collection[TestCase]) -> list[TestResult]:
    """One result per wanted test. Catch2's JSON holds no messages or durations: a failure names
    where its failed assertions are. A test that skipped and failed nothing is skipped."""
    by_name = {c.name: c for c in wanted}
    out: dict[str, TestResult] = {}
    for tc in ((_load(raw).get("test-run") or {}).get("test-cases")) or []:
        case = by_name.get(str((tc.get("test-info") or {}).get("name", "")))
        if case is None:
            continue
        totals = (tc.get("totals") or {}).get("assertions") or {}
        if totals.get("failed"):
            where = [w for run in tc.get("runs") or [] for w in _failed_at(run, [])]
            text = "Failed: " + ", ".join(where) if where else "Failed"
            out[case.name] = TestResult(case.id, "failed", 0, text)
        elif totals.get("skipped"):  # Catch2's rule: a skip and no failure, whatever passed before it
            out[case.name] = TestResult(case.id, "skipped", 0)
        else:
            out[case.name] = TestResult(case.id, "passed", 0)
    return [out.get(c.name) or _missing(c) for c in wanted]


def catch_ran(raw: bytes | str) -> list[str]:
    """The names of the tests a Catch2 run report holds."""
    tests = (_load(raw).get("test-run") or {}).get("test-cases") or []
    return [str((tc.get("test-info") or {}).get("name", "")) for tc in tests if isinstance(tc, dict)]


# CTest --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CTestEntry:
    name: str
    command: list[str]  # empty when the test is NOT_AVAILABLE in this configuration
    cwd: str | None
    file: str | None  # the CMake file that added it, relative to the root
    line: int | None
    env: tuple[str, ...] = ()  # its ENVIRONMENT property, NAME=value each
    special: tuple[str, ...] = ()  # properties that change how it runs or is judged (CTEST_SPECIAL)
    skip_code: int | None = None  # its SKIP_RETURN_CODE (catch_discover_tests sets 4: Catch2's own)
    skip_regex: tuple[str, ...] = ()  # its SKIP_REGULAR_EXPRESSION (gtest_discover_tests: GTEST_SKIP_REGEX)


# Set on a test, these make CTest's verdict differ from the executable's own report, run other tests
# first, or stop or leave out the test on CTest's own terms. SKIP_RETURN_CODE and SKIP_REGULAR_EXPRESSION
# are kept apart (``skip_code``, ``skip_regex``): the discovery helpers set them to what the framework
# reports itself, so what they mean depends on the framework.
CTEST_SPECIAL = (
    "WILL_FAIL",
    "PASS_REGULAR_EXPRESSION",
    "FAIL_REGULAR_EXPRESSION",
    "FIXTURES_REQUIRED",
    "ENVIRONMENT_MODIFICATION",
    "TIMEOUT",
    "REQUIRED_FILES",
)
GTEST_SKIP_REGEX = (r"\[  SKIPPED \]",)  # what gtest_discover_tests sets on every test
_CMAKE_FALSE = {"", "0", "OFF", "NO", "FALSE", "N", "IGNORE", "NOTFOUND"}


def _set(name: str, value: object) -> bool:
    """Whether a property is on: WILL_FAIL and DISABLED by CMake's truth rules, any other by being there."""
    if value is None:
        return False
    if name not in ("WILL_FAIL", "DISABLED"):
        return True
    if isinstance(value, bool):
        return value
    text = str(value).strip().upper()
    return text not in _CMAKE_FALSE and not text.endswith("-NOTFOUND")


def ctest_list_args() -> list[str]:
    return ["--show-only=json-v1"]


def ctest_run_args(names: Iterable[str], report: Path) -> list[str]:
    """Run tests by exact name (all when none), writing JUnit XML."""
    pattern = "|".join(re.escape(n) for n in names)
    return [*(["-R", f"^({pattern})$"] if pattern else []), "--output-junit", str(report)]


def parse_ctest_list(raw: bytes | str, root: Path) -> list[CTestEntry]:
    data = _load(raw)
    graph = data.get("backtraceGraph") or {}
    nodes, files = graph.get("nodes") or [], graph.get("files") or []
    out = []
    for t in data.get("tests") or []:
        file = line = None
        bt = t.get("backtrace")
        if isinstance(bt, int) and 0 <= bt < len(nodes):
            node = nodes[bt]
            if isinstance(node.get("file"), int) and node["file"] < len(files):
                file = rel(str(files[node["file"]]), root)
                line = node.get("line") if file is not None else None
        props = {p.get("name"): p.get("value") for p in t.get("properties") or []}
        cwd = props.get("WORKING_DIRECTORY")
        cmd = [str(a) for a in t.get("command") or []]
        raw_env = props.get("ENVIRONMENT") or []
        env = tuple(str(v) for v in (raw_env if isinstance(raw_env, list) else [raw_env]) if "=" in str(v))
        special = tuple(n for n in CTEST_SPECIAL if _set(n, props.get(n)))
        if _set("DISABLED", props.get("DISABLED")) and not any("DISABLED_" in a for a in cmd[1:]):
            special += ("DISABLED",)  # CTest skips it; gtest_discover_tests' own DISABLED_ tests run when asked
        code = props.get("SKIP_RETURN_CODE")
        skip = int(code) if isinstance(code, (int, str)) and str(code).lstrip("-").isdigit() else None
        regex = props.get("SKIP_REGULAR_EXPRESSION")
        regexes = tuple(str(r) for r in (regex if isinstance(regex, list) else [regex] if regex else []))
        out.append(
            CTestEntry(str(t.get("name", "")), cmd, str(cwd) if cwd else None, file, line, env, special, skip, regexes)
        )
    return out


def ctest_case(entry: CTestEntry) -> TestCase:
    return TestCase(f"ctest::{entry.name}", CTEST, entry.file or "", entry.line, entry.name)


def parse_junit(raw: bytes | str, wanted: Collection[TestCase]) -> list[TestResult]:
    """CTest's JUnit report: one result per wanted test (``status`` run, fail, disabled or
    notrun; ``<skipped>`` for a skip). A test the report lacks is an error."""
    try:
        top = ET.fromstring(raw)  # noqa: S314 - local file written by ctest
    except ET.ParseError as e:
        raise ValueError(str(e)) from e
    by_name = {c.name: c for c in wanted}
    out: dict[str, TestResult] = {}
    for tc in top.iter("testcase"):
        case = by_name.get(tc.get("name", ""))
        if case is None:
            continue
        try:
            ms = round(float(tc.get("time") or 0) * 1000)
        except ValueError:
            ms = 0
        failure = tc.find("failure")
        output = (tc.findtext("system-out") or "").strip()
        if failure is not None or tc.get("status") == "fail":
            msg = failure.get("message") if failure is not None else None
            out[case.name] = TestResult(case.id, "failed", ms, msg or "Failed", output[-4000:] or None)
        elif tc.find("skipped") is not None or tc.get("status") in ("disabled", "notrun"):
            out[case.name] = TestResult(case.id, "skipped", ms)
        else:
            out[case.name] = TestResult(case.id, "passed", ms)
    return [out.get(c.name) or _missing(c) for c in wanted]


# Coverage -----------------------------------------------------------------------------------------


def _keep(file: str | None, drop: Collection[str]) -> bool:
    return file is not None and file not in drop


def parse_lcov(
    text: str, root: Path, drop: Collection[str] = (), lines_of: dict[str, set[int]] | None = None
) -> CoverageData:
    """Covered lines from ``llvm-cov export -format=lcov`` (``SF:`` file, ``DA:line,count``);
    files outside the root and the files in ``drop`` (test sources) are left out. Every ``DA`` line,
    run or not, is added to ``lines_of`` (the lines a test could reach, ADR-39)."""
    cov: dict[str, set[int]] = {}
    file: str | None = None
    for line in text.splitlines():
        if line.startswith("SF:"):
            file = rel(line[3:].strip(), root)
        elif line.startswith("DA:") and _keep(file, drop):
            num, _, count = line[3:].partition(",")
            if num.isdigit() and lines_of is not None:
                lines_of.setdefault(file or "", set()).add(int(num))
            if num.isdigit() and count.split(",")[0].strip() not in ("", "0"):
                cov.setdefault(file or "", set()).add(int(num))
        elif line.startswith("end_of_record"):
            file = None
    return {f: sorted(lines) for f, lines in sorted(cov.items())}


def parse_gcov(
    raw: bytes | str, root: Path, drop: Collection[str] = (), lines_of: dict[str, set[int]] | None = None
) -> CoverageData:
    """Covered lines from ``gcov --json-format --stdout``: one JSON document per line, each for one
    data file; a source path is relative to that document's ``current_working_directory``. Every line
    gcov lists, run or not, is added to ``lines_of`` (ADR-39)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    cov: dict[str, set[int]] = {}
    for doc in text.splitlines():
        if not doc.strip():
            continue
        data = _load(doc)
        cwd = str(data.get("current_working_directory") or "")
        files = data.get("files") or []
        if not isinstance(files, list):
            raise ValueError("not a gcov report")
        for f in files:
            if not isinstance(f, dict) or not isinstance(f.get("lines") or [], list):
                raise ValueError("not a gcov report")
            name = str(f.get("file") or "")
            full = name if name.startswith("/") or (len(name) > 1 and name[1] == ":") else f"{cwd}/{name}"
            file = rel(full, root)
            if not _keep(file, drop):
                continue
            listed = [x for x in f.get("lines") or [] if isinstance(x, dict) and isinstance(x.get("line_number"), int)]
            if lines_of is not None and listed:
                lines_of.setdefault(file or "", set()).update(x["line_number"] for x in listed)
            hit = {x["line_number"] for x in listed if x.get("count")}
            if hit:
                cov.setdefault(file or "", set()).update(hit)
    return {f: sorted(lines) for f, lines in sorted(cov.items())}
