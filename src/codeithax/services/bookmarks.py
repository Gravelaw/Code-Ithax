"""Bookmarks on symbols, with a category and a comment (ADPT-08, ADR-48).

A bookmark is anchored as a note is (ADR-45): by its symbol's ID, fingerprint and text, and the other
symbols of its file; after each index pass ``notes.reanchor(ws, "bookmarks")`` keeps it on its symbol
through edits, moves and renames, or marks it ``needs_review``. Bookmarks stay in state.db: they are one
person's, never shared through git.
"""

from __future__ import annotations

import uuid
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.services.notes import STATES, _place, under
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

MAX_CATEGORY = 100
MAX_COMMENT = 10_000
_INNER = frozenset({"anchor_fingerprint", "anchor_text", "anchor_peers"})  # not served


def _out(mark: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mark.items() if k not in _INNER}


def _category(category: str) -> str | None:
    """A category as stored: stripped, None when blank."""
    if len(category) > MAX_CATEGORY:
        raise CodeIthaxError("bad_request", f"a category has at most {MAX_CATEGORY} characters")
    return category.strip() or None


def _comment(comment: str) -> str | None:
    if len(comment) > MAX_COMMENT:
        raise CodeIthaxError("bad_request", f"a comment has at most {MAX_COMMENT} characters")
    return comment if comment.strip() else None


def add(ws: Workspace, symbol_id: str, category: str = "", comment: str = "") -> dict[str, Any]:
    """A new bookmark on a symbol the index holds."""
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    at, mark_id = now(), uuid.uuid4().hex
    ws.store.add_bookmark(
        {
            "id": mark_id,
            "category": _category(category),
            "comment": _comment(comment),
            "created_at": at,
            "updated_at": at,
            **_place(ws, sym),
            "anchor_state": "attached",
        }
    )
    return get(ws, mark_id)


def get(ws: Workspace, mark_id: str) -> dict[str, Any]:
    mark = ws.store.get_bookmark(mark_id)
    if mark is None:
        raise CodeIthaxError("not_found", f"no bookmark {mark_id}")
    return _out(mark)


def update(
    ws: Workspace,
    mark_id: str,
    category: str | None = None,
    comment: str | None = None,
    symbol_id: str | None = None,
) -> dict[str, Any]:
    """Change a bookmark's category or comment ("" clears either), or move it to another symbol (which
    also ends a review)."""
    fields: dict[str, Any] = {}
    if category is not None:
        fields["category"] = _category(category)
    if comment is not None:
        fields["comment"] = _comment(comment)
    if symbol_id is not None:
        sym = ws.store.get_symbol(symbol_id)
        if sym is None:
            raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
        fields |= {**_place(ws, sym), "anchor_state": "attached"}
    fields["updated_at"] = now()
    if not ws.store.update_bookmark(mark_id, fields):
        raise CodeIthaxError("not_found", f"no bookmark {mark_id}")
    return get(ws, mark_id)


def delete(ws: Workspace, mark_id: str) -> None:
    if not ws.store.delete_bookmark(mark_id):
        raise CodeIthaxError("not_found", f"no bookmark {mark_id}")


def listing(
    ws: Workspace, symbol_id: str = "", category: str = "", state: str = "", path_prefix: str = ""
) -> dict[str, Any]:
    """Bookmarks, newest first, narrowed by symbol, category, anchor state and folder, with every
    category in use (for a picker)."""
    if state and state not in STATES:
        raise CodeIthaxError("bad_request", f"state must be one of {', '.join(STATES)}")
    prefix = path_prefix.strip("/")
    every = ws.store.bookmarks()
    items = [
        _out(b) for b in ws.store.bookmarks(symbol_id, category.strip(), state) if under(b["anchor_symbol"], prefix)
    ]
    categories = sorted({b["category"] for b in every if b["category"] is not None})
    return {"items": items, "total": len(items), "categories": categories}
