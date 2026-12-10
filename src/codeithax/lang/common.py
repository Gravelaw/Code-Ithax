"""Helpers every tree-sitter adapter uses: node text, body fingerprints and syntax errors."""

from __future__ import annotations

import hashlib

from tree_sitter import Node


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text is not None else ""


def _body_hash(node: Node) -> bytes:
    """Fingerprint that ignores whitespace and comments, for notes and history."""
    parts: list[bytes] = []

    def walk(n: Node) -> None:
        if n.type == "comment":
            return
        if n.child_count == 0:
            parts.append(n.text or b"")
        for ch in n.children:
            walk(ch)

    walk(node)
    return hashlib.sha1(b" ".join(parts), usedforsecurity=False).digest()


def _count_errors(node: Node) -> int:
    total = 1 if (node.type == "ERROR" or node.is_missing) else 0
    if node.has_error:
        for ch in node.children:
            total += _count_errors(ch)
    return total


def _first_error(node: Node) -> str | None:
    """Describe the first syntax error in source order, with a 1-based line and column.

    An ERROR node can wrap a large region, so the innermost error inside it is reported when there
    is one. Tree-sitter's positions are where it recovered, so the message says "near".
    """
    if node.is_missing:
        line, col = node.start_point
        return f"missing {node.type!r} near line {line + 1}, column {col + 1}"
    if not node.has_error:
        return None
    for ch in node.children:
        found = _first_error(ch)
        if found:
            return found
    if node.type == "ERROR":
        line, col = node.start_point
        return f"syntax error near line {line + 1}, column {col + 1}"
    return None
