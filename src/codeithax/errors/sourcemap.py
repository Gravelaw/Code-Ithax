"""Source maps (version 3) for frames in compiled JavaScript (TRACE-02, ADR-50 addendum 4).

Facts only: :func:`read` takes a map's JSON text and :meth:`SourceMap.find` gives the original
source, line and column of a generated line and column. Written from the Source Map Revision 3
format description: ``mappings`` holds one group per generated line (``;``), segments split by
``,``, each 1, 4 or 5 Base64 VLQ fields (generated column, source index, original line, original
column, name index); the generated column starts again at 0 on each line, every other field is
relative to the previous segment that has it. An index map (``sections``, each an ``offset`` and an
embedded ``map``) is read as one map: each section's lines start at its offset (its first line's columns
too), in order; a section with a ``url`` instead of a ``map``, or an index map inside one, is not read.
"""

from __future__ import annotations

import base64
import json
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any

_B64 = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}
MAX_MAP = 50_000_000  # characters of one map read
# The last sourceMappingURL comment of a file: "//# sourceMappingURL=x.js.map" ("//@" in old tools).
_URL = re.compile(r"(?://|/\*)[#@]\s*sourceMappingURL=(?P<url>[^\s*]+)")
_DATA = re.compile(r"^data:application/json(?:;charset=[\w-]+)?;base64,(?P<b64>.+)$", re.IGNORECASE)


class MapError(ValueError):
    pass


def _vlq(text: str) -> list[int]:
    """The numbers one segment holds."""
    out: list[int] = []
    value = shift = 0
    for ch in text:
        if (digit := _B64.get(ch)) is None:
            raise MapError(f"not a Base64 VLQ digit: {ch!r}")
        value += (digit & 31) << shift
        if digit & 32:
            shift += 5
            continue
        out.append(-(value >> 1) if value & 1 else value >> 1)
        value = shift = 0
    if shift:
        raise MapError("a segment ends inside a number")
    return out


@dataclass(slots=True)
class SourceMap:
    sources: list[str]
    # Per generated line (0-based): (generated column, source index, original line, original column),
    # in column order; segments with no source are left out.
    lines: list[list[tuple[int, int, int, int]]] = field(default_factory=list)
    columns: list[list[int]] = field(default_factory=list)  # each line's generated columns, for bisect
    # An index map: its sections as (offset line, offset column, map), 0-based, in order. A position is
    # looked up only in the section that holds it, relative to that section's offset.
    sections: list[tuple[int, int, SourceMap]] = field(default_factory=list)
    bases: list[int] = field(default_factory=list)  # where each section's sources start in ``sources``
    starts: list[tuple[int, int]] = field(default_factory=list)  # each section's offset, for bisect

    def find(self, line: int, column: int) -> tuple[str, int, int] | None:
        """The original (source, line, column), all 1-based, of a 1-based generated line and column;
        column 0 (unknown) takes the line's first segment."""
        if self.sections:
            at = (line - 1, max(column - 1, 0))
            i = bisect_right(self.starts, at) - 1
            if i < 0:
                return None
            sl, sc, part = self.sections[i]
            if column > 0 and line - 1 == sl:
                column -= sc
            hit = part._locate(line - sl, column)
            if hit is None:
                return None
            # through this map's own sources, which a caller may have placed (relative to the map's folder)
            return self.sources[self.bases[i] + hit[0]], hit[1], hit[2]
        hit = self._locate(line, column)
        return None if hit is None else (self.sources[hit[0]], hit[1], hit[2])

    def _locate(self, line: int, column: int) -> tuple[int, int, int] | None:
        """A plain map's (source index, original line, original column) for a generated position."""
        if not 1 <= line <= len(self.lines) or not (segs := self.lines[line - 1]):
            return None
        if column <= 0:
            seg = segs[0]
        else:
            i = bisect_right(self.columns[line - 1], column - 1) - 1
            if i < 0:
                return None
            seg = segs[i]
        _, src, oline, ocol = seg
        return src, oline + 1, ocol + 1


def read(text: str) -> SourceMap:
    """A source map from its JSON text; ``MapError`` when it is not one this module reads."""
    if len(text) > MAX_MAP:
        raise MapError("source map too large")
    try:
        data: Any = json.loads(text.removeprefix(")]}'"))  # the prefix some servers add against XSSI
    except ValueError as e:
        raise MapError(str(e)) from e
    if not isinstance(data, dict) or data.get("version") != 3:
        raise MapError("not a version 3 source map")
    if "sections" in data:
        return _index_map(data["sections"])
    return _plain(data)


def _index_map(sections: Any) -> SourceMap:
    """An index map: its sections kept apart, each with its offset, so memory follows the map's text and
    not its offsets, and a lookup never runs into a neighbouring section."""
    if not isinstance(sections, list):
        raise MapError("sections is not a list")
    out = SourceMap([])
    last = (-1, -1)
    for sec in sections:
        off = sec.get("offset") if isinstance(sec, dict) else None
        sub = sec.get("map") if isinstance(sec, dict) else None
        if not isinstance(off, dict) or not isinstance(sub, dict):
            raise MapError("a section needs an offset and an embedded map (a url is not read)")
        line, column = off.get("line"), off.get("column")
        if type(line) is not int or type(column) is not int or line < 0 or column < 0:
            raise MapError("a section offset needs a line and a column")
        if (line, column) <= last:
            raise MapError("sections out of order")
        last = (line, column)
        if sub.get("version") != 3 or "sections" in sub:
            raise MapError("a section's map is not a plain version 3 map")
        part = _plain(sub)
        out.bases.append(len(out.sources))
        out.sources += part.sources
        out.sections.append((line, column, part))
        out.starts.append((line, column))
    return out


def _plain(data: dict[str, Any]) -> SourceMap:
    sources = data.get("sources")
    if not isinstance(sources, list) or not isinstance(data.get("mappings"), str):
        raise MapError("a source map needs sources and mappings")
    root = data.get("sourceRoot") or ""
    if not isinstance(root, str):
        raise MapError("sourceRoot is not a string")
    if root and not root.endswith("/"):
        root += "/"
    out = SourceMap([f"{root}{s}" if isinstance(s, str) else "" for s in sources])
    src = oline = ocol = 0
    for group in data["mappings"].split(";"):
        col = 0
        segs: list[tuple[int, int, int, int]] = []
        for seg in group.split(","):
            if not seg:
                continue
            f = _vlq(seg)
            col += f[0]
            if len(f) >= 4:
                src, oline, ocol = src + f[1], oline + f[2], ocol + f[3]
                if 0 <= src < len(out.sources) and oline >= 0:
                    segs.append((col, src, oline, max(ocol, 0)))
        segs.sort()
        out.lines.append(segs)
        out.columns.append([seg[0] for seg in segs])
    return out


def url_of(js: str, whole: bool = False) -> str | None:
    """The map a compiled file names in its last ``sourceMappingURL`` comment, which is at the end: only
    the last 200,000 characters are searched, or with ``whole`` (an inline map longer than that) the file's
    last line, so a comment on an earlier line is never taken for it."""
    found = None
    for m in _URL.finditer(js.rstrip().rsplit("\n", 1)[-1] if whole else js[-200_000:]):
        found = m["url"]
    return found


def inline(url: str) -> str | None:
    """The JSON text of an inline ``data:`` map, or None when ``url`` is not one."""
    if (m := _DATA.match(url)) is None:
        return None
    try:
        return base64.b64decode(m["b64"], validate=False).decode("utf-8", "replace")
    except ValueError:
        return None
