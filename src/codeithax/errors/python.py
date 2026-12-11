"""Python tracebacks, as Python prints them and as pytest's long report shows them (TRACE-02, ADR-50).

Facts only: the raised exception (the last of a chain), its message, and its frames from the outermost
call to the raising one. A chain's earlier exceptions ("During handling ...", "The above exception was
the direct cause ...") are kept as their type and message, without frames.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_FRAME = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<name>.+?))?\s*$')
_PYTEST_FRAME = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*?\.py):(?P<line>\d+):(?: in (?P<name>\S+)| (?P<exc>[A-Za-z_][\w.]*))?\s*$"
)
_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(?P<name>\w+)\s*\(")
_EXC = re.compile(r"^(?P<type>[A-Za-z_][\w.]*)(?::\s?(?P<msg>.*))?$")  # the unindented line after the frames
_CHAIN = (
    "During handling of the above exception, another exception occurred:",
    "The above exception was the direct cause of the following exception:",
)
_TRACEBACK = "Traceback (most recent call last):"


@dataclass(frozen=True, slots=True)
class Frame:
    file: str
    line: int
    name: str  # the function, "<module>", or "" when the trace does not say


@dataclass(slots=True)
class ParsedError:
    type: str
    message: str
    frames: list[Frame] = field(default_factory=list)  # outermost first; the last raised the error
    causes: list[str] = field(default_factory=list)  # earlier exceptions of a chain, "Type: message"


def _plain(lines: list[str]) -> ParsedError | None:
    """The last traceback of a chain as Python prints it."""
    starts = [i for i, s in enumerate(lines) if s.strip() == _TRACEBACK]
    if not starts:
        return None
    blocks = [lines[a : (starts[k + 1] if k + 1 < len(starts) else len(lines))] for k, a in enumerate(starts)]
    parsed = [_one(b) for b in blocks]
    last = parsed[-1]
    if last is None:
        return None
    last.causes = [f"{p.type}: {p.message}".rstrip(": ") for p in parsed[:-1] if p is not None]
    return last


def _one(block: list[str]) -> ParsedError | None:
    frames: list[Frame] = []
    exc: ParsedError | None = None
    for s in block[1:]:
        if exc is not None:  # the message's later lines, up to a chain marker or the end
            if s.strip() in _CHAIN or not s.strip():
                break
            exc.message += "\n" + s.rstrip()
            continue
        if m := _FRAME.match(s):
            frames.append(Frame(m["file"], int(m["line"]), (m["name"] or "").strip()))
        elif not s.startswith((" ", "\t")) and s.strip() and (m := _EXC.match(s.rstrip())):
            exc = ParsedError(m["type"], (m["msg"] or "").strip(), frames)
    return exc


def _pytest(lines: list[str]) -> ParsedError | None:
    """A pytest failure report. ``--tb=short`` names each frame (``path.py:12: in name``); ``--tb=long``
    (the default) shows each frame's source, ending ``path.py:12:``, and the last ``path.py:30: ExcType``,
    so the function is the ``def`` its source shows. ``E   ...`` lines carry the message."""
    frames: list[Frame] = []
    exc_type = ""
    message: list[str] = []
    in_def = ""  # the function whose source the current long-format entry shows
    for s in lines:
        if m := _PYTEST_FRAME.match(s.rstrip()):
            frames.append(Frame(m["file"], int(m["line"]), m["name"] or in_def))
            in_def = ""
            if m["exc"]:
                exc_type = m["exc"]
                break
            message = []
        elif s.startswith("E ") or s == "E":
            message.append(s[1:].strip())
        elif d := _DEF.match(s.removeprefix(">")):
            in_def = in_def or d["name"]
    if not frames or not message:
        return None
    text = "\n".join(message).strip()
    head, _, rest = text.partition(":")
    head = head.strip()
    if not exc_type and _EXC.match(head) and " " not in head and (head[:1].isupper() or "." in head):
        exc_type = head
    if exc_type and (head == exc_type or head.endswith("." + exc_type)):
        text = rest.strip()
    return ParsedError(exc_type or ("AssertionError" if text.startswith("assert") else "Error"), text, frames)


def parse(text: str) -> ParsedError | None:
    """The error a pasted Python traceback or pytest report shows, or None when it holds neither."""
    lines = text.replace("\r\n", "\n").split("\n")
    return _plain(lines) or _pytest(lines)
