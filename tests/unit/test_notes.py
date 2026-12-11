"""Notes on symbols: add, edit, filter, delete, and keep them on their symbols (NOTE-01 to NOTE-03,
NOTE-06; ADR-45)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.services.core import Services

BODY = "    total = 0\n    for x in items:\n        total += x * weight\n    return total\n"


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
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text(
        f"def weigh(items, weight):\n{BODY}\n\ndef other():\n    return 1\n\n\ndef third():\n    return 3\n"
    )
    (root / "pkg" / "util.py").write_text("def helper():\n    return 2\n")
    return root


def test_add_edit_filter_and_delete(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh, helper = make_id("py", "pkg/calc.py", "weigh"), make_id("py", "pkg/util.py", "helper")

    a = services.add_note(wid, weigh, "Why **weight**?", ["question", "perf", "perf"], author="dana")
    assert a["anchor_symbol"] == weigh and a["anchor_state"] == "attached" and a["status"] == "open"
    assert a["tags"] == ["perf", "question"] and a["author"] == "dana" and a["author_kind"] == "human"
    assert "anchor_fingerprint" not in a and "anchor_text" not in a
    b = services.add_note(wid, helper, "Helper note", ["perf"], author_kind="agent")

    assert [n["id"] for n in services.list_notes(wid)["items"]] == [b["id"], a["id"]]  # newest first
    assert services.list_notes(wid, tag="question")["items"] == [a]
    assert services.list_notes(wid, symbol_id=helper)["items"] == [b]
    assert services.list_notes(wid, author="dana")["total"] == 1
    assert services.list_notes(wid, path_prefix="pkg/util.py")["items"] == [b]
    assert services.list_notes(wid, path_prefix="pkg")["total"] == 2
    assert services.list_notes(wid, path_prefix="pk")["total"] == 0

    done = services.update_note(wid, a["id"], body="Fixed.", tags=[], status="resolved")
    assert (done["body"], done["tags"], done["status"]) == ("Fixed.", [], "resolved")
    assert done["updated_at"] >= a["updated_at"] and done["created_at"] == a["created_at"]
    assert services.list_notes(wid, status="open")["items"] == [b]
    assert services.get_note(wid, a["id"]) == done

    for bad in (
        lambda: services.add_note(wid, weigh, "  "),
        lambda: services.add_note(wid, weigh, "x", ["ok", ""]),
        lambda: services.update_note(wid, a["id"], status="closed"),
        lambda: services.list_notes(wid, state="lost"),
    ):
        with pytest.raises(CodeIthaxError) as e:
            bad()
        assert e.value.code == "bad_request"
    with pytest.raises(CodeIthaxError) as e:
        services.add_note(wid, make_id("py", "pkg/calc.py", "nothing"), "x")
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError) as e:
        services.add_note(wid, "not an id", "x")
    assert e.value.code == "bad_symbol_id"

    services.delete_note(wid, a["id"])
    with pytest.raises(CodeIthaxError) as e:
        services.get_note(wid, a["id"])
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError) as e:
        services.delete_note(wid, a["id"])
    assert e.value.code == "not_found"


def test_notes_follow_edits_moves_and_renames(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    calc = root / "pkg" / "calc.py"
    weigh = make_id("py", "pkg/calc.py", "weigh")
    other = make_id("py", "pkg/calc.py", "other")
    note = services.add_note(wid, weigh, "Keep me")["id"]
    lost = services.add_note(wid, other, "Gone with it")["id"]
    start = services.bus.seq

    def events() -> list[object]:
        return [e for e in services.bus.since(start) or [] if e.type == "note.anchor_changed"]

    # edited in place: the ID still holds
    calc.write_text(calc.read_text().replace("total += x * weight", "total += x * weight  # scaled"))
    _index(services, wid)
    assert services.get_note(wid, note)["anchor_state"] == "attached" and not events()

    # renamed, with a small edit: found again by likeness in the same file
    calc.write_text(calc.read_text().replace("def weigh(", "def weighted_sum(").replace("total = 0", "total = 0.0"))
    _index(services, wid)
    renamed = make_id("py", "pkg/calc.py", "weighted_sum")
    got = services.get_note(wid, note)
    assert (got["anchor_symbol"], got["anchor_state"]) == (renamed, "moved")

    # moved to another file unchanged: found again by its fingerprint
    text = calc.read_text()
    cut = text.index("def weighted_sum(")
    end = text.index("def other(")
    (root / "pkg" / "util.py").write_text("def helper():\n    return 2\n\n\n" + text[cut:end])
    calc.write_text(text[:cut] + text[end:])
    _index(services, wid)
    got = services.get_note(wid, note)
    assert (got["anchor_symbol"], got["anchor_state"]) == (make_id("py", "pkg/util.py", "weighted_sum"), "moved")

    # deleted: waits for review, never deleted
    calc.write_text(calc.read_text().replace("def other():\n    return 1\n", ""))
    _index(services, wid)
    assert services.get_note(wid, lost)["anchor_state"] == "needs_review"
    assert services.list_notes(wid, state="needs_review")["items"][0]["id"] == lost
    assert services.project_health(wid, path_prefix="pkg/calc.py")["notes_needing_review"] == 1
    assert services.project_health(wid, path_prefix="pkg/util.py")["notes_needing_review"] == 0

    # its symbol comes back: attached again
    calc.write_text(calc.read_text() + "\n\ndef other():\n    return 1\n")
    _index(services, wid)
    assert services.get_note(wid, lost)["anchor_state"] == "attached"

    # moved by hand to another symbol
    third = make_id("py", "pkg/calc.py", "third")
    assert services.update_note(wid, lost, symbol_id=third)["anchor_symbol"] == third
    changed = [n for e in events() for n in e.data["notes"]]  # type: ignore[attr-defined]
    assert changed.count(note) == 2 and changed.count(lost) == 3


def test_a_cancelled_pass_moves_no_note(tmp_path: Path, services: Services) -> None:
    from codeithax.index.indexer import IndexReport

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "pkg/calc.py", "other"), "x")["id"]
    ws = services.workspaces.get(wid)
    ws.store.remove_file("pkg/calc.py")  # as if a pass stopped before writing the file again
    services._after_index(ws, IndexReport(cancelled=True))
    assert services.get_note(wid, note)["anchor_state"] == "attached"
    services._after_index(ws, IndexReport(), full=False)  # a watcher pass that did finish
    assert services.get_note(wid, note)["anchor_state"] == "needs_review"


def test_a_failed_reanchor_never_fails_the_pass(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import notes

    def boom(ws: object) -> list[str]:
        raise RuntimeError("boom")

    monkeypatch.setattr(notes, "reanchor", boom)
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)  # asserts the job ends done


async def test_notes_over_rest_and_mcp(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, build_mcp

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    token, port = "t" * 40, 47137
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        r = c.post(f"/api/v1/ws/{wid}/notes", json={"symbol_id": weigh, "body": "Hi", "tags": ["t"]}, headers=auth)
        assert r.status_code == 201
        nid = r.json()["id"]
        assert c.get(f"/api/v1/ws/{wid}/notes", params={"id": weigh}, headers=auth).json()["total"] == 1
        r = c.patch(f"/api/v1/ws/{wid}/notes/{nid}", json={"status": "resolved"}, headers=auth)
        assert r.json()["status"] == "resolved"
        assert c.get(f"/api/v1/ws/{wid}/notes/{nid}", headers=auth).json()["body"] == "Hi"
        assert c.delete(f"/api/v1/ws/{wid}/notes/{nid}", headers=auth).status_code == 204
        assert c.get(f"/api/v1/ws/{wid}/notes/{nid}", headers=auth).status_code == 404
        assert c.post(f"/api/v1/ws/{wid}/notes", json={"symbol_id": weigh, "body": ""}, headers=auth).status_code == 400

    services.add_note(wid, weigh, "For agents", ["a"])
    res = await build_mcp(LocalBackend(services)).call_tool("list_notes", {"workspace": wid, "tag": "a"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else json.loads(res.content[0].text)
    assert [n["body"] for n in out["items"]] == ["For agents"]


def test_a_deleted_near_duplicate_waits_for_review(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    twin = f"def first(items, weight):\n{BODY}\n\ndef second(items, weight):\n{BODY}"
    (root / "m.py").write_text(twin)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "m.py", "first"), "x")["id"]
    (root / "m.py").write_text(f"def second(items, weight):\n{BODY}")  # `second` was there all along
    _index(services, wid)
    got = services.get_note(wid, note)
    assert (got["anchor_symbol"], got["anchor_state"]) == (make_id("py", "m.py", "first"), "needs_review")


def test_reanchoring_waits_for_the_index_and_keeps_a_hand_move(tmp_path: Path, services: Services) -> None:
    import threading

    from codeithax.index.indexer import IndexReport

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    other = make_id("py", "pkg/calc.py", "other")
    note = services.add_note(wid, other, "x")["id"]
    ws = services.workspaces.get(wid)
    ws.store.remove_file("pkg/calc.py")
    done = threading.Event()
    with ws.index_lock:  # a pass is part way: re-anchoring waits for it
        worker = threading.Thread(target=lambda: (services._after_index(ws, IndexReport()), done.set()))
        worker.start()
        assert not done.wait(0.3)
    worker.join(10)
    assert done.is_set() and services.get_note(wid, note)["anchor_state"] == "needs_review"
    # a person moves the note while re-anchoring is between its read and its write: the move stays
    ws.store.update_note(note, {"anchor_state": "attached"})  # as if not yet seen gone: re-anchoring will act
    helper = make_id("py", "pkg/util.py", "helper")
    read = ws.store.note_anchors

    def read_then_moved() -> list[object]:
        anchors = read()
        services.update_note(wid, note, symbol_id=helper)
        return anchors  # type: ignore[return-value]

    ws.store.note_anchors = read_then_moved  # type: ignore[method-assign]
    services._after_index(ws, IndexReport())
    got = services.get_note(wid, note)
    assert (got["anchor_symbol"], got["anchor_state"]) == (helper, "attached")


def test_a_same_body_twin_that_was_there_all_along_is_not_a_move(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "m.py").write_text(
        "class A:\n    def run(self):\n        return 1\n\n\nclass B:\n    def run(self):\n        return 1\n"
    )
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "m.py", "A.run"), "x")["id"]
    (root / "m.py").write_text("class B:\n    def run(self):\n        return 1\n")  # same body hash as A.run
    _index(services, wid)
    assert services.get_note(wid, note)["anchor_state"] == "needs_review"


def test_a_note_stored_before_peers_gets_them_on_the_next_pass(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    note = services.add_note(wid, weigh, "x")["id"]
    ws = services.workspaces.get(wid)
    ws.store.update_note(note, {"anchor_peers": None})  # as stored before state.db version 9
    _index(services, wid)
    peers = ws.store.get_note(note)["anchor_peers"]
    assert peers is not None and make_id("py", "pkg/calc.py", "other") in peers
