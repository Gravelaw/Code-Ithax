"""Summaries: the context a README is written from, drafts, review and staleness (DOC-02, DOC-03, DOC-05,
DOC-06; ADR-73)."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from codeithax.api.app import create_app
from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.core.policy import set_policy
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp
from codeithax.services.core import Services


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _index(services: Services, wid: str) -> None:
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for d in ("pkg/sub", "app", "tests"):
        (root / d).mkdir(parents=True)
    (root / "README.md").write_bytes(b"# Old\n")  # bytes: the same on Windows
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "sub" / "__init__.py").write_text("")
    (root / "pkg" / "core.py").write_text(
        'def base():\n    """The base value.\n\n    Always one."""\n    return 1\n\n\n'
        "class Shape:\n    def area(self):\n        return base()\n"
    )
    (root / "pkg" / "sub" / "util.py").write_text("from pkg.core import base\n\n\ndef helper():\n    return base()\n")
    (root / "app" / "main.py").write_text(
        "from pkg.core import Shape, base\nfrom pkg.sub.util import helper\n\n\n"
        "def run():\n    return Shape().area() + helper() + base()\n"
    )
    (root / "tests" / "test_core.py").write_text(
        "from pkg.core import base\n\n\ndef test_base():\n    assert base() == 1\n"
    )
    return root


def _open(services: Services, tmp_path: Path) -> tuple[Path, str]:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    return root, wid


def test_context_of_a_folder_comes_from_the_index(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, wid = _open(services, tmp_path)
    ctx = services.summary_context(wid, "/pkg/")
    assert ctx["path"] == "pkg" and ctx["kind"] == "module"
    assert ctx["doc_path"] == "pkg/README.md" and ctx["doc"] is None
    assert [f["path"] for f in ctx["files"]] == [
        "pkg/__init__.py",
        "pkg/core.py",
        "pkg/sub/__init__.py",
        "pkg/sub/util.py",
    ]
    core = next(f for f in ctx["files"] if f["path"] == "pkg/core.py")
    shape = make_id("py", "pkg/core.py", "Shape")
    assert [(s["name"], s["parent"]) for s in core["symbols"]] == [("base", None), ("Shape", None), ("area", shape)]
    assert core["symbols"][0]["doc"] == "The base value."  # the first line only

    key = {s["name"]: s for s in ctx["key_symbols"]}
    assert ctx["key_symbols"][0]["name"] == "base"  # used by util.py and main.py, not by its own file or tests
    assert key["base"]["docstring"].startswith("The base value.") and key["base"]["path"] == "pkg/core.py"
    assert key["base"]["tests"] == "untested"  # no test discovered yet
    assert "Shape" in key and "run" not in key  # outside the folder

    rel = ctx["relationships"]
    assert {(r["source"], r["target"]) for r in rel["inside"]} == {("pkg/sub", "pkg/core.py")}
    assert [r["folder"] for r in rel["used_by"]] == ["app"]  # tests/ is not code that uses it
    assert rel["uses"] == []
    assert ctx["stats"]["app"]["files"] == 4 and "groups" in ctx["stats"]
    assert ctx["tests"]["path_prefix"] == "pkg"
    assert len(ctx["source_hash"]) == 64

    project = services.summary_context(wid, "")
    assert project["kind"] == "readme" and project["doc_path"] == "README.md" and project["doc"] == "# Old\n"
    assert [r["folder"] for r in project["relationships"]["used_by"]] == []  # nothing is outside it
    assert ("app", "pkg") in {(r["source"], r["target"]) for r in project["relationships"]["inside"]}
    assert all(not f["path"].startswith("tests/") for f in project["files"])  # test files are tests, not outline

    for bad, code in (("pkg/core.py", "bad_request"), ("../x", "bad_request"), ("pkg/./sub", "bad_request"),
                      ("a\\b", "bad_request"), ("nothing", "not_found")):  # fmt: skip
        with pytest.raises(CodeIthaxError) as e:
            services.summary_context(wid, bad)
        assert e.value.code == code, bad
    assert root.joinpath("README.md").read_text() == "# Old\n"

    from codeithax.services import summaries

    monkeypatch.setattr(summaries, "MAX_OUTLINE", 2)
    monkeypatch.setattr(summaries, "MAX_FILES", 1)
    small = services.summary_context(wid, "pkg")
    assert small["outline_truncated"] and small["files_total"] == 4 and len(small["files"]) == 1
    assert sum(len(f["symbols"]) for f in small["files"]) <= 2


def test_a_draft_is_reviewed_then_written_and_goes_stale(tmp_path: Path, services: Services) -> None:
    root, wid = _open(services, tmp_path)
    set_policy(root, "save_summary", "allow")
    seq = services.bus.seq
    saved = services.agent_save_summary(wid, "pkg", "# pkg\n\nShapes.\n")
    assert saved["state"] == "saved"
    sid = saved["summary"]["id"]
    assert not (root / "pkg" / "README.md").exists()  # nothing written before the user accepts
    got = services.get_summary(wid, sid)
    assert got["markdown"] == "# pkg\n\nShapes.\n" and got["doc"] is None and got["doc_changed"] is False
    assert got["status"] == "draft" and got["author"] == "mcp" and got["route"] == "agent" and not got["stale"]

    (root / "tests" / "test_core.py").write_text("from pkg.core import base\n\n\ndef test_base():\n    assert base()\n")
    _index(services, wid)
    assert not services.get_summary(wid, sid)["stale"]  # tests are not what it describes
    (root / "pkg" / "core.py").write_text((root / "pkg" / "core.py").read_text().replace("return 1", "return 2"))
    _index(services, wid)
    assert services.get_summary(wid, sid)["stale"]  # a body it describes changed (DOC-05)

    done = services.accept_summary(wid, sid, markdown="# pkg\n\nEdited.\n")
    assert done["status"] == "accepted" and done["decided_at"] and done["markdown"] == "# pkg\n\nEdited.\n"
    assert (root / "pkg" / "README.md").read_text() == "# pkg\n\nEdited.\n"  # the user's edit
    for again in (lambda: services.accept_summary(wid, sid), lambda: services.discard_summary(wid, sid)):
        with pytest.raises(CodeIthaxError) as e:
            again()
        assert e.value.code == "conflict"
    events = [e.data["summaries"] for e in services.bus.since(seq) or [] if e.type == "summary.updated"]
    assert events == [[sid], [sid]]

    other = services.agent_save_summary(wid, "pkg/sub", "# sub\n")["summary"]["id"]
    assert services.discard_summary(wid, other)["status"] == "discarded"
    assert not (root / "pkg" / "sub" / "README.md").exists()
    listed = services.list_summaries(wid)["items"]
    assert [s["id"] for s in listed] == [other, sid] and "markdown" not in listed[0]
    assert [s["id"] for s in services.list_summaries(wid, "pkg")["items"]] == [sid]
    assert [s["id"] for s in services.list_summaries(wid, status="discarded")["items"]] == [other]
    with pytest.raises(CodeIthaxError) as e:
        services.list_summaries(wid, status="old")
    assert e.value.code == "bad_request"
    with pytest.raises(CodeIthaxError) as e:
        services.get_summary(wid, "nope")
    assert e.value.code == "not_found"


def test_accept_refuses_a_changed_doc_and_links(tmp_path: Path, services: Services) -> None:
    root, wid = _open(services, tmp_path)
    set_policy(root, "save_summary", "allow")
    sid = services.agent_save_summary(wid, "", "# Project\n")["summary"]["id"]
    (root / "README.md").write_text("# Someone else's edit\n")
    assert services.get_summary(wid, sid)["doc_changed"] is True
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, sid)
    assert e.value.code == "conflict"  # reviewed against the doc as it was
    assert (root / "README.md").read_text() == "# Someone else's edit\n"
    assert services.accept_summary(wid, sid, force=True)["status"] == "accepted"
    assert (root / "README.md").read_text() == "# Project\n"

    outside = tmp_path / "outside.md"
    outside.write_text("keep\n")
    sid = services.agent_save_summary(wid, "app", "# app\n")["summary"]["id"]
    (root / "app" / "README.md").symlink_to(outside)
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, sid, force=True)
    assert e.value.code == "conflict"  # never through a link
    assert outside.read_text() == "keep\n" and services.get_summary(wid, sid)["status"] == "draft"
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "app", "# app again\n")
    assert e.value.code == "conflict"
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, sid, markdown=" ")
    assert e.value.code == "bad_request"


async def test_agents_save_summaries_under_the_folder_policy(tmp_path: Path, services: Services) -> None:
    root, wid = _open(services, tmp_path)
    mcp = build_mcp(LocalBackend(services))

    async def tool(name: str, **args: object) -> dict[str, Any]:
        res = await mcp.call_tool(name, {"workspace": wid, **args})
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict), res
        return out

    ctx = await tool("get_summary_context", path="pkg")
    assert ctx["path"] == "pkg" and ctx["key_symbols"][0]["name"] == "base"  # no approval to read

    seq = services.bus.seq
    asked = await tool("save_summary", path="/pkg", markdown="# pkg\n")
    assert asked["state"] == "pending" and "summary" not in asked
    aid = str(asked["approval_id"])
    requested = [e.data["arguments"] for e in services.bus.since(seq) or [] if e.type == "approval.requested"]
    assert requested == [{"path": "pkg", "markdown": "# pkg\n"}]
    assert services.list_summaries(wid)["items"] == []
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "pkg", "# other\n", approval_id=aid)
    assert e.value.code == "bad_request"  # an approval is for the draft the user saw
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "pkg", "\n")
    assert e.value.code == "bad_request"  # checked before the user is asked
    services.decide_approval(wid, aid, "allow")
    saved = await tool("save_summary", path="pkg", markdown="# pkg\n", approval_id=aid)
    assert saved["state"] == "saved" and saved["summary"]["status"] == "draft"
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "pkg", "# pkg\n", approval_id=aid)  # used once
    assert e.value.code == "not_approved"

    port, token = 47141, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        got = await remote.call("summary_context", workspace=wid, path="pkg/sub")
        assert got["path"] == "pkg/sub" and got["files"][-1]["path"] == "pkg/sub/util.py"
        set_policy(root, "save_summary", "allow")
        put = await remote.call("agent_save_summary", workspace=wid, path="app", markdown="# app\n")
        assert put["state"] == "saved" and set(put) == {"state", "summary"}
        sid = put["summary"]["id"]
        r = await remote.client.get(f"/api/v1/ws/{wid}/summaries", params={"path": "app"})
        assert [s["id"] for s in r.json()["items"]] == [sid]
        r = await remote.client.get(f"/api/v1/ws/{wid}/summaries/{sid}")
        assert r.json()["markdown"] == "# app\n" and r.json()["doc"] is None
        r = await remote.client.post(f"/api/v1/ws/{wid}/summaries/{sid}/accept", json={"markdown": "# App\n"})
        assert r.status_code == 200 and r.json()["status"] == "accepted"
        assert (root / "app" / "README.md").read_text() == "# App\n"
        r = await remote.client.post(f"/api/v1/ws/{wid}/summaries/{sid}/accept", json={"command": ["x"]})
        assert r.status_code == 422  # no other field
        r = await remote.client.post(f"/api/v1/ws/{wid}/summaries/{sid}/discard")
        assert r.status_code == 409
        r = await remote.client.get(f"/api/v1/ws/{wid}/summaries/missing")
        assert r.status_code == 404
    finally:
        await remote.client.aclose()

    set_policy(root, "save_summary", "deny")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "pkg", "# no\n")
    assert e.value.code == "policy_denied"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_accept_keeps_the_readmes_mode_and_a_new_one_gets_the_default(tmp_path: Path, services: Services) -> None:
    from codeithax.services import summaries

    root, wid = _open(services, tmp_path)
    set_policy(root, "save_summary", "allow")
    (root / "README.md").chmod(0o640)
    sid = services.agent_save_summary(wid, "", "# Project\n")["summary"]["id"]
    services.accept_summary(wid, sid)
    assert (root / "README.md").stat().st_mode & 0o777 == 0o640  # mkstemp's 0600 is not kept
    sid = services.agent_save_summary(wid, "pkg", "# pkg\n")["summary"]["id"]
    services.accept_summary(wid, sid)
    assert (root / "pkg" / "README.md").stat().st_mode & 0o777 == 0o666 & ~summaries._UMASK
    assert os.umask(summaries._UMASK) == summaries._UMASK  # the process umask was put back


def test_links_on_the_way_and_a_gone_folder(tmp_path: Path, services: Services) -> None:
    root, wid = _open(services, tmp_path)
    set_policy(root, "save_summary", "allow")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "README.md").write_text("keep\n")
    sub = services.agent_save_summary(wid, "pkg/sub", "# sub\n")["summary"]["id"]
    (root / "pkg" / "sub").rename(tmp_path / "moved")
    (root / "pkg" / "sub").symlink_to(outside, target_is_directory=True)  # a folder on the way is a link
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, sub, force=True)
    assert e.value.code == "conflict" and (outside / "README.md").read_text() == "keep\n"
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "pkg/sub", "# sub again\n")
    assert e.value.code == "conflict"

    (root / "app" / "README.md").symlink_to(outside / "README.md")
    ctx = services.summary_context(wid, "app")  # the context still comes; the link is not followed
    assert ctx["doc"] is None and ctx["doc_is_link"] is True and ctx["files"]
    assert services.summary_context(wid, "pkg")["doc_is_link"] is False
    set_policy(root, "save_summary", "ask")
    seq = services.bus.seq
    with pytest.raises(CodeIthaxError) as e:
        services.agent_save_summary(wid, "app", "# app\n")
    assert e.value.code == "conflict"  # refused before the user is asked
    assert not [x for x in services.bus.since(seq) or [] if x.type == "approval.requested"]

    set_policy(root, "save_summary", "allow")
    gone = services.agent_save_summary(wid, "tests", "# tests\n")["summary"]["id"]
    (root / "tests").rename(tmp_path / "tests_moved")
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, gone, force=True)
    assert e.value.code == "not_found"
    assert services.get_summary(wid, gone)["status"] == "draft"


def test_a_listing_hashes_each_folder_once(tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.services import summaries

    root, wid = _open(services, tmp_path)
    set_policy(root, "save_summary", "allow")
    for text in ("# a\n", "# b\n", "# c\n"):
        services.agent_save_summary(wid, "pkg", text)
    services.agent_save_summary(wid, "app", "# app\n")
    seen: list[str] = []
    real = summaries.source_hash
    monkeypatch.setattr(summaries, "source_hash", lambda ws, folder: seen.append(folder) or real(ws, folder))
    assert len(services.list_summaries(wid)["items"]) == 4
    assert sorted(seen) == ["app", "pkg"]


def test_secrets_never_reach_the_summary_prompt(tmp_path: Path, services: Services) -> None:
    """A constant's signature is its statement, and docstrings and the old README go out too: every string
    of the context is redacted before it leaves (security review, 2026-12)."""
    from codeithax.services import summaries

    root = _project(tmp_path)
    (root / "pkg" / "settings.py").write_text(
        'AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY1"\n'
        'DATABASE_URL = "postgres://admin:hunter2pass@db.example.com/app"\n'
        'OPENAI_KEY = "sk-proj-abcdefghijklmnopqrstuvwxyz0123456789ABCD"\n\n\n'
        'def connect():\n    """Use token=ghp_abcdefghijklmnopqrstuvwxyz0123456789 to connect."""\n    return 1\n'
    )
    (root / "README.md").write_text("Deploy with password: s3cr3t-Passw0rd-value\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    for path in ("pkg", ""):
        _, user = summaries.prompt(services.summary_context(wid, path))
        for secret in ("wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY1", "hunter2pass", "sk-proj-abcdefghij",
                       "ghp_abcdefghij", "s3cr3t-Passw0rd"):  # fmt: skip
            assert secret not in user, (path, secret)
        assert "[redacted]" in user
        json.loads(user.split("Context (JSON):\n", 1)[1])  # still JSON
