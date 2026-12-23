"""Workspace details, forgetting a workspace and its per-user settings (WS-01, WS-02, ADR-71)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import watchfiles
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core.build_config import save_command
from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Resolver
from codeithax.core.paths import workspace_data_dir
from codeithax.index.ignore import IgnoreRules
from codeithax.runner.jobs import JobContext
from codeithax.services import core
from codeithax.services.core import Services, _git_branch

PORT = 47123
TOKEN = "t" * 40
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "proj"
    (r / "pkg").mkdir(parents=True)
    (r / "gen").mkdir()
    (r / "node_modules" / "dep").mkdir(parents=True)
    (r / "pyproject.toml").write_text("[project]\nname = 'p'\n")
    (r / "a.py").write_text("def f():\n    return 1\n")
    (r / "gen" / "g.py").write_text("def g():\n    return 2\n")
    (r / "pkg" / "package.json").write_text("{}\n")
    (r / "pkg" / "x.js").write_text("function x() { return 3; }\n")
    (r / "node_modules" / "dep" / "package.json").write_text("{}\n")  # an ignored folder: no sub-project
    (r / ".git").mkdir()
    (r / ".git" / "HEAD").write_text("ref: refs/heads/feature/x\n")
    return r


def _open_and_index(client: TestClient, services: Services, root: Path) -> str:
    wid = str(client.post("/api/v1/ws", json={"root": str(root)}).json()["id"])
    job = client.post(f"/api/v1/ws/{wid}/index").json()["job_id"]
    services.jobs.wait(job, timeout=30)
    return wid


def _paths(client: TestClient, wid: str) -> set[str]:
    return {f["path"] for f in client.get(f"/api/v1/ws/{wid}/files").json()["items"]}


def test_workspace_details(client: TestClient, services: Services, root: Path) -> None:
    wid = _open_and_index(client, services, root)
    ws = client.get(f"/api/v1/ws/{wid}").json()
    assert ws["id"] == wid and ws["counts"]["files"] == 3
    assert {(s["root"], s["kind"]) for s in ws["subprojects"]} == {(".", "python"), ("pkg", "node")}
    assert next(s for s in ws["subprojects"] if s["kind"] == "python")["langs"] == ["py"]
    assert ws["languages"] == [{"lang": "py", "files": 2}, {"lang": "js", "files": 1}]
    assert ws["indexed_at"] and ws["index_bytes"] > 0
    assert ws["precise"] == {"jedi": False, "scip_at": None, "pyright_at": None}
    assert ws["git_branch"] == "feature/x"
    assert "subprojects" not in client.get("/api/v1/ws").json()[0]  # the list stays cheap


def test_git_branch_is_read_from_head(tmp_path: Path) -> None:
    assert _git_branch(tmp_path) is None  # not a repository
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("0123456789abcdef\n")
    assert _git_branch(tmp_path) is None  # detached
    wt = tmp_path / "wt"
    wt.mkdir()
    (tmp_path / "gitdir").mkdir()
    (tmp_path / "gitdir" / "HEAD").write_text("ref: refs/heads/main\n")
    (wt / ".git").write_text("gitdir: ../gitdir\n")  # a worktree points at its own git folder
    assert _git_branch(wt) == "main"


def test_settings_skip_folders_and_keep_commands_cli_only(client: TestClient, services: Services, root: Path) -> None:
    wid = _open_and_index(client, services, root)
    url = f"/api/v1/ws/{wid}/settings"
    assert client.get(url).json() == {
        "skip": [],
        "test_run_timeout_s": 3600,
        "build_command": None,
        "build_command_cli": "codeithax build set",
    }
    assert "gen/g.py" in _paths(client, wid)

    got = client.put(url, json={"skip": ["gen/", "  "], "test_run_timeout_s": 600}).json()
    assert got["skip"] == ["gen/"] and got["test_run_timeout_s"] == 600
    for job in services.jobs._running.copy():  # the full pass the skip change started
        services.jobs.wait(job, timeout=30)
    assert "gen/g.py" not in _paths(client, wid) and "a.py" in _paths(client, wid)
    assert IgnoreRules(root).ignored("gen/g.py")

    # Commands are set from the CLI only (ADR-30, ADR-36): the endpoint shows the build command, never takes one.
    save_command(root, ["make", "all"])
    assert client.get(url).json()["build_command"] == ["make", "all"]
    r = client.put(url, json={"build_command": ["sh", "-c", "evil"]})
    assert r.status_code == 422
    assert client.get(url).json()["build_command"] == ["make", "all"]

    # A bad value of one setting writes neither.
    r = client.put(url, json={"skip": ["src/"], "test_run_timeout_s": 5})
    assert r.status_code == 400 and r.json()["code"] == "bad_request"
    assert client.get(url).json()["skip"] == ["gen/"]
    assert client.put(url, json={"skip": ["a\nb"]}).status_code == 400
    for bad in ("!", "\\", "[z-a]"):  # lines pathspec refuses: taking one would break every pass and this page
        r = client.put(url, json={"skip": ["src/", bad]})
        assert r.status_code == 400 and "gitignore pattern" in r.json()["detail"], bad
    assert client.get(url).json()["skip"] == ["gen/"]
    # A skip file edited by hand keeps its good lines and drops the others.
    (workspace_data_dir(root) / "skip.json").write_text(json.dumps({"skip": ["gen/", "!", "[z-a]", 3]}))
    assert client.get(url).json()["skip"] == ["gen/"] and client.get(f"/api/v1/ws/{wid}").status_code == 200

    got = client.put(url, json={"skip": []}).json()
    assert got["skip"] == [] and got["test_run_timeout_s"] == 600
    for job in services.jobs._running.copy():
        services.jobs.wait(job, timeout=30)
    assert "gen/g.py" in _paths(client, wid)  # unskipped files come back


def test_forget_keeps_state_and_purge_deletes_it(client: TestClient, services: Services, root: Path) -> None:
    wid = _open_and_index(client, services, root)
    data = workspace_data_dir(root)
    r = client.post(f"/api/v1/ws/{wid}/notes", json={"symbol_id": "py:a.py:f", "body": "keep me"})
    assert r.status_code == 201
    client.put(f"/api/v1/ws/{wid}/settings", json={"test_run_timeout_s": 900})

    assert client.delete(f"/api/v1/ws/{wid}").status_code == 204
    assert client.get(f"/api/v1/ws/{wid}").status_code == 404
    assert client.delete(f"/api/v1/ws/{wid}").status_code == 404
    assert not (data / "index.db").exists() and (data / "state.db").exists()

    again = _open_and_index(client, services, root)  # the folder opens again: notes and settings are back
    assert again == wid and client.get(f"/api/v1/ws/{wid}").json()["counts"]["files"] == 3
    assert [n["body"] for n in client.get(f"/api/v1/ws/{wid}/notes").json()["items"]] == ["keep me"]
    assert client.get(f"/api/v1/ws/{wid}/settings").json()["test_run_timeout_s"] == 900

    assert client.delete(f"/api/v1/ws/{wid}", params={"purge": "true"}).status_code == 204
    assert not data.exists()
    assert root.joinpath("a.py").exists()  # the project itself is never touched


def test_forget_stops_the_workspaces_jobs(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    started = threading.Event()

    def runs(ctx: JobContext) -> dict[str, object]:
        started.set()
        while not ctx.cancelled():
            threading.Event().wait(0.01)
        return {}

    running = services.jobs.submit(wid, ws.store, "slow", runs)
    queued = services.jobs.submit(wid, ws.store, "later", lambda ctx: {})
    assert started.wait(5)
    services.forget_workspace(wid)
    reopened = str(services.open_workspace(root)["id"])
    assert services.job_status(reopened, running)["state"] == "cancelled"
    assert services.job_status(reopened, queued)["state"] == "cancelled"


def test_forget_gives_up_on_a_job_that_will_not_stop(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    release, started = threading.Event(), threading.Event()

    def stuck(ctx: JobContext) -> dict[str, object]:
        started.set()
        release.wait(10)
        return {}

    services.jobs.submit(wid, ws.store, "stuck", stuck)
    queued = services.jobs.submit(wid, ws.store, "behind", lambda ctx: {"cancelled": ctx.cancelled()})
    assert started.wait(5)
    stop = services.jobs.stop_workspace
    services.jobs.stop_workspace = lambda w, timeout=30.0: stop(w, timeout=0.2)  # type: ignore[method-assign]
    with pytest.raises(Exception, match="did not stop"):
        services.forget_workspace(wid)
    release.set()
    services.jobs.wait(queued, timeout=10)
    behind = services.job_status(wid, queued)  # the workspace stayed open: its other jobs are not stopped
    assert behind["state"] == "done" and behind["result"] == {"cancelled": False}
    assert services.workspace(wid)["id"] == wid  # still open and usable
    job = services.start_index(wid)["job_id"]  # and takes jobs again
    services.jobs.wait(job, timeout=30)
    assert services.job_status(wid, job)["state"] == "done"


def test_a_skip_change_reaches_the_watcher(services: Services, root: Path) -> None:
    """The watcher's own rules are read again, so a file saved in a newly skipped folder stays out."""
    services.watch = True
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    watcher = services._watchers[wid]
    services.put_workspace_settings(wid, skip=["gen/"])
    if ws.full_pass_job:
        services.jobs.wait(ws.full_pass_job, timeout=30)
    (root / "gen" / "h.py").write_text("def h():\n    return 4\n")
    (root / "b.py").write_text("def b():\n    return 5\n")
    assert not watcher._wanted(watchfiles.Change.added, str(root / "gen" / "h.py"))
    assert watcher._wanted(watchfiles.Change.added, str(root / "b.py"))


def test_scip_at_is_the_last_scip_job_while_its_evidence_is_in_the_index(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    store = services.workspaces.get(wid).store
    for job_id, finished in (("old", "2026-12-01T00:00:00Z"), ("new", "2026-12-02T00:00:00Z")):
        store.create_job(job_id, "scip", {}, "user", 1)
        store.update_job(job_id, state="done", finished_at=finished)
    store.create_job("failed", "scip", {}, "user", 1)
    store.update_job("failed", state="failed", finished_at="2026-12-03T00:00:00Z")
    assert services.workspace(wid)["precise"]["scip_at"] is None  # no SCIP evidence in the index

    with store.tx() as c:
        edge, file_id = c.execute("SELECT e.id, f.id FROM idx.edges e, idx.files f LIMIT 1").fetchone()
        c.execute(
            "INSERT INTO idx.edge_evidence(edge_id, resolver, confidence, file_id, recorded_at) VALUES (?,?,?,?,?)",
            (edge, int(Resolver.SCIP), 2, file_id, "2026-12-02T00:00:00Z"),
        )
    assert services.workspace(wid)["precise"]["scip_at"] == "2026-12-02T00:00:00Z"  # the newest done job

    with store.tx() as c:
        c.execute("DELETE FROM idx.edge_evidence WHERE resolver=?", (int(Resolver.SCIP),))
    assert services.workspace(wid)["precise"]["scip_at"] is None  # the index lost it (a re-index)


def test_a_request_that_found_the_workspace_before_it_closed_gets_not_found(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    stale = services.workspaces.get(wid)
    services.forget_workspace(wid)
    with pytest.raises(CodeIthaxError) as e:
        stale.store.counts()
    assert e.value.code == "not_found"


def test_a_purge_keeps_the_folder_closed_and_names_what_it_left(
    services: Services, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(root)["id"])
    events: list[dict[str, object]] = []
    seen_open: list[str] = []

    def rmtree(path: Path, onexc: Callable[..., None]) -> None:
        try:
            services.open_workspace(root)  # another request for the folder while it is deleted
        except CodeIthaxError as err:
            seen_open.append(err.code)
        onexc(None, str(path / "state.db"), OSError("in use"))

    monkeypatch.setattr(core.shutil, "rmtree", rmtree)
    mark = services.bus.seq
    with pytest.raises(CodeIthaxError) as e:
        services.forget_workspace(wid, purge=True)
    assert e.value.code == "conflict" and e.value.extra["left"] == [str(workspace_data_dir(root) / "state.db")]
    assert seen_open == ["conflict"]
    events = [ev.data for ev in services.bus.since(mark) or [] if ev.type == "workspace.closed"]
    assert events == [{"purged": False}]
    assert services.open_workspace(root)["id"] == wid  # once done, the folder opens again


def test_a_not_line_in_skip_takes_back_what_gitignore_leaves_out(services: Services, root: Path) -> None:
    (root / ".gitignore").write_text("gen/\n")
    assert IgnoreRules(root).ignored("gen/g.py")
    wid = str(services.open_workspace(root)["id"])
    services.put_workspace_settings(wid, skip=["!gen/"])
    assert not IgnoreRules(root).ignored("gen/g.py")
    assert IgnoreRules(root).ignored("node_modules/dep/package.json")  # built-in folders stay out


def test_a_failed_delete_still_lets_the_folder_open_again(
    services: Services, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(root)["id"])
    real = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "index.db":
            raise PermissionError(13, "in use", str(self))
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    mark = services.bus.seq
    with pytest.raises(CodeIthaxError) as err:
        services.forget_workspace(wid)
    monkeypatch.undo()
    assert err.value.code == "conflict"
    assert [Path(p).name for p in err.value.extra["left"]] == ["index.db"]
    events = [ev.data for ev in services.bus.since(mark) or [] if ev.type == "workspace.closed"]
    assert events == [{"purged": False}]
    assert services.open_workspace(root)["id"] == wid
    job = services.start_index(wid)["job_id"]  # and its jobs run
    services.jobs.wait(job, timeout=30)
    assert services.job_status(wid, job)["state"] == "done"


def test_giving_up_keeps_a_cancel_the_user_asked_for(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    release, started = threading.Event(), threading.Event()

    def stuck(ctx: JobContext) -> dict[str, object]:
        started.set()
        release.wait(10)
        return {"cancelled": ctx.cancelled()}

    job = services.jobs.submit(wid, ws.store, "stuck", stuck)
    assert started.wait(5)
    services.jobs.cancel(job)  # the user's Cancel, before the delete
    assert not services.jobs.stop_workspace(wid, timeout=0.2)
    services.jobs.resume_workspace(wid)
    release.set()
    services.jobs.wait(job, timeout=10)
    assert services.job_status(wid, job)["state"] == "cancelled"


def test_giving_up_keeps_a_cancel_pressed_during_the_wait(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    release, started = threading.Event(), threading.Event()

    def stuck(ctx: JobContext) -> dict[str, object]:
        started.set()
        release.wait(10)
        return {"cancelled": ctx.cancelled()}

    job = services.jobs.submit(wid, ws.store, "stuck", stuck)
    assert started.wait(5)
    timer = threading.Timer(0.1, services.jobs.cancel, args=(job,))  # the user's Cancel, while forgetting waits
    timer.start()
    assert not services.jobs.stop_workspace(wid, timeout=0.5)
    timer.join()
    services.jobs.resume_workspace(wid)
    release.set()
    services.jobs.wait(job, timeout=10)
    assert services.job_status(wid, job)["state"] == "cancelled"


def test_giving_up_takes_back_only_its_own_stop(services: Services, root: Path) -> None:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    release, started = threading.Event(), threading.Event()

    def stuck(ctx: JobContext) -> dict[str, object]:
        started.set()
        release.wait(10)
        return {"cancelled": ctx.cancelled()}

    job = services.jobs.submit(wid, ws.store, "stuck", stuck)
    assert started.wait(5)
    assert not services.jobs.stop_workspace(wid, timeout=0.2)
    services.jobs.resume_workspace(wid)
    release.set()
    services.jobs.wait(job, timeout=10)
    assert services.job_status(wid, job)["state"] == "done"
