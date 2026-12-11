"""Symbol history (HIST-01, HIST-04; ADR-38): walk the workspace's git history into ``state.db`` and read
one symbol's timeline back, across renames and moves.

The walk reads git objects only and runs nothing of the project, so it needs no workspace trust. A
commit read once is never read again: each walk goes on from where the last one stopped.
"""

from __future__ import annotations

from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.history.source import HistoryError
from codeithax.history.walker import Commit, first_parents, walk
from codeithax.index.indexer import default_adapters
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

WALK_LIMIT = 1000  # commits one walk reads when no limit is given
MAX_WALK_LIMIT = 100_000
BATCH = 50  # commits stored per transaction, so a cancelled walk keeps what it read


def check_limit(limit: int | None) -> int:
    if limit is None:
        return WALK_LIMIT
    if not 1 <= limit <= MAX_WALK_LIMIT:
        raise CodeIthaxError("bad_request", f"limit must be 1 to {MAX_WALK_LIMIT}")
    return limit


def walk_history(ws: Workspace, ctx: JobContext, limit: int) -> dict[str, Any]:
    """Read up to ``limit`` commits not read before, newest first, and store what each did to each
    symbol."""
    try:
        line = first_parents(ws.root)
    except HistoryError as e:
        raise JobFailed(str(e), "environment") from e
    forgotten = ws.store.keep_history([c.rev for c in line])  # commits rewritten or reset away since the last walk
    walked = ws.store.walked_commits()
    batch: list[Commit] = []
    commits = changes = 0

    def flush() -> None:
        ws.store.record_history(
            [(c.rev, c.parent, c.seq, c.time, c.author, c.message) for c in batch],
            [
                (ch.symbol_id, c.rev, ch.change, ch.old_symbol_id, ch.body_hash, ch.lines_added, ch.lines_removed)
                for c in batch
                for ch in c.changes
            ],
            now(),
        )
        batch.clear()

    try:
        for commit in walk(ws.root, default_adapters(), walked, limit, ctx.cancelled, line):
            batch.append(commit)
            commits += 1
            changes += len(commit.changes)
            if len(batch) >= BATCH:
                flush()
                ctx.progress(commits / limit, f"{commits} commits read")
    except HistoryError as e:
        raise JobFailed(str(e), "environment") from e
    finally:
        if batch:
            flush()
    return {
        "commits": commits,
        "changes": changes,
        "walked": len(walked) + commits,
        "forgotten": forgotten,
        "cancelled": ctx.cancelled(),
    }


def timeline(ws: Workspace, symbol_id: str, limit: int) -> dict[str, Any]:
    """One symbol's changes, newest first, followed back past renames and moves."""
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be 1 to 1000")
    rows = ws.store.symbol_history(symbol_id, limit)
    return {
        "symbol_id": symbol_id,
        "walked": ws.store.walked_count(),
        "items": [
            {
                "rev": r.rev,
                "time": r.rev_time,
                "author": r.author,
                "message": r.message,
                "change": r.change,
                "symbol_id": r.symbol_id,
                "old_symbol_id": r.old_symbol_id,
                "lines_added": r.lines_added,
                "lines_removed": r.lines_removed,
            }
            for r in rows
        ],
    }
