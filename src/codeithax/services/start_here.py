"""Start here (VIEW-01, ADR-80): the reading order a folder's README gives, for a person new to the project.

The README of the folder (``README.md`` at the root for the project) is read as it is on disk, never
followed through a link (as summaries read it, ADR-73). Its Markdown links that point inside the workspace
become steps, in the order they first appear: a link to an indexed file opens that file's module symbol,
a link to a folder with indexed files opens that folder on the Overview. Links to the web, to anchors and
to files the index does not hold (images, other docs) are left out. Nothing is run and nothing is written.

A project whose README gives no step still gets a few from its code (ADR-89): the files its programs start
in, then the files most others import, each with why it is there.
"""

from __future__ import annotations

import posixpath
import re
from typing import Any
from urllib.parse import unquote

from codeithax.core.errors import CodeIthaxError
from codeithax.services.summaries import MAX_DOC, _read_doc, doc_path
from codeithax.services.workspaces import Workspace

MAX_STEPS = 100
# [label](target) or [label](<target> "title"); an image link ![..](..) is skipped by the caller.
_LINK = re.compile(r"(!?)\[([^\]\n]{1,200})\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"\n]*\")?\s*\)")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _label(text: str) -> str:
    """The link's words without Markdown emphasis or code marks."""
    return re.sub(r"[*_`]+", "", text).strip()


def start_here(ws: Workspace, folder: str) -> dict[str, Any]:
    """The README of ``folder`` ('' for the project) and the indexed files and folders it links to, in order."""
    folder = folder.strip().strip("/")
    if "\\" in folder or any(p in ("", ".", "..") for p in folder.split("/") if folder):
        raise CodeIthaxError("bad_request", "folder must be relative to the workspace root, or '' for it")
    try:
        doc = _read_doc(ws, folder)
    except CodeIthaxError:  # a link on the way to the README: not followed
        doc = None
    out: dict[str, Any] = {
        "path": folder,
        "doc_path": doc_path(folder),
        "found": doc is not None,
        "source": "readme",
        "steps": [],
        "truncated": False,
    }
    if doc is not None:
        _from_readme(ws, folder, doc, out)
    if not out["steps"] and not folder:
        out.update(source="code", steps=_from_code(ws))
    return out


def _module_id(ws: Workspace, path: str) -> str | None:
    return next((s.id for s in ws.store.file_symbols(path) if s.kind == "module"), None)


def _from_code(ws: Workspace) -> list[dict[str, Any]]:
    """The files the project's programs start in, then those most of its files import; each once."""
    starts, used = ws.store.places_to_start()
    why = {s["path"]: {"kind": s["kind"], "name": s["name"], "count": s["count"]} for s in starts}
    for u in used:
        why.setdefault(u["path"], {"kind": "imported", "name": None, "count": u["count"]})
    return [
        {"label": posixpath.basename(p), "path": p, "kind": "file", "symbol_id": _module_id(ws, p), "why": reason}
        for p, reason in why.items()
    ]


def _from_readme(ws: Workspace, folder: str, doc: bytes, out: dict[str, Any]) -> None:
    text = doc.decode("utf-8", "replace")[:MAX_DOC]
    seen: set[str] = set()
    steps: list[dict[str, Any]] = out["steps"]
    for image, label, target in _LINK.findall(text):
        if image or _SCHEME.match(target) or target.startswith(("#", "/")):
            continue
        rel = unquote(target.split("#", 1)[0].split("?", 1)[0])
        path = posixpath.normpath(posixpath.join(folder, rel)) if rel else ""
        if not path or path == "." or path.startswith("../") or path == ".." or path in seen:
            continue
        seen.add(path)
        if ws.store.file_row(path) is not None:
            step = {"label": _label(label) or path, "path": path, "kind": "file",
                    "symbol_id": _module_id(ws, path), "why": None}  # fmt: skip
        elif ws.store.has_files_under(path):
            step = {"label": _label(label) or path, "path": path, "kind": "folder", "symbol_id": None, "why": None}
        else:
            continue  # not in the index: never a step, so it cannot make the list truncated either
        if len(steps) == MAX_STEPS:
            out["truncated"] = True
            break
        steps.append(step)
