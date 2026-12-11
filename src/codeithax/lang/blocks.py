"""Inner blocks of a symbol and their block paths, for notes on inner blocks (NOTE-01, NOTE-02; ADR-49).

A block is a compound statement inside a function, method or class: ``if``, ``for``, ``while``, ``do``,
``try``, ``with``, ``match`` or ``switch``. Its path segment is ``<kind>[<n>]``, ``n`` counting from 1 the
blocks of that kind directly in the same parent block, in source order. A nested function or class that
the index holds as a symbol of its own (``inner``) keeps its blocks; an anonymous one (a callback, a
lambda) is part of the outer symbol, so its blocks are the outer symbol's. Paths follow the symbol ID format's
block part (``.../if[2]/for[1]``). Facts only: the file is parsed here and nothing is stored.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache

import tree_sitter_cpp
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

_COMMON = {
    "if_statement": "if",
    "for_statement": "for",
    "while_statement": "while",
    "do_statement": "do",
    "try_statement": "try",
    "switch_statement": "switch",
}
_KINDS: dict[str, dict[str, str]] = {
    "py": _COMMON | {"with_statement": "with", "match_statement": "match"},
    "js": _COMMON | {"for_in_statement": "for"},
    "ts": _COMMON | {"for_in_statement": "for"},
    "cpp": _COMMON | {"for_range_loop": "for"},
}
_SYMBOLS: dict[str, frozenset[str]] = {  # nodes that are symbols of their own
    "py": frozenset({"function_definition", "class_definition", "lambda"}),
    "js": frozenset(
        {"function_declaration", "function_expression", "arrow_function", "method_definition", "class_declaration"}
        | {"class", "generator_function_declaration", "generator_function"}
    ),
    "cpp": frozenset({"function_definition", "lambda_expression", "class_specifier", "struct_specifier"}),
}
_SYMBOLS["ts"] = _SYMBOLS["js"] | {"abstract_class_declaration"}


@dataclass(frozen=True, slots=True)
class Block:
    path: str  # e.g. "if[2]/for[1]"
    start_line: int  # 1-based, inclusive
    end_line: int
    text: str


@cache
def _parser(lang: str, tsx: bool) -> Parser:
    if lang == "py":
        return Parser(Language(tree_sitter_python.language()))
    if lang == "cpp":
        return Parser(Language(tree_sitter_cpp.language()))
    if lang == "ts":
        ts = tree_sitter_typescript.language_tsx() if tsx else tree_sitter_typescript.language_typescript()
        return Parser(Language(ts))
    return Parser(Language(tree_sitter_javascript.language()))


def _symbol_node(root: Node, lang: str, start_line: int, end_line: int, start_col: int) -> Node | None:
    """The first symbol node that starts within the symbol's lines, at or after its start column (where its
    definition starts, decorators or `export` included), and ends on its last line: of two symbols on one
    line, the one asked for."""
    first = (start_line - 1, start_col)
    best: Node | None = None
    stack = [root]
    while stack:
        n = stack.pop()
        if n.start_point[0] > end_line - 1 or n.end_point[0] < start_line - 1:
            continue
        if n.type in _SYMBOLS[lang] and tuple(n.start_point) >= first and n.end_point[0] == end_line - 1:
            if best is None or n.start_byte < best.start_byte:
                best = n
            continue
        stack.extend(n.children)
    return best


def blocks(
    lang: str,
    path: str,
    src: bytes,
    start_line: int,
    end_line: int,
    start_col: int = 0,
    inner: Iterable[tuple[int, int, int]] = (),
) -> list[Block]:
    """The inner blocks of the symbol on ``start_line``..``end_line`` of ``src`` whose definition starts at
    byte column ``start_col``, in source order. ``inner`` holds the (start line, start column, end line)
    of the symbols the index holds inside it, whose blocks are their own. Empty for a language without
    blocks or when no symbol node has those lines."""
    if lang not in _KINDS:
        return []
    tree = _parser(lang, path.endswith(".tsx")).parse(src)
    top = _symbol_node(tree.root_node, lang, start_line, end_line, start_col)
    if top is None:
        return []
    kinds, symbols = _KINDS[lang], _SYMBOLS[lang]
    # each nested symbol the index holds is the first symbol node from its definition on (decorators too)
    # that ends on its last line, as for the symbol itself: a later anonymous function on that line is not it
    own = {(n.start_byte, n.end_byte) for s, c, e in inner if (n := _symbol_node(top, lang, s, e, c)) is not None}

    def indexed(n: Node) -> bool:
        return (n.start_byte, n.end_byte) in own

    found: list[Block] = []
    stack: list[tuple[Node, str]] = [(c, "") for c in reversed(top.children)]
    counts: dict[tuple[str, str], int] = {}
    while stack:
        n, parent = stack.pop()
        if n.type in symbols and indexed(n):
            continue
        here = parent
        if (kind := kinds.get(n.type)) is not None:
            counts[(parent, kind)] = counts.get((parent, kind), 0) + 1
            here = f"{parent}/{kind}[{counts[(parent, kind)]}]".lstrip("/")
            # "\n" line ends, so a clone with CRLF files (git on Windows) holds the same text
            text = (n.text or b"").decode("utf-8", "replace").replace("\r\n", "\n")
            found.append(Block(here, n.start_point[0] + 1, n.end_point[0] + 1, text))
        stack.extend((c, here) for c in reversed(n.children))
    return found
