"""Stats snapshots per commit and their trend (STATS-08, ADR-42)."""

from __future__ import annotations

from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import get_logger
from codeithax.history.source import HistoryError, open_source
from codeithax.services import stats, testing
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

log = get_logger("trend")


def head(ws: Workspace) -> str | None:
    """The workspace's HEAD commit; None outside git or before the first commit."""
    try:
        source = open_source(ws.root)
    except HistoryError:
        return None
    try:
        return source.head()
    except HistoryError:
        return None
    finally:
        source.close()


def metrics(ws: Workspace) -> dict[str, Any]:
    """What a snapshot keeps: application and test file and line totals, symbols, and the test stats."""
    project = stats.project_stats(ws.store)
    tests = testing.summary(ws, "")
    return {
        "app": project["app"],
        "tests": project["tests"],
        "symbols": sum(project["symbol_kinds"].values()),
        "test_counts": tests["tests"],
        "functions": tests["functions"],
        "tested": tests["tested"],
        "function_share": tests["function_share"],
        "line_share": tests["line_share"],
    }


def take(ws: Workspace, refresh: bool) -> str | None:
    """Snapshot the stats under the HEAD commit. A whole index pass (``refresh`` False) takes a commit's
    first snapshot; a test run or coverage run (``refresh`` True) replaces the metrics of a commit that
    already has one, as its results change the test counts at the same commit, and never takes the first,
    since the index may still be part way to that commit. Returns the commit, or None when there is none.
    A failure is logged, never raised: a snapshot must not fail the job that took it."""
    try:
        rev = head(ws)
        if rev is None or ws.store.has_snapshot(rev) != refresh:
            return rev
        with ws.store.snapshot():
            data = metrics(ws)
        ws.store.put_snapshot(rev, now(), data)
        return rev
    except Exception:  # a snapshot is a side effect of another job: never fail it
        log.warning("stats snapshot failed", exc_info=True)
        return None


def trend(ws: Workspace, limit: int) -> dict[str, Any]:
    """The newest ``limit`` snapshots, oldest first, one per commit (STATS-08)."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 1000")
    return {"items": [{"rev": rev, "taken_at": at, **data} for rev, at, data in ws.store.snapshots(limit)]}
