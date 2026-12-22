"""Named views of the graph (VIEW-09, ADR-85): what the Explorer or the Overview shows (symbol, zoom, filters,
layout), one JSON file each under ``.codeithax/views/``, so git shares them.

The files are the only copy: nothing is kept in state.db, so a pulled view is there at once and a deleted
file is a deleted view. A view's ID is its file's name, made from its name. Symbols are named by their text
IDs and folders by their paths in the project, so a view opens on every machine. A file that is not a valid
view (hand-edited, or of a later format) is left alone and counted as skipped.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, TypeGuard

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services import overlays, repo_files
from codeithax.services.workspaces import Workspace

FOLDER = Path(".codeithax") / "views"
FORMAT = 1
MAX_NAME = 80
MAX_FILE = 200_000
MAX_VIEWS = 500  # read by one listing; a project with more has files nobody picks from
MAX_ITEMS = 1_000  # entries of one list in a view (hidden boxes, languages)
MAX_TEXT = 2_000  # one path or symbol ID
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
_SURROGATE = re.compile("[\ud800-\udfff]")  # JSON can hold half a character, which no answer can encode
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)")  # names Windows keeps for devices
_CONFIDENCE = {c.name.lower() for c in Confidence}
_EDGES = {k.name.lower() for k in EdgeKind}


def view_id(name: str, hashed: bool = False) -> str:
    """The file name for ``name``: its ASCII letters and digits, with a short hash where others were left
    out (or ``hashed`` asks for one), so two names in another script do not become one file."""
    name = name.lower()  # as names are compared
    plain = re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:60].strip("-")
    if hashed or not name.isascii() or not plain or _DEVICE.fullmatch(plain) or len(name) > 60:
        plain = f"{plain or 'view'}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    return plain


def _text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and len(value) <= MAX_TEXT and not _SURROGATE.search(value)


def _texts(value: Any, allowed: set[str] | None = None) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= MAX_ITEMS
        and all(_text(v) and (allowed is None or v in allowed) for v in value)
    )


def _one_of(*allowed: str) -> Any:
    return lambda v: isinstance(v, str) and v in allowed


def _flag(value: Any) -> bool:
    return isinstance(value, bool)


# Each screen's fields and what each may hold; every field is required, and no other is kept.
_FIELDS: dict[str, dict[str, Any]] = {
    "explorer": {
        "symbol": _text,
        "zoom": _one_of("project", "file", "function"),
        "mode": _one_of("graph", "code", "split"),
        "kinds": lambda v: _texts(v, _EDGES),
        "min_confidence": lambda v: isinstance(v, str) and v in _CONFIDENCE,
        "symbols": _texts,
        "hide_langs": _texts,
        "disputed": _flag,
        "tests": _texts,
    },
    "overview": {
        "prefix": _text,
        "level": _one_of("folder", "file", "cluster"),
        "direct": _flag,
        "min_confidence": lambda v: isinstance(v, str) and v in _CONFIDENCE,
        "table": _flag,
        "hidden": _texts,
        "overlay": _one_of("none", *overlays.KINDS),
    },
}
# What a file saved before a field existed stands for.
_DEFAULTS: dict[str, dict[str, Any]] = {"overview": {"overlay": "none"}}


def _checked(doc: Any) -> dict[str, Any] | None:
    """The view ``doc`` describes ({name, screen, state}), or None when it is not one."""
    if not isinstance(doc, dict):
        return None
    name, screen, state = doc.get("name"), doc.get("screen"), doc.get("state")
    fields = _FIELDS.get(screen) if isinstance(screen, str) else None
    if not _text(name) or not name.strip() or len(name) > MAX_NAME or fields is None:
        return None
    if not isinstance(state, dict):
        return None
    state = _DEFAULTS.get(str(screen), {}) | state
    if not all(k in state and ok(state[k]) for k, ok in fields.items()):
        return None
    return {"name": name, "screen": screen, "state": {k: state[k] for k in fields}}


def listing(ws: Workspace) -> dict[str, Any]:
    """Every saved view, by name, and how many files in the folder are not shown: not a view, or past
    the first ``MAX_VIEWS`` files."""
    items: list[dict[str, Any]] = []
    folder = repo_files.safe_folder(ws.root, FOLDER)
    paths = sorted(folder.glob("*.json")) if folder is not None and folder.is_dir() else []
    skipped = len(paths[MAX_VIEWS:])
    for path in paths[:MAX_VIEWS]:
        view = None
        if _ID.fullmatch(path.stem) and (data := repo_files.read(path, MAX_FILE)) is not None:
            try:
                doc = json.loads(data)
            except (ValueError, RecursionError):
                doc = None
            if isinstance(doc, dict) and doc.get("format_version") == FORMAT:
                view = _checked(doc)
        if view is None:
            skipped += 1
        else:
            items.append({"id": path.stem, **view})
    items.sort(key=lambda v: (v["name"].casefold(), v["id"]))
    return {"items": items, "skipped": skipped}


def save(ws: Workspace, name: str, screen: str, state: dict[str, Any], replace: bool = False) -> dict[str, Any]:
    """Write a view's file. A name that a view has already, in any case, is a conflict unless ``replace`` is
    set, which writes that view's own file, whatever it is called. No other file is ever written over."""
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME:
        raise CodeIthaxError("bad_request", f"a view's name has 1 to {MAX_NAME} characters")
    view = _checked({"name": name, "screen": screen, "state": state})
    if view is None:
        raise CodeIthaxError("bad_request", "not a view of the Explorer or the Overview")
    folder = repo_files.safe_folder(ws.root, FOLDER)
    if folder is None:
        raise CodeIthaxError("bad_request", f"{FOLDER.as_posix()} is a link: views are not saved through it")
    now = listing(ws)
    # lower(), as the panel compares names, so its Replace and this agree.
    vid = next((v["id"] for v in now["items"] if v["name"].lower() == name.lower()), None)
    if vid is not None and not replace:
        raise CodeIthaxError("conflict", f"there is a view saved as {FOLDER.as_posix()}/{vid}.json already")
    if vid is None:
        if len(now["items"]) + now["skipped"] >= MAX_VIEWS:
            raise CodeIthaxError("bad_request", f"{FOLDER.as_posix()} has {MAX_VIEWS} files: delete a view first")
        # The plain ID can be another name's ("Foo!" and "Foo"), or a file that is not a view.
        free = (i for i in (view_id(name), view_id(name, hashed=True)) if not os.path.lexists(folder / f"{i}.json"))
        if (vid := next(free, None)) is None:
            raise CodeIthaxError("conflict", f"{FOLDER.as_posix()}/{view_id(name)}.json is in the way")
    path = folder / f"{vid}.json"
    # Sorted keys and one field per line, so git shows and merges a change line by line.
    data = json.dumps({"format_version": FORMAT, **view}, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if len(data.encode()) > MAX_FILE:
        raise CodeIthaxError("bad_request", "the view hides too many boxes to save")
    try:
        repo_files.write(folder, path.name, data.encode())
    except OSError as e:
        raise CodeIthaxError("bad_request", f"could not write {FOLDER.as_posix()}/{path.name}: {e.strerror}") from e
    return {"id": vid, **view}


def delete(ws: Workspace, vid: str) -> None:
    """Remove a view's file; the ID is checked, so it never names a path outside the folder."""
    folder = repo_files.safe_folder(ws.root, FOLDER)
    if folder is None or not _ID.fullmatch(vid) or not (folder / f"{vid}.json").is_file():
        raise CodeIthaxError("not_found", f"no view {vid}")
    try:
        (folder / f"{vid}.json").unlink()
    except FileNotFoundError as e:  # a pull took it away in between
        raise CodeIthaxError("not_found", f"no view {vid}") from e
    except OSError as e:
        raise CodeIthaxError("bad_request", f"could not delete {FOLDER.as_posix()}/{vid}.json: {e.strerror}") from e
