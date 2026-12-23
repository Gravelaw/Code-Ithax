"""Stats snapshots per commit and their trend (STATS-08, ADR-42)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.core.logging import get_logger
from codeithax.history.source import CommitInfo, GitSource, HistoryError, blob_limit, open_source
from codeithax.history.walker import folder_prefix
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import adapter_for, default_adapters
from codeithax.runner.jobs import JobContext
from codeithax.services import stats, testing
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

log = get_logger("trend")

PAST = "history"  # the scope of snapshots counted from git, which a real one of the same commit stands before
PAST_POINTS = 30  # commits from before the first real snapshot that one history read counts, at most

_Counts = tuple[bool, int, int, int, int]  # is a test file; code, comment and blank lines; symbols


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


class _Missing(Exception):
    """An object of the commit is not here (a partial clone): what is left would give false totals."""


def fill_past(ws: Workspace, ctx: JobContext, line: list[CommitInfo]) -> int:
    """Count the code of commits from before the first snapshot, so the trend does not start at the first
    index (STATS-08, ADR-42 addendum): up to ``PAST_POINTS`` of the commits a history read has been through,
    evenly spaced on ``line`` (HEAD's first-parent line, newest first). Each file version is parsed once.
    Only objects of the repository are read, so nothing is known of a commit's tests: those stay unknown.
    Returns how many commits were counted. A failure is logged and never fails the job, as in ``take``."""
    done = 0
    try:
        seen = ws.store.snapshot_revs()
        first = max((i for i, c in enumerate(line) if c.rev in seen), default=-1)
        walked = ws.store.walked_commits()
        # The first index may have been on another branch: what was committed after it is not its past.
        since = ws.store.first_snapshot_at() or now()
        past = [c for c in line[first + 1 :] if c.rev in walked and c.time < since]
        picks = past[:: -(-len(past) // PAST_POINTS) or 1]
        if past and picks[-1] is not past[-1]:
            picks[-1] = past[-1]  # the oldest one read is where the trend starts
        have = ws.store.snapshot_revs(PAST)
        todo = [c for c in picks if c.rev not in have]
        if not todo:
            return 0
        source = open_source(ws.root)
        try:
            prefix, rules = folder_prefix(ws.root, source), IgnoreRules(ws.root)
            counted: dict[tuple[str, str], _Counts | None] = {}
            for i, commit in enumerate(todo):
                ctx.progress(i / len(todo), f"Counting the code of {len(todo)} earlier commits, for the trend")
                try:
                    data = _past_metrics(source, commit.rev, prefix, rules, counted, ctx)
                except _Missing:
                    continue  # counted at a later read, once its objects are here
                if data is None:
                    break
                ws.store.put_snapshot(commit.rev, commit.time, data, PAST)
                done += 1
        finally:
            source.close()
    except Exception:  # a side effect of the history read: never fail it
        log.warning("the trend could not be filled in from history", exc_info=True)
    return done


def _past_metrics(
    source: GitSource,
    rev: str,
    prefix: str,
    rules: IgnoreRules,
    counted: dict[tuple[str, str], _Counts | None],
    ctx: JobContext,
) -> dict[str, Any] | None:
    """The part of ``metrics`` that a commit's files alone give; None when cancelled part way. ``counted``
    keeps each file version's counts for the next commit. Raises ``_Missing`` when part of it is not here."""
    totals = {side: {"files": 0, "code": 0, "comment": 0, "blank": 0} for side in ("app", "tests")}
    symbols = 0
    adapters = default_adapters()
    try:
        tree = source.tree(rev)
    except HistoryError as e:
        raise _Missing from e
    if tree is None:
        raise _Missing
    for path, oid in tree.items():
        if ctx.cancelled():
            return None
        rel = path[len(prefix) :]
        if not oid or not path.startswith(prefix):
            continue
        if (rel, oid) not in counted:
            ad = adapter_for(Path(rel).name, adapters)
            wanted = ad is not None and not rules.ignored(rel)
            src = source.blob(oid, blob_limit(rel)) if wanted else None
            if wanted and src is None and not source.has(oid):
                raise _Missing
            counted[rel, oid] = None
            if ad and src is not None:
                try:
                    facts = ad.extract(rel, src)
                    ids = {make_id(facts.lang, rel, d.qualname, d.overload) for d in facts.definitions}
                except Exception:  # adapters must not raise; one bad file never stops the count
                    log.exception("trend: a version of %s could not be read", rel)
                else:
                    if not facts.is_generated:
                        lines = facts.loc_code, facts.loc_comment, facts.loc_blank
                        counted[rel, oid] = facts.is_test_file, *lines, len(ids)
        if (found := counted[rel, oid]) is None:
            continue
        side = totals["tests" if found[0] else "app"]
        for key, n in zip(side, (1, *found[1:4]), strict=True):
            side[key] += n
        symbols += found[4]
    return {**totals, "symbols": symbols}


def trend(ws: Workspace, limit: int) -> dict[str, Any]:
    """The newest ``limit`` snapshots, oldest first, one per commit (STATS-08): those counted from history,
    which are all older than the first index and say nothing of tests, then the index's own. ``uncounted`` says
    that a history read would look for such commits: none was asked for yet, or none since they are counted."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 1000")
    own = ws.store.snapshots(limit)
    revs = {rev for rev, _, _ in own}
    unknown = dict.fromkeys(("test_counts", "functions", "tested", "function_share", "line_share"))
    past = [(rev, at, {**unknown, **data}) for rev, at, data in ws.store.past_snapshots(limit) if rev not in revs]
    rows = [*past, *own][-limit:]
    return {
        "items": [{"rev": rev, "taken_at": at, **data} for rev, at, data in rows],
        "uncounted": ws.store.walked_count() == 0 or ws.store.past_uncounted(),
    }
