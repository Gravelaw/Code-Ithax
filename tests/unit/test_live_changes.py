"""Uncommitted changes per symbol and symbol diffs (HIST-02, HIST-03; ADR-54)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_history import ADD, SUB, Repo

from codeithax.core.errors import CodeIthaxError
from codeithax.history import source
from codeithax.services import history
from codeithax.services.core import Services


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture(params=["pygit2", "git"])
def via(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Both ways of reading git: pygit2, and the git program (as for a SHA-256 repository)."""
    if request.param == "git":
        monkeypatch.setattr(history, "open_source", lambda root: source._GitProgram(root, "forced"))
    return str(request.param)


def _index(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def test_uncommitted_changes_per_symbol(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD + "\n\n" + SUB, "other.py": "def gone():\n    return 1\n", "eol.py": SUB})
    # the working folder: add edited, sub deleted, mul added; a new file; a deleted file; only line endings changed
    (tmp_path / "calc.py").write_text(ADD.replace("a + b", "b + a") + "\n\ndef mul(a, b):\n    return a * b\n")
    (tmp_path / "new.py").write_text("def fresh():\n    return 2\n")
    (tmp_path / "other.py").unlink()
    (tmp_path / "eol.py").write_bytes(SUB.replace("\n", "\r\n").encode())
    wid = _index(services, tmp_path)
    got = services.uncommitted_changes(wid)
    assert got["head"] == str(r.repo.head.target) and got["files"] == 3 and not got["truncated"]
    assert sorted((i["symbol_id"], i["change"], i["lines_added"], i["lines_removed"]) for i in got["items"]) == [
        ("py:calc.py:add", "modified", 1, 1),
        ("py:calc.py:mul", "added", 2, 0),
        ("py:calc.py:sub", "deleted", 0, 3),
        ("py:new.py:fresh", "added", 2, 0),
        ("py:other.py:gone", "deleted", 0, 2),
    ]
    only = services.uncommitted_changes(wid, "new", 1)
    assert [i["symbol_id"] for i in only["items"]] == ["py:new.py:fresh"] and not only["truncated"]
    capped = services.uncommitted_changes(wid, "", 1)
    assert capped["total"] == 5 and capped["truncated"] and len(capped["items"]) == 1
    with pytest.raises(CodeIthaxError, match="limit"):
        services.uncommitted_changes(wid, "", 0)


def test_a_symbol_diff_between_versions_follows_its_renames(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"calc.py": ADD})
    r.commit("rename", {"calc.py": ADD.replace("def add", "def plus")})
    (tmp_path / "calc.py").write_text(ADD.replace("def add", "def plus").replace("a + b", "a + b + 0"))
    wid = _index(services, tmp_path)
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)

    d = services.diff_symbol(wid, "py:calc.py:plus", "HEAD~1")  # to the working folder
    assert (d["old"]["symbol_id"], d["old"]["rev"], d["old"]["start_line"]) == ("py:calc.py:add", "HEAD~1", 1)
    assert (d["new"]["symbol_id"], d["new"]["rev"]) == ("py:calc.py:plus", None)
    assert "-def add(a, b):" in d["diff"] and "+def plus(a, b):" in d["diff"] and "+    total = a + b + 0" in d["diff"]
    assert (d["lines_added"], d["lines_removed"]) == (2, 2)
    same = services.diff_symbol(wid, "py:calc.py:plus", "HEAD", "HEAD")
    assert same["diff"] == "" and same["old"]["text"] == same["new"]["text"]
    gone = services.diff_symbol(wid, "py:calc.py:nothing", "HEAD")
    assert gone["old"]["symbol_id"] is None and gone["new"]["symbol_id"] is None and gone["diff"] == ""
    for rev in ("--output=/tmp/x", "main", "HEAD:calc.py", "abc"):
        with pytest.raises(CodeIthaxError, match=r"revision|commit"):
            services.diff_symbol(wid, "py:calc.py:plus", rev)
    with pytest.raises(CodeIthaxError, match="no commit"):
        services.diff_symbol(wid, "py:calc.py:plus", "HEAD~9")


async def test_rest_and_mcp_for_changes_and_diffs(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend, build_mcp

    Repo(tmp_path).commit("first", {"calc.py": ADD})
    (tmp_path / "calc.py").write_text(ADD.replace("a + b", "a - b"))
    wid = _index(services, tmp_path)
    port, token = 47128, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    mcp = build_mcp(remote)

    async def tool(name: str, args: dict[str, object]) -> dict[str, Any]:
        res = await mcp.call_tool(name, {"workspace": wid, **args})
        assert not getattr(res, "isError", False), res
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else json.loads(res.content[0].text)
        assert isinstance(out, dict)
        return out

    changes = await tool("uncommitted_changes", {"path_prefix": "calc"})
    assert [(i["symbol_id"], i["change"]) for i in changes["items"]] == [("py:calc.py:add", "modified")]
    d = await tool("diff_symbol", {"symbol_id": "py:calc.py:add"})
    assert "+    total = a - b" in d["diff"] and d["new"]["rev"] is None
    r = await remote.client.get(f"/api/v1/ws/{wid}/history/diff", params={"id": "py:calc.py:add", "from_rev": "-x"})
    assert r.status_code == 400
    await remote.client.aclose()
