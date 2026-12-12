"""Reading a SCIP index (``index.scip``, ADR-70): the documents' occurrences, decoded from the protobuf
wire format by hand, for the few fields the upgrade needs.

Field numbers are those of the SCIP schema (``Index``, ``Document``, ``Occurrence``, the range
messages). Unknown fields are skipped, so a newer index with more fields still reads.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

DEFINITION = 0x1  # SymbolRole bit
UTF16 = 2  # Document.position_encoding: UTF-16 code units (the default when unset, 0, as in LSP)
UTF8 = 1  # UTF-8 bytes
UTF32 = 3  # code points


class ScipError(ValueError):
    """The file is not a SCIP index this reader can read."""


@dataclass(frozen=True, slots=True)
class Occurrence:
    """One symbol at one place: lines and characters 0-based, the end exclusive, characters in the
    document's position encoding."""

    line: int
    start: int
    end_line: int
    end: int
    symbol: str
    roles: int

    @property
    def definition(self) -> bool:
        return bool(self.roles & DEFINITION)


@dataclass(slots=True)
class Document:
    path: str  # relative to the index's project root, with forward slashes
    encoding: int = 0
    occurrences: list[Occurrence] = field(default_factory=list)


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        if i >= len(buf) or shift > 63:
            raise ScipError("truncated varint")
        b = buf[i]
        i += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            return value, i
        shift += 7


def _fields(buf: bytes) -> Iterator[tuple[int, int, int | bytes]]:
    """(field number, wire type, value) of one message: varints as ints, length-delimited as bytes."""
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(buf, i)
            yield number, wire, value
        elif wire == 2:
            size, i = _varint(buf, i)
            if i + size > len(buf):
                raise ScipError("truncated field")
            yield number, wire, buf[i : i + size]
            i += size
        elif wire == 1:
            i += 8
        elif wire == 5:
            i += 4
        else:
            raise ScipError(f"unsupported wire type {wire}")
        if i > len(buf):
            raise ScipError("truncated field")


def _int32(v: int) -> int:
    v &= 0xFFFFFFFFFFFFFFFF
    return v - (1 << 64) if v >= 1 << 63 else v


def _ints(raw: int | bytes) -> list[int]:
    """A repeated int32: packed (bytes) or one varint."""
    if isinstance(raw, int):
        return [_int32(raw)]
    out, i = [], 0
    while i < len(raw):
        v, i = _varint(raw, i)
        out.append(_int32(v))
    return out


def _range(raw: bytes, names: tuple[str, ...]) -> dict[str, int]:
    got = dict.fromkeys(names, 0)
    for number, wire, value in _fields(raw):
        if wire == 0 and 1 <= number <= len(names):
            got[names[number - 1]] = _int32(int(value))
    return got


def _occurrence(raw: bytes) -> Occurrence | None:
    legacy: list[int] = []
    typed: tuple[int, int, int, int] | None = None
    symbol, roles = "", 0
    for number, wire, value in _fields(raw):
        if number == 1:
            legacy.extend(_ints(value))
        elif number == 2 and wire == 2:
            symbol = bytes(value).decode("utf-8", "replace")
        elif number == 3 and wire == 0:
            roles = _int32(int(value))
        elif number == 8 and wire == 2:  # SingleLineRange
            r = _range(bytes(value), ("line", "start", "end"))
            typed = (r["line"], r["start"], r["line"], r["end"])
        elif number == 9 and wire == 2:  # MultiLineRange
            r = _range(bytes(value), ("line", "start", "end_line", "end"))
            typed = (r["line"], r["start"], r["end_line"], r["end"])
    if typed is None:  # the typed range wins over the deprecated repeated one
        if len(legacy) == 3:
            typed = (legacy[0], legacy[1], legacy[0], legacy[2])
        elif len(legacy) == 4:
            typed = (legacy[0], legacy[1], legacy[2], legacy[3])
    if typed is None or not symbol:
        return None
    return Occurrence(typed[0], typed[1], typed[2], typed[3], symbol, roles)


def _document(raw: bytes) -> Document:
    doc = Document("")
    for number, wire, value in _fields(raw):
        if number == 1 and wire == 2:
            doc.path = bytes(value).decode("utf-8", "replace").replace("\\", "/")
        elif number == 2 and wire == 2:
            if (occ := _occurrence(bytes(value))) is not None:
                doc.occurrences.append(occ)
        elif number == 6 and wire == 0:
            doc.encoding = int(value)
    return doc


def read_index(data: bytes) -> list[Document]:
    """The documents of an index, in its order (a document split over several entries is joined)."""
    docs: dict[str, Document] = {}
    for number, wire, value in _fields(data):
        if number == 2 and wire == 2:
            doc = _document(bytes(value))
            if not doc.path:
                continue
            if doc.path in docs:
                docs[doc.path].occurrences.extend(doc.occurrences)
            else:
                docs[doc.path] = doc
    return list(docs.values())


def column(line: bytes, character: int, encoding: int) -> int:
    """The byte column of a character position on one line of UTF-8 text."""
    if encoding == UTF8:
        return min(character, len(line))
    text = line.decode("utf-8", "replace")
    units = 0
    for i, ch in enumerate(text):
        if units >= character:
            return len(text[:i].encode("utf-8"))
        units += 2 if encoding != UTF32 and ord(ch) > 0xFFFF else 1
    return len(line)


@dataclass(frozen=True, slots=True)
class Site:
    """A call or read to place: ``line`` 1-based, ``col`` the byte column where it starts (its object,
    for a method call), ``name`` its last part."""

    ref_id: int
    line: int
    col: int
    name: str
    read: bool = False


@dataclass(frozen=True, slots=True)
class Answer:
    ref_id: int
    path: str
    line: int  # 1-based line of the definition
    name: str


_LOOK_AHEAD = 3  # lines after a site's start where its name may stand (``obj\n  .method()``)


def _text(lines: list[bytes], occ: Occurrence, encoding: int) -> str:
    if occ.line != occ.end_line or not 0 <= occ.line < len(lines):
        return ""
    line = lines[occ.line]
    return line[column(line, occ.start, encoding) : column(line, occ.end, encoding)].decode("utf-8", "replace")


def _package(symbol: str) -> tuple[str, str, str] | None:
    """The manager, name and version of a global symbol (``<scheme> <manager> <name> <version> <descriptors>``)."""
    if symbol.startswith("local "):
        return None
    parts = symbol.split(" ", 4)
    return (parts[1], parts[2], parts[3]) if len(parts) == 5 else None


def _continues(above: bytes, line: bytes) -> bool:
    """Whether a line continues the expression above it: it starts with ``.`` or ``?.``, maybe after
    closing brackets (``obj\n    .method()``, ``q(\n  x,\n).filter()``), or the line above ends in ``.``
    or a backslash."""
    return line.lstrip().lstrip(b")]}").lstrip().startswith((b".", b"?.")) or above.rstrip().endswith((b".", b"\\"))


def _callable(symbol: str, read: bool) -> bool:
    """A call names a function, method or type (``().``, ``#``); a read also a term (``.``). Locals and
    parameters are never targets of the index's edges."""
    if symbol.startswith("local "):
        return False
    if symbol.endswith(("().", "#")):
        return True
    return read and symbol.endswith(".") and not symbol.endswith(").")


class Definitions:
    """Where each symbol of an index is defined, read lazily from the files it names."""

    def __init__(self, docs: list[Document], read_file: Callable[[str], bytes | None]) -> None:
        self._at: dict[str, tuple[Document, Occurrence]] = {}
        for doc in docs:
            for occ in doc.occurrences:
                if occ.definition and not occ.symbol.startswith("local ") and occ.symbol not in self._at:
                    self._at[occ.symbol] = (doc, occ)
        self._read = read_file
        self._lines: dict[str, list[bytes] | None] = {}
        # The packages the index's own documents define symbols in: the project (scip-python's
        # `codeithax-workspace 0`, scip-typescript's package.json name and version).
        self._own = {pkg for sym in self._at if (pkg := _package(sym)) is not None}

    def lines(self, path: str) -> list[bytes] | None:
        if path not in self._lines:
            data = self._read(path)
            self._lines[path] = None if data is None else data.split(b"\n")
        return self._lines[path]

    def defines(self, symbol: str) -> bool:
        return symbol in self._at

    def own(self, symbol: str) -> bool:
        """Whether a symbol belongs to the project's own package, defined in the index or not (a file
        the indexer left out): such a site was not looked at."""
        return _package(symbol) in self._own

    def of(self, symbol: str) -> tuple[str, int, str] | None:
        got = self._at.get(symbol)
        if got is None:
            return None
        doc, occ = got
        lines = self.lines(doc.path)
        name = _text(lines, occ, doc.encoding) if lines is not None else ""
        return (doc.path, occ.line + 1, name) if name else None


def resolve(doc: Document, data: bytes, sites: list[Site], defs: Definitions) -> tuple[list[Answer], set[int]]:
    """Answers for the sites of one file whose targets the index defines in the project, and the ref ids
    it looked at: answered, or placed on a local or a symbol from outside the project. A site is placed on
    the first occurrence of its name at or after where it starts (on its line or the next few), not a
    definition; two sites placed on one occurrence are left out."""
    lines = data.split(b"\n")
    by_line: dict[int, list[tuple[int, Occurrence]]] = {}
    for occ in doc.occurrences:
        if not occ.definition and occ.line == occ.end_line and 0 <= occ.line < len(lines):
            by_line.setdefault(occ.line, []).append((column(lines[occ.line], occ.start, doc.encoding), occ))
    placed: dict[int, Occurrence] = {}
    for site in sites:
        row = site.line - 1
        for r in range(row, row + _LOOK_AHEAD + 1):
            if r > row and not (0 < r < len(lines) and _continues(lines[r - 1], lines[r])):
                continue  # a later line holds the site's name only when it continues the expression
            hits = sorted(
                (col, o) for col, o in by_line.get(r, ()) if (r > row or col >= site.col)
                and _text(lines, o, doc.encoding) == site.name
            )  # fmt: skip
            if hits:
                placed[site.ref_id] = hits[0][1]
                break
    seen: dict[Occurrence, int] = {}
    for occ in placed.values():
        seen[occ] = seen.get(occ, 0) + 1
    placed = {r: o for r, o in placed.items() if seen[o] == 1}
    answers: list[Answer] = []
    checked: set[int] = set()
    for site in sites:
        if (hit := placed.get(site.ref_id)) is None:
            continue
        target = defs.of(hit.symbol) if _callable(hit.symbol, site.read) else None
        if target is not None:
            answers.append(Answer(site.ref_id, *target))
            checked.add(site.ref_id)
        elif hit.symbol.startswith("local ") or not (defs.defines(hit.symbol) or defs.own(hit.symbol)):
            # A local, or a symbol defined outside the project (a package, the standard library): the
            # indexer did look, and the call goes nowhere in the project. A symbol of the project's own
            # package that the index does not define (a file it left out) was not looked at. A project
            # symbol it defines but whose file cannot be read is not an answer either way.
            checked.add(site.ref_id)
    return answers, checked
