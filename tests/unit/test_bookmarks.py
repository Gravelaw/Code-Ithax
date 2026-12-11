"""Bookmarks and custom node labels, colours and tooltips (ADPT-07, ADPT-08; ADR-48)."""

from __future__ import annotations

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
    (root / "pkg" / "calc.py").write_text(f"def weigh(items, weight):\n{BODY}\n\ndef other():\n    return 1\n")
    (root / "pkg" / "util.py").write_text("def helper():\n    return 2\n")
    return root


def _code(call: object) -> str:
    with pytest.raises(CodeIthaxError) as e:
        call()  # type: ignore[operator]
    return e.value.code


def test_add_edit_filter_and_delete_bookmarks(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh, helper = make_id("py", "pkg/calc.py", "weigh"), make_id("py", "pkg/util.py", "helper")

    a = services.add_bookmark(wid, weigh, " hot path ", "check the weights")
    assert (a["anchor_symbol"], a["anchor_state"], a["category"], a["comment"]) == (
        weigh, "attached", "hot path", "check the weights",
    )  # fmt: skip
    assert "anchor_fingerprint" not in a and "anchor_text" not in a and "anchor_peers" not in a
    b = services.add_bookmark(wid, helper)
    assert (b["category"], b["comment"]) == (None, None)

    got = services.list_bookmarks(wid)
    assert [m["id"] for m in got["items"]] == [b["id"], a["id"]] and got["categories"] == ["hot path"]
    assert services.list_bookmarks(wid, category="hot path")["items"] == [a]
    assert services.list_bookmarks(wid, symbol_id=helper)["items"] == [b]
    assert services.list_bookmarks(wid, path_prefix="pkg/util.py")["items"] == [b]
    assert services.list_bookmarks(wid, path_prefix="pk")["total"] == 0

    c = services.update_bookmark(wid, a["id"], category="", comment="later")
    assert (c["category"], c["comment"], c["created_at"]) == (None, "later", a["created_at"])
    assert services.list_bookmarks(wid)["categories"] == []
    moved = services.update_bookmark(wid, b["id"], symbol_id=weigh)
    assert moved["anchor_symbol"] == weigh

    assert _code(lambda: services.add_bookmark(wid, weigh, "x" * 101)) == "bad_request"
    assert _code(lambda: services.update_bookmark(wid, a["id"], comment="x" * 10_001)) == "bad_request"
    assert _code(lambda: services.list_bookmarks(wid, state="lost")) == "bad_request"
    assert _code(lambda: services.add_bookmark(wid, make_id("py", "pkg/calc.py", "nothing"))) == "not_found"
    assert _code(lambda: services.add_bookmark(wid, "not an id")) == "bad_symbol_id"
    assert _code(lambda: services.update_bookmark(wid, "nope", comment="x")) == "not_found"

    services.delete_bookmark(wid, a["id"])
    assert _code(lambda: services.delete_bookmark(wid, a["id"])) == "not_found"
    assert services.list_bookmarks(wid)["total"] == 1


def test_bookmarks_follow_edits_moves_and_renames(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    calc = root / "pkg" / "calc.py"
    weigh, other = make_id("py", "pkg/calc.py", "weigh"), make_id("py", "pkg/calc.py", "other")
    mark = services.add_bookmark(wid, weigh, "core")["id"]
    lost = services.add_bookmark(wid, other)["id"]
    note = services.add_note(wid, weigh, "A note on the same symbol")["id"]
    start = services.bus.seq

    def changed() -> list[str]:
        events = [e for e in services.bus.since(start) or [] if e.type == "bookmark.anchor_changed"]
        return [m for e in events for m in e.data["bookmarks"]]

    # renamed with a small edit: found again by likeness, as the note on it is
    calc.write_text(calc.read_text().replace("def weigh(", "def weighted_sum(").replace("total = 0", "total = 0.0"))
    _index(services, wid)
    renamed = make_id("py", "pkg/calc.py", "weighted_sum")
    got = services.list_bookmarks(wid, symbol_id=renamed)["items"]
    assert [(m["id"], m["anchor_state"], m["category"]) for m in got] == [(mark, "moved", "core")]
    assert services.get_note(wid, note)["anchor_symbol"] == renamed

    # moved to another file unchanged: found again by its fingerprint
    text = calc.read_text()
    cut, end = text.index("def weighted_sum("), text.index("def other(")
    (root / "pkg" / "util.py").write_text("def helper():\n    return 2\n\n\n" + text[cut:end])
    calc.write_text(text[:cut] + text[end:])
    _index(services, wid)
    moved = make_id("py", "pkg/util.py", "weighted_sum")
    assert services.list_bookmarks(wid, symbol_id=moved)["items"][0]["id"] == mark

    # deleted: waits for review, never deleted; back again: attached
    calc.write_text(calc.read_text().replace("def other():\n    return 1\n", ""))
    _index(services, wid)
    assert [m["id"] for m in services.list_bookmarks(wid, state="needs_review")["items"]] == [lost]
    calc.write_text(calc.read_text() + "\n\ndef other():\n    return 1\n")
    _index(services, wid)
    assert services.list_bookmarks(wid, symbol_id=other)["items"][0]["anchor_state"] == "attached"
    assert changed().count(mark) == 2 and changed().count(lost) == 2


def test_bookmark_reanchoring_keeps_a_hand_move(tmp_path: Path, services: Services) -> None:
    from codeithax.index.indexer import IndexReport

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    ws = services.workspaces.get(wid)
    mark = services.add_bookmark(wid, make_id("py", "pkg/calc.py", "other"))["id"]
    ws.store.remove_file("pkg/calc.py")
    helper = make_id("py", "pkg/util.py", "helper")
    read = ws.store.note_anchors

    def read_then_moved(table: str = "notes") -> list[object]:
        anchors = read(table)
        if table == "bookmarks":
            services.update_bookmark(wid, mark, symbol_id=helper)
        return anchors  # type: ignore[return-value]

    ws.store.note_anchors = read_then_moved  # type: ignore[method-assign]
    services._after_index(ws, IndexReport())
    got = services.list_bookmarks(wid)["items"][0]
    assert (got["anchor_symbol"], got["anchor_state"]) == (helper, "attached")
    with pytest.raises(ValueError):
        ws.store.set_anchor("node_styles", mark, {"anchor_state": "moved"}, helper)
    with pytest.raises(ValueError):
        ws.store.set_anchor("bookmarks", mark, {"comment": "x"}, helper)


def test_node_styles(tmp_path: Path, services: Services) -> None:
    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    calc = root / "pkg" / "calc.py"
    weigh, other = make_id("py", "pkg/calc.py", "weigh"), make_id("py", "pkg/calc.py", "other")
    start = services.bus.seq

    got = services.put_node_style(wid, weigh, label=" Entry ", color="#A1B2C3", tooltip="Start here")
    assert got == {"symbol_id": weigh, "label": "Entry", "color": "#a1b2c3", "tooltip": "Start here"}
    services.put_node_style(wid, other, color="#000000")
    assert services.list_node_styles(wid) == {
        "items": [{"symbol_id": other, "label": None, "color": "#000000", "tooltip": None}, got],
        "total": 2,
    }
    # an edit in place keeps the ID, so the style stays; a symbol that goes keeps its style for when it is back
    calc.write_text(calc.read_text().replace("total = 0", "total = 0.0").replace("def other():\n    return 1\n", ""))
    _index(services, wid)
    assert services.list_node_styles(wid)["total"] == 2
    assert services.put_node_style(wid, other, label="back soon")["label"] == "back soon"  # it waits: may change

    for bad in (
        lambda: services.put_node_style(wid, weigh, color="red"),
        lambda: services.put_node_style(wid, weigh, color="#12345"),
        lambda: services.put_node_style(wid, weigh, label="x" * 81),
        lambda: services.put_node_style(wid, weigh, tooltip="x" * 2001),
    ):
        assert _code(bad) == "bad_request"
    assert _code(lambda: services.put_node_style(wid, make_id("py", "pkg/x.py", "f"), label="x")) == "not_found"
    assert _code(lambda: services.put_node_style(wid, "nope", label="x")) == "bad_symbol_id"

    cleared = services.put_node_style(wid, other, label="", color=None, tooltip="  ")  # nothing left: removed
    assert cleared == {"symbol_id": other, "label": None, "color": None, "tooltip": None}
    services.delete_node_style(wid, weigh)
    assert services.list_node_styles(wid) == {"items": [], "total": 0}
    assert _code(lambda: services.delete_node_style(wid, weigh)) == "not_found"
    events = [e.data["symbols"] for e in services.bus.since(start) or [] if e.type == "node_style.changed"]
    assert len(events) == 5


def test_bookmarks_and_node_styles_over_rest(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    weigh = make_id("py", "pkg/calc.py", "weigh")
    token, port = "t" * 40, 47139
    auth = {"Authorization": f"Bearer {token}"}
    base = f"/api/v1/ws/{wid}"
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        r = c.post(f"{base}/bookmarks", json={"symbol_id": weigh, "category": "todo"}, headers=auth)
        assert r.status_code == 201
        mark = r.json()
        assert set(mark) == {"id", "category", "comment", "created_at", "updated_at", "anchor_symbol", "anchor_state"}
        r = c.patch(f"{base}/bookmarks/{mark['id']}", json={"comment": "look"}, headers=auth)
        assert r.json()["comment"] == "look"
        got = c.get(f"{base}/bookmarks", params={"category": "todo"}, headers=auth).json()
        assert got["total"] == 1 and got["categories"] == ["todo"]
        assert c.delete(f"{base}/bookmarks/{mark['id']}", headers=auth).status_code == 204
        assert c.delete(f"{base}/bookmarks/{mark['id']}", headers=auth).status_code == 404

        r = c.put(f"{base}/node-styles", params={"id": weigh}, json={"label": "Entry"}, headers=auth)
        assert r.json() == {"symbol_id": weigh, "label": "Entry", "color": None, "tooltip": None}
        assert c.put(f"{base}/node-styles", params={"id": weigh}, json={"color": "x"}, headers=auth).status_code == 400
        assert c.get(f"{base}/node-styles", headers=auth).json()["total"] == 1
        assert c.delete(f"{base}/node-styles", params={"id": weigh}, headers=auth).status_code == 204
        assert c.get(f"{base}/node-styles", headers=auth).json() == {"items": [], "total": 0}


def test_a_failed_bookmark_reanchor_keeps_the_note_events(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.services import notes

    root = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    note = services.add_note(wid, make_id("py", "pkg/calc.py", "other"), "x")["id"]
    real = notes.reanchor

    def notes_only(ws: object, table: str = "notes") -> list[str]:
        if table == "bookmarks":
            raise RuntimeError("boom")
        return real(ws, table)  # type: ignore[arg-type]

    monkeypatch.setattr(notes, "reanchor", notes_only)
    start = services.bus.seq
    calc = root / "pkg" / "calc.py"
    calc.write_text(calc.read_text().replace("def other():\n    return 1\n", ""))
    _index(services, wid)  # asserts the job ends done
    events = [e for e in services.bus.since(start) or [] if e.type == "note.anchor_changed"]
    assert [n for e in events for n in e.data["notes"]] == [note]
