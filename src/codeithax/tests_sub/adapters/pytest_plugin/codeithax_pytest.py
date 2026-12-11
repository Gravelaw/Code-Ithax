"""A pytest plugin that Code-Ithax loads into the project's own interpreter (TEST-01, TEST-05, ADR-32).

It runs in the project's environment, so it imports nothing from Code-Ithax and only the standard
library. It writes one JSON object per line to the file named by ``CODEITHAX_PYTEST_OUT``:
``{"t": "item", ...}`` for each collected test, ``{"t": "error", ...}`` for a file that failed to
collect and ``{"t": "result", ...}`` for each finished test. Lines are flushed as they are written, so
the server can stream results while pytest runs.
"""

from __future__ import annotations

import json
import os
from typing import Any

_OUT = os.environ.get("CODEITHAX_PYTEST_OUT")
_IDS = os.environ.get("CODEITHAX_PYTEST_IDS")
_worker = False  # under pytest-xdist, workers report to the controller, which writes the results


def pytest_configure(config: Any) -> None:
    global _worker
    _worker = hasattr(config, "workerinput")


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
