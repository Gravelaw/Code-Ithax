"""Hotspots from the walked history (HIST-05, ADR-55), and submodules left out of uncommitted changes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from test_history import ADD, SUB, Repo

from codeithax.core.errors import CodeIthaxError
from codeithax.history import source
from codeithax.mcp.lean import unpack
from codeithax.services import history
from codeithax.services.core import Services

GONE = "def gone():\n    return 1\n"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _index(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _hot(got: dict[str, Any]) -> list[tuple[str, int, int, int]]:
    return [(i["symbol_id"], i["changes"], i["lines"], i["score"]) for i in got["items"]]


def test_hotspots_count_changes_across_renames_times_lines_now(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD + "\n\n" + SUB, "lib/gone.py": GONE})
    r.commit("edit add", {"calc.py": ADD.replace("a + b", "b + a") + "\n\n" + SUB})
    r.commit("rename add", {"calc.py": ADD.replace("a + b", "b + a").replace("def add", "def plus") + "\n\n" + SUB})
    plus = ADD.replace("a + b", "b + a + 0").replace("def add", "def plus")
    r.commit("edit plus", {"calc.py": plus + "\n\n" + SUB})
    r.commit("edit sub, drop gone", {"calc.py": plus + "\n\n" + SUB.replace("a - b", "b - a"), "lib/gone.py": None})
    wid = _index(services, tmp_path)
    assert services.hotspots(wid)["walked"] == 0
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)

    got = services.hotspots(wid)
    # plus: added, edited, renamed, edited (4 changes x 3 lines); sub: added, edited; gone was deleted
    assert got["walked"] == 5 and got["total"] == 2
    assert _hot(got) == [("py:calc.py:plus", 4, 3, 12), ("py:calc.py:sub", 2, 3, 6)]
    assert got["items"][0]["churn"] > 0 and got["items"][0]["last_changed"]
    assert _hot(services.hotspots(wid, commits=2)) == [("py:calc.py:plus", 1, 3, 3), ("py:calc.py:sub", 1, 3, 3)]
    assert _hot(services.hotspots(wid, path_prefix="lib")) == []
    assert len(services.hotspots(wid, limit=1)["items"]) == 1
    for bad in ({"commits": 0}, {"commits": 10_001}, {"limit": 0}):
        with pytest.raises(CodeIthaxError, match="must be"):
            services.hotspots(wid, **bad)  # type: ignore[arg-type]


def test_a_symbol_deleted_and_added_again_starts_over(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("edit", {"calc.py": ADD.replace("a + b", "b + a")})
    r.commit("drop", {"calc.py": SUB})
    r.commit("again", {"calc.py": SUB + "\n\n" + ADD.replace("total = a + b", "s = 1\n    total = a + b + s")})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    # add's changes before it was deleted belong to the earlier symbol
    assert dict((i["symbol_id"], i["changes"]) for i in services.hotspots(wid)["items"])["py:calc.py:add"] == 1


@pytest.mark.parametrize("via", ["pygit2", "git"])
def test_files_of_a_submodule_are_not_uncommitted_changes(
    tmp_path: Path, services: Services, via: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if via == "git":
        monkeypatch.setattr(history, "open_source", lambda root: source._GitProgram(root, "forced"))
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    # vendor/lib is a submodule: a gitlink in HEAD, a folder with a .git file and code on disk (#205 minor)
    index = r.repo.index
    index.read()
    index.add(pygit2.IndexEntry("vendor/lib", pygit2.Oid(hex="1" * 40), pygit2.enums.FileMode.COMMIT))
    index.write()
    who = pygit2.Signature("Dev", "dev@example.invalid", 1_800_000_000, 0)
    r.repo.create_commit("HEAD", who, who, "submodule", index.write_tree(), [r.repo.head.target])
    (tmp_path / "vendor" / "lib").mkdir(parents=True)
    (tmp_path / "vendor" / "lib" / ".git").write_text("gitdir: ../../.git/modules/lib\n")
    (tmp_path / "vendor" / "lib" / "lib.py").write_text(SUB)
    (tmp_path / "calc.py").write_text(ADD.replace("a + b", "a - b"))
    wid = _index(services, tmp_path)
    got = services.uncommitted_changes(wid)
    assert [(i["symbol_id"], i["change"]) for i in got["items"]] == [("py:calc.py:add", "modified")]


async def test_hotspots_over_rest_and_mcp(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend, build_mcp

    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("edit", {"calc.py": ADD.replace("a + b", "b + a")})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    port, token = 47129, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    res = await build_mcp(remote).call_tool("hotspots", {"workspace": wid, "path_prefix": "calc", "commits": 10})
    assert not getattr(res, "isError", False), res
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [(i["symbol_id"], i["changes"], i["score"]) for i in out["items"]] == [("py:calc.py:add", 2, 6)]
    bad = await remote.client.get(f"/api/v1/ws/{wid}/history/hotspots", params={"commits": 0})
    assert bad.status_code == 400
    await remote.client.aclose()


def test_a_renamed_symbol_keeps_its_changes_when_its_old_name_comes_back(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("edit", {"calc.py": ADD.replace("a + b", "b + a")})
    plus = ADD.replace("a + b", "b + a").replace("def add", "def plus")
    r.commit("rename", {"calc.py": plus})
    r.commit("a new add", {"calc.py": plus + "\n\ndef add(x):\n    return x\n"})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    got = {i["symbol_id"]: i["changes"] for i in services.hotspots(wid)["items"]}
    assert got == {"py:calc.py:plus": 3, "py:calc.py:add": 1}  # #206 review: plus was 1


def test_the_window_is_the_newest_walked_commits_even_with_a_gap(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("edit", {"calc.py": ADD.replace("a + b", "b + a")})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    for n in range(3):  # three commits on top, of which a limited walk reads only the newest; made in the
        # object store only, as the open workspace's files cannot be added on every platform (Windows)
        head = str(r.repo.head.target)
        r.snapshot(f"more {n}", {"calc.py": ADD.replace("a + b", f"b + a + {n}")}, [head], "HEAD", 1_800_000_000 + n)
    services.jobs.wait(services.start_history_walk(wid, 1)["job_id"], timeout=60)
    # the newest two walked commits are the last one and "edit", though two unread commits lie between
    assert [(i["symbol_id"], i["changes"]) for i in services.hotspots(wid, commits=2)["items"]] == [
        ("py:calc.py:add", 2)
    ]


def test_a_deleted_symbols_earlier_id_does_not_count_for_a_later_one(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD + "\n\n" + SUB})
    r.commit("edit add", {"calc.py": ADD.replace("a + b", "b + a") + "\n\n" + SUB})
    plus = ADD.replace("a + b", "b + a").replace("def add", "def plus")
    r.commit("rename add", {"calc.py": plus + "\n\n" + SUB})
    r.commit("drop plus", {"calc.py": SUB})
    r.commit("rename sub", {"calc.py": SUB.replace("def sub", "def add")})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    # add now is the old sub: added, renamed (#206 review: it got add's old changes too, 4)
    assert [(i["symbol_id"], i["changes"]) for i in services.hotspots(wid)["items"]] == [("py:calc.py:add", 2)]


def test_a_rename_into_a_reused_id_does_not_take_the_deleted_symbols_changes(
    tmp_path: Path, services: Services
) -> None:
    def f(name: str, body: str) -> str:
        return f"def {name}(a, b):\n    v = {body}\n    return v\n"

    r = Repo(tmp_path)
    r.commit("c1", {"m.py": f("old", "a + b") + "\n\n" + f("q", "a * b")})
    r.commit("c2", {"m.py": f("old", "b + a") + "\n\n" + f("q", "a * b")})
    r.commit("c3", {"m.py": f("r", "b + a") + "\n\n" + f("q", "a * b")})
    r.commit("c4", {"m.py": f("q", "a * b")})
    r.commit("c5", {"m.py": f("old", "a * b")})
    r.commit("c6", {"m.py": f("a", "a * b")})
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    timeline = [h["change"] for h in services.get_history(wid, "py:m.py:a")["items"]]
    assert timeline == ["renamed", "renamed", "added"]
    # #206 review: a counted c1 and c2, the deleted old's changes, too (5)
    assert [(i["symbol_id"], i["changes"]) for i in services.hotspots(wid)["items"]] == [("py:m.py:a", 3)]
