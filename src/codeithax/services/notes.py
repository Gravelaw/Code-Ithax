"""Notes on symbols (NOTE-01, NOTE-02, NOTE-03, NOTE-06; ADR-45).

A note is anchored to a symbol by its ID, its fingerprint (body hash) and its text. After each index pass
that was not cancelled, ``reanchor`` keeps every note on its symbol: the ID first; when the ID is gone, a
symbol with the same fingerprint (a move); then a symbol in the same file whose text, with its own name set
aside, is at least ``LIKENESS`` alike (a rename with or without edits), for texts of at least
``MIN_TOKENS`` tokens. A note on an inner block (its symbol ID ends in a block path, ``.../if[2]``) is
then found in its symbol by its path, confirmed by its text; failing that, by the one block whose text is
``LIKENESS`` alike (ADR-49). A note no step places waits for a person as ``needs_review``; a note is
never deleted for losing its symbol.
"""

from __future__ import annotations

import re
import uuid
from difflib import SequenceMatcher
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import SymbolId, SymbolIdError
from codeithax.lang.blocks import Block, blocks
from codeithax.lang.notebook import source_text
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow, now

LIKENESS = 0.8
MIN_TOKENS = 16  # a shorter text (`return 1`) is too common to match by likeness alone
STATUSES = ("open", "resolved")
STATES = ("attached", "moved", "needs_review")
MAX_BODY = 100_000
_TOKEN = re.compile(r"\w+|[^\w\s]")
_INNER = frozenset({"anchor_fingerprint", "anchor_text", "anchor_peers", "synced_hash", "anchor_block"})  # not served


def _out(note: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in note.items() if k not in _INNER}
    block = note.get("anchor_block")
    out["block_path"] = block["path"] if block else None  # the inner block, under anchor_symbol (ADR-49)
    lines = [block["start"], block["end"]] if block and block["start"] is not None else None
    out["block_lines"] = lines  # as of the last index pass; None until a note read from a file is placed
    return out


def _split(symbol_id: str) -> tuple[str, str]:
    """A symbol ID's symbol part and its block path ("" for none)."""
    try:
        sid = SymbolId.parse(symbol_id)
    except SymbolIdError:
        return symbol_id, ""
    return str(SymbolId(sid.lang, sid.path, sid.qualname, sid.overload)), "/".join(sid.blocks)


def _blocks(ws: Workspace, sym: SymbolRow) -> list[Block]:
    try:
        src = source_text(sym.path, (ws.root / sym.path).read_bytes())
    except OSError:
        return []
    inner = [
        (s.start_line, s.start_col, s.end_line)
        for s in ws.store.symbols_in_file(sym.path)
        if s.id != sym.id
        and (s.start_line, s.start_col) > (sym.start_line, sym.start_col)
        and s.end_line <= sym.end_line
    ]
    return blocks(sym.lang, sym.path, src, sym.start_line, sym.end_line, sym.start_col, inner)


def symbol_blocks(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    """The inner blocks of a symbol the index holds, in source order, each with its path, kind and lines:
    what a note on a block can be put on (ADR-49)."""
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    items = [
        {
            "path": b.path,
            "kind": b.path.rsplit("/", 1)[-1].split("[")[0],
            "start_line": b.start_line,
            "end_line": b.end_line,
        }
        for b in _blocks(ws, sym)
    ]
    return {"symbol_id": symbol_id, "items": items}


def _block(b: Block) -> dict[str, Any]:
    return {"path": b.path, "text": b.text, "start": b.start_line, "end": b.end_line}


def _target(ws: Workspace, symbol_id: str) -> tuple[SymbolRow, dict[str, Any] | None]:
    """The symbol a note goes on and, for an ID with a block path, that block now."""
    base, path = _split(symbol_id)
    sym = ws.store.get_symbol(base)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {base}")
    if not path:
        return sym, None
    for b in _blocks(ws, sym):
        if b.path == path:
            return sym, _block(b)
    raise CodeIthaxError("not_found", f"no block {path} in {base}")


def _lines(ws: Workspace, path: str) -> list[str]:
    try:
        data = source_text(path, (ws.root / path).read_bytes())  # a notebook: its virtual file (ADR-61)
        return data.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _text(ws: Workspace, sym: SymbolRow, lines: list[str] | None = None) -> str:
    """The symbol's lines as the file holds them now ("" when the file cannot be read)."""
    lines = _lines(ws, sym.path) if lines is None else lines
    return "\n".join(lines[sym.start_line - 1 : sym.end_line])


def _place(ws: Workspace, sym: SymbolRow) -> dict[str, Any]:
    """The anchor columns for a note on ``sym`` as the index and the file hold it now: its ID, fingerprint
    and text, and the other symbols of its file, which a later rename may not land on (ADR-45)."""
    return {
        "anchor_symbol": sym.id,
        "anchor_fingerprint": ws.store.body_hash(sym.id),
        "anchor_text": _text(ws, sym),
        "anchor_peers": {
            sid: (h or b"").hex() for sid, h in sorted(ws.store.body_hashes_in_file(sym.path).items()) if sid != sym.id
        },
    }


def _tokens(text: str, name: str) -> list[str]:
    """The text's tokens with the symbol's own name set aside, so a rename alone changes nothing."""
    return ["\0" if t == name else t for t in _TOKEN.findall(text)]


def _check_tags(tags: list[str]) -> list[str]:
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise CodeIthaxError("bad_request", "tags must be a list of non-empty strings")
    return sorted({t.strip() for t in tags})


def _check_body(body: str) -> str:
    if not body.strip() or len(body) > MAX_BODY:
        raise CodeIthaxError("bad_request", f"a note needs a body of 1 to {MAX_BODY} characters")
    return body


def request(ws: Workspace, symbol_id: str, body: str, tags: list[str]) -> dict[str, Any]:
    """A note an agent asks to add, checked as ``add`` would and with its tags in stored form: what the
    user sees and allows (ADR-37 addendum)."""
    _target(ws, symbol_id)
    return {"symbol_id": symbol_id, "body": _check_body(body), "tags": _check_tags(tags)}


def add(ws: Workspace, symbol_id: str, body: str, tags: list[str], author: str, author_kind: str) -> dict[str, Any]:
    """A new open note on a symbol the index holds, or on one of its inner blocks (NOTE-01)."""
    if author_kind not in {"human", "agent"}:
        raise CodeIthaxError("bad_request", "author_kind must be human or agent")
    sym, block = _target(ws, symbol_id)
    at, note_id = now(), uuid.uuid4().hex
    note: dict[str, Any] = {
        "id": note_id,
        "body": _check_body(body),
        "tags": _check_tags(tags),
        "status": "open",
        "visibility": "shared",
        "author": author or None,
        "author_kind": author_kind,
        "created_at": at,
        "updated_at": at,
        **_place(ws, sym),
        "anchor_state": "attached",
        "synced_hash": None,
        "anchor_block": block,
    }
    ws.store.add_note(note)
    return get(ws, note_id)


def get(ws: Workspace, note_id: str) -> dict[str, Any]:
    note = ws.store.get_note(note_id)
    if note is None:
        raise CodeIthaxError("not_found", f"no note {note_id}")
    return _out(note)


def update(
    ws: Workspace,
    note_id: str,
    body: str | None = None,
    tags: list[str] | None = None,
    status: str | None = None,
    symbol_id: str | None = None,
) -> dict[str, Any]:
    """Change a note's text, tags or status, or move it to another symbol (which also ends a review)."""
    fields: dict[str, Any] = {}
    if body is not None:
        fields["body"] = _check_body(body)
    if tags is not None:
        fields["tags"] = _check_tags(tags)
    if status is not None:
        if status not in STATUSES:
            raise CodeIthaxError("bad_request", "status must be open or resolved")
        fields["status"] = status
    if symbol_id is not None:
        sym, block = _target(ws, symbol_id)
        fields |= {**_place(ws, sym), "anchor_state": "attached", "anchor_block": block}
    fields["updated_at"] = now()
    if not ws.store.update_note(note_id, fields):
        raise CodeIthaxError("not_found", f"no note {note_id}")
    return get(ws, note_id)


def delete(ws: Workspace, note_id: str) -> None:
    if not ws.store.delete_note(note_id):
        raise CodeIthaxError("not_found", f"no note {note_id}")


def _path(symbol_id: str) -> str:
    try:
        return SymbolId.parse(symbol_id).path
    except SymbolIdError:
        return ""


def under(symbol_id: str, prefix: str) -> bool:
    """Whether a note's symbol lies in a file under ``prefix`` (a folder or file; empty for all)."""
    path = _path(symbol_id)
    return not prefix or path == prefix or path.startswith(prefix + "/")


def listing(
    ws: Workspace,
    symbol_id: str = "",
    status: str = "",
    state: str = "",
    author: str = "",
    tag: str = "",
    path_prefix: str = "",
    limit: int | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """Notes, newest first, narrowed by symbol, status, anchor state, author, tag and folder (NOTE-06);
    one page of them with ``limit`` and ``offset`` (``limit=0``: the count alone). ``total`` counts all."""
    if (limit is not None and limit < 0) or offset < 0:
        raise CodeIthaxError("bad_request", "limit and offset must not be negative")
    if status and status not in STATUSES:
        raise CodeIthaxError("bad_request", "status must be open or resolved")
    if state and state not in STATES:
        raise CodeIthaxError("bad_request", f"state must be one of {', '.join(STATES)}")
    prefix = path_prefix.strip("/")
    base, block = _split(symbol_id) if symbol_id else ("", "")
    items = [
        _out(n)
        for n in ws.store.notes(base, status, state, author, tag)
        if under(n["anchor_symbol"] or "", prefix) and (not block or (n["anchor_block"] or {}).get("path") == block)
    ]
    page = items[offset:] if limit is None else items[offset : offset + limit]
    return {"items": page, "total": len(items)}


def _there_all_along(peers: dict[str, bytes | None], sid: str, body: bytes | None) -> bool:
    """Whether ``sid`` was in the file when the note was placed. A peer whose fingerprint changed may be
    another symbol that took its ID (ADR-16 duplicate suffixes renumber), so it counts only when its
    fingerprint is the same as then, or was not kept."""
    return sid in peers and (peers[sid] is None or peers[sid] == (body or b""))


def _closest(ws: Workspace, old_id: str, text: str, peers: dict[str, bytes | None] | None) -> str | None:
    """The symbol of the old symbol's file, other than those the file held when the note was placed
    (``peers``) and the module, whose text, names set aside, is most like the note's stored text: at least
    ``LIKENESS`` alike, and no other as alike. None when ``peers`` is not known."""
    try:
        old = SymbolId.parse(old_id)
    except SymbolIdError:
        return None
    old_name = re.split(r"[.:]", old.qualname)[-1]
    want = _tokens(text, old_name)
    if peers is None or len(want) < MIN_TOKENS:
        return None
    lines = _lines(ws, old.path)
    matcher = SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(want)
    scored = []
    bodies = ws.store.body_hashes_in_file(old.path)
    for sym in ws.store.symbols_in_file(old.path):
        if sym.lang != old.lang or _there_all_along(peers, sym.id, bodies.get(sym.id)) or sym.kind == "module":
            continue
        matcher.set_seq1(_tokens(_text(ws, sym, lines), sym.name))
        if min(matcher.real_quick_ratio(), matcher.quick_ratio()) < LIKENESS:  # bounds first: ratio is slow
            continue
        if (ratio := matcher.ratio()) >= LIKENESS:
            scored.append((ratio, sym.id))
    scored.sort(reverse=True)
    if not scored or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]


def _like(a: str, b: str) -> float:
    if a == b:
        return 1.0
    m = SequenceMatcher(None, _TOKEN.findall(a), _TOKEN.findall(b), autojunk=False)
    return m.ratio() if min(m.real_quick_ratio(), m.quick_ratio()) >= LIKENESS else 0.0


def _reblock(ws: Workspace, symbol_id: str, block: dict[str, Any], state: str) -> dict[str, Any]:
    """The anchor fields of a note on an inner block of ``symbol_id`` (ADR-49): its block at the same path
    if that text is at least ``LIKENESS`` alike; else the one block of the symbol that is (an exact copy,
    or of at least ``MIN_TOKENS`` tokens), moved; else ``needs_review``, the block kept as it was."""
    sym = ws.store.get_symbol(symbol_id)
    found = _blocks(ws, sym) if sym is not None else []
    same = [b for b in found if b.path == block["path"] and _like(b.text, block["text"]) >= LIKENESS]
    if same:
        new = _block(same[0])
        return {"anchor_block": new} if new != block else {}
    long = len(_TOKEN.findall(block["text"])) >= MIN_TOKENS
    scored = sorted(
        ((r, b.path) for b in found if (r := _like(b.text, block["text"])) >= LIKENESS and (long or r == 1.0)),
        reverse=True,
    )
    if not scored or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return {"anchor_state": "needs_review"} if state != "needs_review" else {}
    new = _block(next(b for b in found if b.path == scored[0][1]))
    return {"anchor_block": new, "anchor_state": "moved"}


def reanchor(ws: Workspace, table: str = "notes") -> list[str]:
    """Keep each note (or, with ``table`` "bookmarks", each bookmark: ADR-48) on its symbol after an index
    pass (NOTE-02, NOTE-03). Returns the IDs of those whose symbol or state changed. Each write holds only
    if it is still on the symbol it was read on, so one a person moves meanwhile keeps their move. The
    caller holds the workspace's index lock."""
    store = ws.store
    anchors = store.note_anchors(table)
    by_body = store.symbols_with_body([a.fingerprint for a in anchors if not a.found and a.fingerprint])
    changed: list[str] = []
    for a in anchors:
        fields: dict[str, Any] = {}
        if a.found:
            if a.state == "needs_review":  # the symbol is back
                fields["anchor_state"] = "attached"
            # edited in place, or stored before the peers (state.db 9) or their fingerprints were kept
            stale = a.body_now != a.fingerprint or a.peers is None or None in a.peers.values()
            if stale and (sym := store.get_symbol(a.symbol)) is not None:
                fields |= _place(ws, sym)  # keep the fingerprint, text and peers current
        else:
            lang = a.symbol.partition(":")[0] + ":"
            same = [
                s
                for s in (by_body.get(a.fingerprint, []) if a.fingerprint else [])
                if s.startswith(lang) and (a.peers is None or not _there_all_along(a.peers, s, a.fingerprint))
            ]
            target = same[0] if len(same) == 1 else _closest(ws, a.symbol, a.text, a.peers)
            if target is not None and (sym := store.get_symbol(target)) is not None:
                fields = {**_place(ws, sym), "anchor_state": "moved"}
            elif a.state != "needs_review":
                fields = {"anchor_state": "needs_review"}
        if a.block is not None and (a.found or "anchor_symbol" in fields):  # its symbol is placed: now its block
            state = fields.get("anchor_state", a.state)
            fields |= _reblock(ws, fields.get("anchor_symbol", a.symbol), a.block, state)
        moved = (
            fields.get("anchor_symbol", a.symbol) != a.symbol
            or fields.get("anchor_state", a.state) != a.state
            or "anchor_block" in fields  # a new path, or the same block on new lines
        )
        if fields and store.set_anchor(table, a.id, fields, if_symbol=a.symbol) and moved:
            changed.append(a.id)
    return changed
