"""Node and V8 stack traces, as `err.stack` prints them and as Node prints an uncaught error (TRACE-02,
ADR-50).

Facts only, in the shape of ``python.ParsedError``: the error's type and message, and its frames from
the outermost call to the one that threw (V8 prints them innermost first). ``[cause]`` chains, which
Node prints through ``util.inspect``, are not followed yet. Source maps are not applied: a frame in
compiled JavaScript names the compiled file.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from codeithax.errors.python import MAX_LINE, Frame, ParsedError

# "    at name (file:line:col)", "    at file:line:col", with "async " or "new " before the name.
_AT = re.compile(r"^\s+at (?:(?P<name>[^()]*?) \((?P<loc>.*)\)|(?P<bare>\S+))\s*$")  # loc to the last ")"
_LOC = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?$")
_HEAD = re.compile(r"^(?P<type>[A-Za-z_$][\w$.]*)(?: \[[A-Z0-9_]+\])?(?::\s?(?P<msg>.*))?$")


def _file(loc: str) -> str:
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
    return Frame(_file(lm["file"]), int(lm["line"]), _name(m["name"] or ""))


def parse(text: str) -> ParsedError | None:
    """The error a pasted Node or V8 stack shows, or None when it holds none."""
    lines = text.replace("\r\n", "\n").split("\n")
    first = next((i for i, s in enumerate(lines) if len(s) <= MAX_LINE and _AT.match(s)), None)
    if first is None:
        return None
    start = first  # the message block: the non-empty lines just before the first frame
    while start > 0 and lines[start - 1].strip():
        start -= 1
    head = next((i for i in range(start, first) if _HEAD.match(lines[i])), None)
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
    return ParsedError(m["type"], message, frames[::-1])
