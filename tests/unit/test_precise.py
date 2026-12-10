"""Jedi upgrades Python call edges to high confidence (IDX-07)."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.index.upgrade import upgrade_calls
from codeithax.services.core import Services
from codeithax.store.repo import Store

GO = "py:b.py:go"
ENGINE_START = "py:a.py:Engine.start"
CAR_START = "py:a.py:Car.start"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        st = (root / rel).stat()  # out of the racy window, so a pass trusts size and time
        os.utime(root / rel, ns=(st.st_atime_ns, st.st_mtime_ns - 10_000_000_000))
    return root


ENGINE = "class Engine:\n    def start(self):\n        pass\n\n\ndef make():\n    return Engine()\n"
USER = "from a import make\n\n\ndef go():\n    e = make()\n    e.start()\n"


def _calls(store: Store) -> set[tuple[str, str, str]]:
    return {(s, d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s == GO}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "data")
    yield st
    st.close()


def test_a_name_match_is_confirmed_at_high_confidence(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    # `e.start()`: e is no import, so only the unique-name fallback binds it, at low confidence.
    assert (GO, ENGINE_START, "low") in _calls(store)
    rep = upgrade_calls(root, store, threading.Lock())
    assert rep.files == 2 and rep.confirmed >= 2  # go -> make and go -> Engine.start
    assert _calls(store) == {(GO, "py:a.py:make", "high"), (GO, ENGINE_START, "high")}


def test_a_call_the_name_fallback_cannot_decide_gets_an_edge(tmp_path: Path, store: Store) -> None:
    two = ENGINE + "\n\nclass Car:\n    def start(self):\n        pass\n"
    root = _write(tmp_path / "p", {"a.py": two, "b.py": USER})
    index_workspace(root, store)
    assert not any(d.endswith(".start") for _, d, _ in _calls(store))  # two `start`s: never guessed
    upgrade_calls(root, store, threading.Lock())
    assert (GO, ENGINE_START, "high") in _calls(store)
    assert not any(d == CAR_START for _, d, _ in _calls(store))


def test_a_file_changed_since_indexing_is_left_alone(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    (root / "b.py").write_text(USER + "\n# edited, not indexed yet\n")
    rep = upgrade_calls(root, store, threading.Lock(), paths=["b.py"])
    assert rep.files == 0 and (GO, ENGINE_START, "low") in _calls(store)


def test_re_indexing_a_file_drops_its_jedi_evidence(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    _write(root, {"b.py": USER + "\n# edited\n"})
    index_workspace(root, store)
    assert (GO, ENGINE_START, "low") in _calls(store)  # until the next upgrade looks at b.py again


def test_a_precise_answer_rebinds_a_wrong_target(tmp_path: Path, store: Store) -> None:
    two = ENGINE + "\n\nclass Car:\n    def start(self):\n        pass\n"
    root = _write(tmp_path / "p", {"a.py": two, "b.py": USER})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    sites = store.call_sites("b.py")
    assert sites is not None
    content_hash, calls = sites
    start = next(ref_id for ref_id, _, _, name in calls if name == "start")
    # A later answer that names Car.start (line 12) moves the edge there: the higher tier decides.
    assert store.apply_precise("b.py", content_hash, [(start, "a.py", 12, "start")]) == 1
    assert (GO, CAR_START, "high") in _calls(store)
    assert not any(d == ENGINE_START for _, d, _ in _calls(store))
    assert store.apply_precise("b.py", b"stale hash", [(start, "a.py", 2, "start")]) == 0


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2, precise=True)
    yield s
    s.close()


def test_the_index_job_queues_the_upgrade(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    assert ws.precise_job is not None
    services.jobs.wait(ws.precise_job, timeout=60)
    assert _calls(ws.store) == {(GO, "py:a.py:make", "high"), (GO, ENGINE_START, "high")}
    jobs = {j["type"]: j for j in services.list_jobs(wid)}
    assert jobs["precise"]["started_by"] == "system" and jobs["precise"]["result"]["files"] == 2


def test_requests_while_an_upgrade_waits_join_it(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(root, ws.store)
    with ws.index_lock:  # the job waits here for its first file
        first = services._submit_precise(ws, ["a.py"], "system")
        assert services._submit_precise(ws, ["b.py"], "system") == first
        assert services.start_precise(wid)["job_id"] == first
    services.jobs.wait(first, timeout=60)
    assert [j["type"] for j in services.list_jobs(wid)].count("precise") == 1
    assert (GO, ENGINE_START, "high") in _calls(ws.store)
    again = services.start_precise(wid)["job_id"]  # the first has finished, so this is a new job
    assert again != first


def test_compiled_extensions_in_importable_folders(tmp_path: Path) -> None:
    from codeithax.precise.jedi_upgrade import compiled_extensions

    root = _write(tmp_path / "p", {"pkg/__init__.py": "", "pkg/fast.cpython-312-x86_64-linux-gnu.so": "x"})
    (root / ".venv/lib").mkdir(parents=True)
    (root / ".venv/lib/numpy_core.so").write_text("x")  # not importable from the workspace: never counted
    (root / "node_modules/x").mkdir(parents=True)
    (root / "node_modules/x/addon.so").write_text("x")
    assert compiled_extensions(root) == ["pkg/fast.cpython-312-x86_64-linux-gnu.so"]


def test_an_untrusted_workspace_with_compiled_extensions_is_not_upgraded(tmp_path: Path, services: Services) -> None:
    from codeithax.core.errors import CodeIthaxError
    from codeithax.core.trust import set_trusted

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER, "native.pyd": "not a real module"})
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    assert ws.precise_job is None  # the automatic upgrade after indexing was skipped
    with pytest.raises(CodeIthaxError) as e:
        services.start_precise(wid)
    assert e.value.code == "untrusted_workspace"
    with pytest.raises(CodeIthaxError, match="started_by"):
        services.start_precise(wid, started_by="robot")
    set_trusted(root, True)
    services.jobs.wait(services.start_precise(wid)["job_id"], timeout=60)
    assert (GO, ENGINE_START, "high") in _calls(ws.store)


def test_the_rest_route_starts_the_upgrade(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    with TestClient(create_app(services, "t" * 40, 47123), base_url="http://127.0.0.1:47123") as c:
        c.headers["Authorization"] = "Bearer " + "t" * 40
        wid = c.post("/api/v1/ws", json={"root": str(root)}).json()["id"]
        services.jobs.wait(c.post(f"/api/v1/ws/{wid}/index").json()["job_id"], timeout=30)
        job = c.post(f"/api/v1/ws/{wid}/precise").json()["job_id"]
        services.jobs.wait(job, timeout=60)
        assert c.get(f"/api/v1/ws/{wid}/jobs/{job}").json()["state"] == "done"
        assert "index.precise" in c.get("/api/v1/hello").json()["capabilities"]
