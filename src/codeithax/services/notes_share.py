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
import tempfile
from pathlib import Path
from typing import Any

from codeithax.core.logging import get_logger
from codeithax.services.notes import MAX_BODY
from codeithax.services.workspaces import Workspace

log = get_logger("notes")

FOLDER = Path(".codeithax") / "notes"
SETTING = "notes.share"
FORMAT = 1
BLOCK_FORMAT = 2  # a note on an inner block (ADR-49): a Code-Ithax that reads only 1 skips it, never loses it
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
    block = note.get("anchor_block")
    doc = {k: note[k] for k in _KEYS} | {
        "format_version": BLOCK_FORMAT if block else FORMAT,
        # a block's path and text, not its lines: they move with every edit above it (ADR-49 addendum)
        "anchor": ({"block": {"path": block["path"], "text": block["text"]}} if block else {})
        | {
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


def _block_ok(block: Any) -> bool:
    return (
        isinstance(block, dict)
        and {"path", "text"} <= set(block) <= {"path", "text", "start", "end"}  # #170 wrote lines; ignored
        and isinstance(block["path"], str)
        and all(re.fullmatch(r"[a-z_]+\[\d+\]", p) for p in block["path"].split("/"))
        and isinstance(block["text"], str)
    )


def decode(data: bytes, name: str) -> dict[str, Any] | None:
    """The note a file holds, as state.db columns, or None when it is not a valid note file."""
    try:
        doc = json.loads(data)
        anchor = doc["anchor"]
        ok = (
            (doc["format_version"] == FORMAT and "block" not in anchor)
            or (doc["format_version"] == BLOCK_FORMAT and _block_ok(anchor.get("block")))
        ) and (
            doc["id"] == name
            and _ID.fullmatch(name) is not None
            and all(isinstance(doc[k], str) for k in ("body", "status", "author_kind", "created_at", "updated_at"))
            and doc["body"].strip() != ""
            and len(doc["body"]) <= MAX_BODY
            and doc["status"] in ("open", "resolved")
            and doc["author_kind"] in ("human", "agent")
            and isinstance(doc["tags"], list)
            and all(isinstance(t, str) and t.strip() for t in doc["tags"])
            and (doc["author"] is None or isinstance(doc["author"], str))
            and isinstance(anchor["symbol"], str)
            and (anchor["text"] is None or isinstance(anchor["text"], str))
            and anchor["state"] in ("attached", "moved", "needs_review")
            and _peers_ok(anchor["peers"])
        )
        if not ok:
            return None
        note = {k: doc[k] for k in _KEYS} | {
            "visibility": "shared",
            "anchor_symbol": anchor["symbol"],
            "anchor_state": anchor["state"],
            "anchor_fingerprint": bytes.fromhex(anchor["fingerprint"]) if anchor["fingerprint"] else None,
            "anchor_text": str(anchor["text"] or ""),
            "anchor_peers": anchor["peers"],
            # lines not known until the next re-anchoring places it (sync keeps a note's own when the path holds)
            "anchor_block": (
                {"path": anchor["block"]["path"], "text": anchor["block"]["text"], "start": None, "end": None}
                if "block" in anchor
                else None
            ),
        }
        # the hash of the file as this program writes it, so a file that git or an editor changed only in
        # form (line ends, key order, escapes) is the same note
        return note | {"synced_hash": _digest(encode(note))}
    except (ValueError, KeyError, TypeError):
        return None


def _safe_folder(ws: Workspace) -> Path | None:
    """The notes folder, or None when ``.codeithax`` or ``notes`` is a link or leads out of the workspace:
    a cloned repository chooses what these paths are, so they are never followed."""
    root = ws.root.resolve()
    path = root
    for part in FOLDER.parts:
        path = path / part
        if path.is_symlink():
            log.warning("notes folder not used: %s is a link", path)
            return None
    if path.exists() and not path.resolve().is_relative_to(root):
        return None
    return path


def _write(folder: Path, name: str, data: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=folder)  # a new file: never a link's target
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, folder / name)  # replaces a link there, never writes through it; never half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def export(ws: Workspace, note_id: str) -> None:
    """Write one note's file (or remove it when the note is gone or private), when sharing is on."""
    if not enabled(ws) or (folder := _safe_folder(ws)) is None:
        return
    note = ws.store.get_note(note_id)
    if note is None or note["visibility"] != "shared":
        try:
            (folder / f"{note_id}.json").unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove the file of note %s", note_id, exc_info=True)
        return
    data = encode(note)
    try:
        _write(folder, f"{note_id}.json", data)
    except OSError:  # the note is saved; the next sync writes its file (synced_hash still says it differs)
        log.warning("could not write the file of note %s", note_id, exc_info=True)
        return
    ws.store.update_note(note_id, {"synced_hash": _digest(data)})


def sync(ws: Workspace, deletions: bool = False) -> tuple[dict[str, int], list[str], list[str]]:
    """Bring the folder and state.db together (see the module docstring). Returns the counts of what
    changed, the IDs of the notes deleted and the IDs of the notes read from their files. A note whose
    file was synced and is gone is deleted only when ``deletions`` is set (an explicit sync) and the
    folder holds other note files; otherwise it is kept and counted as ``missing``, so a checkout or a
    clean that removes the files deletes nothing. A file that is there but skipped is never gone."""
    counts = {"read": 0, "written": 0, "deleted": 0, "skipped": 0, "missing": 0}
    gone: list[str] = []
    came: list[str] = []
    if not enabled(ws):
        return counts, gone, came
    if (folder := _safe_folder(ws)) is None:
        counts["skipped"] += 1
        return counts, gone, came
    files: dict[str, bytes] = {}
    present: set[str] = set()  # every file name there, read or skipped: a skipped file is no deletion
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            present.add(path.stem)
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE:
                    counts["skipped"] += 1
                    continue
                files[path.stem] = path.read_bytes()
            except OSError:
                counts["skipped"] += 1
    every = {n["id"]: n for n in ws.store.notes()}
    local = {i: n for i, n in every.items() if n["visibility"] == "shared"}
    for name, data in files.items():
        if name in every and name not in local:  # a private note's ID: never overwritten from a file
            counts["skipped"] += 1
            continue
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
        if note is not None and theirs["synced_hash"] == note["synced_hash"]:  # the same note in another form
            if mine_changed:
                export(ws, name)
                counts["written"] += 1
            continue
        if note is not None and mine_changed and note["updated_at"] > theirs["updated_at"]:
            export(ws, name)  # both changed: the newer edit wins, here ours
            counts["written"] += 1
            continue
        mine = (note or {}).get("anchor_block")
        same = note is not None and note["anchor_symbol"] == theirs["anchor_symbol"]
        if theirs["anchor_block"] and mine and same and mine["path"] == theirs["anchor_block"]["path"]:
            theirs["anchor_block"] |= {"start": mine["start"], "end": mine["end"]}
        ws.store.put_note(theirs)
        counts["read"] += 1
        came.append(name)
    for note_id, note in local.items():
        if note_id in present:
            continue
        if note["synced_hash"] is None:
            export(ws, note_id)
            counts["written"] += 1
        elif deletions and present:  # its file was there and someone removed it
            ws.store.delete_note(note_id)
            log.info("note %s deleted: its file was removed", note_id)
            counts["deleted"] += 1
            gone.append(note_id)
        else:
            counts["missing"] += 1
    return counts, gone, came


def set_enabled(ws: Workspace, on: bool) -> tuple[dict[str, Any], list[str]]:
    """Turn sharing on (and sync at once) or off. Turning it off leaves the files where they are and
    forgets what was written, so turning it on again writes every note afresh instead of reading a
    file removed meanwhile as a deletion."""
    ws.store.set_setting(SETTING, "on" if on else "off")
    if not on:
        for note in ws.store.notes():
            if note["synced_hash"] is not None:
                ws.store.update_note(note["id"], {"synced_hash": None})
    counts, _, came = sync(ws)
    return {"enabled": on, **counts}, came
