"""A pytest plugin that Code-Ithax loads into the project's own interpreter (TEST-01, TEST-05, ADR-32).

It runs in the project's environment, so it imports nothing from Code-Ithax and only the standard
library. It writes one JSON object per line to the file named by ``CODEITHAX_PYTEST_OUT``:
``{"t": "item", ...}`` for each collected test, ``{"t": "error", ...}`` for a file that failed to
collect and ``{"t": "result", ...}`` for each finished test. Lines are flushed as they are written, so
the server can stream results while pytest runs.

When ``CODEITHAX_PYTEST_COVERAGE`` names a file, the plugin also measures per-test coverage with the
project's own coverage.py (imported only then): each test's setup, call and teardown run in a coverage
context named by its node id, and at the end the lines each test ran, per project file, are written to
that file (``.<worker id>`` added under pytest-xdist, one file per process) as
``{"tests": {node id: {file: [lines]}}}``, or ``{"error": ...}`` when coverage.py cannot be used. Code
that runs at import time is in no test's context and is left out. Test code (test files, conftest.py,
anything under a test or tests folder) and files outside the project folder are left out too.
"""

from __future__ import annotations

import json
import os
from typing import Any

_OUT = os.environ.get("CODEITHAX_PYTEST_OUT")
_IDS = os.environ.get("CODEITHAX_PYTEST_IDS")
_COV = os.environ.get("CODEITHAX_PYTEST_COVERAGE")
_worker = False  # under pytest-xdist, workers report to the controller, which writes the results
_cov: Any = None  # the coverage.Coverage measuring this process
_cov_out = ""
_test_files: set[str] = set()


def pytest_configure(config: Any) -> None:
    global _worker, _cov, _cov_out
    _worker = hasattr(config, "workerinput")
    if not _COV:
        return
    _cov_out = _COV + (f".{config.workerinput['workerid']}" if _worker else "")
    try:
        import coverage
    except ImportError:
        _write_cov({"error": "coverage.py is not installed in the project's environment"})
        return
    # sys.monitoring (coverage.py's default core on Python 3.14) reports a line once, to whichever test ran
    # it first, so a line two tests run would count for one only: trace every line, as contexts need.
    try:
        from coverage.tracer import CTracer  # noqa: F401
    except ImportError:
        os.environ["COVERAGE_CORE"] = "pytrace"
    else:
        os.environ["COVERAGE_CORE"] = "ctrace"
    root = str(config.rootpath)
    _cov = coverage.Coverage(data_file=None, source=[root], config_file=False, omit=_omit(root))
    _cov.start()


def _omit(root: str) -> list[str]:
    """Environments inside the project folder are not project code."""
    out = []
    for name in os.listdir(root):
        if os.path.isfile(os.path.join(root, name, "pyvenv.cfg")) or name in {"node_modules", "site-packages"}:
            out.append(os.path.join(root, name, "*"))
    return out


def _is_test_path(rel: str) -> bool:
    """Test code by the Python adapter's rule (``lang/python/adapter.py`` ``is_test_path``, which this
    file cannot import): ``test_*.py``, ``*_test.py``, ``conftest.py`` or anything under a ``test`` or
    ``tests`` folder, so fixtures and helpers are not code under test."""
    *folders, name = rel.split("/")
    stem = name.rsplit(".", 1)[0]
    return (
        stem.startswith("test_")
        or stem.endswith("_test")
        or stem == "conftest"
        or bool({"test", "tests"} & set(folders))
    )


def _write_cov(obj: dict[str, Any]) -> None:
    with open(_cov_out, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)


def pytest_runtest_logstart(nodeid: str, location: Any) -> None:
    if _cov is not None:
        _cov.switch_context(nodeid)


def pytest_unconfigure(config: Any) -> None:
    if _cov is None:
        return
    _cov.stop()
    data = _cov.get_data()
    root = str(config.rootpath)
    tests: dict[str, dict[str, list[int]]] = {}
    for path in data.measured_files():
        rel = _rel(path, root)
        if rel.startswith("../") or os.path.isabs(rel) or rel in _test_files or _is_test_path(rel):
            continue
        for line, contexts in data.contexts_by_lineno(path).items():
            for ctx in contexts:
                if ctx:  # "" is code that ran outside any test (at import time)
                    tests.setdefault(ctx, {}).setdefault(rel, []).append(line)
    for files in tests.values():
        for lines in files.values():
            lines.sort()
    _write_cov({"tests": tests})


def pytest_collection_modifyitems(session: Any, config: Any, items: list[Any]) -> None:
    """A long selection comes as a file of node ids, not on the command line."""
    if not _IDS:
        return
    with open(_IDS, encoding="utf-8") as fh:
        keep = set(json.load(fh))
    chosen = [i for i in items if i.nodeid in keep]
    config.hook.pytest_deselected(items=[i for i in items if i.nodeid not in keep])
    items[:] = chosen


def _emit(obj: dict[str, Any]) -> None:
    if not _OUT:
        return
    with open(_OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj) + "\n")


def _rel(path: str, root: str) -> str:
    try:
        rel = os.path.relpath(path, root)
    except ValueError:  # another drive on Windows
        return path.replace(os.sep, "/")
    return rel.replace(os.sep, "/")


def pytest_collection_finish(session: Any) -> None:
    root = str(session.config.rootpath)  # the adapter passes --rootdir, so node ids are relative to it too
    for item in session.items:
        path, line, _name = item.location
        spec = getattr(item, "callspec", None)
        params = {k: repr(v)[:200] for k, v in spec.params.items()} if spec is not None else {}
        full = getattr(item, "path", None)
        if type(item).__name__ != "DoctestItem":  # a doctest's file is the code it documents, not a test file
            _test_files.add(_rel(str(full), root) if full is not None else path.replace(os.sep, "/"))
        _emit(
            {
                "t": "item",
                "id": item.nodeid,
                "file": _rel(str(full), root) if full is not None else path.replace(os.sep, "/"),
                "line": None if line is None else line + 1,
                "name": item.name,
                "params": params,
            }
        )


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _emit({"t": "error", "id": report.nodeid, "message": str(report.longrepr)[-4000:]})


_pending: dict[str, dict[str, Any]] = {}


def pytest_runtest_logreport(report: Any) -> None:
    if _worker:
        return
    # One result per test, written when the test finishes: the call phase's outcome, or setup's when it
    # failed or skipped; a failing teardown turns any of them into ``error``.
    if report.when == "call" or (report.when == "setup" and not report.passed):
        status = "passed" if report.passed else "skipped" if report.skipped else "failed"
        if report.when == "setup" and report.failed:
            status = "error"
        _pending[report.nodeid] = _result(report, status)
    elif report.when == "teardown" and report.failed:
        first = _pending.get(report.nodeid)
        res = _result(report, "error")
        if first is not None and first["status"] == "failed":  # keep the test's own failure first
            res["message"] = f"{first['message']}; teardown: {res['message']}"
            res["stack"] = f"{first['stack']}\n\nteardown:\n{res['stack']}"
        res["duration_ms"] += first["duration_ms"] if first else 0
        _pending[report.nodeid] = res


def pytest_runtest_logfinish(nodeid: str, location: Any) -> None:
    if _cov is not None:
        _cov.switch_context("")
    if not _worker and nodeid in _pending:
        _emit(_pending.pop(nodeid))


def _result(report: Any, status: str) -> dict[str, Any]:
    message = None
    if not report.passed:
        crash = getattr(report.longrepr, "reprcrash", None)
        message = crash.message if crash is not None else str(report.longrepr)[-2000:]
    return {
        "t": "result",
        "id": report.nodeid,
        "status": status,
        "duration_ms": int(report.duration * 1000),
        "message": message,
        "stack": None if report.passed else str(report.longrepr)[-20000:],
    }
