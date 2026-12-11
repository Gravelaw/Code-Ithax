"""Node and V8 stack traces, as `err.stack` prints them and as Node prints an uncaught error (TRACE-02,
ADR-50).

Facts only, in the shape of ``python.ParsedError``: the error's type and message, and its frames from
the outermost call to the one that threw (V8 prints them innermost first). Each ``[cause]`` that
Node prints through ``util.inspect`` is kept as its ``Type: message``; its frames are not followed yet.
Each frame keeps its column, so that a frame in compiled JavaScript can be mapped through its source map
(``errors/sourcemap.py``, applied where the files are read).
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from codeithax.errors.python import MAX_LINE, Frame, ParsedError

# "    at name (file:line:col)", "    at file:line:col", with "async " or "new " before the name
# ("async " also before a bare location: "    at async file:///p/main.mjs:3:1").
# The last frame ends " {" when Node prints the error's properties or its [cause] after it.
_AT = re.compile(r"^\s+at (?:(?P<name>[^()]*?) \((?P<loc>.*)\)|(?:async )?(?P<bare>.+?:\d+(?::\d+)?))(?:\s*\{)?\s*$")
_LOC = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?$")
# "TypeError: x", "AssertionError [ERR_ASSERTION]: x"; the REPL and browsers print "Uncaught TypeError: x".
_HEAD = re.compile(r"^(?:Uncaught )?(?P<type>[A-Za-z_$][\w$.]*)(?: \[[A-Z0-9_]+\])?(?::\s?(?P<msg>.*))?$")
_CARET = re.compile(r"^\s*\^+\s*$")  # under the source line Node prints before an uncaught error
_CAUSE = re.compile(r"^\s*\[cause\]: (?P<cause>\S.*)$")


def file_url(loc: str) -> str:
    """The path a ``file://`` URL names, else ``loc`` as it is."""
    if loc.startswith("file://"):
        path = unquote(loc.removeprefix("file://"))
        return path[1:] if re.match(r"^/[A-Za-z]:/", path) else path  # file:///C:/x -> C:/x
    return loc


def _name(raw: str) -> str:
    """The function a frame names: "Object.foo" -> "foo", "new Foo" -> "Foo", "async run" -> "run"."""
    name = raw.split(" [as ")[0]
    for prefix in ("async ", "new "):
        name = name.removeprefix(prefix)
    if name.startswith("<") or not name:
        return name
    return name.rsplit(".", 1)[-1]


def _frame(m: re.Match[str]) -> Frame | None:
    loc = m["loc"] if m["loc"] is not None else m["bare"]
    if loc in ("native", "<anonymous>") or loc.startswith("eval at "):
        return Frame(loc, 0, _name(m["name"] or "")) if loc == "<anonymous>" else None
    if (lm := _LOC.match(loc)) is None:
        return None
    return Frame(file_url(lm["file"]), int(lm["line"]), _name(m["name"] or ""), int(lm["col"] or 0))


def _head(lines: list[str], first: int) -> int | None:
    """The line that starts the error's message, before the first frame. First the block of
    non-empty lines just above the frames: its first ``...Error`` line, else its first ``Type: text``
    line. A message may hold blank lines (Node's assert does), so when that block has no head, the
    nearest ``...Error`` line above it, never past the caret under Node's source line."""
    stop = next((i + 1 for i in range(first - 1, -1, -1) if _CARET.match(lines[i])), 0)
    start = first
    while start > stop and lines[start - 1].strip():
        start -= 1
    heads = [(i, m) for i in range(start, first) if (m := _HEAD.match(lines[i]))]
    for i, m in heads:
        if m["type"].endswith(("Error", "Exception")):
            return i
    for i, m in heads:
        if m["msg"] is not None:
            return i
    for i in range(start - 1, stop - 1, -1):
        if (m := _HEAD.match(lines[i])) and m["type"].endswith(("Error", "Exception")):
            return i
    return heads[0][0] if heads else None


def parse(text: str) -> ParsedError | None:
    """The error a pasted Node or V8 stack shows, or None when it holds none."""
    lines = text.replace("\r\n", "\n").split("\n")
    first = next((i for i, s in enumerate(lines) if len(s) <= MAX_LINE and _AT.match(s)), None)
    if first is None:
        return None
    head = _head(lines, first)
    if head is None:
        return None
    m = _HEAD.match(lines[head])
    assert m is not None
    message = "\n".join([m["msg"] or "", *lines[head + 1 : first]]).strip()
    frames: list[Frame] = []
    for s in lines[first:]:
        if len(s) > MAX_LINE or not (am := _AT.match(s)):
            if s.strip().startswith("..."):  # "... 3 lines matching cause stack trace ..."
                continue
            break
        if (f := _frame(am)) is not None:
            frames.append(f)
    if not frames:
        return None
    causes = [c["cause"].strip() for s in lines[first:] if len(s) <= MAX_LINE and (c := _CAUSE.match(s))]
    return ParsedError(m["type"], message, frames[::-1], causes)
