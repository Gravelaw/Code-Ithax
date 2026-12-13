"""Summaries (DOC-02, DOC-03, DOC-05, DOC-06; ADR-73): the context a project README or a folder's README
is written from, the drafts written from it, and their review.

The context comes from the index only: the folder's files and outline, the symbols other code uses most
(with signatures and docstrings), its links to other folders, its tests and its stats, and the doc it
would replace. A draft is stored in state.db and never touches the repository until the user accepts it;
accepting writes ``<folder>/README.md`` (``README.md`` for the project) and refuses when that file changed
since the draft was saved. A summary is stale when the body hashes of the code it describes change.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import threading
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services import stats, testing
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow

DOC_NAME = "README.md"
MAX_FILES = 200  # files listed in the outline
MAX_OUTLINE = 600  # symbols listed in the outline
KEY_SYMBOLS = 25  # the most used symbols, with docstrings
MAX_LINKS = 20  # rows in each list of links
MAX_DOCSTRING = 800  # characters of a key symbol's docstring
MAX_DOC = 64_000  # characters of the existing doc given in the context
MAX_MARKDOWN = 200_000  # characters of a draft
STATUSES = ("draft", "accepted", "discarded")
LINK_KINDS = (EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.READS)

_UMASK = os.umask(0o022)  # read once at import, before other threads, and put back at once
os.umask(_UMASK)
_accept_lock = threading.Lock()  # one accept at a time: the doc check and the write go together


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def scope(ws: Workspace, path: str) -> str:
    """The folder ``path`` names, relative to the root ('' for the project). It must be a folder with
    indexed application or test files, not a file."""
    folder = path.strip().strip("/")
    parts = folder.split("/") if folder else []
    if "\\" in folder or any(p in ("", ".", "..") for p in parts):
        raise CodeIthaxError("bad_request", "path must be a folder relative to the workspace root, or '' for it")
    rows = [r for r in ws.store.file_stats() if _under(r.path, folder)]
    if any(r.path == folder for r in rows):
        raise CodeIthaxError("bad_request", "summaries are of a folder or the project, not of one file")
    if not rows:
        raise CodeIthaxError("not_found", f"no indexed files under {folder or 'the workspace'}")
    return folder


def _under(path: str, folder: str) -> bool:
    return not folder or path == folder or path.startswith(folder + "/")


def doc_path(folder: str) -> str:
    """The doc a summary of ``folder`` is written to, relative to the root."""
    return f"{folder}/{DOC_NAME}" if folder else DOC_NAME


def _doc_file(ws: Workspace, folder: str) -> Path:
    """The doc's absolute path. No part of the way to it may be a link, so a cloned repository cannot point
    an accepted summary outside the workspace or at another file."""
    root = ws.root.resolve()
    path = root
    for part in [*folder.split("/"), DOC_NAME] if folder else [DOC_NAME]:
        path = path / part
        if path.is_symlink():
            raise CodeIthaxError(
                "conflict", f"{path.relative_to(root).as_posix()} is a link; summaries never follow one"
            )
    return path


def _read_doc(ws: Workspace, folder: str) -> bytes | None:
    path = _doc_file(ws, folder)
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def _hash(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def source_hash(ws: Workspace, folder: str) -> str:
    """One hash over the ids and body hashes of the application code under ``folder``: it changes when a
    symbol is added, removed or its body changes (DOC-05)."""
    h = hashlib.sha256()
    for sid, body in ws.store.body_hashes_under(folder):
        h.update(sid.encode())
        h.update(b"\0")
        h.update(body.hex().encode() if body is not None else b"-")
        h.update(b"\n")
    return h.hexdigest()


def _group(path: str, folder: str) -> str:
    """The entry one level below ``folder`` that ``path`` is in: a sub-folder, or the file itself."""
    rest = path[len(folder) + 1 :] if folder else path
    head = rest.split("/", 1)[0]
    return f"{folder}/{head}" if folder else head


def _dir(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _brief(s: SymbolRow) -> dict[str, Any]:
    return {"id": s.id, "name": s.name, "kind": s.kind, "line": s.start_line, "signature": s.signature}


def _first_line(text: str | None) -> str | None:
    if not text:
        return None
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    return line or None


def context(ws: Workspace, path: str) -> dict[str, Any]:
    """What a summary of a folder or the project is written from (DOC-02, MCP get_summary_context).
    Bounded: lists say how many there were when they hold fewer."""
    folder = scope(ws, path)
    every = ws.store.file_stats()
    under = [r for r in every if _under(r.path, folder)]
    test_files = {r.path for r in every if r.is_test}  # tests anywhere: their links are not the code's
    app = sorted((r for r in under if not r.is_test and not r.is_generated), key=lambda r: r.path)

    outline = ws.store.outline_symbols(folder, MAX_OUTLINE + 1)
    listed = outline[:MAX_OUTLINE]
    ids = {s.id for s in listed}
    by_file: dict[str, list[dict[str, Any]]] = {}
    for s in listed:
        parent = s.parent_id if s.parent_id in ids else None  # a class it is in; not its module
        by_file.setdefault(s.path, []).append(_brief(s) | {"parent": parent, "doc": _first_line(s.docstring)})
    files = [
        {"path": r.path, "lang": r.lang, "code_lines": r.code, "symbols": by_file.get(r.path, [])}
        for r in app[:MAX_FILES]
    ]

    used = ws.store.most_used(folder, KEY_SYMBOLS)
    rows = {s.id: s for s in ws.store.symbols_by_id([sid for sid, _ in used])}
    tested = testing.status_map(ws)["symbols"]
    key = [
        _brief(rows[sid])
        | {
            "path": rows[sid].path,
            "uses": n,
            "docstring": (rows[sid].docstring or "")[:MAX_DOCSTRING] or None,
            "tests": tested.get(sid, "untested"),
        }
        for sid, n in used
        if sid in rows
    ]

    uses: Counter[str] = Counter()
    used_by: Counter[str] = Counter()
    inside: Counter[tuple[str, str]] = Counter()
    for src, dst, _kind, n, _disputed in ws.store.file_links(LINK_KINDS, Confidence.MEDIUM):
        if src in test_files or dst in test_files:
            continue
        a, b = _under(src, folder), _under(dst, folder)
        if a and b:
            ga, gb = _group(src, folder), _group(dst, folder)
            if ga != gb:
                inside[(ga, gb)] += n
        elif a:
            uses[_dir(dst)] += n
        elif b:
            used_by[_dir(src)] += n

    def ranked(c: Counter[Any], name: str) -> list[dict[str, Any]]:
        return [
            ({"source": k[0], "target": k[1]} if isinstance(k, tuple) else {name: k}) | {"links": n}
            for k, n in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_LINKS]
        ]

    try:
        doc, linked = _read_doc(ws, folder), False
    except CodeIthaxError:  # a link on the way: not followed, and accepting there is refused
        doc, linked = None, True
    project = stats.project_stats(ws.store, "folder", folder, include_tests=False)
    return {
        "path": folder,
        "kind": "module" if folder else "readme",
        "doc_path": doc_path(folder),
        "doc": doc.decode("utf-8", "replace")[:MAX_DOC] if doc is not None else None,
        "doc_is_link": linked,
        "doc_hash": _hash(doc),
        "files": files,
        "files_total": len(app),
        "outline_truncated": len(outline) > MAX_OUTLINE,
        "key_symbols": key,
        "relationships": {
            "inside": ranked(inside, ""),
            "uses": ranked(uses, "folder"),
            "used_by": ranked(used_by, "folder"),
        },
        "tests": testing.summary(ws, folder),
        "stats": {k: project[k] for k in ("app", "tests", "languages", "groups", "symbol_kinds") if k in project},
        "source_hash": source_hash(ws, folder),
    }


MAX_PROMPT = 120_000  # characters of context sent to a provider
SYSTEM = (
    "You write the README.md of one folder of a software project, or of the whole project, for the "
    "developers who work on it. Use only the facts in the context, which Code-Ithax read from its index "
    "of the code: never invent a function, option, command or behaviour it does not show. Write Markdown "
    "only, with no preamble: a '# ' heading naming the folder (or the project), what it is for, its main "
    "parts and key symbols (in backticks), how it connects to the rest of the project, and how it is "
    "tested. Be brief; prefer short paragraphs and lists. When the context gives the current README "
    "(doc), keep what is still true of the code and drop what is not."
)


def _redacted(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redacted(v) for v in value]
    return value


def prompt(ctx: dict[str, Any]) -> tuple[str, str]:
    """The system and user text a provider gets for one summary (DOC-01): the context as JSON, cut to
    ``MAX_PROMPT`` characters by listing fewer files' outlines, never by cutting JSON in two."""
    # Every string redacted (the threat model's LLM control): a constant's signature is its statement,
    # so `API_KEY = "..."` would otherwise go out as written, and so would secrets in docstrings or the README.
    data = _redacted({k: v for k, v in ctx.items() if k not in ("source_hash", "doc_hash")})
    files = list(data.get("files", []))
    while True:
        text = json.dumps(data | {"files": files}, separators=(",", ":"), ensure_ascii=False)
        if len(text) <= MAX_PROMPT or not files:
            break
        files = files[: len(files) // 2]
    if len(text) > MAX_PROMPT:  # still too long without an outline: leave out the old README too
        text = json.dumps(data | {"files": [], "doc": None}, separators=(",", ":"), ensure_ascii=False)
    # Without files and doc the rest is bounded by the context's own caps (25 key symbols with 800
    # characters of docstring, 20 links per list, stats), far below MAX_PROMPT.
    where = f"the folder {ctx['path']}" if ctx["path"] else "the whole project"
    return SYSTEM, f"Write the README for {where}. Context (JSON):\n{text}"


def unwrap(answer: str) -> str:
    """The Markdown of an answer, without a code fence around the whole of it."""
    text = answer.strip()
    lines = text.splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        text = "\n".join(lines[1:-1]).strip()
    return text + "\n"


def out(ws: Workspace, row: dict[str, Any], full: bool = False, hashes: dict[str, str] | None = None) -> dict[str, Any]:
    """A summary as REST and MCP give it; ``full`` adds the draft and the doc as it is now, for review.
    ``hashes`` keeps each folder's source hash across the rows of one listing."""
    hashes = {} if hashes is None else hashes
    if row["target"] not in hashes:
        hashes[row["target"]] = source_hash(ws, row["target"])
    data: dict[str, Any] = {
        "id": row["id"],
        "path": row["target"],
        "kind": row["kind"],
        "status": row["status"],
        "author": row["author"],
        "route": row["route"],
        "doc_path": doc_path(row["target"]),
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
        "stale": row["source_hash"] != hashes[row["target"]],
    }
    if full:
        try:
            doc = _read_doc(ws, row["target"])
        except CodeIthaxError:
            doc = None
        data["markdown"] = row["draft"]
        data["doc"] = doc.decode("utf-8", "replace") if doc is not None else None
        data["doc_changed"] = row["status"] == "draft" and _hash(doc) != row["doc_hash"]
    return data


def check_doc(ws: Workspace, folder: str) -> None:
    """Raise ``conflict`` when the doc of ``folder`` is reached through a link, where no summary can be
    saved or written."""
    _not_a_file(_doc_file(ws, folder))


def _not_a_file(path: Path) -> Path:
    """Raise ``conflict`` when something other than a file stands where the doc goes (a folder named
    README.md): a rename would fail there."""
    if path.exists() and not path.is_file():
        raise CodeIthaxError("conflict", f"{path.name} there is not a file")
    return path


def check_markdown(markdown: str) -> str:
    if not markdown.strip():
        raise CodeIthaxError("bad_request", "markdown is empty")
    if len(markdown) > MAX_MARKDOWN:
        raise CodeIthaxError("bad_request", f"markdown is longer than {MAX_MARKDOWN} characters")
    return markdown


def save(
    ws: Workspace, path: str, markdown: str, author: str, route: str, basis: tuple[str, str | None] | None = None
) -> dict[str, Any]:
    """Store a draft summary of a folder or the project, for the user to review (DOC-03). Nothing is
    written to the repository. ``basis`` is the (source hash, doc hash) of the context the draft was
    written from, when that was read earlier than now (a model's answer), so a change made meanwhile still
    counts as stale or as a changed doc."""
    folder = scope(ws, path)
    check_markdown(markdown)
    source, doc = basis if basis is not None else (source_hash(ws, folder), _hash(_read_doc(ws, folder)))
    row = {
        "id": uuid.uuid4().hex,
        "target": folder,
        "kind": "module" if folder else "readme",
        "draft": markdown,
        "status": "draft",
        "source_hash": source,
        "route": route,
        "author": author,
        "doc_hash": doc,
        "created_at": _now(),
        "decided_at": None,
    }
    ws.store.add_summary(row)
    return out(ws, row)


def get(ws: Workspace, summary_id: str) -> dict[str, Any]:
    row = ws.store.get_summary(summary_id)
    if row is None:
        raise CodeIthaxError("not_found", f"no summary {summary_id}")
    return out(ws, row, full=True)


def listing(ws: Workspace, path: str | None, status: str, limit: int) -> dict[str, Any]:
    if status and status not in STATUSES:
        raise CodeIthaxError("bad_request", f"status must be one of {', '.join(STATUSES)}")
    if not 1 <= limit <= 500:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 500")
    target = path.strip().strip("/") if path is not None else None
    hashes: dict[str, str] = {}
    return {"items": [out(ws, r, hashes=hashes) for r in ws.store.summaries(target, status, limit)]}


def _mode(path: Path) -> int:
    """The permission bits a written doc gets: those of the file it replaces, else the default for a new
    file (0o666 less the umask), as an editor would leave them."""
    try:
        return stat.S_IMODE(path.lstat().st_mode)
    except FileNotFoundError:
        return 0o666 & ~_UMASK


def _write(path: Path, text: str) -> None:
    mode = _mode(path)
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=path.parent)  # a new file: never a link's target
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, mode)  # mkstemp makes it owner-only
        os.replace(tmp, path)  # replaces a link there, never writes through it; never half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _draft(ws: Workspace, summary_id: str) -> dict[str, Any]:
    row = ws.store.get_summary(summary_id)
    if row is None:
        raise CodeIthaxError("not_found", f"no summary {summary_id}")
    if row["status"] != "draft":
        raise CodeIthaxError("conflict", f"summary {summary_id} was already {row['status']}")
    return row


def accept(ws: Workspace, summary_id: str, markdown: str | None = None, force: bool = False) -> dict[str, Any]:
    """Write a draft (or the user's edit of it) to its doc and mark it accepted (DOC-03). Refused with
    ``conflict`` when the doc changed since the draft was saved, unless ``force``: the user reviewed the
    draft against the doc as it was."""
    with _accept_lock:
        row = _draft(ws, summary_id)
        text = check_markdown(markdown) if markdown is not None else row["draft"]
        file = _not_a_file(_doc_file(ws, row["target"]))
        if not force and _hash(_read_doc(ws, row["target"])) != row["doc_hash"]:
            raise CodeIthaxError("conflict", f"{doc_path(row['target'])} changed since this draft was saved")
        if not file.parent.is_dir():
            raise CodeIthaxError("not_found", f"folder {row['target']} is gone")
        _write(file, text)
        if not ws.store.decide_summary(summary_id, "accepted", _now(), markdown):
            raise CodeIthaxError("conflict", f"summary {summary_id} is no longer a draft")
    return get(ws, summary_id)


def discard(ws: Workspace, summary_id: str) -> dict[str, Any]:
    with _accept_lock:  # never between an accept's write and its mark
        _draft(ws, summary_id)
        if not ws.store.decide_summary(summary_id, "discarded", _now()):
            raise CodeIthaxError("conflict", f"summary {summary_id} is no longer a draft")
    return get(ws, summary_id)
