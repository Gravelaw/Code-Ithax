"""Notes shared through git as one JSON file each under ``.codeithax/notes/`` (NOTE-04, ADR-46).

Sharing is off until the user turns it on for a workspace. While it is on, every shared note is written
to ``.codeithax/notes/<id>.json`` when it changes, and ``sync`` brings the folder and state.db together:
a file that changed since it was last written or read (``synced_hash``) updates its note, unless the note
changed too and is newer; a note whose file was written or read before and is now gone was deleted by
someone else (a pull) and is deleted here; a shared note with no file yet gets one. Private notes never
leave state.db. A file that is not a valid note is left alone and counted as skipped.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from codeithax.core.logging import get_logger
from codeithax.services.workspaces import Workspace

log = get_logger("notes")

FOLDER = Path(".codeithax") / "notes"
SETTING = "notes.share"
FORMAT = 1
MAX_FILE = 1_000_000
_ID = re.compile(r"[0-9a-f]{32}")
_KEYS = ("id", "body", "tags", "status", "author", "author_kind", "created_at", "updated_at")


def enabled(ws: Workspace) -> bool:
    return ws.store.get_setting(SETTING) == "on"


def _folder(ws: Workspace) -> Path:
    return ws.root / FOLDER


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(note: dict[str, Any]) -> bytes:
    """A note's file: sorted keys and one field per line, so two people's changes merge line by line."""
    doc = {k: note[k] for k in _KEYS} | {
        "format_version": FORMAT,
        "anchor": {
            "symbol": note["anchor_symbol"],
            "state": note["anchor_state"],
            "fingerprint": note["anchor_fingerprint"].hex() if note["anchor_fingerprint"] else None,
            "text": note["anchor_text"],
            "peers": note["anchor_peers"],
        },
    }
    return (json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def _peers_ok(peers: Any) -> bool:
    """A note's peers: ID -> fingerprint hex ("" for none), or a list of IDs, or not known."""
    if isinstance(peers, dict):
        return all(isinstance(v, str) and re.fullmatch(r"(?:[0-9a-f]{2})*", v) for v in peers.values())
    return peers is None or (isinstance(peers, list) and all(isinstance(p, str) for p in peers))


def decode(data: bytes, name: str) -> dict[str, Any] | None:
    """The note a file holds, as state.db columns, or None when it is not a valid note file."""
    try:
        doc = json.loads(data)
        anchor = doc["anchor"]
        ok = (
            doc["format_version"] == FORMAT
            and doc["id"] == name
            and _ID.fullmatch(name) is not None
            and all(isinstance(doc[k], str) for k in ("body", "status", "author_kind", "created_at", "updated_at"))
            and doc["status"] in ("open", "resolved")
            and doc["author_kind"] in ("human", "agent")
            and isinstance(doc["tags"], list)
            and all(isinstance(t, str) for t in doc["tags"])
            and (doc["author"] is None or isinstance(doc["author"], str))
            and isinstance(anchor["symbol"], str)
            and (anchor["text"] is None or isinstance(anchor["text"], str))
            and anchor["state"] in ("attached", "moved", "needs_review")
            and _peers_ok(anchor["peers"])
        )
        if not ok:
            return None
        return {k: doc[k] for k in _KEYS} | {
            "visibility": "shared",
            "anchor_symbol": anchor["symbol"],
            "anchor_state": anchor["state"],
            "anchor_fingerprint": bytes.fromhex(anchor["fingerprint"]) if anchor["fingerprint"] else None,
            "anchor_text": str(anchor["text"] or ""),
            "anchor_peers": anchor["peers"],
            "synced_hash": _digest(data),
        }
    except (ValueError, KeyError, TypeError):
        return None


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)  # a reader never sees half a file


def export(ws: Workspace, note_id: str) -> None:
    """Write one note's file (or remove it when the note is gone or private), when sharing is on."""
    if not enabled(ws):
        return
    path = _folder(ws) / f"{note_id}.json"
    note = ws.store.get_note(note_id)
    if note is None or note["visibility"] != "shared":
        path.unlink(missing_ok=True)
        return
    data = encode(note)
    _write(path, data)
    ws.store.update_note(note_id, {"synced_hash": _digest(data)})


def sync(ws: Workspace) -> dict[str, int]:
    """Bring the folder and state.db together (see the module docstring). Counts what changed."""
    counts = {"read": 0, "written": 0, "deleted": 0, "skipped": 0}
    if not enabled(ws):
        return counts
    folder = _folder(ws)
    files: dict[str, bytes] = {}
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                if path.stat().st_size > MAX_FILE:
                    counts["skipped"] += 1
                    continue
                files[path.stem] = path.read_bytes()
            except OSError:
                counts["skipped"] += 1
    local = {n["id"]: n for n in ws.store.notes() if n["visibility"] == "shared"}
    for name, data in files.items():
        note = local.get(name)
        digest = _digest(data)
        mine_changed = note is not None and _digest(encode(note)) != note["synced_hash"]
        if note is not None and note["synced_hash"] == digest:  # the file is as we last wrote or read it
            if mine_changed:  # the note changed here since (an edit, a re-anchor)
                export(ws, name)
                counts["written"] += 1
            continue
        theirs = decode(data, name)
        if theirs is None:
            counts["skipped"] += 1
            log.warning("not a note file: %s", folder / f"{name}.json")
            continue
        if note is not None and mine_changed and note["updated_at"] > theirs["updated_at"]:
            export(ws, name)  # both changed: the newer edit wins, here ours
            counts["written"] += 1
            continue
        ws.store.put_note(theirs)
        counts["read"] += 1
    for note_id, note in local.items():
        if note_id in files:
            continue
        if note["synced_hash"] is not None:  # its file was there and someone removed it
            ws.store.delete_note(note_id)
            counts["deleted"] += 1
        else:
            export(ws, note_id)
            counts["written"] += 1
    return counts


def set_enabled(ws: Workspace, on: bool) -> dict[str, Any]:
    """Turn sharing on (and sync at once) or off. Turning it off leaves the files where they are and
    forgets what was written, so turning it on again writes every note afresh instead of reading a
    file removed meanwhile as a deletion."""
    ws.store.set_setting(SETTING, "on" if on else "off")
    if not on:
        for note in ws.store.notes():
            if note["synced_hash"] is not None:
                ws.store.update_note(note["id"], {"synced_hash": None})
    return {"enabled": on, **sync(ws)}
