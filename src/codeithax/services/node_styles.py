"""Custom labels, colours and tooltips of graph nodes, by symbol ID (ADPT-07, ADR-48).

A style is kept per workspace in state.db under the symbol's ID and follows nothing else: a symbol keeps
its style while its ID stays (ADR-16 IDs survive edits in place), and a style whose symbol is gone waits
for the ID to come back. A colour is ``#rrggbb``; the views draw it as the node's accent.
"""

from __future__ import annotations

import re
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.services.workspaces import Workspace

MAX_LABEL = 80
MAX_TOOLTIP = 2_000
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def _text(value: str | None, most: int, what: str) -> str | None:
    if value is None:
        return None
    if len(value) > most:
        raise CodeIthaxError("bad_request", f"a {what} has at most {most} characters")
    return value.strip() or None


def _color(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    if _COLOR.fullmatch(value.strip()) is None:
        raise CodeIthaxError("bad_request", "a colour is #rrggbb")
    return value.strip().lower()


def listing(ws: Workspace) -> dict[str, Any]:
    items = ws.store.node_styles()
    return {"items": items, "total": len(items)}


def put(ws: Workspace, symbol_id: str, label: str | None, color: str | None, tooltip: str | None) -> dict[str, Any]:
    """Set a symbol's label, colour and tooltip (each blank or None: none). A style with none of them is
    removed. Returns the style as stored now (all None when removed)."""
    style = (_text(label, MAX_LABEL, "label"), _color(color), _text(tooltip, MAX_TOOLTIP, "tooltip"))
    if style == (None, None, None):
        ws.store.delete_node_style(symbol_id)
        return {"symbol_id": symbol_id, "label": None, "color": None, "tooltip": None}
    if ws.store.get_symbol(symbol_id) is None and ws.store.get_node_style(symbol_id) is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")  # a style that waits may be changed
    ws.store.put_node_style(symbol_id, *style)
    return {"symbol_id": symbol_id, "label": style[0], "color": style[1], "tooltip": style[2]}


def delete(ws: Workspace, symbol_id: str) -> None:
    if not ws.store.delete_node_style(symbol_id):
        raise CodeIthaxError("not_found", f"no style for {symbol_id}")
