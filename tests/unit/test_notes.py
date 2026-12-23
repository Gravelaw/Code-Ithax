"""Notes on symbols: add, edit, filter, delete, and keep them on their symbols (NOTE-01 to NOTE-03,
NOTE-06; ADR-45)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pygit2
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.history import source
from codeithax.index.ignore import gitignored
from codeithax.mcp.lean import unpack
from codeithax.services import notes_share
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


def test_each_change_to_a_note_is_an_event(tmp_path: Path, services: Services) -> None:
    """Open editors keep their notes current from events (VSC-05): adding, editing, resolving,
    moving and deleting a note, by the user or by an agent, each publish one."""
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh, helper = make_id("py", "pkg/calc.py", "weigh"), make_id("py", "pkg/util.py", "helper")
    seq = services.bus.seq
    a = services.add_note(wid, weigh, "Why?")
    services.update_note(wid, a["id"], body="Why this weight?")
    services.update_note(wid, a["id"], status="resolved")
    services.update_note(wid, a["id"], symbol_id=helper)
    services.delete_note(wid, a["id"])
    seen = [(e.type, e.workspace, e.data["notes"]) for e in services.bus.since(seq) or [] if e.type.startswith("note.")]
    assert seen == [
        ("note.updated", wid, [a["id"]]),
        ("note.updated", wid, [a["id"]]),
        ("note.updated", wid, [a["id"]]),
        ("note.anchor_changed", wid, [a["id"]]),
        ("note.deleted", wid, [a["id"]]),
    ]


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
        # on an inner block (ADR-49)
        got = c.get(f"/api/v1/ws/{wid}/symbol/blocks", params={"id": weigh}, headers=auth).json()
        assert got == {"symbol_id": weigh, "items": [{"path": "for[1]", "kind": "for", "start_line": 3, "end_line": 4}]}
        nothing = make_id("py", "pkg/calc.py", "nothing")
        assert c.get(f"/api/v1/ws/{wid}/symbol/blocks", params={"id": nothing}, headers=auth).status_code == 404
        r = c.post(f"/api/v1/ws/{wid}/notes", json={"symbol_id": f"{weigh}/for[1]", "body": "Loop"}, headers=auth)
        assert r.status_code == 201 and (r.json()["block_path"], r.json()["block_lines"]) == ("for[1]", [3, 4])
        bid = r.json()["id"]
        missing = {"symbol_id": f"{weigh}/while[1]", "body": "x"}
        assert c.post(f"/api/v1/ws/{wid}/notes", json=missing, headers=auth).status_code == 404
        got = c.get(f"/api/v1/ws/{wid}/notes", params={"id": f"{weigh}/for[1]"}, headers=auth).json()
        assert [n["id"] for n in got["items"]] == [bid]
        r = c.patch(f"/api/v1/ws/{wid}/notes/{bid}", json={"symbol_id": weigh}, headers=auth)
        assert (r.json()["block_path"], r.json()["block_lines"]) == (None, None)
        assert c.patch(f"/api/v1/ws/{wid}/notes/{bid}", json=missing, headers=auth).status_code == 404
        assert c.delete(f"/api/v1/ws/{wid}/notes/{bid}", headers=auth).status_code == 204
        # one page, or the count alone (the rail's open-notes badge)
        ids = [
            c.post(f"/api/v1/ws/{wid}/notes", json={"symbol_id": weigh, "body": f"n{i}"}, headers=auth).json()["id"]
            for i in range(3)
        ]
        url = f"/api/v1/ws/{wid}/notes"
        assert c.get(url, params={"status": "open", "limit": 0}, headers=auth).json() == {"items": [], "total": 3}
        page = c.get(url, params={"limit": 2, "offset": 1}, headers=auth).json()
        assert [n["id"] for n in page["items"]] == ids[::-1][1:3] and page["total"] == 3
        assert c.get(url, params={"limit": -1}, headers=auth).status_code == 400

    services.add_note(wid, weigh, "For agents", ["a"])
    res = await build_mcp(LocalBackend(services)).call_tool("list_notes", {"workspace": wid, "tag": "a"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [n["body"] for n in out["items"]] == ["For agents"]
    services.add_note(wid, f"{weigh}/for[1]", "On the loop", ["b"])
    res = await build_mcp(LocalBackend(services)).call_tool(
        "list_notes", {"workspace": wid, "symbol_id": f"{weigh}/for[1]"}
    )
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [(n["body"], n["block_path"], n["block_lines"]) for n in out["items"]] == [("On the loop", "for[1]", [3, 4])]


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

    def read_then_moved(table: str = "notes") -> list[object]:
        anchors = read(table)
        if table == "notes":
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


def test_a_note_follows_its_symbol_when_a_duplicate_suffix_renumbers(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    first = "    def f(x):\n        return x + 1\n"
    second = "    def f(x):\n        return x * 2\n"
    (root / "m.py").write_text(f"if X:\n{first}else:\n{second}")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "m.py", "f~2"), "x")["id"]
    (root / "m.py").write_text(f"if X:\n    pass\nelse:\n{second}")  # the second f is now plain f
    _index(services, wid)
    got = services.get_note(wid, note)
    assert (got["anchor_symbol"], got["anchor_state"]) == (make_id("py", "m.py", "f"), "moved")


def test_a_note_with_peers_stored_as_a_list_is_placed_and_refreshed(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "m.py").write_text(
        "class A:\n    def run(self):\n        return 1\n\n\nclass B:\n    def run(self):\n        return 1\n"
    )
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "m.py", "A.run"), "x")["id"]
    ws = services.workspaces.get(wid)
    listed = sorted(ws.store.get_note(note)["anchor_peers"])
    ws.store.update_note(note, {"anchor_peers": listed})  # as state.db 9 stored them: IDs only
    (root / "m.py").write_text("class B:\n    def run(self):\n        return 1\n")
    _index(services, wid)
    assert services.get_note(wid, note)["anchor_state"] == "needs_review"  # a listed peer stays a twin
    other = services.add_note(wid, make_id("py", "m.py", "B.run"), "y")["id"]
    ws.store.update_note(other, {"anchor_peers": ["py:m.py:B"]})
    _index(services, wid)
    assert isinstance(ws.store.get_note(other)["anchor_peers"], dict)  # refreshed with fingerprints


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


def test_notes_shared_through_git_files(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    folder = root / ".codeithax" / "notes"
    weigh = make_id("py", "pkg/calc.py", "weigh")
    before = services.add_note(wid, weigh, "Made before sharing", ["t"])
    assert not folder.exists()  # sharing is off until turned on
    assert services.notes_sharing(wid) == {"enabled": False}

    got = services.set_notes_sharing(wid, True)
    assert got == {"enabled": True, "read": 0, "written": 1, "deleted": 0, "skipped": 0, "missing": 0}
    path = folder / f"{before['id']}.json"
    doc = json.loads(path.read_text())
    assert doc["body"] == "Made before sharing" and doc["anchor"]["symbol"] == weigh and doc["format_version"] == 1
    assert path.read_text().endswith("}\n") and '\n  "body"' in path.read_text()  # one field per line

    # edits here are written at once; a deletion here removes the file
    services.update_note(wid, before["id"], body="Edited here")
    assert json.loads(path.read_text())["body"] == "Edited here"
    gone = services.add_note(wid, weigh, "Short-lived")["id"]
    assert (folder / f"{gone}.json").exists()
    services.delete_note(wid, gone)
    assert not (folder / f"{gone}.json").exists()

    # a pull changes one note, adds another and removes a third
    doc["body"], doc["updated_at"] = "Edited by a teammate", "2999-01-01T00:00:00.000+00:00"
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    theirs = dict(doc, id="ab" * 16, body="Their new note")
    (folder / f"{theirs['id']}.json").write_text(json.dumps(theirs, indent=2, sort_keys=True) + "\n")
    third = services.add_note(wid, weigh, "Removed upstream")["id"]
    (folder / f"{third}.json").unlink()
    (folder / ("cd" * 16 + ".json")).write_text("{not json")
    (folder / "evil.json").write_text(json.dumps(dict(doc, id="evil")))
    bad = dict(doc, id="ef" * 16, anchor=dict(doc["anchor"], peers="not a list"))
    (folder / f"{bad['id']}.json").write_text(json.dumps(bad))
    seq = services.bus.seq
    got = services.sync_notes(wid)
    assert got == {"enabled": True, "read": 2, "written": 0, "deleted": 1, "skipped": 3, "missing": 0}
    events = {e.type: e.data["notes"] for e in services.bus.since(seq) or [] if e.type.startswith("note.")}
    assert events["note.updated"] == sorted([before["id"], theirs["id"]]) and events["note.deleted"] == [third]
    assert services.get_note(wid, before["id"])["body"] == "Edited by a teammate"
    assert services.get_note(wid, theirs["id"])["body"] == "Their new note"
    with pytest.raises(CodeIthaxError):
        services.get_note(wid, third)
    assert services.sync_notes(wid)["read"] == 0  # nothing new the second time

    # both sides changed (here, as when a re-anchor ran before the pull was read): the newer edit wins
    ws = services.workspaces.get(wid)
    ws.store.update_note(theirs["id"], {"body": "Mine, newer", "updated_at": "2998-01-01T00:00:00.000+00:00"})
    stale = dict(theirs, body="Theirs, older", updated_at="2000-01-01T00:00:00.000+00:00")
    (folder / f"{theirs['id']}.json").write_text(json.dumps(stale, indent=2, sort_keys=True) + "\n")
    assert services.sync_notes(wid)["written"] == 1
    assert json.loads((folder / f"{theirs['id']}.json").read_text())["body"] == "Mine, newer"

    # a note that moves is written again after the pass
    calc = root / "pkg" / "calc.py"
    calc.write_text(calc.read_text().replace("def weigh(", "def weighted(").replace("total = 0", "total = 0.0"))
    _index(services, wid)
    assert json.loads(path.read_text())["anchor"] == json.loads(path.read_text())["anchor"] | {
        "symbol": make_id("py", "pkg/calc.py", "weighted"),
        "state": "moved",
    }

    # off: files stay, nothing more is written; on again: every note written afresh, none lost
    assert services.set_notes_sharing(wid, False)["enabled"] is False
    services.update_note(wid, before["id"], body="Not written")
    assert json.loads(path.read_text())["body"] != "Not written"
    for f in folder.glob("*.json"):
        f.unlink()
    got = services.set_notes_sharing(wid, True)
    assert got["deleted"] == 0 and got["written"] == 2
    assert json.loads(path.read_text())["body"] == "Not written"


@pytest.mark.parametrize("by", ["pygit2", "git"])
def test_sharing_says_when_git_ignores_the_notes_folder(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    if by == "git":
        if shutil.which("git") is None:
            pytest.skip("needs the git program")
        monkeypatch.setattr(notes_share, "open_source", lambda root: source._GitProgram(root, "forced"))
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    if by == "pygit2":  # no repository yet: nothing to say
        assert "ignored" not in services.notes_sharing(wid)
    repo = pygit2.init_repository(str(tmp_path))  # the workspace is a folder of the repository
    # What a person ignores on their own machine says nothing about the others.
    Path(repo.path, "info").mkdir(exist_ok=True)
    Path(repo.path, "info", "exclude").write_text(".codeithax/\n")
    assert "ignored" not in services.notes_sharing(wid)
    (tmp_path / ".gitignore").write_text(".codeithax/\n")
    assert services.notes_sharing(wid) == {"enabled": False, "ignored": True}
    assert services.set_notes_sharing(wid, True)["ignored"] is True
    # What the Notes screen says to write, but in the wrong file: the folder above still leaves it all out.
    advice = ".codeithax/*\n!.codeithax/notes/\n"
    (root / ".gitignore").write_text(advice)
    assert services.notes_sharing(wid) == {"enabled": True, "ignored": True}
    (tmp_path / ".gitignore").write_text(advice)
    assert services.notes_sharing(wid) == {"enabled": True}
    (root / ".gitignore").write_text("notes/*.json\n")  # the deeper file has the last word
    assert services.notes_sharing(wid) == {"enabled": True}  # `notes/*.json` holds a slash: this folder's own
    (root / ".codeithax").mkdir(exist_ok=True)
    (root / ".codeithax" / ".gitignore").write_text("notes/*.json\n")
    assert services.notes_sharing(wid) == {"enabled": True, "ignored": True}


@pytest.mark.parametrize(
    ("lines", "ignored"),
    [
        (".codeithax/*\n!.codeithax/notes/**", True),  # what is inside comes back, the folder itself does not
        (".codeithax/*\n!.codeithax/", True),
        ("notes/\n!.codeithax/", True),
        ("*\n!*/\n!*.json", False),
        ("**/notes/*.json", True),
        (".codeithax/**/note.json", True),
        ("n?te.[jx]son\n!not[!e].json", True),
        ("**\n!**/", True),
        ("/note.json\n.codeithax/note.json", False),  # not in those folders
        ("notes/note.json/", False),  # for a folder of that name
        ("!\n\\\n[\n# notes\n\\#x\n\nnotes  ", True),  # lines that say nothing, then trailing spaces
        ("*.json\n!note.json", False),
        ("\ufeff.codeithax/", True),  # a byte order mark is not part of the line
        ("**/**/.codeithax/", True),
        (".codeithax/**/**/notes/", True),
        (".codeithax/***/note.json", True),
        ("[[:alpha:]]ote.json", True),
        ("[[:digit:]]ote.json", False),
        ("[\\n]ote.json", True),
        ("n[a-\\z]te.json", True),
        ("[n\\]]ote.json", True),
        ("[!\\]]ote.json", True),
        (".codeithax[/]notes", False),
        ("[n-a]ote.json", True),  # a range that runs backwards is its first character
        ("[z-n]ote.json", False),
        ("[a\\-z]ote.json", False),  # an escaped dash is a dash
        ("note.json\n![a", True),  # a bracket that never closes matches nothing
        ("[note.json", False),
    ],
)
def test_ignore_lines_are_read_as_git_reads_them(tmp_path: Path, lines: str, ignored: bool) -> None:
    (tmp_path / ".gitignore").write_text(lines + "\n", "utf-8")
    rel = ".codeithax/notes/note.json"
    assert gitignored(tmp_path, rel) is ignored
    if (git := shutil.which("git")) is not None:  # the program agrees
        pygit2.init_repository(str(tmp_path))
        env = {**os.environ, "HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)}
        res = subprocess.run([git, "check-ignore", "-q", "--no-index", rel], cwd=tmp_path, env=env, check=False)
        assert (res.returncode == 0) is ignored


def test_notes_sharing_over_rest(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    token, port = "t" * 40, 47138
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        assert c.get(f"/api/v1/ws/{wid}/notes/sharing", headers=auth).json() == {"enabled": False}
        r = c.put(f"/api/v1/ws/{wid}/notes/sharing", json={"enabled": True}, headers=auth)
        assert r.json()["enabled"] is True
        assert c.post(f"/api/v1/ws/{wid}/notes/sync", headers=auth).json()["read"] == 0


@pytest.mark.skipif(sys.platform == "win32", reason="links need extra rights on Windows")
def test_shared_note_files_never_lead_out_of_the_workspace(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_text("keep me")
    (root / ".codeithax").mkdir()
    (root / ".codeithax" / "notes").symlink_to(outside, target_is_directory=True)  # a committed link
    services.set_notes_sharing(wid, True)
    services.add_note(wid, weigh, "a note")
    assert sorted(p.name for p in outside.iterdir()) == ["victim.txt"]  # nothing written through the link

    (root / ".codeithax" / "notes").unlink()
    note = services.add_note(wid, weigh, "another")["id"]
    folder = root / ".codeithax" / "notes"
    doc = json.loads((folder / f"{note}.json").read_text())
    (folder / f"{note}.json").unlink()
    (folder / f"{note}.json").symlink_to(victim)  # a file link: replaced, never written through
    services.update_note(wid, note, body="edited")
    assert victim.read_text() == "keep me" and not (folder / f"{note}.json").is_symlink()
    linked = "ab" * 16
    (folder / f"{linked}.json").symlink_to(outside / "theirs.json")
    (outside / "theirs.json").write_text(json.dumps(dict(doc, id=linked), indent=2, sort_keys=True))
    got = services.sync_notes(wid)
    assert got["skipped"] == 1 and got["read"] == 0  # a linked file is never read
    with pytest.raises(CodeIthaxError):
        services.get_note(wid, linked)


def test_a_missing_notes_folder_deletes_no_note(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    services.set_notes_sharing(wid, True)
    kept = [services.add_note(wid, weigh, f"note {i}")["id"] for i in range(2)]
    folder = root / ".codeithax" / "notes"
    saved = {p.name: p.read_bytes() for p in folder.iterdir()}
    for p in folder.iterdir():  # a checkout of a branch without the folder, or git clean
        p.unlink()
    folder.rmdir()
    _index(services, wid)  # a pass never deletes
    got = services.sync_notes(wid)  # nor does an explicit sync when no note file is there at all
    assert got["deleted"] == 0 and got["missing"] == 2
    assert [services.get_note(wid, n)["body"] for n in kept] == ["note 0", "note 1"]
    folder.mkdir()
    for name, data in saved.items():  # the files come back
        (folder / name).write_bytes(data)
    assert services.sync_notes(wid) == {
        "enabled": True,
        "read": 0,
        "written": 0,
        "deleted": 0,
        "skipped": 0,
        "missing": 0,
    }
    (folder / f"{kept[0]}.json").unlink()  # a pull that removes one note
    _index(services, wid)
    assert services.get_note(wid, kept[0])["body"] == "note 0"  # a pass keeps it
    assert services.sync_notes(wid)["deleted"] == 1  # an explicit sync deletes it
    big = folder / f"{kept[1]}.json"
    big.write_bytes(b" " * 1_000_001)  # there but skipped: never read as removed
    got = services.sync_notes(wid)
    assert got["deleted"] == 0 and got["skipped"] == 1
    assert services.get_note(wid, kept[1])["body"] == "note 1"
    with pytest.raises(CodeIthaxError):
        services.get_note(wid, kept[0])


def test_a_shared_file_cannot_replace_a_private_note_or_break_note_rules(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    services.set_notes_sharing(wid, True)
    folder = root / ".codeithax" / "notes"
    shared = services.add_note(wid, weigh, "shared")["id"]
    doc = json.loads((folder / f"{shared}.json").read_text())
    ws = services.workspaces.get(wid)
    private = services.add_note(wid, weigh, "private")["id"]
    with ws.store.tx() as c:  # no route makes a private note yet
        c.execute("UPDATE notes SET visibility='private', synced_hash=NULL WHERE id=?", (private,))
    (folder / f"{private}.json").write_text(json.dumps(dict(doc, id=private, body="taken over")))
    huge = "cd" * 16
    (folder / f"{huge}.json").write_text(json.dumps(dict(doc, id=huge, body="x" * 100_001)))
    blank = "ef" * 16
    (folder / f"{blank}.json").write_text(json.dumps(dict(doc, id=blank, tags=[" "])))
    got = services.sync_notes(wid)
    assert got["skipped"] == 3 and got["read"] == 0
    assert services.get_note(wid, private)["body"] == "private"


async def test_agent_notes_follow_the_folder_policy(tmp_path: Path, services: Services) -> None:
    """add_note over MCP asks the user by default; an allowed note is added once, as the agent's, and
    only the exact note the user saw; the folder's policy can allow or deny agents outright (ADR-37)."""
    from codeithax.core.policy import set_policy
    from codeithax.mcp.server import LocalBackend, build_mcp

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    mcp = build_mcp(LocalBackend(services))

    async def add(**args: object) -> dict[str, object]:
        res = await mcp.call_tool("add_note", {"workspace": wid, "symbol_id": weigh, **args})
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict), res
        return out

    seq = services.bus.seq
    asked = await add(body="Check the units", tags=["b", "a "])
    assert asked["state"] == "pending" and "note" not in asked
    aid = str(asked["approval_id"])
    events = [e for e in services.bus.since(seq) or [] if e.type == "approval.requested"]
    assert [e.data["arguments"] for e in events] == [
        {"symbol_id": weigh, "body": "Check the units", "tags": ["a", "b"]}
    ]
    assert (await add(body="Check the units", tags=["a", "b"]))["approval_id"] == aid  # one prompt
    assert services.list_notes(wid)["total"] == 0  # nothing added yet
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, "Something else", ["a", "b"], approval_id=aid)
    assert e.value.code == "bad_request"  # an approval is for the note the user saw
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, " ")
    assert e.value.code == "bad_request"  # checked before the user is asked

    services.decide_approval(wid, aid, "allow")
    added = await add(body="Check the units", tags=["a", "b"], approval_id=aid)
    assert added["state"] == "added"
    note = added["note"]
    assert isinstance(note, dict) and note["author_kind"] == "agent" and note["author"] == "mcp"
    assert note["tags"] == ["a", "b"] and services.list_notes(wid)["total"] == 1
    added_events = [e.data["notes"] for e in services.bus.since(seq) or [] if e.type == "note.updated"]
    assert added_events == [[note["id"]]]  # open editors show an agent's note too (VSC-05)
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, "Check the units", ["a", "b"], approval_id=aid)  # used once
    assert e.value.code == "not_approved"

    # through the REST route that `codeithax mcp` over stdio uses; the user answers over REST
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend

    port, token = 47139, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        got = await remote.call("agent_add_note", workspace=wid, symbol_id=weigh, body="Over REST", tags=["x,y"])
        assert got["state"] == "pending" and set(got) == {"state", "approval_id", "detail"}
        r = await remote.client.post(f"/api/v1/ws/{wid}/approvals/{got['approval_id']}", params={"decision": "allow"})
        assert r.status_code == 200
        again = await remote.call(
            "agent_add_note",
            workspace=wid,
            symbol_id=weigh,
            body="Over REST",
            tags=["x,y"],
            approval_id=got["approval_id"],
        )
        assert set(again) == {"state", "note"} and again["state"] == "added"
        assert again["note"]["tags"] == ["x,y"] and again["note"]["author_kind"] == "agent"  # a JSON body
    finally:
        await remote.client.aclose()

    set_policy(root, "add_note", "allow")
    assert (await add(body="Straight in"))["state"] == "added"
    set_policy(root, "add_note", "deny")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, "No")
    assert e.value.code == "policy_denied"
    assert services.list_notes(wid)["total"] == 3


def test_note_files_in_another_form_failed_writes_and_events(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import notes_share

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    folder = root / ".codeithax" / "notes"
    folder.mkdir(parents=True)
    theirs = {
        "id": "ab" * 16, "body": "From a teammate", "tags": [], "status": "open", "author": "sam",
        "author_kind": "human", "created_at": "2026-01-01T00:00:00.000+00:00",
        "updated_at": "2026-01-01T00:00:00.000+00:00", "format_version": 1,
        "anchor": {"symbol": weigh, "state": "attached", "fingerprint": None, "text": "", "peers": None},
    }  # fmt: skip
    path = folder / f"{theirs['id']}.json"
    path.write_text(json.dumps(theirs))
    seq = services.bus.seq
    assert services.set_notes_sharing(wid, True)["read"] == 1
    updated = [e.data["notes"] for e in services.bus.since(seq) or [] if e.type == "note.updated"]
    assert updated == [[theirs["id"]]]  # turning sharing on tells the UI what came in

    # the same note with CRLF line ends and keys in another order is not a change
    text = json.dumps(dict(reversed(json.loads(path.read_text()).items())), indent=4)
    path.write_bytes(text.replace("\n", "\r\n").encode())
    assert services.sync_notes(wid) == {
        "enabled": True,
        "read": 0,
        "written": 0,
        "deleted": 0,
        "skipped": 0,
        "missing": 0,
    }

    # a pass reads a pull and says so
    doc = json.loads(path.read_text())
    path.write_text(json.dumps(doc | {"body": "Edited by sam", "updated_at": "2027-01-01T00:00:00.000+00:00"}))
    seq = services.bus.seq
    _index(services, wid)
    assert services.get_note(wid, theirs["id"])["body"] == "Edited by sam"
    assert [theirs["id"]] in [e.data["notes"] for e in services.bus.since(seq) or [] if e.type == "note.updated"]

    # a file that cannot be written leaves the note saved; the next sync writes it
    def fail(*_: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(notes_share.repo_files, "write", fail)
    note = services.add_note(wid, weigh, "Saved anyway")["id"]
    assert not (folder / f"{note}.json").exists()
    monkeypatch.undo()
    assert services.sync_notes(wid)["written"] == 1
    assert json.loads((folder / f"{note}.json").read_text())["body"] == "Saved anyway"


def test_a_note_file_that_cannot_be_removed_brings_the_note_back(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    services.set_notes_sharing(wid, True)
    note = services.add_note(wid, make_id("py", "pkg/calc.py", "weigh"), "Stays on disk")["id"]
    path = root / ".codeithax" / "notes" / f"{note}.json"
    real = Path.unlink

    def stuck(self: Path, missing_ok: bool = False) -> None:
        if self == path:
            raise PermissionError("read-only")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", stuck)
    services.delete_note(wid, note)  # the delete itself holds
    monkeypatch.undo()
    with pytest.raises(CodeIthaxError):
        services.get_note(wid, note)
    assert path.exists()
    assert services.sync_notes(wid)["read"] == 1  # no tombstones (ADR-46): the file brings it back
    assert services.get_note(wid, note)["body"] == "Stays on disk"


def test_agent_note_errors_after_and_before_the_gate(tmp_path: Path, services: Services) -> None:
    from codeithax.core.policy import set_policy

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    aid = str(services.agent_add_note(wid, weigh, "On weigh")["approval_id"])
    services.decide_approval(wid, aid, "allow")
    calc = root / "pkg" / "calc.py"
    calc.write_text(calc.read_text().replace("def weigh(", "def weighed("))
    _index(services, wid)  # the symbol is gone between allow and retry
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, "On weigh", approval_id=aid)
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError) as e:  # checked before the approval is looked at: never spends it
        services.agent_add_note(wid, weigh, "On weigh", approval_id=aid)
    assert e.value.code == "not_found"
    assert services.list_notes(wid)["total"] == 0

    set_policy(root, "add_note", "deny")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, "py:nowhere.py:x", " ")  # a denied agent hears the policy first
    assert e.value.code == "policy_denied"


def test_an_add_that_fails_after_the_gate_spends_or_gives_back_the_approval(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import notes as notes_mod

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    aid = str(services.agent_add_note(wid, weigh, "On weigh")["approval_id"])
    services.decide_approval(wid, aid, "allow")

    def state() -> str:
        return next(a["state"] for a in services.list_approvals(wid)["items"] if a["id"] == aid)

    def broken(*_: object, **__: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr(notes_mod, "add", broken)
    with pytest.raises(OSError):
        services.agent_add_note(wid, weigh, "On weigh", approval_id=aid)
    assert state() == "allowed"  # a failure a retry may get past: the user's yes is given back

    def gone(*_: object, **__: object) -> None:
        raise CodeIthaxError("not_found", "no symbol")

    monkeypatch.setattr(notes_mod, "add", gone)
    with pytest.raises(CodeIthaxError) as e:
        services.agent_add_note(wid, weigh, "On weigh", approval_id=aid)
    assert e.value.code == "not_found" and e.value.detail.endswith("ask again without approval_id")
    assert state() != "allowed"  # spent: the allowed note can never be added
    monkeypatch.undo()
    assert services.list_notes(wid)["total"] == 0


LOOP = "    for item in items:\n        if item.weight > limit:\n            heavy.append(item.name)\n"


def test_notes_on_inner_blocks_follow_edits(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    calc = root / "pkg" / "calc.py"
    calc.write_text(
        f"def sort(items, limit):\n    heavy = []\n{LOOP}    if not heavy:\n        return None\n    return heavy\n"
    )
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    sort = make_id("py", "pkg/calc.py", "sort")
    note = services.add_note(wid, f"{sort}/for[1]/if[1]", "Why only heavy ones?")
    assert (note["anchor_symbol"], note["block_path"], note["block_lines"]) == (sort, "for[1]/if[1]", [4, 5])
    whole = services.add_note(wid, sort, "On the whole function")
    assert (whole["block_path"], whole["block_lines"]) == (None, None)
    tail = services.add_note(wid, f"{sort}/if[1]", "Empty case")["id"]
    assert [n["id"] for n in services.list_notes(wid, symbol_id=sort)["items"]] == [tail, whole["id"], note["id"]]
    assert [n["id"] for n in services.list_notes(wid, symbol_id=f"{sort}/if[1]")["items"]] == [tail]
    with pytest.raises(CodeIthaxError) as e:
        services.add_note(wid, f"{sort}/while[1]", "x")
    assert e.value.code == "not_found"
    start = services.bus.seq

    # lines above it: same path, new lines
    calc.write_text(calc.read_text().replace("    heavy = []\n", "    heavy = []\n    count = 0\n"))
    _index(services, wid)
    got = services.get_note(wid, note["id"])
    assert (got["anchor_state"], got["block_path"], got["block_lines"]) == ("attached", "for[1]/if[1]", [5, 6])

    # a new block before it in the same parent: its path changes, found by its text
    calc.write_text(
        calc.read_text().replace(
            LOOP, LOOP.replace("    for item", "    for x in []:\n        if x: pass\n    for item")
        )
    )
    _index(services, wid)
    got = services.get_note(wid, note["id"])
    assert (got["anchor_state"], got["block_path"]) == ("moved", "for[2]/if[1]")
    assert services.get_note(wid, tail)["block_path"] == "if[1]"  # "if not heavy" is at top level: still if[1]

    # the symbol renamed with its blocks: both steps
    calc.write_text(calc.read_text().replace("def sort(", "def sort_heavy("))
    _index(services, wid)
    got = services.get_note(wid, note["id"])
    assert (got["anchor_symbol"], got["block_path"]) == (make_id("py", "pkg/calc.py", "sort_heavy"), "for[2]/if[1]")

    # the block deleted: needs review; the whole-symbol note stays attached
    calc.write_text(
        calc.read_text().replace(
            "        if item.weight > limit:\n            heavy.append(item.name)\n", "        heavy.append(item)\n"
        )
    )
    _index(services, wid)
    assert services.get_note(wid, note["id"])["anchor_state"] == "needs_review"
    assert services.get_note(wid, whole["id"])["anchor_state"] == "moved"
    # back again: attached
    calc.write_text(
        calc.read_text().replace(
            "        heavy.append(item)\n", "        if item.weight > limit:\n            heavy.append(item.name)\n"
        )
    )
    _index(services, wid)
    assert services.get_note(wid, note["id"])["anchor_state"] == "attached"
    changed = [n for e in services.bus.since(start) or [] if e.type == "note.anchor_changed" for n in e.data["notes"]]
    assert changed.count(note["id"]) == 5  # new lines, new path, renamed, lost, back

    # moved by hand onto another block
    moved = services.update_note(wid, note["id"], symbol_id=make_id("py", "pkg/calc.py", "sort_heavy") + "/for[1]")
    assert (moved["block_path"], moved["anchor_state"]) == ("for[1]", "attached")


def test_notes_on_blocks_are_shared_as_format_2(tmp_path: Path, services: Services) -> None:
    from codeithax.services import notes_share

    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text(f"def sort(items, limit):\n    heavy = []\n{LOOP}    return heavy\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    sort = make_id("py", "pkg/calc.py", "sort")
    services.set_notes_sharing(wid, True)
    on_block = services.add_note(wid, f"{sort}/for[1]", "Loop")["id"]
    plain = services.add_note(wid, sort, "Whole")["id"]
    folder = root / ".codeithax" / "notes"
    doc = json.loads((folder / f"{on_block}.json").read_text())
    assert doc["format_version"] == 2 and doc["anchor"]["block"]["path"] == "for[1]"
    assert json.loads((folder / f"{plain}.json").read_text())["format_version"] == 1
    assert doc["anchor"]["block"] == {"path": "for[1]", "text": LOOP.strip()}  # no lines: they move with every edit
    read = notes_share.decode((folder / f"{on_block}.json").read_bytes(), on_block)
    assert (read["anchor_block"]["start"], read["anchor_block"]["end"]) == (None, None)

    for bad in (
        {"path": "for[1]/../x", "text": ""},
        {"path": "for[1]", "text": "", "colour": "red"},
        {"path": "for[1]", "text": 3},
        None,
    ):
        broken = dict(doc, anchor=dict(doc["anchor"], block=bad))
        assert notes_share.decode(json.dumps(broken).encode(), on_block) is None
    assert notes_share.decode(json.dumps(dict(doc, format_version=1)).encode(), on_block) is None  # a block needs 2

    old = dict(doc, anchor=dict(doc["anchor"], block={"path": "for[1]", "text": "x", "start": 3, "end": 5}))
    got = notes_share.decode(json.dumps(old).encode(), on_block)  # as #170 wrote it: lines read, not used
    assert got is not None and (got["anchor_block"]["start"], got["anchor_block"]["text"]) == (None, "x")

    # another clone edits the block note: it comes back with its block
    doc["body"] = "Loop, edited"
    doc["updated_at"] = "9999"
    (folder / f"{on_block}.json").write_text(json.dumps(doc))
    services.sync_notes(wid)
    got = services.get_note(wid, on_block)
    assert (got["body"], got["block_path"]) == ("Loop, edited", "for[1]")
    assert got["block_lines"] == [3, 5]  # its own lines kept, as the path holds

    # lines above the block move it: the database follows, the file does not change
    before = (folder / f"{on_block}.json").read_bytes()
    calc = root / "pkg" / "calc.py"
    calc.write_text("import os\n\n" + calc.read_text())
    _index(services, wid)
    assert services.get_note(wid, on_block)["block_lines"] == [5, 7]
    assert (folder / f"{on_block}.json").read_bytes() == before


def test_block_paths_skip_indexed_inner_symbols_but_not_callbacks(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "outer.py").write_text(
        "def outer(xs):\n    def inner(y):\n        if y:\n            return 1\n    for x in xs:\n        pass\n"
    )
    (root / "pkg" / "cb.js").write_text("function run(xs) {\n  xs.forEach((x) => {\n    if (x) { go(x) }\n  })\n}\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    outer = make_id("py", "pkg/outer.py", "outer")
    assert services.add_note(wid, f"{outer}/for[1]", "x")["block_lines"] == [5, 6]
    with pytest.raises(CodeIthaxError):  # the if is inner's, an indexed symbol of its own
        services.add_note(wid, f"{outer}/if[1]", "x")
    inner = make_id("py", "pkg/outer.py", "outer.inner")
    assert services.add_note(wid, f"{inner}/if[1]", "x")["block_lines"] == [3, 4]
    run = make_id("js", "pkg/cb.js", "run")
    assert services.add_note(wid, f"{run}/if[1]", "in the callback")["block_lines"] == [3, 3]


def test_a_block_note_from_another_clone_gets_its_lines_on_the_next_pass(tmp_path: Path, services: Services) -> None:
    import uuid

    from codeithax.services import notes_share

    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text(f"def sort(items, limit):\n    heavy = []\n{LOOP}    return heavy\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    services.set_notes_sharing(wid, True)
    sort = make_id("py", "pkg/calc.py", "sort")
    theirs = services.add_note(wid, f"{sort}/for[1]", "From a teammate")["id"]
    data = (root / ".codeithax" / "notes" / f"{theirs}.json").read_bytes()
    services.delete_note(wid, theirs)  # as if this clone never had it
    nid = uuid.uuid4().hex
    (root / ".codeithax" / "notes" / f"{nid}.json").write_bytes(data.replace(theirs.encode(), nid.encode()))
    ws = services.workspaces.get(wid)
    with ws.notes_lock:
        notes_share.sync(ws)  # read without re-anchoring: no lines yet
    got = services.get_note(wid, nid)
    assert (got["block_path"], got["block_lines"]) == ("for[1]", None)
    start = services.bus.seq
    _index(services, wid)
    assert services.get_note(wid, nid)["block_lines"] == [3, 5]
    changed = [n for e in services.bus.since(start) or [] if e.type == "note.anchor_changed" for n in e.data["notes"]]
    assert changed == [nid]


def test_lines_are_kept_from_a_file_only_on_the_same_symbol(tmp_path: Path, services: Services) -> None:
    from codeithax.services import notes_share

    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    body = f"(items, limit):\n    heavy = []\n{LOOP}    return heavy\n"
    (root / "pkg" / "calc.py").write_text(f"def f{body}\n\ndef g{body}")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    services.set_notes_sharing(wid, True)
    f, g = make_id("py", "pkg/calc.py", "f"), make_id("py", "pkg/calc.py", "g")
    nid = services.add_note(wid, f"{f}/for[1]", "Loop")["id"]
    path = root / ".codeithax" / "notes" / f"{nid}.json"
    doc = json.loads(path.read_text())
    doc["anchor"]["symbol"] = g  # a teammate moved it to g's loop
    doc["updated_at"] = "9999"
    path.write_text(json.dumps(doc))
    ws = services.workspaces.get(wid)
    with ws.notes_lock:
        notes_share.sync(ws)
    got = services.get_note(wid, nid)
    assert (got["anchor_symbol"], got["block_lines"]) == (g, None)  # not f's lines
    _index(services, wid)
    assert services.get_note(wid, nid)["block_lines"] == [11, 13]
