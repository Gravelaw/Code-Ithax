"""Stable symbol IDs.

Format (System Architecture, "Symbol ID format")::

    <lang>:<relative path>:<qualified name>[#<overload tag>][/<block>...]

Examples::

    py:src/shop/orders.py:OrderService.submit
    ts:web/src/cart.ts:Cart.addItem
    cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3
    py:src/shop/orders.py:OrderService.submit/if[2]/for[1]
    py:notebooks/eda.ipynb:cell[3f2a9b1c].load_data

Reserved characters are percent-encoded so that every ID parses back to the
same parts: in the path ``%``, ``:`` and ``#``; in the qualified name ``%``,
``#`` and ``/`` (C++ ``::`` and ``operator/`` stay readable apart from the
slash). Paths always use forward slashes and are relative to the workspace.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

LANGS: frozenset[str] = frozenset({"py", "js", "ts", "cpp"})
_BLOCK_RE = re.compile(r"^[a-z_]+\[\d+\]$")
_PATH_ESC = {"%": "%25", ":": "%3A", "#": "%23"}
_QUAL_ESC = {"%": "%25", "#": "%23", "/": "%2F"}


class SymbolIdError(ValueError):
    """Raised when a string is not a valid symbol ID or its parts are invalid."""


def _encode(text: str, table: dict[str, str]) -> str:
    return "".join(table.get(ch, ch) for ch in text)


def _decode(text: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "%":
            hexpart = text[i + 1 : i + 3]
            if len(hexpart) != 2:
                raise SymbolIdError(f"bad escape in {text!r}")
            try:
                out.append(chr(int(hexpart, 16)))
            except ValueError as exc:
                raise SymbolIdError(f"bad escape in {text!r}") from exc
            i += 3
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def normalize_path(path: str) -> str:
    """Return a workspace-relative path with forward slashes and no leading ``./``."""
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or re.match(r"^[A-Za-z]:/", p):
        raise SymbolIdError(f"path must be relative to the workspace: {path!r}")
    if any(part == ".." for part in p.split("/")):
        raise SymbolIdError(f"path must not leave the workspace: {path!r}")
    return p


def overload_tag(param_types: list[str]) -> str:
    """Short, stable tag for one overload: 4 hex characters of a hash of the parameter types.

    Whitespace inside each type is collapsed so formatting changes do not change the tag.
    """
    norm = ",".join(" ".join(t.split()) for t in param_types)
    return hashlib.sha1(norm.encode("utf-8"), usedforsecurity=False).hexdigest()[:4]


@dataclass(frozen=True, slots=True)
class SymbolId:
    lang: str
    path: str
    qualname: str
    overload: str | None = None
    blocks: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.lang not in LANGS:
            raise SymbolIdError(f"unknown language {self.lang!r}")
        object.__setattr__(self, "path", normalize_path(self.path))
        if not self.qualname:
            raise SymbolIdError("qualified name must not be empty")
        if self.overload is not None and not re.fullmatch(r"[0-9a-f]{4,16}", self.overload):
            raise SymbolIdError(f"overload tag must be 4-16 hex characters: {self.overload!r}")
        for b in self.blocks:
            if not _BLOCK_RE.match(b):
                raise SymbolIdError(f"bad block path segment {b!r}")

    def __str__(self) -> str:
        s = f"{self.lang}:{_encode(self.path, _PATH_ESC)}:{_encode(self.qualname, _QUAL_ESC)}"
        if self.overload:
            s += f"#{self.overload}"
        for b in self.blocks:
            s += f"/{b}"
        return s

    @property
    def parent_block(self) -> SymbolId | None:
        """The enclosing block or symbol, or None for a symbol without blocks."""
        if not self.blocks:
            return None
        return SymbolId(self.lang, self.path, self.qualname, self.overload, self.blocks[:-1])

    def with_block(self, block: str) -> SymbolId:
        return SymbolId(self.lang, self.path, self.qualname, self.overload, (*self.blocks, block))

    @classmethod
    def parse(cls, text: str) -> SymbolId:
        lang, sep, rest = text.partition(":")
        if not sep:
            raise SymbolIdError(f"not a symbol ID: {text!r}")
        raw_path, sep, rest = rest.partition(":")
        if not sep:
            raise SymbolIdError(f"not a symbol ID: {text!r}")
        qual_part, *blocks = rest.split("/")
        raw_qual, hash_sep, tag = qual_part.partition("#")
        return cls(
            lang=lang,
            path=_decode(raw_path),
            qualname=_decode(raw_qual),
            overload=tag if hash_sep else None,
            blocks=tuple(blocks),
        )


def make_id(lang: str, path: str, qualname: str, overload: str | None = None) -> str:
    """Convenience: build and format a symbol ID in one call."""
    return str(SymbolId(lang, path, qualname, overload))


def notebook_cell_qualname(cell_id: str, name: str | None = None) -> str:
    """Qualified name for a notebook cell, or for a symbol defined inside it."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cell_id):
        raise SymbolIdError(f"bad notebook cell id {cell_id!r}")
    base = f"cell[{cell_id}]"
    return f"{base}.{name}" if name else base
