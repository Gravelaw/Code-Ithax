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
from codeithax.mcp.lean import unpack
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


def test_impact_of_the_uncommitted_changes(tmp_path: Path, services: Services, via: str) -> None:
    """Impact reads the working folder's changes itself: the symbols of ``uncommitted_changes``, with no diff
    to paste (ADPT-03)."""
    large = ADD + "#" * (source.MAX_BLOB + 1) + "\n"
    r = Repo(tmp_path)
    r.commit(
        "first",
        {
            "calc.py": "MAX = 3\n\n" + ADD + "\n\n" + SUB + "    # end\n",
            "use.py": "from calc import add\n\ndef total():\n    return add(1, 2)\n",
            "eol.py": SUB,
            "gone.py": SUB,
            "shrunk.py": large,
            "zero.py": ADD,
        },
    )
    body = "MAX = 3\n\n" + ADD.replace("a + b", "b + a") + "\n\n" + SUB  # add edited, sub's last line removed
    (tmp_path / "calc.py").write_bytes(body.replace("\n", "\r\n").encode())
    (tmp_path / "eol.py").write_bytes(SUB.replace("\n", "\r\n").encode())  # only its line endings
    (tmp_path / "new.py").write_text("def fresh():\n    return 2\n")
    (tmp_path / "gone.py").unlink()
    (tmp_path / "shrunk.py").write_text(ADD)
    (tmp_path / "zero.py").write_text(ADD.replace("a + b", "a + b  # \0"))  # text all the same
    (tmp_path / "never.py").write_text(ADD)
    wid = _index(services, tmp_path)
    (tmp_path / "never.py").unlink()  # indexed, never committed, gone again: no change
    got = services.impact(wid, uncommitted=True)
    lines = {c["id"]: c["lines"] for c in got["changed"]}
    at = body.split("\n").index("    total = b + a") + 1
    assert lines["py:calc.py:add"] == [at] and "py:calc.py:sub" in lines
    assert {k for k in lines if k.endswith(("fresh", "sub", "total", "add"))} == {
        "py:calc.py:add", "py:calc.py:sub", "py:new.py:fresh", "py:zero.py:add",
    }  # fmt: skip
    assert "py:calc.py:<module>" not in lines and "never.py" not in str(got)
    assert [(a["id"], a["via"]) for a in got["affected"]] == [("py:use.py:total", "py:calc.py:add")]
    assert (got["unindexed"], got["unread"]) == (["gone.py"], ["shrunk.py"])
    for wrong in ({"uncommitted": True, "diff": "x"}, {"uncommitted": True, "symbol_id": "py:calc.py:add"}, {}):
        with pytest.raises(CodeIthaxError, match="exactly one"):
            services.impact(wid, **wrong)


def test_impact_of_an_uncommitted_notebook_reads_its_cells(tmp_path: Path, services: Services, via: str) -> None:
    """A notebook's symbols are placed by the lines of its code cells, not of its JSON (ADR-61)."""

    def book(first: int, out: str) -> str:
        cells = [
            {"cell_type": "code", "id": f"c{i}", "metadata": {}, "execution_count": None, "source": src,
             "outputs": [{"output_type": "stream", "name": "stdout", "text": [out]}]}
            for i, src in enumerate([f"def first():\n    return {first}\n", "def second():\n    return 2\n"])
        ]  # fmt: skip
        meta = {"kernelspec": {"name": "python3", "display_name": "p", "language": "python"}}
        return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": meta, "cells": cells}, indent=1)

    Repo(tmp_path).commit("first", {"n.ipynb": book(1, "a")})
    (tmp_path / "n.ipynb").write_text(book(1, "b"))  # run again: only its outputs changed
    wid = _index(services, tmp_path)
    assert services.impact(wid, uncommitted=True)["changed"] == []
    (tmp_path / "n.ipynb").write_text(book(5, "b"))
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert [c["name"] for c in services.impact(wid, uncommitted=True)["changed"]] == ["first"]


def test_impact_of_uncommitted_changes_without_git_says_so(tmp_path: Path, services: Services) -> None:
    (tmp_path / "calc.py").write_text(ADD)
    wid = _index(services, tmp_path)
    for ask in (services.uncommitted_changes, lambda w: services.impact(w, uncommitted=True)):
        with pytest.raises(CodeIthaxError, match="not inside a git repository") as e:
            ask(wid)
        assert (e.value.code, e.value.status) == ("not_git", 400)  # told apart from a request that is wrong


def test_a_change_outside_every_function_names_its_file(
    tmp_path: Path, services: Services, via: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"limits.py": "MAX = 3\n\n" + ADD, "calc.py": "MIN = 1\n\n" + ADD, "eol.py": "A = 1\n"})
    (tmp_path / "limits.py").write_text("MAX = 4\n\n" + ADD)  # a constant only
    (tmp_path / "calc.py").write_text("MIN = 2\n\n" + ADD.replace("a + b", "b + a"))  # and a function
    (tmp_path / "eol.py").write_bytes(b"A = 1\r\n")
    wid = _index(services, tmp_path)
    got = services.uncommitted_changes(wid)
    assert [i["symbol_id"] for i in got["items"]] == ["py:calc.py:add"]
    assert (got["elsewhere"], got["elsewhere_total"], got["truncated"]) == (["limits.py"], 1, False)
    (tmp_path / "calc.py").write_text("MIN = 2\n\n" + ADD)  # now a constant only, too
    cut = services.uncommitted_changes(wid, limit=1)
    assert (cut["elsewhere"], cut["elsewhere_total"], cut["truncated"]) == (["calc.py"], 2, True)
    real = history.symbols_of
    unread = lambda rel, data, ad: None if rel == "calc.py" else real(rel, data, ad)  # noqa: E731
    monkeypatch.setattr(history, "symbols_of", unread)
    got = services.uncommitted_changes(wid)
    assert (got["elsewhere"], got["unread"], got["unread_total"]) == (
        ["limits.py"],
        ["calc.py"],
        1,
    )  # not compared, but never "no change"


def test_changed_files_that_cannot_be_read_are_named_and_unchanged_ones_are_not(
    tmp_path: Path, services: Services, via: str
) -> None:
    large = ADD + "#" * (source.MAX_BLOB + 1) + "\n"
    r = Repo(tmp_path)
    kept = {"kept.py": large, "eol.py": large}
    r.commit("first", {**kept, "shrunk.py": large, "binary.py": "A = '\0'\n", "gone.py": large, "link.py": ADD})
    (tmp_path / "eol.py").write_bytes(large.replace("\n", "\r\n").encode())  # only its line endings
    (tmp_path / "shrunk.py").write_text(ADD)  # HEAD's side is too large
    (tmp_path / "binary.py").write_text("A = 1\n")
    (tmp_path / "gone.py").unlink()
    want = ["binary.py", "gone.py", "shrunk.py"]
    wid = _index(services, tmp_path)
    got = services.uncommitted_changes(wid)
    assert (got["unread"], got["elsewhere"], got["items"]) == (want, [], [])
    (tmp_path / "link.py").unlink()
    try:
        (tmp_path / "link.py").symlink_to(tmp_path / "shrunk.py")
    except OSError:
        pytest.skip("symbolic links are not available here")
    index = r.repo.index
    (tmp_path / "same.py").symlink_to("shrunk.py")  # HEAD holds it as a link too: nothing changed there
    index.add("same.py")
    index.write()
    head = r.repo.head.target
    who = r.repo[head].author
    r.repo.create_commit("HEAD", who, who, "a link", index.write_tree(), [head])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert "same.py" in services.workspaces.get(wid).store.indexed_paths()
    assert services.uncommitted_changes(wid)["unread"] == ["binary.py", "gone.py", "link.py", "shrunk.py"]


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
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict)
        return out

    changes = await tool("uncommitted_changes", {"path_prefix": "calc"})
    assert [(i["symbol_id"], i["change"]) for i in changes["items"]] == [("py:calc.py:add", "modified")]
    d = await tool("diff_symbol", {"symbol_id": "py:calc.py:add"})
    assert "+    total = a - b" in d["diff"] and "rev" not in d["new"]
    reached = await tool("impact", {"uncommitted": True})  # through the REST body, as the tool's server calls it
    assert [(c["id"], c["lines"]) for c in reached["changed"]] == [("py:calc.py:add", [2])]
    r = await remote.client.get(f"/api/v1/ws/{wid}/history/diff", params={"id": "py:calc.py:add", "from_rev": "-x"})
    assert r.status_code == 400
    await remote.client.aclose()


def test_moves_across_files_pair_and_unread_files_are_not_deleted(tmp_path: Path, services: Services, via: str) -> None:
    big = "def keep():\n    return 1\n"
    r = Repo(tmp_path)
    r.commit("first", {"a.py": ADD, "old.py": SUB + "\n\ndef other():\n    return 2\n", "big.py": big})
    # #205 review: add moved to another file, old.py renamed (as git mv), big.py grown past what is parsed
    (tmp_path / "a.py").unlink()
    (tmp_path / "b.py").write_text(ADD)
    (tmp_path / "old.py").rename(tmp_path / "new.py")
    (tmp_path / "big.py").write_text(big + "#" * (source.MAX_BLOB + 1))
    wid = _index(services, tmp_path)
    got = services.uncommitted_changes(wid)
    assert sorted((i["symbol_id"], i["change"], i["old_symbol_id"], i["path"]) for i in got["items"]) == [
        ("py:b.py:add", "moved", "py:a.py:add", "b.py"),
        ("py:new.py:other", "moved", "py:old.py:other", "new.py"),
        ("py:new.py:sub", "moved", "py:old.py:sub", "new.py"),
    ]
    assert got["files"] == 4  # a.py, b.py, old.py, new.py
    assert (got["unread"], got["unread_total"]) == (["big.py"], 1)


def test_diff_counts_lines_that_start_with_signs_and_stays_in_the_workspace(
    tmp_path: Path, services: Services, via: str
) -> None:
    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("def f():\n    return 'secret'\n")
    r = Repo(root)
    js = "function step(i) {\n  i++;\n  return i;\n}\n"
    r.commit("first", {"step.js": js})
    (root / "step.js").write_text(js.replace("  i++;\n", "  --i;\n  ++i;\n"))
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available here")
    wid = _index(services, root)
    d = services.diff_symbol(wid, "js:step.js:step")
    assert "+  --i;" in d["diff"] and "+  ++i;" in d["diff"] and (d["lines_added"], d["lines_removed"]) == (2, 1)
    leak = services.diff_symbol(wid, "py:link/secret.py:f")  # a folder link out of the workspace is not read
    assert leak["new"]["text"] is None and "secret" not in leak["diff"]
    with pytest.raises(CodeIthaxError, match="revision"):
        services.diff_symbol(wid, "js:step.js:step", "HEAD\n")
    # a hex name that git would read as a branch, pointing at another commit, is not taken for a commit id
    head = str(r.repo.head.target)
    name = next(c for c in ("cafe", "beef", "face") if not head.startswith(c))
    r.repo.create_branch(name, r.repo.head.peel())
    with pytest.raises(CodeIthaxError, match="no commit"):
        services.diff_symbol(wid, "js:step.js:step", name)
    assert services.diff_symbol(wid, "js:step.js:step", head[:8])["old"]["text"] is not None


async def test_a_rename_not_yet_committed_is_diffed_with_old_ids(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend, build_mcp

    Repo(tmp_path).commit("first", {"calc.py": ADD})
    (tmp_path / "calc.py").unlink()
    (tmp_path / "math2.py").write_text(ADD.replace("a + b", "b + a"))  # moved, and edited
    wid = _index(services, tmp_path)
    [moved] = services.uncommitted_changes(wid)["items"]
    assert (moved["symbol_id"], moved["old_symbol_id"]) == ("py:math2.py:add", "py:calc.py:add")
    assert services.diff_symbol(wid, "py:math2.py:add")["old"]["symbol_id"] is None  # no walk: not found
    d = services.diff_symbol(wid, "py:math2.py:add", old_ids=["py:calc.py:add"])
    assert (d["old"]["symbol_id"], d["old"]["path"], d["new"]["path"]) == ("py:calc.py:add", "calc.py", "math2.py")
    assert (d["lines_added"], d["lines_removed"]) == (1, 1)
    with pytest.raises(CodeIthaxError):
        services.diff_symbol(wid, "py:math2.py:add", old_ids=["not an id"])
    with pytest.raises(CodeIthaxError, match="at most 20"):
        services.diff_symbol(wid, "py:math2.py:add", old_ids=[f"py:x.py:f{n}" for n in range(21)])
    assert (
        services.diff_symbol(wid, "py:math2.py:add", old_ids=[f"py:x.py:f{n}" for n in range(19)] + ["py:calc.py:add"])[
            "old"
        ]["path"]
        == "calc.py"
    )

    port, token = 47130, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    rest = await remote.client.get(
        f"/api/v1/ws/{wid}/history/diff", params={"id": "py:math2.py:add", "old_id": ["py:x.py:y", "py:calc.py:add"]}
    )
    assert rest.status_code == 200 and rest.json()["old"]["symbol_id"] == "py:calc.py:add"
    many = await remote.client.get(
        f"/api/v1/ws/{wid}/history/diff",
        params={"id": "py:math2.py:add", "old_id": [f"py:x.py:f{n}" for n in range(21)]},
    )
    assert many.status_code == 400
    res = await build_mcp(remote).call_tool(
        "diff_symbol", {"workspace": wid, "symbol_id": "py:math2.py:add", "old_ids": ["py:calc.py:add"]}
    )
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["old"]["path"] == "calc.py"
    await remote.client.aclose()
