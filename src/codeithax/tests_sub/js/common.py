"""Shared parts of the Vitest, Jest and Mocha adapters (TEST-01, TEST-03, TEST-05).

The adapters return facts: the commands to run and parsers for what the runners write. They never
run anything themselves, so the caller decides trust (ADR-18) and limits (runner.limits).
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Any

from codeithax.lang.base import CoverageData, TestCase, TestResult

TITLE_SEP = " > "


@dataclass(frozen=True, slots=True)
class Command:
    """One runner invocation. `report` is the file the runner writes its JSON to (relative to
    the scratch folder the caller passes in), `coverage_dir` the folder for coverage-final.json.
    `env` is added to the caller's filtered environment: CI=true stops watch mode, prompts and
    snapshot writes in all three runners; NO_COLOR and FORCE_COLOR=0 keep colour codes out of
    the output that errors quote and that names a file which failed to load."""

    argv: list[str]
    cwd: Path
    report: Path | None = None
    coverage_dir: Path | None = None
    env: dict[str, str] = field(default_factory=lambda: {"CI": "true", "NO_COLOR": "1", "FORCE_COLOR": "0"})


def load_json(raw: bytes | str) -> Any:
    """Parse a report file. Raises ValueError when it is not JSON (a crashed runner)."""
    return json.loads(raw)


_DRIVE = re.compile(r"^/?([A-Za-z]):/")


def rel_path(path: str, root: PurePath) -> str | None:
    """The POSIX path of `path` relative to `root`, or None when it lies outside or in node_modules.
    Windows paths (`C:\\x`, `file:///C:/x`) compare with the drive letter in any case."""
    p = (path[7:] if path.startswith("file://") else path).replace("\\", "/")
    r = root.as_posix().replace("\\", "/")
    m, rm = _DRIVE.match(p), _DRIVE.match(r)
    if m:
        p = m.group(1).lower() + ":/" + p[m.end() :]
    if rm:
        r = rm.group(1).lower() + ":/" + r[rm.end() :]
    if m or p.startswith("/"):
        prefix = r.rstrip("/") + "/"
        if not p.startswith(prefix):
            return None
        p = p[len(prefix) :]
    rel = PurePosixPath(p)
    if "node_modules" in rel.parts or ".." in rel.parts:
        return None
    return rel.as_posix()


def test_id(file: str, titles: list[str] | tuple[str, ...]) -> str:
    """`test/a.test.ts::outer > inner > name`, stable across runs of the same source."""
    return f"{file}::{TITLE_SEP.join(titles)}"


# printf-style tokens (`%#` row index from 0, `%$` from 1, `%p` Jest's pretty-format) and
# `$name` / `${a.b}` interpolations that test.each fills in per row.
_EACH_TOKEN = re.compile(r"%[sdifjoOcp#$]|\$\{[^}]*\}|\$[A-Za-z_][\w.]*")


_JS_SPECIAL = re.compile(r"[\\^$.*+?()[\]{}|/]")


def js_escape(text: str) -> str:
    """Escape for a JavaScript RegExp, also valid in Python's `re`. Only syntax characters are
    escaped: an identity escape such as `\\#` is an error in a JavaScript `u`-flag pattern."""
    return _JS_SPECIAL.sub(lambda m: "\\" + m.group(0), text)


def _title_regex(title: str) -> str:
    """A regex for one title; test.each placeholders match any text, `%%` a literal `%`."""
    parts = []
    for chunk in title.split("%%"):
        pos, pieces = 0, []
        for m in _EACH_TOKEN.finditer(chunk):
            pieces.append(js_escape(chunk[pos : m.start()]) + ".*?")
            pos = m.end()
        pieces.append(js_escape(chunk[pos:]))
        parts.append("".join(pieces))
    return "%".join(parts)


def name_pattern(cases: list[TestCase] | list[list[str]], seps: tuple[str, ...] = (TITLE_SEP, " ")) -> str:
    """One anchored regex for the full names of the given tests (title lists). Runners join
    titles with " > " (Vitest 4+) or a space (Jest, Mocha, older Vitest): both are accepted."""
    sep = "(?:" + "|".join(js_escape(s) for s in seps) + ")"
    alts = []
    for c in cases:
        titles = titles_of(c) if isinstance(c, TestCase) else c
        alts.append(sep.join(_title_regex(t) for t in titles))
    return "^(?:" + "|".join(alts) + ")$"


def titles_of(case: TestCase) -> list[str]:
    return case.id.split("::", 1)[1].split(TITLE_SEP) if "::" in case.id else [case.name]


def split_failure(text: str) -> tuple[str, str | None]:
    """Split a failure message into the message and the stack (from the first `    at ` line)."""
    m = re.search(r"^\s+at ", text, re.MULTILINE)
    if not m:
        return text.strip(), None
    return text[: m.start()].strip(), text[m.start() :].rstrip() or None


STATUS = {
    "passed": "passed",
    "failed": "failed",
    "pending": "skipped",
    "skipped": "skipped",
    "todo": "skipped",
    "disabled": "skipped",
    "focused": "passed",
}


def assertion_results(data: dict[str, Any], root: Path) -> list[TestResult]:
    """Results from a Jest-shaped report (Jest `--json`, Vitest `--reporter=json`), one per test,
    plus an `error` result with the file as its ID for a file that failed to load."""
    out: list[TestResult] = []
    for suite in data.get("testResults", []):
        file = rel_path(str(suite.get("name", "")), root)
        if file is None:
            continue
        asserts = suite.get("assertionResults") or []
        if not asserts and suite.get("status") == "failed":
            msg, stack = split_failure(str(suite.get("message") or "test file failed to load"))
            out.append(TestResult(test_id=file, status="error", message=msg, stack=stack))
            continue
        for a in asserts:
            tid = test_id(file, [*a.get("ancestorTitles", []), a.get("title", "")])
            res = TestResult(
                test_id=tid,
                status=STATUS.get(str(a.get("status")), "error"),
                duration_ms=round(a.get("duration") or 0),
            )
            fails = a.get("failureMessages") or []
            if fails:
                res.message, res.stack = split_failure(str(fails[0]))
            out.append(res)
    return out


def make_case(framework: str, file: str, titles: list[str], line: int | None) -> TestCase:
    return TestCase(id=test_id(file, titles), framework=framework, file=file, line=line, name=titles[-1])


def istanbul_lines(data: dict[str, Any], root: Path) -> CoverageData:
    """Covered lines per file from an Istanbul `coverage-final.json` (all three runners write it).

    A line counts as covered when a statement that starts on it ran, as Istanbul's own line
    summary counts. V8 coverage put into Istanbul's form line by line (c8, Jest's v8 provider)
    makes every line a statement and counts a whole range as run, so a statement that starts
    inside a function the run never called is not covered, and nor is a line whose only code is
    the header of such a function (`export function f() {`, which the module's range holds), a
    blank line or a `//` comment line. A whole-line statement (line form) that starts inside such a
    function counts when the line holds code outside it (`}).concat([7]);` after an uncalled
    callback). Files outside `root` and in node_modules are dropped."""
    out: CoverageData = {}
    for key, entry in data.items():
        if not isinstance(entry, dict):
            continue
        file = rel_path(str(entry.get("path") or key), root)
        if file is None:
            continue
        smap = entry.get("statementMap") or {}
        counts = entry.get("s") or {}
        uncalled = _never_called(entry)
        source = _source_lines(root / file)
        lines: set[int] = set()
        for sid, loc in smap.items():
            start = _pos(loc.get("start") if isinstance(loc, dict) else None)
            if counts.get(sid, 0) <= 0 or start is None:
                continue
            inside = any(a <= start < b for a, b in uncalled)
            if inside and not (source is not None and _whole_line(loc, start)):
                continue
            if source is not None and not _has_code(source, start[0], uncalled):
                continue
            lines.add(start[0])
        if lines:
            out[file] = sorted(lines)
    return out


_Pos = tuple[int, int]
# What a line keeps once the functions never called are blanked out, and runs nothing: keywords that
# can come before a function or method header (JavaScript and TypeScript), and separators.
_NO_RUNTIME = re.compile(
    r"\b(?:export|default|async|static|get|set|public|private|protected|override|readonly|abstract|declare)\b|[;,]"
)


def istanbul_statements(data: dict[str, Any], root: Path) -> CoverageData:
    """Statement lines per file from the same report, run or not (TEST-07, ADR-39): the start line of
    every statement, on the same terms as `istanbul_lines` (a blank line or a `//` comment line holds
    none). With V8 coverage every line is a statement, so a function never called keeps its header
    and body lines here and none in the covered lines: they are the lines no test reached."""
    out: CoverageData = {}
    for key, entry in data.items():
        if not isinstance(entry, dict):
            continue
        file = rel_path(str(entry.get("path") or key), root)
        if file is None:
            continue
        source = _source_lines(root / file)
        lines: set[int] = set()
        for loc in (entry.get("statementMap") or {}).values():
            start = _pos(loc.get("start") if isinstance(loc, dict) else None)
            if start is not None and (source is None or _has_code(source, start[0], [])):
                lines.add(start[0])
        if lines:
            out[file] = sorted(lines)
    return out


def _pos(p: Any) -> _Pos | None:
    """A (line, column) position from Istanbul's {line, column}; a missing column counts as 0."""
    if not isinstance(p, dict):
        return None
    try:
        return int(p["line"]), int(p.get("column") or 0)
    except (KeyError, TypeError, ValueError):
        return None


def _whole_line(loc: Any, start: _Pos) -> bool:
    """A statement that V8 line-form coverage made of one whole line: from column 0 to the same line's
    end. Whether it ran is told by the line's text outside the functions never called."""
    end = _pos(loc.get("end")) if isinstance(loc, dict) else None
    return start[1] == 0 and end is not None and end[0] == start[0]


def _never_called(entry: dict[str, Any]) -> list[tuple[_Pos, _Pos]]:
    """The (start, end) spans of every function the run never called: nothing in one ran (a
    function nested in it cannot run either). A function with no call count is taken as called."""
    calls = entry.get("f") or {}
    out: list[tuple[_Pos, _Pos]] = []
    for fid, fn in (entry.get("fnMap") or {}).items():
        loc = fn.get("loc") if isinstance(fn, dict) else None
        if calls.get(fid, 1) != 0 or not isinstance(loc, dict):
            continue
        start, end = _pos(loc.get("start")), _pos(loc.get("end"))
        if start is not None and end is not None:
            out.append((start, end))
    return out


def _source_lines(path: Path) -> list[str] | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _has_code(source: list[str], line: int, uncalled: list[tuple[_Pos, _Pos]]) -> bool:
    """Whether `line` holds code outside the functions never called: not when it is blank, a `//`
    comment, or only the header of such a function with keywords before it (`export`, `default`,
    `async`, `static`, `get`, `set` and TypeScript's modifiers, as whole words): a declaration runs
    nothing; `const f = () => {` still assigns, and stays."""
    if not 1 <= line <= len(source):
        return True
    text = source[line - 1]
    if text.lstrip().startswith("//"):
        return False
    kept = list(text)
    for a, b in uncalled:
        if a[0] <= line <= b[0]:
            lo = a[1] if a[0] == line else 0
            hi = b[1] if b[0] == line else len(text)
            kept[lo:hi] = [" "] * len(kept[lo:hi])
    rest = "".join(kept)
    return bool(_NO_RUNTIME.sub("", rest.split("//")[0]).strip())


def package_json(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def uses(root: Path, package: str, configs: tuple[str, ...]) -> bool:
    """True when the project depends on `package` or has one of its config files."""
    pkg = package_json(root)
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps = pkg.get(section)
        if isinstance(deps, dict) and package in deps:
            return True
    if package in pkg:  # "jest": {...} or "mocha": {...} config keys
        return True
    return any((root / c).is_file() for c in configs)


class RunnerMissing(RuntimeError):
    """The project has no copy of the runner. Code-Ithax never installs or downloads one. A
    RuntimeError, as a run that cannot start is for the TestAdapter contract (ADR-32)."""


def bin_argv(root: Path, package: str, top: Path | None = None) -> list[str]:
    """`node <entry>` for the project's own copy of a runner (TEST-08): the nearest
    node_modules/<package> from `root` up to `top` (the workspace root, where workspaces hoist
    it), its entry point read from the `bin` of its package.json. Starting the entry with node,
    not the .bin shim, keeps cmd.exe out on Windows, where a `.cmd` shim would read `^ | % &`
    in a name filter as its own syntax. Raises RunnerMissing when no copy is found."""
    dirs = [root]
    if top is not None and root.is_relative_to(top):
        dirs += [p for p in root.parents if p.is_relative_to(top)]
    for d in dirs:
        pkg_dir = d / "node_modules" / package
        meta = package_json(pkg_dir)
        entry = meta.get("bin")
        if isinstance(entry, dict):
            entry = entry.get(package)
        if isinstance(entry, str) and (pkg_dir / entry).is_file():
            return ["node", str(pkg_dir / entry)]
    manager = package_manager(dirs)
    if manager == "yarn-pnp":
        raise RunnerMissing(
            f"{package}: this is a Yarn Plug'n'Play project with no node_modules; Code-Ithax runs the "
            "project's own runner from node_modules, so set `nodeLinker: node-modules` in .yarnrc.yml "
            "and run `yarn install`"
        )
    how = f"; install the project's packages with `{manager} install`" if manager else ""
    raise RunnerMissing(f"{package} is not installed in this project (node_modules/{package}){how}")


# Lockfiles by package manager, in the order they are checked in each folder.
_LOCKS = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("package-lock.json", "npm"), ("bun.lock", "bun"))


def package_manager(dirs: list[Path]) -> str | None:
    """The package manager of the nearest folder with a lockfile (``pnpm``, ``yarn``, ``npm`` or
    ``bun``), ``yarn-pnp`` for a Yarn Plug'n'Play install (``.pnp.cjs``), or None. Facts only: nothing
    is run."""
    for d in dirs:
        if (d / ".pnp.cjs").is_file():
            return "yarn-pnp"
        for lock, manager in _LOCKS:
            if (d / lock).is_file():
                return manager
    return None


def matches(case: TestCase, result_id: str, known: Collection[str] = ()) -> bool:
    """True when a reported test is `case` or one row of it, when `case` is a test.each template.
    A result that is itself a discovered test (`known`, the discovered IDs) is never a row of
    another: `adds %i` must not absorb a sibling `adds negative numbers`."""
    if result_id == case.id:
        return True
    if result_id in known:
        return False
    prefix = case.file + "::"
    rx = re.compile(name_pattern([titles_of(case)], seps=(TITLE_SEP,)))
    return result_id.startswith(prefix) and rx.match(result_id[len(prefix) :]) is not None


_RANK = {"error": 3, "failed": 2, "passed": 1, "skipped": 0}


def fold(a: TestResult, b: TestResult) -> TestResult:
    """Two results for one ID (test.each rows): the worst status and its failure, summed time."""
    worst = max((a, b), key=lambda r: _RANK.get(r.status, 3))
    return TestResult(a.test_id, worst.status, a.duration_ms + b.duration_ms, worst.message, worst.stack)


def select(results: list[TestResult], wanted: list[TestCase], known: Collection[str] = ()) -> list[TestResult]:
    """The results for the tests that were asked for, one each, in the order asked.

    A name filter reports the file's other tests as skipped, so those are dropped. A test.each
    template matches each of its rows: they fold into one result (the worst status, the summed
    duration, the first failure). A file that failed to load fails each of its tests, and a test
    the runner did not report at all is an `error`, so a crash never reads as a pass."""
    by_id = {r.test_id: r for r in results}
    out: list[TestResult] = []
    for case in wanted:
        hits = [by_id[case.id]] if case.id in by_id else [r for r in results if matches(case, r.test_id, known)]
        if not hits and case.file in by_id:  # the whole file failed to load
            broken = by_id[case.file]
            hits = [TestResult(case.id, "error", 0, broken.message, broken.stack)]
        if not hits:
            out.append(TestResult(case.id, "error", 0, f"No result: {case.framework} did not report this test."))
            continue
        worst = max(hits, key=lambda r: _RANK.get(r.status, 3))
        out.append(
            TestResult(
                test_id=case.id,
                status=worst.status,
                duration_ms=sum(r.duration_ms for r in hits),
                message=worst.message,
                stack=worst.stack,
            )
        )
    return out


# A source path with a line number in runner output: Vite's `File: /p/a.test.ts:1:0`, a stack
# frame `(/p/a.spec.js:1:7)`, Node's syntax error header `/p/a.spec.js:1`, or a file:// URL.
_SOURCE_AT = re.compile(r"(?:file://)?((?:/|[A-Za-z]:[\\/])[^\s()'\"]+?\.[cm]?[jt]sx?):\d+")


def failing_files(output: str, root: Path) -> list[str]:
    """The project files the runner output names, in order and once each, outside node_modules:
    first the file that failed to load, then those down its stack (the test file that imported
    it, when it is a source module)."""
    seen: list[str] = []
    for m in _SOURCE_AT.finditer(output):
        rel = rel_path(m.group(1), root)
        if rel is not None and rel not in seen:
            seen.append(rel)
    return seen
