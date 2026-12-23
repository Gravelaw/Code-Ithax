"""Stats snapshots per commit and their trend (STATS-08, ADR-42)."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.mcp.lean import unpack
from codeithax.runner.jobs import JobContext
from codeithax.services.core import Services
from conftest import make_venv


def _git(root: Path, *args: str, date: str | None = None) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.invalid",
        "GIT_COMMITTER_NAME": "Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.invalid",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        **({"GIT_COMMITTER_DATE": date} if date else {}),
    }
    out = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip()


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _done(services: Services, wid: str, job: str) -> None:
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"


async def test_one_snapshot_per_commit_updated_by_test_runs(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    (root / ".gitignore").write_text(".venv/\n")
    make_venv(root)
    set_trusted(root, True)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    first = _git(root, "rev-parse", "HEAD")

    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    (snap,) = services.stats_trend(wid)["items"]
    assert snap["rev"] == first and snap["app"]["files"] == 1 and snap["tests"]["files"] == 1
    assert snap["test_counts"]["discovered"] == 0 and snap["symbols"] >= 3  # two modules, add, test_add
    _done(services, wid, services.start_index(wid)["job_id"])
    assert services.stats_trend(wid)["items"] == [snap]  # a commit seen before keeps its snapshot

    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    _done(services, wid, services.start_test_run(wid)["job_id"])
    (after_run,) = services.stats_trend(wid)["items"]  # the same commit, now with the run's results
    assert after_run["rev"] == first and after_run["test_counts"]["passed"] == 1
    assert after_run["function_share"] == 1.0 and after_run["taken_at"] == snap["taken_at"]

    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    (after_cov,) = services.stats_trend(wid)["items"]  # a coverage run refreshes it with the line share
    assert after_cov["line_share"] == 1.0 and after_run["line_share"] is None
    assert after_cov["taken_at"] == snap["taken_at"]  # the commit keeps the time it was first seen

    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
    _git(root, "commit", "-q", "-am", "second")
    _done(services, wid, services.start_index(wid)["job_id"])
    items = services.stats_trend(wid)["items"]
    assert [i["rev"] for i in items] == [first, _git(root, "rev-parse", "HEAD")]  # oldest first
    assert items[1]["app"]["code"] == items[0]["app"]["code"] + 2 and items[1]["function_share"] == 0.5
    assert services.stats_trend(wid, limit=1)["items"] == items[1:]
    with pytest.raises(CodeIthaxError) as e:
        services.stats_trend(wid, limit=0)
    assert e.value.code == "bad_request"

    from codeithax.mcp.server import LocalBackend, build_mcp

    res = await build_mcp(LocalBackend(services)).call_tool("get_stats_trend", {"workspace": wid, "limit": 5})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [i["rev"] for i in out["items"]] == [i["rev"] for i in items]

    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    token, port = "t" * 40, 47135
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.get(f"/api/v1/ws/{wid}/stats/trend", headers={"Authorization": f"Bearer {token}"}).json()
    assert [i["rev"] for i in got["items"]] == [i["rev"] for i in items]


def test_only_a_whole_pass_takes_a_first_snapshot(tmp_path: Path, services: Services) -> None:
    from codeithax.index.indexer import IndexReport

    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    ws = services.workspaces.get(wid)
    with ws.store.tx() as c:
        c.execute("DELETE FROM stats_snapshots")
    services._after_index(ws, IndexReport(cancelled=True))  # a cancelled whole pass
    services._after_index(ws, IndexReport(), full=False)  # a watcher pass over a few files
    assert services.stats_trend(wid)["items"] == []
    from codeithax.services import trend

    assert trend.take(ws, refresh=True) == _git(root, "rev-parse", "HEAD")  # a test run ends first
    assert services.stats_trend(wid)["items"] == []  # it refreshes only a commit a whole pass has seen
    services._after_index(ws, IndexReport())  # a whole pass
    assert [i["rev"] for i in services.stats_trend(wid)["items"]] == [_git(root, "rev-parse", "HEAD")]


def test_no_snapshot_outside_git_or_before_the_first_commit(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    assert services.stats_trend(wid)["items"] == []
    _git(root, "init", "-q")  # a repository with no commit yet
    _done(services, wid, services.start_index(wid)["job_id"])
    assert services.stats_trend(wid)["items"] == []


def test_a_failed_snapshot_never_fails_its_job(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import trend

    def broken(_ws: object) -> dict[str, object]:
        raise RuntimeError("no stats today")

    monkeypatch.setattr(trend, "metrics", broken)
    root = tmp_path / "proj"
    root.mkdir()
    (root / "test_a.py").write_text("def test_a():\n    pass\n")
    (root / ".gitignore").write_text(".venv/\n")
    make_venv(root)
    set_trusted(root, True)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "first")
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])  # each asserts the job ended done
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    _done(services, wid, services.start_test_run(wid)["job_id"])
    assert services.stats_trend(wid)["items"] == []


def _items(services: Services, wid: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = services.stats_trend(wid)["items"]
    return items


def _repo(root: Path, versions: list[dict[str, str]]) -> list[str]:
    """A repository with one commit per set of files written; their ids, oldest first."""
    root.mkdir()
    _git(root, "init", "-q")
    revs = []
    for i, files in enumerate(versions):
        for rel, text in files.items():
            (root / rel).write_text(text)
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", f"commit {i}")
        revs.append(_git(root, "rev-parse", "HEAD"))
    return revs


def test_reading_the_history_counts_the_commits_before_the_first_index(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    add = "def add(a, b):\n    return a + b\n"
    revs = _repo(
        root,
        [
            {"calc.py": "# sums\n\n" + add, "notes.txt": "not code\n"},
            {
                "calc.py": add + "\n\ndef sub(a, b):\n    return a - b\n",
                "test_calc.py": "def test_add():\n    pass\n",
                "made_pb2.py": "# Generated by a tool. DO NOT EDIT!\nX = 1\n",
            },
            {"more.py": add},
        ],
    )
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    (own,) = services.stats_trend(wid)["items"]
    assert services.stats_trend(wid)["uncounted"]  # the history was never read
    job = services.start_history_walk(wid)["job_id"]
    _done(services, wid, job)
    assert services.job_status(wid, job)["result"]["trend"] == 2
    first, second, last = services.stats_trend(wid)["items"]
    assert not services.stats_trend(wid)["uncounted"]
    assert [first["rev"], second["rev"], last] == [revs[0], revs[1], own]  # the indexed one stays as it was
    assert first["app"] == {"files": 1, "code": 2, "comment": 1, "blank": 1} and first["symbols"] == 2
    assert first["tests"] == {"files": 0, "code": 0, "comment": 0, "blank": 0}
    # Counted as the index counts: tests apart, generated files left out.
    assert second["app"]["files"] == 1 and second["app"]["code"] == 4 and second["tests"]["code"] == 2
    assert second["symbols"] == 5  # two modules, add, sub, test_add
    for snap in (first, second):  # nothing is known of tests that were never looked for
        assert [snap[k] for k in ("test_counts", "functions", "tested", "function_share", "line_share")] == [None] * 5
    assert first["taken_at"].startswith(_git(root, "show", "-s", "--format=%cs", revs[0])[:4])

    # The limit is over both kinds together, and keeps the newest.
    assert services.stats_trend(wid, limit=2)["items"] == [second, own]
    assert services.stats_trend(wid, limit=1)["items"] == [own]

    job = services.start_history_walk(wid)["job_id"]  # nothing new to count
    _done(services, wid, job)
    assert services.job_status(wid, job)["result"]["trend"] == 0 and len(services.stats_trend(wid)["items"]) == 3

    with services.workspaces.get(wid).store.tx() as c:  # read by a version that did not count them
        c.execute("DELETE FROM stats_snapshots WHERE scope='history'")
    assert services.stats_trend(wid)["uncounted"]
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert len(_items(services, wid)) == 3 and not services.stats_trend(wid)["uncounted"]

    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    token, port = "t" * 40, 47137
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.get(f"/api/v1/ws/{wid}/stats/trend", headers={"Authorization": f"Bearer {token}"}).json()
    assert [i["test_counts"] is None for i in got["items"]] == [True, True, False] and got["uncounted"] is False

    _git(root, "checkout", "-q", revs[1])  # indexed after all: its own snapshot stands for it
    _done(services, wid, services.start_index(wid)["job_id"])
    items = services.stats_trend(wid)["items"]
    assert sorted(i["rev"] for i in items) == sorted(revs)
    (real,) = [i for i in items if i["rev"] == revs[1]]
    assert real["test_counts"] is not None
    assert [real[k] for k in ("app", "tests", "symbols")] == [second[k] for k in ("app", "tests", "symbols")]


def test_a_long_history_is_counted_at_evenly_spaced_commits(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import trend

    monkeypatch.setattr(trend, "PAST_POINTS", 3)
    root = tmp_path / "proj"
    revs = _repo(root, [{"a.py": "x = 1\n" * (i + 1)} for i in range(8)])
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    _done(services, wid, services.start_history_walk(wid, limit=6)["job_id"])  # the newest six, the indexed one too
    counted = {i["rev"]: i["app"]["code"] for i in services.stats_trend(wid)["items"]}
    assert counted == {revs[7]: 8, revs[6]: 7, revs[4]: 5, revs[2]: 3}  # as far back as was read


def test_only_what_the_index_would_read_is_counted_and_a_dropped_commit_leaves_the_trend(
    tmp_path: Path, services: Services
) -> None:
    repo = tmp_path / "repo"
    (repo / "tests" / "app").mkdir(parents=True)  # the workspace: its own files are no tests for being in here
    revs = []
    for i, files in enumerate(
        [
            {"outside.py": "x = 1\n", "tests/app/a.py": "x = 1\n", "tests/app/old.py": "y = 1\ny = 2\n"},
            {"tests/app/a.py": "x = 1\nx = 2\n"},
            {"tests/app/.gitignore": "old.py\n"},
        ]
    ):
        if i == 0:
            _git(repo, "init", "-q")
        for rel, text in files.items():
            (repo / rel).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"commit {i}")
        revs.append(_git(repo, "rev-parse", "HEAD"))
    root = repo / "tests" / "app"
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    counted = [(i["rev"], i["app"]["files"], i["app"]["code"], i["tests"]["files"]) for i in _items(services, wid)]
    # old.py is still tracked, but ignored now, as the index has it.
    assert counted == [(revs[0], 1, 1, 0), (revs[1], 1, 2, 0), (revs[2], 1, 2, 0)]

    # The second commit is rewritten away: it leaves the trend at the next history read.
    _git(repo, "checkout", "-q", revs[0])
    (root / "b.py").write_text("z = 1\n")
    _git(repo, "add", "-A")
    late = datetime.now(UTC) + timedelta(hours=1)  # after the index: commit times count whole seconds
    _git(repo, "commit", "-q", "-m", "another second", date=late.isoformat())
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [i["rev"] for i in _items(services, wid)] == [revs[0], revs[2]]


def test_commits_made_after_a_first_index_on_another_branch_are_not_its_past(
    tmp_path: Path, services: Services
) -> None:
    root = tmp_path / "proj"
    (first,) = _repo(root, [{"a.py": "x = 1\n"}])
    _git(root, "checkout", "-q", "-b", "side")
    (root / "a.py").write_text("x = 2\n")
    _git(root, "commit", "-q", "-am", "side")
    side = _git(root, "rev-parse", "HEAD")
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    _git(root, "checkout", "-q", first)
    late = datetime.now(UTC) + timedelta(hours=1)
    for i in range(2):
        (root / "a.py").write_text(f"x = {i + 3}\n")
        _git(root, "commit", "-q", "-am", f"later {i}", date=late.isoformat())
    _done(services, wid, services.start_index(wid)["job_id"])
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [i["rev"] for i in _items(services, wid)] == [first, side, _git(root, "rev-parse", "HEAD")]


def test_a_history_with_nothing_older_than_the_first_index_has_nothing_uncounted(
    tmp_path: Path, services: Services
) -> None:
    root = tmp_path / "proj"
    (first,) = _repo(root, [{"a.py": "x = 1\n"}])
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    for i, when in enumerate([timedelta(hours=1), timedelta(days=-1)]):  # one made after it, one pulled in
        (root / "a.py").write_text(f"x = {i + 3}\n")
        _git(root, "commit", "-q", "-am", f"later {i}", date=(datetime.now(UTC) + when).isoformat())
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    trend = services.stats_trend(wid)
    assert [i["rev"] for i in trend["items"]] == [first] and trend["uncounted"] is False


@pytest.mark.parametrize("program", [False, True])
def test_a_commit_with_missing_objects_is_not_counted(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch, program: bool
) -> None:
    from codeithax.history import source
    from codeithax.services import trend

    if program:
        monkeypatch.setattr(trend, "open_source", lambda root: source._GitProgram(root, "forced"))
    root = tmp_path / "proj"
    revs = _repo(root, [{"a.py": "x = 1\n" * n, "b.py": "y = 1\n"} for n in (4, 3, 2)])
    oid = _git(root, "rev-parse", f"{revs[1]}:a.py")
    obj = root / ".git" / "objects" / oid[:2] / oid[2:]
    kept = obj.read_bytes()
    obj.chmod(0o600)
    obj.unlink()  # as in a clone made with --filter=blob:none
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [(i["rev"], i["app"]["code"]) for i in _items(services, wid)] == [(revs[0], 5), (revs[2], 3)]
    obj.write_bytes(kept)  # fetched since
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [(i["rev"], i["app"]["code"]) for i in _items(services, wid)] == [(revs[0], 5), (revs[1], 4), (revs[2], 3)]


@pytest.mark.parametrize("program", [False, True])
@pytest.mark.parametrize("folder", ["", "pkg"])
def test_a_commit_with_a_missing_folder_does_not_end_the_count(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch, program: bool, folder: str
) -> None:
    from codeithax.history import source
    from codeithax.services import trend

    if program:
        monkeypatch.setattr(trend, "open_source", lambda root: source._GitProgram(root, "forced"))
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    _git(root, "init", "-q")
    revs = []
    for n in (4, 3, 2):
        (root / "pkg" / "a.py").write_text("x = 1\n" * n)
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", f"{n} lines")
        revs.append(_git(root, "rev-parse", "HEAD"))
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [i["rev"] for i in _items(services, wid)] == revs
    ws = services.workspaces.get(wid)
    with ws.store.tx() as c:
        c.execute("DELETE FROM stats_snapshots WHERE scope='history'")
    oid = _git(root, "rev-parse", f"{revs[1]}:{folder}")
    obj = root / ".git" / "objects" / oid[:2] / oid[2:]
    obj.chmod(0o600)
    obj.unlink()  # as in a clone made with --filter=tree:0
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    assert [(i["rev"], i["app"]["code"]) for i in _items(services, wid)] == [(revs[0], 4), (revs[2], 2)]


def test_a_cancelled_count_keeps_no_part_of_a_commit(tmp_path: Path, services: Services) -> None:
    from codeithax.history.walker import first_parents
    from codeithax.services import trend

    class Ctx:
        """Cancelled once the first commit's three files and one of the second's were looked at."""

        looks = 0

        def progress(self, fraction: float, detail: str = "") -> None: ...

        def cancelled(self) -> bool:
            self.looks += 1
            return self.looks > 4

    root = tmp_path / "proj"
    revs = _repo(root, [{"a.py": "x = 1\n", "b.py": "x = 1\n", "c.py": "x = 1\n"}, {"a.py": "x = 2\n"}])
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_history_walk(wid)["job_id"])
    ws = services.workspaces.get(wid)
    with ws.store.tx() as c:
        c.execute("DELETE FROM stats_snapshots")
    assert trend.fill_past(ws, cast(JobContext, Ctx()), first_parents(ws.root)) == 1
    assert [(i["rev"], i["app"]["files"]) for i in _items(services, wid)] == [(revs[1], 3)]


def test_a_failed_count_never_fails_the_history_read(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import trend

    def broken(*_: object) -> None:
        raise RuntimeError("no counts today")

    root = tmp_path / "proj"
    _repo(root, [{"a.py": "x = 1\n"}, {"a.py": "x = 2\n"}])
    wid = str(services.open_workspace(root)["id"])
    monkeypatch.setattr(trend, "_past_metrics", broken)
    job = services.start_history_walk(wid)["job_id"]
    _done(services, wid, job)
    result = services.job_status(wid, job)["result"]
    assert result["trend"] == 0 and result["commits"] == 2 and services.stats_trend(wid)["items"] == []


def test_head_through_the_git_program(tmp_path: Path) -> None:
    from codeithax.history import source

    _git(tmp_path, "init", "-q")
    git = source._GitProgram(tmp_path, "forced")
    assert git.head() is None  # no commit yet
    (tmp_path / "a.txt").write_text("a\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "first")
    assert git.head() == _git(tmp_path, "rev-parse", "HEAD")
    git.close()
