"""Tests (TEST-01, TEST-04, TEST-05, TEST-08): discover and run the project's tests with every test
framework it uses (pytest in its own environment; Vitest, Jest and Mocha with its own copies; GoogleTest,
Catch2 and CTest from its CMake build folder), store what
was found and each result, and stream results as ``tests.result`` events.

The workspace must be trusted (ADR-18): discovery imports the project's test modules. pytest and the C++
frameworks run in the workspace folder (ADR-32); the JavaScript ones also in projects below it (ADR-88).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import asdict, astuple, dataclass
from pathlib import Path
from typing import Any, Protocol

from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.ids import SymbolIdError, make_id
from codeithax.core.ws_settings import load_test_timeout
from codeithax.index.indexer import content_hash
from codeithax.lang.base import CoverageData, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.services import errors as errors_service
from codeithax.services.node_projects import NodeProjects, node_folders
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import TestInfo, TestRow, now
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter
from codeithax.tests_sub.cpp import ADAPTERS as CPP_ADAPTERS
from codeithax.tests_sub.cpp.build import CANNOT_START
from codeithax.tests_sub.cpp.build import build as cpp_build
from codeithax.tests_sub.js import ADAPTERS as JS_ADAPTERS
from codeithax.tests_sub.python_env import find_python

PYTEST = "pytest"
SUBPROJECT = "."
LAST = ("passed", "failed", "skipped", "error", "none")
NO_PYTHON = "no Python environment found for this project (.venv, venv, uv, Poetry, conda or python3)"
CPP = frozenset(cls.framework for cls in CPP_ADAPTERS)


class _Adapter(Protocol):
    framework: str

    def detect(self, project: SubProject) -> bool: ...
    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]: ...
    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]: ...
    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None: ...
    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None: ...


@dataclass(slots=True)
class _Framework:
    adapter: _Adapter
    project: SubProject


def symbol_for(nodeid: str) -> str | None:
    """The Python symbol a pytest node id names: ``tests/t.py::TestA::test_b[1]`` is
    ``py:tests/t.py:TestA.test_b``. A file on its own names no symbol."""
    file, _, rest = nodeid.partition("::")
    if rest.endswith("]") and "[" in rest:  # parameters may hold anything, "::" included
        rest = rest[: rest.index("[")]
    if not rest or not file.endswith(".py"):
        return None
    try:
        return make_id("py", file, rest.replace("::", "."))
    except SymbolIdError:  # a test outside the project folder (testpaths=../shared, say)
        return None


def frameworks(ws: Workspace) -> tuple[dict[str, _Framework | None], str | None]:
    """Every framework Code-Ithax can drive, by name, with its adapter (None when pytest has no Python
    environment to run in), and the Python environment found, for the job's result."""
    env = find_python(ws.root)
    found: dict[str, _Framework | None] = {
        PYTEST: _Framework(PytestAdapter(env.python), SubProject(ws.root, SUBPROJECT, "python")) if env else None
    }
    folders = node_folders(ws.root)
    for cls in JS_ADAPTERS:
        js = NodeProjects(cls, ws.root, folders)
        found[js.framework] = _Framework(js, SubProject(ws.root, SUBPROJECT, "node"))
    for cpp_cls in CPP_ADAPTERS:  # the build folder is found from the workspace folder (compile_commands.json)
        cpp = cpp_cls(ws.root)
        found[cpp.framework] = _Framework(cpp, SubProject(ws.root, SUBPROJECT, "cmake"))
    return found, f"{env.python} ({env.how})" if env else None


def _build_cpp(ws: Workspace, ctx: JobContext, names: Iterable[str]) -> str | None:
    """Build the project first when the job may run C++ tests (WS-02, ADR-36); the error if that fails.
    The C++ frameworks then keep their stored tests and fail (or give their chosen tests that error)."""
    if not CPP.intersection(names):
        return None
    try:
        ran = cpp_build(ws.root, RunOptions(cancelled=ctx.cancelled))
    except RuntimeError as e:
        return str(e)
    if ran:
        ctx.progress(0.0, "built: " + "; ".join(ran))
    return None


def _check_trust(ws: Workspace) -> None:
    if not ws.trusted:  # trust may have been withdrawn since the job was queued
        raise JobFailed("the workspace is no longer trusted", "untrusted")


def _failed(errors: dict[str, str]) -> JobFailed:
    """Cause ``environment`` when the only failure is a build program that is not there, else ``user_code``."""
    missing = set(errors) == {"build"} and errors["build"].startswith(CANNOT_START)
    return JobFailed("; ".join(f"{fw}: {why}" for fw, why in errors.items()), "environment" if missing else "user_code")


def _not_installed(known: Mapping[str, _Framework | None]) -> list[dict[str, str]]:
    """The folders below the workspace folder whose packages are not installed (ADR-88)."""
    return [
        {"framework": name, "folder": folder}
        for name, fw in known.items()
        for folder in (fw.adapter.not_installed if fw and isinstance(fw.adapter, NodeProjects) else ())
    ]


def _named(folders: Iterable[Mapping[str, str]]) -> str:
    return ", ".join(f"{n['folder']} ({n['framework']})" for n in folders)


def _nothing_runs(known: Mapping[str, _Framework | None]) -> JobFailed:
    """Why no framework can run: packages to install in the projects that need them, else no Python."""
    left = _named(_not_installed(known))
    return JobFailed(f"the packages of {left} are not installed" if left else NO_PYTHON, "environment")


def discover(ws: Workspace, ctx: JobContext) -> dict[str, Any]:
    """Discover with every framework the project uses. A framework it does not use has its tests
    removed; one whose discovery fails keeps what it found last, and the job fails naming it once the
    others are stored."""
    _check_trust(ws)
    known, python = frameworks(ws)
    built = _build_cpp(ws, ctx, known)
    errors: dict[str, str] = {"build": built} if built else {}
    used = {
        name: fw
        for name, fw in known.items()
        if fw is not None and not (built and name in CPP) and fw.adapter.detect(fw.project)
    }
    not_installed = _not_installed(known)
    if not used and known[PYTEST] is None and not built and not not_installed:
        raise JobFailed(NO_PYTHON, "environment")
    found: dict[str, dict[str, int]] = {}
    for name, fw in known.items():
        if fw is None or (built and name in CPP):
            continue  # no Python environment, or the build failed: what it found last stays
        cases: list[TestCase] = []
        if name in used:
            try:
                cases = fw.adapter.discover(fw.project, RunOptions(timeout_s=300, cancelled=ctx.cancelled))
            except (RuntimeError, OSError) as e:  # OSError: the runner's program (node) cannot start
                errors[name] = str(e)
            if ctx.cancelled():  # what a stopped listing found may be partial: every framework keeps its tests
                break
            if name in errors:
                continue
        # The tests of a project whose packages are gone stay, as those of any framework that cannot run do.
        js = fw.adapter if isinstance(fw.adapter, NodeProjects) and fw.adapter.not_installed else None
        kept = [_case(t) for t in ws.store.tests(name, limit=-1)[0] if js.left_out(t.runner_id)] if js else []
        rows = [
            TestRow(
                f"{name}:{c.id}",
                symbol_for(c.id) if name == PYTEST else None,
                c.id,
                c.file,
                c.line,
                c.params,
                "broken" if c.error else "runnable",
                c.error,
            )
            for c in [*cases, *kept]
        ]
        ws.store.replace_tests(name, SUBPROJECT, rows)
        if name in used:
            broken = sum(c.error is not None for c in cases)
            found[name] = {"tests": len(cases) - broken, "broken": broken}
        if ctx.cancelled():
            break
    with ws.index_lock:  # covers edges come only from tests that are still discovered (ADR-34)
        ws.store.relink_tests()
    if errors and not ctx.cancelled():
        if not_installed:  # a failed job keeps only its error, so it says this too
            errors["not looked for"] = f"{_named(not_installed)}, whose packages are not installed"
        raise _failed(errors)
    return {
        "frameworks": found,
        "python": python,
        "tests": sum(f["tests"] for f in found.values()),
        "broken": sum(f["broken"] for f in found.values()),
        "not_installed": not_installed,
    }


def run(ws: Workspace, ctx: JobContext, bus: EventBus, test_ids: list[str] | None) -> dict[str, Any]:
    """Run the given tests, or every test of every framework the project uses when ``test_ids`` is None;
    each result is stored and published as it comes. The run id is the job id.

    A framework that cannot run at all (no runner, a broken config) fails a full run, naming it, after the
    others have run; pytest without a Python environment is left out of a full run when another framework
    is used, and fails it with cause ``environment`` when none is. In a run of chosen tests, the chosen
    tests of a framework that cannot run are stored as ``error`` with the reason instead, as the adapters
    do for a test that never reports."""
    _check_trust(ws)
    known, python = frameworks(ws)
    plan: dict[str, list[TestCase]] = {}
    if test_ids is not None:
        found, _ = ws.store.tests(ids=test_ids, limit=max(len(test_ids), 1))
        for t in found:
            if t.state == "runnable":  # with its parameters: a C++ test names its executable there
                plan.setdefault(t.framework, []).append(_case(t))
        expected = sum(len(v) for v in plan.values())
        built = _build_cpp(ws, ctx, plan)
    else:
        built = _build_cpp(ws, ctx, known)
        plan = {
            n: []
            for n, fw in known.items()
            if fw is not None and not (built and n in CPP) and fw.adapter.detect(fw.project)
        }
        if not plan and not built and (known[PYTEST] is None or _not_installed(known)):
            raise _nothing_runs(known)
        expected = sum(ws.store.tests(n, limit=1)[1] for n in plan)
    started, counts, done = now(), dict.fromkeys(LAST[:4], 0), 0
    code_rev = ws.store.code_rev()  # the code these results are on (ADR-40)
    errors: dict[str, str] = {"build": built} if built and test_ids is None else {}
    opts = RunOptions(timeout_s=load_test_timeout(ws.root), cancelled=ctx.cancelled)
    failures: list[tuple[str, str | None, str]] = []  # (test ID, message, stack) of each failing test

    def record(test_id: str, status: str, ms: int, message: str | None, stack: str | None) -> None:
        nonlocal done
        done += 1
        # A result the adapter or the service made up for a test that never reported ("No result: ...":
        # stopped, timed out, could not start) says nothing about the code, so it never makes a test flaky.
        made_up = status == "error" and (message or "").startswith("No result")
        ws.store.record_test_result(
            ctx.job_id, test_id, status, ms, message, stack, started, None if made_up else code_rev
        )
        counts[status] = counts.get(status, 0) + 1
        if status in ("failed", "error") and stack and not made_up:
            failures.append((test_id, message, stack))
        bus.publish("tests.result", ws.id, run_id=ctx.job_id, test_id=test_id, status=status, duration_ms=ms)
        ctx.progress(min(done / max(expected, 1), 0.99), f"{done} tests finished")

    for name, chosen in plan.items():
        fw = known.get(name)
        reported: set[str] = set()
        try:
            if fw is None:  # pytest without a Python environment, or a framework this version no longer drives
                raise RuntimeError(NO_PYTHON if name == PYTEST else "no adapter for this framework")
            if built and name in CPP:  # chosen C++ tests after a failed build
                raise RuntimeError(built)
            remember = getattr(fw.adapter, "remember", None)
            if chosen and callable(remember):  # a fresh JS adapter: the stored discovery, broken files included
                remember(fw.project, [_case(t) for t in ws.store.tests(name, limit=-1)[0]])
            for r in fw.adapter.run(fw.project, chosen, opts):
                reported.add(r.test_id)
                record(f"{name}:{r.test_id}", r.status, r.duration_ms, r.message, r.stack)
        except (RuntimeError, OSError) as e:  # the run failed as a whole
            if chosen and not ctx.cancelled():
                for c in chosen:
                    if c.id not in reported:
                        record(f"{name}:{c.id}", "error", 0, f"No result: {name} could not run.", str(e)[-2000:])
            else:
                errors[name] = str(e)
        if ctx.cancelled():
            break
    captured = _capture(ws, ctx.job_id, bus, failures)
    if errors and not ctx.cancelled():  # stopped before a runner collected anything: cancelled, not failed
        raise _failed(errors)
    return {"frameworks": sorted(plan), "python": python, "counts": counts, "errors": captured}


def _capture(ws: Workspace, run_id: str, bus: EventBus, failures: list[tuple[str, str | None, str]]) -> int:
    """Store the errors of a run's failing tests (TRACE-01) and announce each; how many were stored."""
    stored = errors_service.capture_failures(ws, run_id, failures)
    for error_id, repeated in stored:
        bus.publish("error.traced", ws.id, error=error_id, repeated=repeated)
    return len(stored)


def _case(t: TestInfo) -> TestCase:
    error = (t.collect_error or "failed to collect") if t.state == "broken" else None
    return TestCase(t.runner_id, t.framework, t.file or "", t.line, params=t.params, error=error)


def _symbol_lines(ws: Workspace, data: CoverageData) -> tuple[list[tuple[str, list[int], float]], dict[str, str]]:
    """Covered lines by the innermost indexed symbol around each (a module holds lines outside its
    functions and classes), with the share of the symbol's lines they are, and each symbol's file. Lines
    in files the index does not have are dropped."""
    spans = ws.store.symbol_spans(data)
    hit: dict[str, set[int]] = {}
    size: dict[str, int] = {}
    where: dict[str, str] = {}
    for path, lines in data.items():
        syms = sorted(spans.get(path, []), key=lambda s: s[2] - s[1])  # smallest span first
        for line in lines:
            sid = next((s for s, a, b in syms if a <= line <= b), None)
            if sid is None:
                continue
            hit.setdefault(sid, set()).add(line)
            where[sid] = path
        for s, a, b in syms:
            size[s] = b - a + 1
    return [(s, sorted(ls), round(len(ls) / max(size[s], 1), 4)) for s, ls in sorted(hit.items())], where


def _on_disk(root: Path, paths: Iterable[str]) -> dict[str, bytes | None]:
    """The content hash of each file as it is now, as the index takes it; None for one that cannot be read."""
    out: dict[str, bytes | None] = {}
    for p in paths:
        try:
            out[p] = content_hash((root / p).read_bytes())
        except OSError:
            out[p] = None
    return out


def coverage(ws: Workspace, ctx: JobContext, test_ids: list[str] | None) -> dict[str, Any]:
    """Measure the coverage of the given tests, or of every test of every framework the project uses, and
    store each test's lines per symbol (TEST-03, ADR-34), and the calls the runs saw (ADR-35). A framework
    that measures a batch in one run does; the others run each test alone. A framework that cannot run
    fails the job after the others."""
    _check_trust(ws)
    known, python = frameworks(ws)
    stored = {t.id: t for t in ws.store.tests(limit=-1)[0] if t.state == "runnable"}
    plan: dict[str, list[TestCase]] = {}
    if test_ids is not None:
        for tid in test_ids:
            if tid in stored:
                plan.setdefault(stored[tid].framework, []).append(_case(stored[tid]))
        built = _build_cpp(ws, ctx, plan)
    else:
        built = _build_cpp(ws, ctx, known)
        plan = {
            n: []
            for n, fw in known.items()
            if fw is not None and not (built and n in CPP) and fw.adapter.detect(fw.project)
        }
        if not plan and not built and (known[PYTEST] is None or _not_installed(known)):
            raise _nothing_runs(known)
    known_tests = Counter(t.framework for t in stored.values())
    expected, done = sum(len(chosen) or known_tests[n] for n, chosen in plan.items()), 0

    def finished() -> None:
        nonlocal done
        done += 1
        ctx.progress(min(done / max(expected, 1), 0.99), f"{done} tests measured")

    opts = RunOptions(timeout_s=load_test_timeout(ws.root), cancelled=ctx.cancelled, on_test=finished)
    errors: dict[str, str] = {"build": built} if built else {}
    measured = links = calls = 0
    executable: dict[str, set[int]] = {}  # statement lines per file, joined across this job's frameworks
    for name, chosen in plan.items():
        fw = known.get(name)
        if built and name in CPP:
            continue  # the build failed: named once in the job's error
        try:
            if fw is None:
                raise RuntimeError(NO_PYTHON if name == PYTEST else "no adapter for this framework")
            mine = [_case(t) for t in stored.values() if t.framework == name]
            remember = getattr(fw.adapter, "remember", None)
            if callable(remember):
                remember(fw.project, [_case(t) for t in ws.store.tests(name, limit=-1)[0]])
            batch = fw.adapter.batch_coverage(fw.project, chosen, opts)
            if batch is None:  # one run per test
                batch = {}
                for case in chosen or mine:
                    if ctx.cancelled():
                        break
                    one = fw.adapter.run_with_coverage(fw.project, case, opts)
                    if one is not None:
                        batch[case.id] = one
                    finished()
            disk = _on_disk(ws.root, {p for data in batch.values() for p in data})
            for tid, data in batch.items():
                if f"{name}:{tid}" not in stored:  # collected since the last discovery: not a known test
                    continue
                found, where = _symbol_lines(ws, data)
                ws.store.replace_coverage(f"{name}:{tid}", ctx.job_id, found, {s: disk[p] for s, p in where.items()})
                measured, links = measured + 1, links + len(found)
            observed = getattr(fw.adapter, "observed_calls", None)
            seen = observed(fw.project) if callable(observed) else []
            if seen:  # calls that ran (ADR-35), with their files as the run saw them
                hashes = _on_disk(ws.root, {c.caller_file for c in seen} | {c.callee_file for c in seen})
                ws.store.record_calls(ctx.job_id, [astuple(c) for c in seen], {p: h for p, h in hashes.items() if h})
                calls += len(seen)
            statements_of = getattr(fw.adapter, "executable_lines", None)
            statements = statements_of(fw.project) if callable(statements_of) else {}
            for path, lines in statements.items():  # what a test could reach (ADR-39)
                executable.setdefault(path, set()).update(lines)
            if isinstance(fw.adapter, NodeProjects) and (why := fw.adapter.coverage_failure(chosen)):
                errors[name] = why  # one project could not measure: what the others gave is stored
        except (RuntimeError, OSError) as e:
            errors[name] = str(e)
        if ctx.cancelled():
            break
    if executable:  # one row per file: two frameworks measuring one file add up (a header in two programs)
        hashes = _on_disk(ws.root, executable)
        ws.store.record_executable(
            ctx.job_id, {p: sorted(ls) for p, ls in executable.items()}, {p: h for p, h in hashes.items() if h}
        )
    if measured or calls:
        with ws.index_lock:  # covers edges follow the stored coverage (ADR-34), as an index pass would
            ws.store.relink_tests()
    if errors and not ctx.cancelled():
        raise _failed(errors)
    return {"frameworks": sorted(plan), "python": python, "tests": measured, "links": links, "calls": calls}


def coverage_of(ws: Workspace, test_id: str) -> dict[str, Any]:
    """The lines one test ran in each symbol, from its last coverage run; ``stale`` when the symbol's file
    has changed since (the lines may have moved) or the index no longer has the symbol."""
    found, _ = ws.store.tests(ids=[test_id], limit=1)
    if not found:
        raise CodeIthaxError("unknown_test", f"no test {test_id}")
    rows = ws.store.coverage_of(test_id)
    run_id = ws.store.coverage_run(test_id)
    return {
        "test_id": test_id,
        "run_id": run_id,
        "measured": run_id is not None,
        "items": [
            {"symbol_id": s, "lines": lines, "line_ratio": ratio, "stale": stale} for s, lines, ratio, _, stale in rows
        ],
    }


def check_ids(ws: Workspace, test_ids: list[str]) -> None:
    if not 1 <= len(test_ids) <= 1000:
        raise CodeIthaxError("bad_request", "give 1 to 1000 test ids, or none to run every test")
    found, _ = ws.store.tests(ids=test_ids, limit=len(test_ids))
    missing = set(test_ids) - {t.id for t in found}
    if missing:
        raise CodeIthaxError("not_found", f"unknown test ids: {', '.join(sorted(missing)[:5])}")


def listing(ws: Workspace, last: str | None, limit: int, offset: int) -> dict[str, Any]:
    if last is not None and last not in (*LAST, "flaky"):
        raise CodeIthaxError("bad_request", f"last must be one of {', '.join((*LAST, 'flaky'))}")
    if not 1 <= limit <= 1000 or offset < 0:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000 and offset 0 or more")
    with ws.store.snapshot():
        items, total = ws.store.tests(last=last, limit=limit, offset=offset)
        linked = _links_by_test(ws, items)
        names: dict[str, str | None] = {}  # symbols shared between tests are looked up once

        def name_of(sid: str) -> str | None:
            if sid not in names:
                sym = ws.store.get_symbol(sid)
                names[sid] = sym.name if sym is not None else None
            return names[sid]

        out = [{**_item(t), "covers": _covers(linked[t.id], name_of)} for t in items]
    return {"total": total, "offset": offset, "items": out}


STATUS = ("failing", "passing", "not_run")  # worst first; a symbol with no link is untested


def _stands_for(t: TestInfo, at: dict[str, str] | None = None) -> list[str]:
    """The test symbols a discovered test is one of the tests of: its own symbol and each symbol around it
    (a test class stands for its tests). A test discovered before the index had its symbol was stored
    without one (replace_tests keeps only indexed ids): its node id still names it. A C++ test is the
    ``TEST`` (or ``TEST_CASE``) symbol at its file and line, from ``at`` (``_at_lines``)."""
    sid = t.symbol_id or (symbol_for(t.runner_id) if t.framework == PYTEST else (at or {}).get(t.id))
    if not sid:
        return []
    head, _, qual = sid.rpartition(":")
    parts = qual.split(".")
    return [f"{head}:{'.'.join(parts[:i])}" for i in range(1, len(parts) + 1)]


def _at_lines(ws: Workspace, tests: list[TestInfo]) -> dict[str, str]:
    """The symbol each C++ test is, by test id: the innermost indexed symbol, not a module, around the
    line its framework reports (the ``TEST(Suite, Name)`` macro line). Tests of other frameworks, and
    ones whose line is in no symbol (a CTest test's ``add_test`` in CMakeLists.txt), have none."""
    cpp = {cls.framework for cls in CPP_ADAPTERS}
    mine = [t for t in tests if t.framework in cpp and t.file and t.line]
    spans = ws.store.symbol_spans({t.file for t in mine if t.file})
    out: dict[str, str] = {}
    for t in mine:
        around = [(b - a, s) for s, a, b in spans.get(t.file or "", []) if a <= (t.line or 0) <= b]
        inner = min((x for x in around if not x[1].endswith(":<module>")), default=None)
        if inner is not None:
            out[t.id] = inner[1]
    return out


def _tests_by_source(
    ws: Workspace,
) -> tuple[dict[str, list[TestInfo]], dict[str, list[TestInfo]], dict[str, TestInfo]]:
    """Discovered tests by each test symbol they stand for (``_stands_for``), by file (a test module
    stands for every test in it), and by id."""
    by_symbol: dict[str, list[TestInfo]] = {}
    by_file: dict[str, list[TestInfo]] = {}
    every = ws.store.tests(limit=-1)[0]
    at = _at_lines(ws, every)
    for t in every:
        for sid in _stands_for(t, at):
            by_symbol.setdefault(sid, []).append(t)
        if t.file:
            by_file.setdefault(t.file, []).append(t)
    return by_symbol, by_file, {t.id: t for t in every}


def _linked(
    src: str, path: str, by_symbol: dict[str, list[TestInfo]], by_file: dict[str, list[TestInfo]]
) -> list[TestInfo]:
    """The discovered tests a linked test symbol stands for: itself, the tests of a test class, or every
    test of a test module's file."""
    return by_file.get(path, []) if src.endswith(":<module>") else by_symbol.get(src, [])


def _status(tests: list[TestInfo]) -> str:
    last = {t.last_status for t in tests}
    if last & {"failed", "error"}:
        return "failing"
    return "passing" if "passed" in last else "not_run"


def status_map(ws: Workspace) -> dict[str, Any]:
    """Test status per linked code symbol (VIEW-05 Tests filter): failing when any linked test's last
    result failed, passing when one passed and none failed, else not_run. Symbols left out are untested,
    also when their links stand for no discovered test."""
    by_symbol, by_file, tests = _tests_by_source(ws)
    linked: dict[str, list[TestInfo]] = {}
    for src, path, dst, _, how in ws.store.test_links():
        if how != "coverage":  # coverage is per test: from its rows below, never widened to a file
            linked.setdefault(dst, []).extend(_linked(src, path, by_symbol, by_file))
    for test_id, dst in ws.store.coverage_pairs():
        if test_id in tests:
            linked.setdefault(dst, []).append(tests[test_id])
    return {"symbols": {dst: _status(ts) for dst, ts in sorted(linked.items()) if ts}}  # no test found: untested


RANK = {"low": 1, "medium": 2, "high": 3}
_NAMES = {v: k for k, v in RANK.items()}


def tests_for(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    """The discovered tests linked to one symbol, each with the best confidence of its links and their
    types (static, naming, coverage)."""
    by_symbol, by_file, tests = _tests_by_source(ws)
    best: dict[str, tuple[int, TestInfo]] = {}
    types: dict[str, set[str]] = {}
    found = [(t, conf, how) for src, path, _, conf, how in ws.store.test_links(symbol_id) if how != "coverage"
             for t in _linked(src, path, by_symbol, by_file)]  # fmt: skip
    found += [(tests[tid], "high", "coverage") for tid, _ in ws.store.coverage_pairs(symbol_id) if tid in tests]
    for t, conf, how in found:
        if RANK[conf] > best.get(t.id, (0, t))[0]:
            best[t.id] = (RANK[conf], t)
        types.setdefault(t.id, set()).add(how)
    items = sorted(best.values(), key=lambda b: (b[1].file or "", b[1].line or 0, b[1].id))
    return {"items": [{**_item(t), "link_confidence": _NAMES[r], "link_types": sorted(types[t.id])} for r, t in items]}


TEST_STATES = (*STATUS, "untested")


def symbols_in_states(ws: Workspace, states: str) -> tuple[list[str], bool] | None:
    """The code symbols whose test status is one of ``states`` (comma-separated, ``untested`` for symbols
    no discovered test is linked to), as (symbol ids, exclude): with ``untested`` the ids are the tested
    symbols to leave out, else the ones to keep. None when ``states`` is empty (no filter)."""
    wanted = {s.strip() for s in states.split(",") if s.strip()}
    if not wanted:
        return None
    unknown = wanted - set(TEST_STATES)
    if unknown:
        first = sorted(unknown)[0]
        raise CodeIthaxError("bad_request", f"unknown test state {first!r}; one of {', '.join(TEST_STATES)}")
    tested: dict[str, str] = status_map(ws)["symbols"]
    if "untested" in wanted:
        return sorted(s for s, st in tested.items() if st not in wanted), True
    return sorted(s for s, st in tested.items() if st in wanted), False


def _links_by_test(ws: Workspace, tests: list[TestInfo]) -> dict[str, dict[str, tuple[int, set[str]]]]:
    """Per test: each code symbol it is linked to, with the link's best confidence rank and its link
    types. Links come from the test's own symbol, a test class around it, and its file's module (static
    and naming links), and from its own fresh coverage. The links are read once and looked up by source
    symbol and by module file, and the coverage of every test in ``tests`` in one batch."""
    at = _at_lines(ws, tests)
    by_src: dict[str, list[tuple[str, str, str]]] = {}
    by_module: dict[str, list[tuple[str, str, str]]] = {}
    for src, path, dst, conf, how in ws.store.test_links():
        if how == "coverage":
            continue
        by_src.setdefault(src, []).append((dst, conf, how))
        if src.endswith(":<module>"):
            by_module.setdefault(path, []).append((dst, conf, how))
    covered: dict[str, list[str]] = {}
    for test_id, dst in ws.store.coverage_pairs(test_ids=[t.id for t in tests]):
        covered.setdefault(test_id, []).append(dst)
    out: dict[str, dict[str, tuple[int, set[str]]]] = {}
    for t in tests:
        pairs = [p for src in set(_stands_for(t, at)) for p in by_src.get(src, ())]
        pairs += by_module.get(t.file, []) if t.file is not None else []
        pairs += [(dst, "high", "coverage") for dst in covered.get(t.id, ())]
        mine: dict[str, tuple[int, set[str]]] = {}
        for dst, conf, how in pairs:
            rank, types = mine.get(dst, (0, set()))
            mine[dst] = (max(rank, RANK[conf]), types | {how})
        out[t.id] = mine
    return out


def links_of(ws: Workspace, test_id: str) -> dict[str, Any]:
    """The code symbols one discovered test is linked to (the inverse of ``tests_for``), each with its
    best confidence and its link types."""
    found, _ = ws.store.tests(ids=[test_id], limit=1)
    if not found:
        raise CodeIthaxError("unknown_test", f"no test {test_id}")
    items = []
    for dst, (rank, types) in _links_by_test(ws, found)[test_id].items():
        sym = ws.store.get_symbol(dst)
        if sym is not None:
            items.append({**asdict(sym), "link_confidence": _NAMES[rank], "link_types": sorted(types)})
    items.sort(key=lambda i: (i["path"], i["start_line"], i["id"]))
    return {"test_id": test_id, "items": items}


COVERS_SHOWN = 2  # symbols named in a test's `covers`; the rest are counted


def _covers(linked: dict[str, tuple[int, set[str]]], name_of: Callable[[str], str | None]) -> dict[str, Any]:
    """What a test covers, for the Tests table: how many code symbols it is linked to, and the strongest
    few (best confidence, then most link types, then by ID), named."""
    first: list[dict[str, str]] = []
    for dst, _link in sorted(linked.items(), key=lambda kv: (-kv[1][0], -len(kv[1][1]), kv[0])):
        if len(first) == COVERS_SHOWN:
            break
        if (name := name_of(dst)) is not None:
            first.append({"id": dst, "name": name})
    return {"count": len(linked), "first": first}


def gaps(ws: Workspace, path_prefix: str, limit: int, offset: int) -> dict[str, Any]:
    """Coverage gaps (TEST-07): the functions and methods of application code under ``path_prefix`` that
    no discovered test is linked to (statically, by name or by fresh coverage), by path and line, with
    how many there are of each, so the tested share follows (STATS-05)."""
    if not 1 <= limit <= 1000 or offset < 0:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000 and offset 0 or more")
    prefix = path_prefix.strip("/")
    every = ws.store.code_functions(prefix)
    tested = status_map(ws)["symbols"]
    untested = [s for s in every if s.id not in tested]
    return {
        "path_prefix": prefix,
        "functions": len(every),
        "tested": len(every) - len(untested),
        "total": len(untested),
        "offset": offset,
        "items": [asdict(s) for s in untested[offset : offset + limit]],
    }


# A test's last result, worst first, as the Test map colours a function by its worst test.
_WORST = {"failed": 0, "error": 0, "skipped": 1, "passed": 2, "none": 3}


def test_map(ws: Workspace, path_prefix: str, limit: int) -> dict[str, Any]:
    """The Test map (spec "Graph pane modes"; TEST-02, TEST-03): the functions and methods of application
    code under ``path_prefix`` on one side, the discovered tests linked to them on the other, and the links
    between them with their best confidence and types (static, naming, coverage). At most ``limit``
    symbols, by path and line, and the tests linked to those; untested symbols are kept, with no link."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000")
    prefix = path_prefix.strip("/")
    every = ws.store.code_functions(prefix)
    shown = every[:limit]
    wanted = {s.id for s in shown}
    _, _, tests = _tests_by_source(ws)
    links: list[dict[str, Any]] = []
    for test_id, mine in _links_by_test(ws, list(tests.values())).items():
        for dst, (rank, types) in mine.items():
            if dst in wanted:
                links.append({"test_id": test_id, "symbol_id": dst, "confidence": _NAMES[rank], "types": sorted(types)})
    by_file = sorted({lk["test_id"] for lk in links}, key=lambda t: (tests[t].file or "", tests[t].line or 0, t))
    order = {t: i for i, t in enumerate(by_file)}

    # At most `limit` tests, but every shown symbol that has a test keeps one: first each symbol's worst
    # test by last result, so a cut never hides a failure (failed, error or broken, as the map colours a
    # file that fails to collect; then skipped, passed, not run; ties in file order; at most one per
    # symbol, so at most `limit`), then the rest in file order while there is room.
    def worst_first(t: str) -> tuple[int, int]:
        status = "failed" if tests[t].state == "broken" else tests[t].last_status or "none"
        return _WORST.get(status, len(_WORST)), order[t]

    first: dict[str, str] = {}
    for lk in links:
        if lk["symbol_id"] not in first or worst_first(lk["test_id"]) < worst_first(first[lk["symbol_id"]]):
            first[lk["symbol_id"]] = lk["test_id"]
    kept = set(first.values())
    for t in order:
        if len(kept) >= limit:
            break
        kept.add(t)
    linked = sorted(kept, key=order.__getitem__)
    return {
        "path_prefix": prefix,
        "functions": len(every),
        "truncated": len(every) > limit or len(order) > len(kept),
        "symbols": [asdict(s) for s in shown],
        "tests": [_item(tests[t]) for t in linked],
        "links": sorted((lk for lk in links if lk["test_id"] in kept), key=lambda lk: (lk["test_id"], lk["symbol_id"])),
    }


TEST_GROUPS = ("framework", "language", "folder")
_TS = (".ts", ".tsx", ".mts", ".cts")


def _language(framework: str, file: str) -> str:
    """A test's language: Python for pytest, C++ for the C++ frameworks, else TypeScript or JavaScript by
    the test file's suffix."""
    if framework == PYTEST:
        return "python"
    if framework in CPP:
        return "cpp"
    return "typescript" if file.endswith(_TS) else "javascript"


def _tally(rows: list[tuple[str, str, str | None, bool, str, int]]) -> dict[str, int]:
    """Tests by state (all discovered, runnable, broken), by last result (``none``: never ran) and flaky."""
    counts = dict.fromkeys((*LAST, "broken", "flaky", "runnable", "discovered"), 0)
    for _, state, last, flaky, _, n in rows:
        counts[last or "none"] = counts.get(last or "none", 0) + n
        counts["discovered"] += n
        if state in ("broken", "runnable"):
            counts[state] += n
        if flaky:
            counts["flaky"] += n
    return counts


def summary(ws: Workspace, path_prefix: str, group_by: str | None = None) -> dict[str, Any]:
    """Test stats for a folder or file (STATS-04, STATS-05): discovered tests by state, by last result and
    flaky (passed and failed on the same code, ADR-40), also per framework, language or folder when
    ``group_by`` says so; the share of application functions and methods a discovered test is linked to
    (as in ``gaps``); and, where a coverage run measured files that have not changed since, the share of
    their statement lines some test's fresh coverage holds (as in ``unreached``). A share is None when
    there is nothing to count. Folder groups are the folders one level below ``path_prefix``."""
    if group_by is not None and group_by not in TEST_GROUPS:
        raise CodeIthaxError("bad_request", f"group_by must be one of {', '.join(TEST_GROUPS)}")
    prefix = path_prefix.strip("/")
    rows = ws.store.test_counts(prefix)
    every = ws.store.code_functions(prefix)
    linked = status_map(ws)["symbols"]
    tested = sum(1 for s in every if s.id in linked)
    files = ws.store.unreached(prefix)
    executable = sum(len(set(statements)) for _, statements, _ in files)
    reached = sum(len(set(statements) & set(hit)) for _, statements, hit in files)
    out: dict[str, Any] = {
        "path_prefix": prefix,
        "tests": _tally(rows),
        "functions": len(every),
        "tested": tested,
        "function_share": round(tested / len(every), 4) if every else None,
        "measured_files": len(files),
        "executable": executable,
        "reached": reached,
        "line_share": round(reached / executable, 4) if executable else None,
    }
    if group_by is not None:
        depth = len(prefix.split("/")) + 1 if prefix else 1

        def key(framework: str, file: str) -> str:
            if group_by == "framework":
                return framework
            if group_by == "language":
                return _language(framework, file)
            return "/".join(file.split("/")[:-1][:depth])

        grouped: dict[str, list[tuple[str, str, str | None, bool, str, int]]] = {}
        for r in rows:
            grouped.setdefault(key(r[0], r[4]), []).append(r)
        out["groups"] = [{"key": k, "tests": _tally(v)} for k, v in sorted(grouped.items())]
    return out


def history(ws: Workspace, test_id: str, limit: int) -> dict[str, Any]:
    """One test's runs, newest first, and whether it is flaky (TEST-06, ADR-40)."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 1000")
    found, _ = ws.store.tests(ids=[test_id], limit=1)
    if not found:
        raise CodeIthaxError("unknown_test", f"no discovered test {test_id}")
    flaky, _ = ws.store.tests(ids=[test_id], last="flaky", limit=1)
    runs = [
        {"run_id": r, "status": st, "duration_ms": ms, "message": msg, "started_at": at, "code_rev": rev}
        for r, st, ms, msg, at, rev in ws.store.test_history(test_id, limit)
    ]
    return {"test_id": test_id, "flaky": bool(flaky), "runs": runs}


def unreached(ws: Workspace, path_prefix: str, limit: int, offset: int) -> dict[str, Any]:
    """Lines no test reaches (TEST-07, ADR-39): for each application file under ``path_prefix`` that a
    coverage run measured and that has not changed since, the statement lines no test's fresh coverage
    holds, by path, each grouped under the innermost function or method around it. Counts cover every
    measured file; ``items`` lists the files with lines left."""
    if not 1 <= limit <= 1000 or offset < 0:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000 and offset 0 or more")
    prefix = path_prefix.strip("/")
    files = ws.store.unreached(prefix)
    functions: dict[str, list[Any]] = {}
    for f in ws.store.code_functions(prefix):
        functions.setdefault(f.path, []).append(f)
    items, executable, reached = [], 0, 0
    for path, statements, hit in files:
        missing = sorted(set(statements) - set(hit))
        executable, reached = executable + len(statements), reached + len(statements) - len(missing)
        if not missing:
            continue
        around: dict[str, dict[str, Any]] = {}
        for line in missing:
            inner = min(
                (f for f in functions.get(path, []) if f.start_line <= line <= f.end_line),
                key=lambda f: f.end_line - f.start_line,
                default=None,
            )
            if inner is not None:
                entry = around.setdefault(
                    inner.id,
                    {"id": inner.id, "name": inner.name, "start_line": inner.start_line, "end_line": inner.end_line,
                     "missing": []},
                )  # fmt: skip
                entry["missing"].append(line)
        items.append(
            {"path": path, "executable": len(statements), "reached": len(statements) - len(missing),
             "missing": missing, "symbols": sorted(around.values(), key=lambda e: (e["start_line"], e["id"]))}
        )  # fmt: skip
    return {
        "path_prefix": prefix,
        "files": len(files),
        "executable": executable,
        "reached": reached,
        "total": len(items),
        "offset": offset,
        "items": items[offset : offset + limit],
    }


def _item(t: TestInfo) -> dict[str, Any]:
    return {
        "id": t.id, "symbol_id": t.symbol_id, "framework": t.framework, "file": t.file, "line": t.line,
        "params": t.params, "state": t.state, "collect_error": t.collect_error, "last_status": t.last_status,
        "last_duration_ms": t.last_duration_ms, "last_message": t.last_message, "last_run_at": t.last_run_at,
    }  # fmt: skip
