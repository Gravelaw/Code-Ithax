"""Graph changes between two versions (HIST-06, ADR-56)."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_history import Repo

from codeithax.core.errors import CodeIthaxError
from codeithax.history import source
from codeithax.services import history
from codeithax.services.core import Services

HELP = "def helper(x):\n    return x * 2\n"
CALC = (
    "from lib import helper\n\n\ndef total(a, b):\n    return helper(a) + b\n\n\ndef other():\n    return total(1, 2)\n"
)


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture(params=["pygit2", "git"])
def via(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "git":
        monkeypatch.setattr(history, "open_source", lambda root: source._GitProgram(root, "forced"))
    return str(request.param)


def _index(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _edges(rows: list[dict[str, Any]]) -> list[tuple[str, str, str | None, str, str | None]]:
    return [(r["source"], r["kind"], r["target"], r["name"], r["resolved"]) for r in rows]


def test_edges_added_and_removed_between_commits(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP + "\n\ndef spare():\n    return 0\n", "calc.py": CALC})
    # total stops calling helper and calls spare; other is renamed to again and still calls total
    calc = CALC.replace("helper(a) + b", "spare() + a + b").replace("import helper", "import spare")
    r.commit("second", {"calc.py": calc.replace("def other", "def again")})
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid)
    assert got["files"] == 1 and not got["truncated"]
    assert _edges(got["added"]) == [
        ("py:calc.py:<module>", "imports", None, "lib.spare", None),
        ("py:calc.py:total", "calls", "py:lib.py:spare", "spare", "name"),
    ]
    assert _edges(got["removed"]) == [
        ("py:calc.py:<module>", "imports", None, "lib.helper", None),
        ("py:calc.py:total", "calls", "py:lib.py:helper", "helper", "name"),
    ]
    assert got["total"] == 4
    # nothing between a commit and itself; the other way round swaps added and removed
    assert services.graph_changes(wid, "HEAD", "HEAD")["total"] == 0
    back = services.graph_changes(wid, "HEAD", "HEAD~1")
    assert _edges(back["added"]) == _edges(got["removed"])
    assert services.graph_changes(wid, path_prefix="lib")["total"] == 0
    capped = services.graph_changes(wid, limit=1)
    assert capped["truncated"] and len(capped["added"]) + len(capped["removed"]) == 1
    for bad in ("--all", "main", "HEAD:calc.py"):
        with pytest.raises(CodeIthaxError, match="revision"):
            services.graph_changes(wid, bad)
    with pytest.raises(CodeIthaxError, match="no commit"):
        services.graph_changes(wid, "HEAD~5")
    with pytest.raises(CodeIthaxError, match="limit"):
        services.graph_changes(wid, limit=0)


def test_graph_changes_in_the_working_folder(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    (tmp_path / "calc.py").write_text(CALC.replace("return total(1, 2)", "return helper(3)"))
    (tmp_path / "new.py").write_text("from calc import total\n\n\ndef use():\n    return total(0, 0)\n")
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid, "HEAD", "working")
    assert got["to_rev"] is None and got["files"] == 2
    assert _edges(got["added"]) == [
        ("py:calc.py:other", "calls", "py:lib.py:helper", "helper", "name"),
        ("py:new.py:<module>", "imports", None, "calc.total", None),
        ("py:new.py:use", "calls", "py:calc.py:total", "total", "name"),
    ]
    assert _edges(got["removed"]) == [("py:calc.py:other", "calls", "py:calc.py:total", "total", "file")]


def test_names_no_symbol_or_many_symbols_have_stay_names(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"a.py": "def f():\n    return g()\n", "b.py": "def h():\n    return 1\n"})
    r.commit(
        "second",
        {
            "a.py": "def f():\n    return nowhere()\n",
            "b.py": "def g():\n    return 3\n",
            "c.py": "def g():\n    return 4\n",
        },
    )
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid)
    assert _edges(got["added"]) == [("py:a.py:f", "calls", None, "nowhere", None)]
    assert _edges(got["removed"]) == [("py:a.py:f", "calls", None, "g", None)]


async def test_graph_changes_over_rest_and_mcp(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend, build_mcp

    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    r.commit("second", {"calc.py": CALC.replace("helper(a) + b", "a + b")})
    wid = _index(services, tmp_path)
    port, token = 47131, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    res = await build_mcp(remote).call_tool("graph_changes", {"workspace": wid, "path_prefix": "calc"})
    assert not getattr(res, "isError", False), res
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else json.loads(res.content[0].text)
    assert [(e["source"], e["target"]) for e in out["removed"]] == [("py:calc.py:total", "py:lib.py:helper")]
    bad = await remote.client.get(f"/api/v1/ws/{wid}/history/graph", params={"from_rev": "-x"})
    assert bad.status_code == 400
    await remote.client.aclose()


def test_walked_count_agrees_with_the_snapshot_it_is_read_in(tmp_path: Path, services: Services) -> None:
    Repo(tmp_path).commit("first", {"lib.py": HELP})
    wid = _index(services, tmp_path)
    store = services.workspaces.get(wid).store
    with store.snapshot():
        before = store.walked_count()
        t = threading.Thread(target=store.record_history, args=([("r" * 40, None, 0, "t", "a", "m")], [], "now"))
        t.start()
        t.join()
        assert store.walked_count() == before  # #206 review: it read the writer's newer count
    assert store.walked_count() == before + 1
