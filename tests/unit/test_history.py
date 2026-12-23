"""Symbol history (HIST-01, HIST-04; ADR-38): the pygit2 walker, the history.walk job and the timeline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.history import source, walker
from codeithax.history.source import HistoryError, open_source
from codeithax.history.walker import walk
from codeithax.index.indexer import default_adapters
from codeithax.mcp.lean import unpack
from codeithax.runner.jobs import JobContext
from codeithax.services import history
from codeithax.services.core import Services

ADD = "def add(a, b):\n    total = a + b\n    return total\n"
SUB = "def sub(a, b):\n    diff = a - b\n    return diff\n"


class Repo:
    """A SHA-1 git repository with one commit per step, a second apart."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = pygit2.init_repository(str(root))
        self.time = 1_700_000_000

    def commit(self, message: str, files: dict[str, str | None]) -> str:
        for name, text in files.items():
            path = self.root / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        index = self.repo.index
        index.add_all()
        for name, text in files.items():
            if text is None and name in index:
                index.remove(name)
        index.write()
        self.time += 1
        who = pygit2.Signature("Dev", "dev@example.invalid", self.time, 0)
        parents = [] if self.repo.head_is_unborn else [self.repo.head.target]
        oid = self.repo.create_commit("HEAD", who, who, message + "\n\nbody", index.write_tree(), parents)
        return str(oid)

    def snapshot(self, message: str, files: dict[str, str], parents: list[str], ref: str | None, when: int) -> str:
        """A commit of exactly ``files``, made in git's object store only (for branches and merges)."""
        index = pygit2.Index()
        for name, text in files.items():
            index.add(pygit2.IndexEntry(name, self.repo.create_blob(text.encode()), pygit2.enums.FileMode.BLOB))
        who = pygit2.Signature("Dev", "dev@example.invalid", when, 0)
        tree = index.write_tree(self.repo)
        return str(self.repo.create_commit(ref, who, who, message, tree, [pygit2.Oid(hex=p) for p in parents]))


def _changes(root: Path, walked: set[str] | None = None, limit: int = 100) -> list[tuple[str, str, str, str | None]]:
    out = []
    for c in walk(root, default_adapters(), walked or set(), limit):
        out += [(c.message, ch.change, ch.symbol_id, ch.old_symbol_id) for ch in c.changes]
    return out


def test_a_commit_tells_what_it_did_to_each_symbol(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("second", {"calc.py": ADD + "\n\n" + SUB})
    r.commit("change sub", {"calc.py": ADD + "\n\n" + SUB.replace("a - b", "b - a")})
    r.commit("drop sub", {"calc.py": ADD})
    r.commit("readme only", {"README.md": "hi\n"})
    assert _changes(tmp_path) == [
        ("drop sub", "deleted", "py:calc.py:sub", None),
        ("change sub", "modified", "py:calc.py:sub", None),
        ("second", "added", "py:calc.py:sub", None),
        ("first", "added", "py:calc.py:add", None),
    ]


def test_renames_and_moves_are_one_symbol(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD + "\n\n" + SUB})
    r.commit("rename", {"calc.py": ADD.replace("def add", "def plus") + "\n\n" + SUB})
    r.commit("move", {"calc.py": ADD.replace("def add", "def plus"), "ops.py": SUB})
    r.commit("rename file", {"ops.py": None, "minus.py": SUB})
    edited = SUB.replace("def sub", "def minus").replace("    return diff", "    diff = diff * 1\n    return diff")
    r.commit("rename and edit", {"minus.py": edited})
    got = _changes(tmp_path)
    assert got[:4] == [
        ("rename and edit", "renamed", "py:minus.py:minus", "py:minus.py:sub"),
        ("rename file", "moved", "py:minus.py:sub", "py:ops.py:sub"),
        ("move", "moved", "py:ops.py:sub", "py:calc.py:sub"),
        ("rename", "renamed", "py:calc.py:plus", "py:calc.py:add"),
    ]


def test_unlike_symbols_are_not_paired(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("replace", {"calc.py": "def other(x):\n    if x:\n        print(x, x, x)\n    return [x] * 9\n"})
    assert _changes(tmp_path, limit=1) == [
        ("replace", "added", "py:calc.py:other", None),
        ("replace", "deleted", "py:calc.py:add", None),
    ]


def test_walked_commits_are_not_read_again_and_limit_counts_new_ones(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    first = r.commit("first", {"calc.py": ADD})
    second = r.commit("second", {"calc.py": ADD + "\n\n" + SUB})
    assert [c.rev for c in walk(tmp_path, default_adapters(), set(), 1)] == [second]
    assert [c.rev for c in walk(tmp_path, default_adapters(), {second}, 1)] == [first]


def test_a_workspace_in_a_subfolder_sees_its_own_paths(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"app/calc.py": ADD, "other/x.py": SUB})
    assert _changes(tmp_path / "app") == [("first", "added", "py:calc.py:add", None)]


def test_no_repository_is_a_history_error(tmp_path: Path) -> None:
    with pytest.raises(HistoryError):
        list(walk(tmp_path, default_adapters(), set(), 1))


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _walk(services: Services, wid: str, limit: int | None = None) -> dict[str, object]:
    job = services.start_history_walk(wid, limit)["job_id"]
    services.jobs.wait(job, timeout=60)
    status = services.job_status(wid, job)
    assert status["state"] == "done", status
    return dict(status["result"])


def test_the_timeline_follows_a_symbol_back_past_renames_and_moves(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD + "\n\n" + SUB})
    r.commit("edit", {"calc.py": ADD + "\n\n" + SUB.replace("a - b", "b - a")})
    r.commit("move", {"calc.py": ADD, "ops.py": SUB.replace("a - b", "b - a")})
    r.commit("rename", {"ops.py": SUB.replace("a - b", "b - a").replace("def sub", "def minus")})
    r.commit("new sub", {"calc.py": ADD + "\n\n" + SUB})  # a new symbol under the old ID
    wid = str(services.open_workspace(tmp_path)["id"])  # never trusted: the walk runs no project code
    assert services.get_history(wid, "py:ops.py:minus") == {"symbol_id": "py:ops.py:minus", "walked": 0, "items": []}
    assert _walk(services, wid, 2) == {
        "trend": 2,
        "commits": 2,
        "changes": 2,
        "walked": 2,
        "forgotten": 0,
        "cancelled": False,
    }
    assert _walk(services, wid)["commits"] == 3
    hist = services.get_history(wid, "py:ops.py:minus")
    assert hist["walked"] == 5
    assert [(i["message"], i["change"], i["symbol_id"]) for i in hist["items"]] == [
        ("rename", "renamed", "py:ops.py:minus"),
        ("move", "moved", "py:ops.py:sub"),
        ("edit", "modified", "py:calc.py:sub"),
        ("first", "added", "py:calc.py:sub"),
    ]
    first = hist["items"][-1]
    assert first["author"] == "Dev" and first["time"] == "2023-11-14T22:13:21+00:00"
    assert (first["lines_added"], first["lines_removed"]) == (3, 0)
    assert hist["items"][2]["lines_added"] == 1 and hist["items"][2]["lines_removed"] == 1
    newer = services.get_history(wid, "py:calc.py:sub")["items"]
    assert [i["message"] for i in newer] == ["new sub"]  # the old sub's rows are minus's
    assert _walk(services, wid)["commits"] == 0
    assert len(services.get_history(wid, "py:ops.py:minus", limit=1)["items"]) == 1
    with pytest.raises(CodeIthaxError):
        services.get_history(wid, "py:ops.py:minus", limit=0)
    with pytest.raises(CodeIthaxError):
        services.start_history_walk(wid, 0)


def test_a_workspace_without_git_fails_the_walk_job(tmp_path: Path, services: Services) -> None:
    (tmp_path / "calc.py").write_text(ADD)
    wid = str(services.open_workspace(tmp_path)["id"])
    job = services.start_history_walk(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    status = services.job_status(wid, job)
    assert status["state"] == "failed" and "git" in status["result"]["error"]


def test_rest_routes_for_history(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    Repo(tmp_path).commit("first", {"calc.py": ADD})
    port, token = 47126, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        wid = c.post("/api/v1/ws", json={"root": str(tmp_path)}).json()["id"]
        assert c.post(f"/api/v1/ws/{wid}/history/walk", params={"limit": 0}).status_code == 400
        job = c.post(f"/api/v1/ws/{wid}/history/walk", params={"limit": 5}).json()["job_id"]
        services.jobs.wait(job, timeout=60)
        body = c.get(f"/api/v1/ws/{wid}/history", params={"id": "py:calc.py:add"}).json()
        assert body["walked"] == 1 and [i["change"] for i in body["items"]] == ["added"]
        assert "history" in c.get("/api/v1/hello").json()["capabilities"]


def test_a_short_symbol_renamed_everywhere_in_its_body_keeps_its_shape(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": "def ab():\n    return ab\n"})  # too few tokens left alike by tokens alone
    r.commit("rename", {"calc.py": "def cd():\n    return cd\n"})
    assert _changes(tmp_path, limit=1) == [("rename", "renamed", "py:calc.py:cd", "py:calc.py:ab")]


async def _tool(mcp: Any, wid: str, name: str, args: dict[str, object]) -> dict[str, object]:
    res = await mcp.call_tool(name, {"workspace": wid, **args})
    assert not getattr(res, "isError", False), res
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert isinstance(out, dict)
    return out


async def test_mcp_history_tools_local_and_through_rest(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("rename", {"calc.py": ADD.replace("def add", "def plus")})
    wid = str(services.open_workspace(tmp_path)["id"])
    port, token = 47127, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    for backend, limit in ((LocalBackend(services), 1), (remote, 5)):
        mcp = build_mcp(backend)
        job = await _tool(mcp, wid, "walk_history", {"limit": limit})
        services.jobs.wait(str(job["job_id"]), timeout=60)
        assert services.job_status(wid, str(job["job_id"]))["started_by"] == "agent"
        hist = await _tool(mcp, wid, "get_history", {"symbol_id": "py:calc.py:plus"})
        changes = [i["change"] for i in hist["items"]]  # type: ignore[union-attr]
        assert changes == (["renamed"] if limit == 1 else ["renamed", "added"])
    await remote.client.aclose()


def test_a_merge_carries_its_side_branch_and_the_side_commits_are_not_read(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    t = r.time
    first = r.snapshot("first", {"calc.py": ADD}, [], "refs/heads/main", t + 1)
    edited = ADD.replace("a + b", "b + a")
    side = r.snapshot("side edit", {"calc.py": edited}, [first], None, t + 2)
    other = r.snapshot("main other", {"calc.py": ADD + "\n\n" + SUB}, [first], "refs/heads/main", t + 3)
    r.snapshot("merge side", {"calc.py": edited + "\n\n" + SUB}, [other, side], "refs/heads/main", t + 4)
    r.repo.set_head("refs/heads/main")
    assert _changes(tmp_path) == [
        ("merge side", "modified", "py:calc.py:add", None),
        ("main other", "added", "py:calc.py:sub", None),
        ("first", "added", "py:calc.py:add", None),
    ]


def test_commits_with_one_time_keep_their_order_in_the_timeline(tmp_path: Path, services: Services) -> None:
    """A rebase gives commits one committer time: the first-parent line orders them, not the clock."""
    r = Repo(tmp_path)
    t = r.time
    head = r.snapshot("first", {"calc.py": ADD}, [], "refs/heads/main", t)
    plus = ADD.replace("def add", "def plus")
    head = r.snapshot("rename", {"calc.py": plus}, [head], "refs/heads/main", t)
    for n in range(6):
        plus = plus.replace("    return total", f"    total += {n}\n    return total")
        head = r.snapshot(f"edit {n}", {"calc.py": plus}, [head], "refs/heads/main", t)
    r.repo.set_head("refs/heads/main")
    wid = str(services.open_workspace(tmp_path)["id"])
    _walk(services, wid)
    items = services.get_history(wid, "py:calc.py:plus")["items"]
    assert [i["message"] for i in items] == [f"edit {n}" for n in range(5, -1, -1)] + ["rename", "first"]


def test_rewritten_commits_are_forgotten_on_the_next_walk(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    t = r.time
    first = r.snapshot("first", {"calc.py": ADD}, [], "refs/heads/main", t + 1)
    r.snapshot("edit", {"calc.py": ADD.replace("a + b", "b + a")}, [first], "refs/heads/main", t + 2)
    r.repo.set_head("refs/heads/main")
    wid = str(services.open_workspace(tmp_path)["id"])
    assert _walk(services, wid)["commits"] == 2
    amended = r.snapshot("edit, amended", {"calc.py": ADD.replace("a + b", "b + a + 0")}, [first], None, t + 3)
    r.repo.references["refs/heads/main"].set_target(amended)
    result = _walk(services, wid)
    assert (result["commits"], result["forgotten"], result["walked"]) == (1, 1, 2)
    items = services.get_history(wid, "py:calc.py:add")["items"]
    assert [i["message"] for i in items] == ["edit, amended", "first"]


def test_files_the_index_ignores_are_left_out(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit(
        "first",
        {
            ".codeithaxignore": "vendor/\n",
            "calc.py": ADD,
            "vendor/lib.py": SUB,
            "node_modules/x.js": "function f() {}\n",
        },
    )
    assert _changes(tmp_path) == [("first", "added", "py:calc.py:add", None)]


def _git(root: Path, *args: str, when: int = 1_700_000_000) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Dev",
        "GIT_AUTHOR_EMAIL": "dev@example.invalid",
        "GIT_COMMITTER_NAME": "Dev",
        "GIT_COMMITTER_EMAIL": "dev@example.invalid",
        "GIT_AUTHOR_DATE": f"{when} +0000",
        "GIT_COMMITTER_DATE": f"{when} +0000",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    out = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def _sha256_repo(root: Path) -> None:
    """The same story as test_renames_and_moves_are_one_symbol, in a SHA-256 repository, with a merge."""
    _git(root, "init", "-q", "--object-format=sha256", "-b", "main")
    steps: list[tuple[str, dict[str, str | None]]] = [
        ("first", {"calc.py": ADD + "\n\n" + SUB}),
        ("rename", {"calc.py": ADD.replace("def add", "def plus") + "\n\n" + SUB}),
        ("move", {"calc.py": ADD.replace("def add", "def plus"), "ops.py": SUB}),
        ("rename file", {"ops.py": None, "minus.py": SUB}),
    ]
    for n, (message, files) in enumerate(steps):
        for name, text in files.items():
            if text is None:
                _git(root, "rm", "-q", name)
            else:
                (root / name).write_text(text)
                _git(root, "add", name)
        _git(root, "commit", "-q", "-m", message, when=1_700_000_000 + n)
    _git(root, "checkout", "-q", "-b", "side")
    (root / "minus.py").write_text(SUB.replace("a - b", "b - a"))
    _git(root, "commit", "-q", "-am", "side edit", when=1_700_000_010)
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge side", "side", when=1_700_000_011)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
def test_a_sha256_repository_is_read_with_the_git_program(tmp_path: Path, services: Services) -> None:
    try:
        _git(tmp_path, "init", "-q", "--object-format=sha256", str(tmp_path / "probe"))
    except subprocess.CalledProcessError:
        pytest.skip("git without SHA-256 support")
        pytest.skip("git without SHA-256 support")
    root = tmp_path / "repo"
    root.mkdir()
    _sha256_repo(root)
    with pytest.raises(pygit2.GitError):  # what this pygit2 cannot do, so the fallback is what runs
        pygit2.Repository(str(root))
    assert type(open_source(root)).__name__ == "_GitProgram"
    assert _changes(root) == [
        ("merge side", "modified", "py:minus.py:sub", None),
        ("rename file", "moved", "py:minus.py:sub", "py:ops.py:sub"),
        ("move", "moved", "py:ops.py:sub", "py:calc.py:sub"),
        ("rename", "renamed", "py:calc.py:plus", "py:calc.py:add"),
        ("first", "added", "py:calc.py:add", None),
        ("first", "added", "py:calc.py:sub", None),
    ]
    wid = str(services.open_workspace(root)["id"])
    assert _walk(services, wid)["commits"] == 5
    items = services.get_history(wid, "py:minus.py:sub")["items"]
    assert [i["message"] for i in items] == ["merge side", "rename file", "move", "first"]
    assert len(items[0]["rev"]) == 64 and items[0]["author"] == "Dev"
    assert items[-1]["time"] == "2023-11-14T22:13:20+00:00"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
def test_both_sources_tell_the_same_story(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Repo(tmp_path)
    r.commit("first line\nwraps here", {"calc.py": ADD + "\n\n" + SUB, "data.bin": "\0\1\2"})
    r.commit("rename", {"calc.py": ADD.replace("def add", "def plus") + "\n\n" + SUB})
    r.commit("move", {"calc.py": ADD.replace("def add", "def plus"), "ops.py": SUB})
    r.commit("rename file", {"ops.py": None, "minus.py": SUB})
    r.commit("drop", {"minus.py": None})

    def story() -> list[tuple[object, ...]]:
        return [
            (c.rev, c.parent, c.time, c.author, c.message, c.seq, c.changes)
            for c in walk(tmp_path, default_adapters(), set(), 9)
        ]

    by_pygit2 = story()
    monkeypatch.setattr(walker, "open_source", lambda root: source._GitProgram(root, "forced"))
    by_git = story()
    assert by_git == by_pygit2 and len(by_git) == 5
    assert by_git[-1][3:5] == ("Dev", "first line")
    git = source._GitProgram(tmp_path, "forced")
    blob = r.repo.revparse_single("HEAD~4:data.bin").id
    assert git.blob(str(blob)) is None and git.blob("0" * 40) is None  # binary, missing
    git.close()


def test_the_git_program_reads_names_in_utf8_whatever_the_log_encoding(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.repo.config["i18n.logOutputEncoding"] = "latin1"
    r.commit("Größe für Zoë", {"calc.py": ADD})
    git = source._GitProgram(tmp_path, "forced")
    assert [c.message for c in git.line()] == ["Größe für Zoë"]
    git.close()


def test_an_empty_repository_has_no_history(tmp_path: Path) -> None:
    Repo(tmp_path)
    assert _changes(tmp_path) == []


def _stop_after(calls: int) -> Callable[[], bool]:
    seen = [0]

    def cancelled() -> bool:
        seen[0] += 1
        return seen[0] > calls

    return cancelled


def test_a_cancelled_walk_keeps_what_it_read_and_the_next_goes_on(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Repo(tmp_path)
    text = ADD
    for n in range(5):
        text = text.replace("    return total", f"    total += {n}\n    return total")
        r.commit(f"c{n}", {"calc.py": text})
    monkeypatch.setattr(history, "BATCH", 2)  # one full batch, then a part one at the stop
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    ctx = JobContext("j", wid, ws.store, services.bus)
    monkeypatch.setattr(ctx, "cancelled", _stop_after(3))  # three commits read, then stopped
    ws.store.create_job("j", "history.walk", {}, "user")
    result = history.walk_history(ws, ctx, 100)
    assert (result["commits"], result["cancelled"]) == (3, True)
    assert ws.store.walked_count() == 3
    assert [i["message"] for i in services.get_history(wid, "py:calc.py:add")["items"]] == ["c4", "c3", "c2"]
    assert _walk(services, wid)["commits"] == 2
    assert len(services.get_history(wid, "py:calc.py:add")["items"]) == 5


def test_large_binary_and_unreadable_files_are_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.lang.python.adapter import PythonAdapter

    monkeypatch.setattr(source, "MAX_BLOB", 500)
    real = PythonAdapter.extract

    def extract(self: PythonAdapter, rel: str, src: bytes) -> object:
        if rel == "bad.py":
            raise RuntimeError("adapter bug")
        return real(self, rel, src)

    monkeypatch.setattr(PythonAdapter, "extract", extract)
    r = Repo(tmp_path)
    big = ADD.replace("def add", "def big") + "\n# " + "x" * 600 + "\n"
    r.commit("first", {"calc.py": ADD, "big.py": big, "bad.py": SUB, "bin.py": "def b():\n    return 1\n\0"})
    assert _changes(tmp_path) == [("first", "added", "py:calc.py:add", None)]


def test_unrelated_stubs_are_not_paired_but_a_short_symbol_in_its_file_is(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"a.py": "def load():\n    pass\n"})
    r.commit("swap", {"a.py": None, "b.py": "def save():\n    pass\n"})
    assert _changes(tmp_path, limit=1) == [
        ("swap", "added", "py:b.py:save", None),
        ("swap", "deleted", "py:a.py:load", None),
    ]
    r.commit("move", {"b.py": None, "c.py": "def save():\n    pass\n"})  # the same name moves
    assert _changes(tmp_path, limit=1) == [("move", "moved", "py:c.py:save", "py:b.py:save")]


def test_past_the_pair_limit_only_hash_and_shape_pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    edited = ADD.replace("def add", "def plus").replace("    return total", "    total = total * 1\n    return total")
    r.commit("rename and edit", {"calc.py": edited})
    assert _changes(tmp_path, limit=1) == [("rename and edit", "renamed", "py:calc.py:plus", "py:calc.py:add")]
    monkeypatch.setattr(walker, "MAX_PAIRS", 0)
    assert _changes(tmp_path, limit=1) == [
        ("rename and edit", "added", "py:calc.py:plus", None),
        ("rename and edit", "deleted", "py:calc.py:add", None),
    ]


def test_a_file_unreadable_for_a_while_keeps_its_timeline(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.lang.python.adapter import PythonAdapter

    monkeypatch.setattr(source, "MAX_BLOB", 500)
    real = PythonAdapter.extract

    def extract(self: PythonAdapter, rel: str, src: bytes) -> object:
        if b"broken" in src:
            raise RuntimeError("adapter bug")
        return real(self, rel, src)

    monkeypatch.setattr(PythonAdapter, "extract", extract)
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("too large", {"calc.py": ADD + "\n# " + "x" * 600 + "\n"})
    r.commit("small again", {"calc.py": ADD + "\n# small\n"})
    r.commit("breaks the adapter", {"calc.py": ADD + "\n# broken\n"})
    r.commit("mended", {"calc.py": ADD})
    r.commit("edit", {"calc.py": ADD.replace("a + b", "b + a")})
    assert _changes(tmp_path) == [
        ("edit", "modified", "py:calc.py:add", None),
        ("first", "added", "py:calc.py:add", None),
    ]
    wid = str(services.open_workspace(tmp_path)["id"])
    _walk(services, wid)
    items = services.get_history(wid, "py:calc.py:add")["items"]
    assert [i["message"] for i in items] == ["edit", "first"]


def _clone(src: Path, dst: Path, *args: str) -> None:
    _git(src.parent, "clone", "-q", *args, src.resolve().as_uri(), str(dst))


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
@pytest.mark.parametrize("by", ["pygit2", "git"])
def test_a_shallow_clone_waits_for_its_oldest_commit_and_deepening_reorders(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    if by == "git":
        monkeypatch.setattr(walker, "open_source", lambda root: source._GitProgram(root, "forced"))
    origin = tmp_path / "origin"
    r = Repo(origin)
    r.commit("first", {"calc.py": ADD})
    r.commit("comment", {"calc.py": "# calc\n" + ADD})
    r.commit("edit", {"calc.py": "# calc\n" + ADD.replace("a + b", "b + a")})
    r.commit("edit again", {"calc.py": "# calc\n" + ADD.replace("a + b", "b + a + 0")})
    clone = tmp_path / "clone"
    _clone(origin, clone, "--depth", "2")
    line = walker.first_parents(clone)
    assert [(c.message, c.boundary) for c in line] == [("edit again", False), ("edit", True)]
    wid = str(services.open_workspace(clone)["id"])
    assert _walk(services, wid)["commits"] == 1  # "edit" waits: its parent is not here
    assert [i["message"] for i in services.get_history(wid, "py:calc.py:add")["items"]] == ["edit again"]
    _git(clone, "fetch", "-q", "--unshallow")
    assert _walk(services, wid)["commits"] == 3
    items = services.get_history(wid, "py:calc.py:add")["items"]
    assert [(i["message"], i["change"]) for i in items] == [
        ("edit again", "modified"),  # its place on the line moved from 1 to 3 when the clone deepened
        ("edit", "modified"),
        ("first", "added"),
    ]
    assert services.workspaces.get(wid).store.walked_count() == 4


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
@pytest.mark.parametrize("by", ["pygit2", "git"])
def test_a_shallow_clone_that_reaches_the_root_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    if by == "git":
        monkeypatch.setattr(walker, "open_source", lambda root: source._GitProgram(root, "forced"))
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "--object-format=sha1", "-b", "main")
    (origin / "calc.py").write_text(ADD)
    _git(origin, "add", "calc.py")
    _git(origin, "commit", "-q", "-m", "A", when=1_700_000_001)
    _git(origin, "commit", "-q", "--allow-empty", "-m", "B", when=1_700_000_002)
    _git(origin, "checkout", "-q", "-b", "side", "HEAD~1")
    for n in range(5):
        _git(origin, "commit", "-q", "--allow-empty", "-m", f"s{n}", when=1_700_000_010 + n)
    _git(origin, "checkout", "-q", "main")
    _git(origin, "merge", "-q", "--no-ff", "-m", "M", "side", when=1_700_000_020)
    clone = tmp_path / "clone"
    _clone(origin, clone, "--depth", "4")
    assert len((clone / ".git" / "shallow").read_text().split()) == 1  # the side branch is cut, not the root
    assert [(c.message, c.boundary) for c in walker.first_parents(clone)] == [
        ("M", False),
        ("B", False),
        ("A", False),
    ]
    assert _changes(clone) == [("A", "added", "py:calc.py:add", None)]


def _signed_commit(root: Path) -> None:
    """Points HEAD at a copy of its commit that carries a (bogus) signature header."""
    raw = _git(root, "cat-file", "commit", "HEAD")
    head, _, message = raw.partition("\n\n")
    sig = "gpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n -----END PGP SIGNATURE-----"
    path = root / "signed.txt"
    path.write_text(f"{head}\n{sig}\n\n{message}\n")
    rev = _git(root, "hash-object", "-w", "-t", "commit", str(path))
    path.unlink()
    _git(root, "update-ref", "HEAD", rev)


@pytest.mark.skipif(shutil.which("git") is None or os.name == "nt", reason="needs git and a shell script")
def test_the_git_program_runs_no_program_the_repository_names(tmp_path: Path) -> None:
    r = Repo(tmp_path / "repo")
    r.commit("first", {"calc.py": ADD})
    root = tmp_path / "repo"
    _signed_commit(root)
    marker = tmp_path / "ran"
    script = tmp_path / "gpg.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    script.chmod(0o755)
    for key, value in [("log.showSignature", "true"), ("gpg.program", str(script)), ("core.pager", str(script))]:
        _git(root, "config", "--local", key, value)
    _git(root, "log", "-1", "--format=%H")  # the setup does run it, through git's own log
    assert marker.exists()
    marker.unlink()
    git = source._GitProgram(root, "forced")
    try:
        line = git.line()
        assert [c.message for c in line] == ["first"]
        git.changes(line[0])
    finally:
        git.close()
    assert not marker.exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
def test_a_partial_clone_is_not_fetched_from_while_reading(tmp_path: Path) -> None:
    r = Repo(tmp_path / "origin")
    r.commit("first", {"calc.py": ADD})
    r.commit("second", {"calc.py": ADD + "\n\n" + SUB})
    origin = tmp_path / "origin"
    _git(origin, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    _clone(origin, clone, "--filter=blob:none", "--no-checkout")

    def missing() -> int:
        out = _git(clone, "rev-list", "--objects", "--all", "--missing=print")
        return sum(1 for line in out.splitlines() if line.startswith("?"))

    before = missing()
    assert before > 0
    version = source._git_version(_git(clone, "version").encode())
    if version < source.LAZY_FETCH_OFF:
        with pytest.raises(HistoryError, match="partial clone"):
            source._GitProgram(clone, "forced")
    else:
        git = source._GitProgram(clone, "forced")
        try:
            for c in git.line():
                for f in git.changes(c):
                    assert f.new_blob is None or git.blob(f.new_blob) is None
        finally:
            git.close()
    assert missing() == before


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
def test_a_promisor_remote_in_an_included_config_is_seen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`git config --local` reads .git/config alone; git also honours the files it includes, where a
    repository can hide a promisor remote (security review, 2026-12)."""
    r = Repo(tmp_path / "repo")
    r.commit("first", {"calc.py": ADD})
    root = tmp_path / "repo"
    (root / ".git" / "extra").write_text('[remote "origin"]\n\turl = /nowhere\n\tpromisor = true\n')
    _git(root, "config", "--local", "include.path", "extra")
    monkeypatch.setattr(source, "LAZY_FETCH_OFF", (999, 0))  # every git counts as old: the guard decides
    with pytest.raises(HistoryError, match="partial clone"):
        source._GitProgram(root, "forced")


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
def test_reading_goes_on_after_the_git_program_ended(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git stops at an object it may not fetch; a read just after may still take it for running."""
    r = Repo(tmp_path / "repo")
    r.commit("first", {"calc.py": ADD})
    git = source._GitProgram(tmp_path / "repo", "forced")
    try:
        oid = (git.tree("HEAD") or {})["calc.py"]

        def stand_in(code: str) -> None:
            monkeypatch.setattr(git, "_cmd", lambda args: [sys.executable, "-c", code])
            git.close()

        with monkeypatch.context() as m:
            m.setattr(git, "_cmd", lambda args: [sys.executable, "-c", ""])
            ended = git._batch_program()
            ended.wait()
        monkeypatch.setattr(ended, "poll", lambda: None)
        assert git.blob(oid) == ADD.encode()
        assert git._batch is not ended
        # git gives up on the object: it is not there, and the next read has a program of its own.
        stand_in("input(); raise SystemExit(128)")
        assert git.blob(oid) is None
        # Any other end, or no start at all: an error, never "not there", which would leave the file out of
        # the history.
        stand_in("input()")
        with pytest.raises(HistoryError, match="twice"):
            git.blob(oid)
        stand_in("import sys; sys.stdin.close()")
        with pytest.raises(HistoryError, match="twice"):
            git.blob(oid)
        monkeypatch.setattr(git, "_cmd", lambda args: [str(tmp_path / "no-such-program")])
        with pytest.raises(HistoryError, match="could not start"):
            git.blob(oid)
        monkeypatch.undo()
        assert git.blob(oid) == ADD.encode()
    finally:
        git.close()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs the git program")
@pytest.mark.parametrize("layer", ["config", "environment"])
def test_reading_a_partial_clone_never_reaches_its_remote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: str
) -> None:
    """Even past the version guard, the git program is told never to use a transport, so an older git
    cannot lazy-fetch (and so run a repository's uploadpack or ssh command). Each layer alone stops it:
    the `-c protocol.*` settings, and GIT_ALLOW_PROTOCOL=none, which also covers remote helpers."""
    r = Repo(tmp_path / "origin")
    r.commit("first", {"calc.py": ADD})
    r.commit("second", {"calc.py": ADD + "\n\n" + SUB})
    origin = tmp_path / "origin"
    _git(origin, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    _clone(origin, clone, "--filter=blob:none", "--no-checkout")
    _git(clone, "config", "--local", "protocol.file.allow", "always")  # the repository's own say is overruled

    def missing() -> int:
        out = _git(clone, "rev-list", "--objects", "--all", "--missing=print")
        return sum(1 for line in out.splitlines() if line.startswith("?"))

    before = missing()
    monkeypatch.setattr(source, "LAZY_FETCH_OFF", (0, 0))  # as if git honoured GIT_NO_LAZY_FETCH
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")
    git = source._GitProgram(clone, "forced")
    env, cmd = git._env, git._cmd
    if layer == "config":  # the environment layer off
        monkeypatch.setattr(
            git,
            "_env",
            lambda: {k: v for k, v in env().items() if k != "GIT_ALLOW_PROTOCOL"} | {"GIT_NO_LAZY_FETCH": "0"},
        )
    else:  # the config layer off: drop every `-c protocol.*` and `-c core.sshCommand`

        def without(args: list[str]) -> list[str]:
            out = cmd(args)
            drop = {i for i, a in enumerate(out) if a.startswith(("protocol.", "core.sshCommand"))}
            return [a for i, a in enumerate(out) if i not in drop and i + 1 not in drop]

        monkeypatch.setattr(git, "_env", lambda: {**env(), "GIT_NO_LAZY_FETCH": "0"})
        monkeypatch.setattr(git, "_cmd", without)
    try:
        for c in git.line():
            for f in git.changes(c):
                assert f.new_blob is None or git.blob(f.new_blob) is None
    finally:
        git.close()
    assert missing() == before


@pytest.mark.skipif(shutil.which("git") is None or os.name == "nt", reason="needs git and a shell script")
def test_a_git_program_in_the_workspace_is_never_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Repo(tmp_path / "repo")
    r.commit("first", {"calc.py": ADD})
    root = tmp_path / "repo"
    marker = tmp_path / "ran"
    planted = root / "git"
    planted.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    planted.chmod(0o755)
    monkeypatch.chdir(root)
    monkeypatch.setenv("PATH", "." + os.pathsep + os.pathsep + os.environ["PATH"])  # relative and empty entries
    git = source._GitProgram(root, "forced")
    try:
        assert os.path.isabs(git.git) and Path(git.git) != planted
        assert [c.message for c in git.line()] == ["first"]
    finally:
        git.close()
    assert not marker.exists()
