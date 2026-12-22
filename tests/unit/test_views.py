"""Named views saved as files in the project (VIEW-09, ADR-85)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core.errors import CodeIthaxError
from codeithax.services import views
from codeithax.services.core import Services

EXPLORER: dict[str, Any] = {
    "symbol": "py:pkg/geometry.py:square", "zoom": "file", "mode": "split", "kinds": ["calls"],
    "min_confidence": "medium", "symbols": ["function"], "hide_langs": ["js"], "disputed": False, "tests": ["failing"],
}  # fmt: skip
OVERVIEW: dict[str, Any] = {
    "prefix": "pkg", "level": "file", "direct": True, "min_confidence": "low", "table": False, "hidden": ["pkg/a.py"],
    "overlay": "cycles",
}  # fmt: skip


@pytest.fixture
def proj(py_small: Path) -> Iterator[tuple[Services, str, Path]]:
    services = Services(workers=1)
    yield services, str(services.open_workspace(py_small)["id"]), py_small
    services.close()


def _refused(code: str, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises(CodeIthaxError) as e:
        call(*args, **kwargs)
    assert e.value.code == code


def test_a_view_is_a_file_that_another_clone_reads(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    saved = services.save_view(wid, "  Square   and its callers ", "explorer", EXPLORER)
    assert saved == {
        "id": "square-and-its-callers", "name": "Square and its callers", "screen": "explorer", "state": EXPLORER
    }  # fmt: skip
    services.save_view(wid, "Core files", "overview", OVERVIEW)
    file = root / ".codeithax/views/square-and-its-callers.json"
    assert json.loads(file.read_text()) == {"format_version": 1, **{k: v for k, v in saved.items() if k != "id"}}
    # The files are the only copy: one that a pull brings is a view, one deleted is gone.
    file.with_name("from-git.json").write_text(file.read_text().replace("Square and its callers", "A pulled one"))
    (root / ".codeithax/views/core-files.json").unlink()
    got = services.list_views(wid)
    assert [(v["id"], v["name"]) for v in got["items"]] == [
        ("from-git", "A pulled one"), ("square-and-its-callers", "Square and its callers")
    ]  # fmt: skip
    assert got["skipped"] == 0


def test_a_taken_name_is_replaced_only_when_asked(proj: tuple[Services, str, Path]) -> None:
    services, wid, _ = proj
    services.save_view(wid, "Mine", "overview", OVERVIEW)
    _refused("conflict", services.save_view, wid, "mine", "explorer", EXPLORER)
    services.save_view(wid, "mine", "explorer", EXPLORER, replace=True)
    assert [(v["name"], v["screen"]) for v in services.list_views(wid)["items"]] == [("mine", "explorer")]
    services.delete_view(wid, "mine")
    assert services.list_views(wid)["items"] == []
    _refused("not_found", services.delete_view, wid, "mine")


@pytest.mark.parametrize(
    "bad",
    [
        {"zoom": "galaxy"}, {"kinds": ["likes"]}, {"kinds": "calls"}, {"disputed": 1}, {"symbol": None},
        {"min_confidence": ["low"]}, {"hide_langs": ["x"] * 1001}, {"symbol": "x" * 2001},
    ],
)  # fmt: skip
def test_a_file_or_request_that_is_not_a_view_is_refused(proj: tuple[Services, str, Path], bad: dict[str, Any]) -> None:
    services, wid, root = proj
    _refused("bad_request", services.save_view, wid, "Bad", "explorer", EXPLORER | bad)
    assert not (root / ".codeithax").exists()
    services.save_view(wid, "Good", "explorer", EXPLORER)
    file = root / ".codeithax/views/good.json"
    file.with_name("bad.json").write_text(json.dumps(json.loads(file.read_text()) | {"state": EXPLORER | bad}))
    got = services.list_views(wid)
    assert [v["id"] for v in got["items"]] == ["good"] and got["skipped"] == 1


def test_broken_and_later_files_are_skipped_and_kept(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    services.save_view(wid, "Good", "explorer", EXPLORER)
    folder = root / ".codeithax/views"
    good = json.loads((folder / "good.json").read_text())
    (folder / "broken.json").write_text("<<<<<<< HEAD\n{")
    (folder / "deep.json").write_text("[" * 100_000)
    (folder / "later.json").write_text(json.dumps(good | {"format_version": 2}))
    (folder / "Not An Id.json").write_text(json.dumps(good))
    (folder / "half.json").write_text(json.dumps(good | {"name": "\ud800"}))  # half a character: no UTF-8
    (folder / "half-path.json").write_text(json.dumps(good | {"state": EXPLORER | {"hide_langs": ["\udfff"]}}))
    (folder / "huge.json").write_text(json.dumps(good | {"more": "x" * views.MAX_FILE}))
    got = services.list_views(wid)
    assert [v["id"] for v in got["items"]] == ["good"] and got["skipped"] == 7
    json.dumps(got, ensure_ascii=False).encode()  # what the route sends
    assert len(list(folder.iterdir())) == 8
    _refused("bad_request", services.save_view, wid, "Good", "overview", EXPLORER, replace=True)  # the other's state
    _refused("bad_request", services.save_view, wid, " ", "explorer", EXPLORER)
    _refused("bad_request", services.save_view, wid, "x" * 81, "explorer", EXPLORER)
    _refused("bad_request", services.save_view, wid, "\ud800", "explorer", EXPLORER)


def test_replace_writes_the_file_of_the_view_with_that_name_and_no_other(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    folder = root / ".codeithax/views"
    names = lambda: {v["id"]: v["name"] for v in services.list_views(wid)["items"]}  # noqa: E731
    size = services.save_view(wid, "Größe", "explorer", EXPLORER)["id"]
    services.save_view(wid, "größe", "explorer", EXPLORER, replace=True)
    assert names() == {size: "größe"}
    # A pulled file whose name is not the one this version would give it, beside another view that has that one.
    (folder / f"{size}.json").rename(folder / "from-git.json")
    pulled = (folder / "from-git.json").read_text("utf-8")
    (folder / "from-git.json").write_text(pulled.replace("größe", "Foo!"), "utf-8")
    services.save_view(wid, "Foo", "explorer", EXPLORER)
    _refused("conflict", services.save_view, wid, "foo!", "overview", OVERVIEW)
    services.save_view(wid, "foo!", "overview", OVERVIEW, replace=True)
    assert names() == {"foo": "Foo", "from-git": "foo!"}
    # Two names that give one ID, and a file that is not a view: each name gets a file of its own.
    (folder / "bar.json").write_text("mine")
    ids = [services.save_view(wid, n, "explorer", EXPLORER)["id"] for n in ("Foo?", "Bar")]
    assert len({*ids, "foo", "bar"}) == 4 and (folder / "bar.json").read_text() == "mine"
    (folder / f"{ids[1]}.json").write_text("mine too")
    _refused("conflict", services.save_view, wid, "Bar", "explorer", EXPLORER, replace=True)


def test_a_file_that_cannot_be_deleted_gives_the_reason(
    proj: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, _ = proj
    services.save_view(wid, "Mine", "explorer", EXPLORER)
    for error, code in ((PermissionError(13, "Permission denied"), "bad_request"), (FileNotFoundError(), "not_found")):

        def unlink(self: Path, missing_ok: bool = False, error: OSError = error) -> None:
            raise error

        with monkeypatch.context() as m:
            m.setattr(Path, "unlink", unlink)
            _refused(code, services.delete_view, wid, "mine")
    assert [v["id"] for v in services.list_views(wid)["items"]] == ["mine"]


def test_files_past_the_limit_are_counted_and_no_more_are_saved(
    proj: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, _ = proj
    for name in ("a", "b"):
        services.save_view(wid, name, "explorer", EXPLORER)
    monkeypatch.setattr(views, "MAX_VIEWS", 2)
    _refused("bad_request", services.save_view, wid, "c", "explorer", EXPLORER)
    services.save_view(wid, "b", "overview", OVERVIEW, replace=True)
    monkeypatch.setattr(views, "MAX_VIEWS", 1)
    got = services.list_views(wid)
    assert [v["id"] for v in got["items"]] == ["a"] and got["skipped"] == 1


@pytest.mark.skipif(os.name == "nt", reason="links need a privilege on Windows")
def test_links_in_the_project_are_never_followed(proj: tuple[Services, str, Path], tmp_path: Path) -> None:
    services, wid, root = proj
    services.save_view(wid, "Good", "explorer", EXPLORER)
    folder, outside = root / ".codeithax/views", tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.json").write_text((folder / "good.json").read_text())
    (folder / "linked.json").symlink_to(outside / "secret.json")
    assert services.list_views(wid)["skipped"] == 1
    for replace in (False, True):  # never written through, nor over: the view gets another file
        assert services.save_view(wid, "linked", "overview", OVERVIEW, replace)["id"] != "linked"
    assert (folder / "linked.json").is_symlink()
    assert json.loads((outside / "secret.json").read_text())["screen"] == "explorer"
    for f in folder.iterdir():
        f.unlink()
    folder.rmdir()
    folder.symlink_to(outside, target_is_directory=True)
    assert services.list_views(wid) == {"items": [], "skipped": 0}
    _refused("bad_request", services.save_view, wid, "New", "explorer", EXPLORER)
    _refused("not_found", services.delete_view, wid, "secret")
    assert [f.name for f in outside.iterdir()] == ["secret.json"]


def test_ids_are_plain_file_names_and_never_paths(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    (root / ".codeithax").mkdir()
    (root / ".codeithax/x.json").write_text("{}")
    for vid in ("../x", "..", "a/b", "A", ""):
        _refused("not_found", services.delete_view, wid, vid)
    assert (root / ".codeithax/x.json").exists()
    assert views.view_id("../../etc/Passwd!") == "etc-passwd"
    names = ["con", "LPT1", "图", "表", "???", "Größe", "Grosse", "x" * 61, "x" * 62]
    ids = [views.view_id(n) for n in names]
    assert len(set(ids)) == len(ids) and all(views._ID.fullmatch(i) for i in ids)
    assert not {"con", "lpt1"} & set(ids)


def test_the_routes_save_list_and_delete_and_publish_changes(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    token, port = "t" * 40, 47124
    url, seq = f"/api/v1/ws/{wid}/views", services.bus.seq
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        assert c.get(url).status_code == 401
        c.headers["Authorization"] = f"Bearer {token}"
        body: dict[str, Any] = {"name": "Mine", "screen": "overview", "state": OVERVIEW}
        r = c.post(url, json=body)
        assert r.status_code == 201 and r.json() == {"id": "mine", **body}
        assert c.post(url, json=body).status_code == 409
        assert c.post(url, json=body | {"replace": True}).status_code == 201
        assert c.post(url, json=body | {"name": "Other", "state": EXPLORER}).status_code == 400
        assert c.get(url).json() == {"items": [{"id": "mine", **body}], "skipped": 0}
        # One file with half a character must not take the whole list down.
        bad = {"format_version": 1, **body, "name": "\ud800"}
        (root / ".codeithax/views/half.json").write_text(json.dumps(bad))
        assert c.get(url).json() == {"items": [{"id": "mine", **body}], "skipped": 1}
        assert c.delete(f"{url}/mine").status_code == 204
        assert c.delete(f"{url}/mine").status_code == 404
    assert [e.data for e in services.bus.since(seq) or [] if e.type == "view.changed"] == [{"view": "mine"}] * 3


def test_a_view_saved_before_overlays_opens_with_none(proj: tuple[Services, str, Path]) -> None:
    services, wid, root = proj
    services.save_view(wid, "Core", "overview", OVERVIEW)
    file = root / ".codeithax/views/core.json"
    doc = json.loads(file.read_text())
    del doc["state"]["overlay"]
    file.write_text(json.dumps(doc))
    got = services.list_views(wid)
    assert (got["items"][0]["state"], got["skipped"]) == ({**OVERVIEW, "overlay": "none"}, 0)
    doc["state"]["overlay"] = "heat"  # of a later version
    file.write_text(json.dumps(doc))
    assert services.list_views(wid)["skipped"] == 1
