"""C and C++ crash reports: sanitizer reports (AddressSanitizer, LeakSanitizer, ThreadSanitizer,
MemorySanitizer, UndefinedBehaviorSanitizer) and gdb or lldb backtraces (TRACE-02, ADR-50).

Facts only, in the shape of ``python.ParsedError``: the error's type and message, and the frames of the
stack that shows where it happened, from the outermost call to the innermost (sanitizers and debuggers
print them innermost first). A sanitizer's other stacks ("allocated by thread T0 here:", "previously
freed by ...") are left out. A frame with no source line (code built without debug information, a
system library) keeps its function name, and its file is the module in angle brackets, such as
``<libc.so.6>``. Names are read as printed: sanitizers and debuggers print them demangled; a mangled
name (``_Z...``) is read for its function name (``errors.demangle``), or kept as it is when that fails.
"""

from __future__ import annotations

import re

from codeithax.errors.demangle import function_name
from codeithax.errors.python import MAX_LINE, Frame, ParsedError

# "==12==ERROR: AddressSanitizer: heap-buffer-overflow on address ...", "WARNING: ThreadSanitizer: data race"
_SANITIZER = re.compile(r"^(?:==\d+==)?(?:ERROR|WARNING): (?P<tool>\w+Sanitizer): (?P<rest>.+)$")
# "a.cpp:3:53: runtime error: signed integer overflow: ..." (UndefinedBehaviorSanitizer)
_UBSAN = re.compile(r"^(?P<file>\S.*?):(?P<line>\d+)(?::\d+)?: runtime error: (?P<msg>.+)$")
# "    #0 0x55c3 in shop::f(int) /p/a.cpp:7:3", "    #5 0x55c3 in _start (/p/asan+0x1364) (BuildId: ...)",
# "    #1 f /p/a.cpp:5:3 (app+0x1234)" (ThreadSanitizer)
_SAN_FRAME = re.compile(r"^\s*#\d+\s+(?:0x[0-9a-fA-F]+(?: in |\s+))?(?P<rest>.+)$")
# "#5  0x00005555 in shop::Box<int>::get (this=0x7ff) at b.cpp:4", "#0  f (a=1) at x.c:3", "... from /lib/x.so"
_GDB_FRAME = re.compile(r"^#\d+\s+(?P<addr>0x[0-9a-fA-F]+ in )?(?P<rest>.+)$")
# "  * frame #5: 0x00005555 b`shop::Box<int>::get(this=0x7ff) const at b.cpp:4:78"
_LLDB_FRAME = re.compile(r"^\s*(?:\*\s*)?frame #\d+: 0x[0-9a-fA-F]+ (?:(?P<module>[^`\s]+)`)?(?P<rest>.+)$")
# gdb: "Program received signal ..." for one thread; "Thread 2 "worker" received signal ..." for several
_SIGNAL = re.compile(
    r'^(?:Program|Thread \d+(?: "[^"\n]{0,200}")?) (?:received|terminated with) signal (?P<sig>\w+), (?P<msg>.+?)\.?$'
)
_STOP = re.compile(r"stop reason = (?:signal )?(?P<sig>[\w.]+)(?: \((?P<msg>.*)\))?")  # lldb
_THROW = re.compile(r"^terminate called after throwing an instance of '(?P<type>.+)'$")
_WHAT = re.compile(r"^\s*what\(\):\s*(?P<msg>.*)$")
_LOC = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?$")
_MODULE = re.compile(r"\((?P<module>[^()]+)\+0x[0-9a-fA-F]+\)")  # fullmatched on a frame's last "(...)"
_BUILD_ID = re.compile(r"\(BuildId: [0-9a-fA-F]+\)")
_QUALIFIERS = ("const", "volatile", "&", "&&", "noexcept")
# Every pattern here is anchored, or matched against one bracket group: frame lines can be long, and a
# leading \s+ searched along a line would be quadratic in its whitespace runs.


def _close(text: str, end: int) -> int:
    """Where the bracket group that ends at ``text[end]`` opens, or -1."""
    pairs = {")": "(", ">": "<", "]": "["}
    depth = []
    for i in range(end, -1, -1):
        c = text[i]
        if c in pairs:
            depth.append(pairs[c])
        elif depth and c == depth[-1]:
            depth.pop()
            if not depth:
                return i
    return -1


def _module(text: str) -> tuple[str, str] | None:
    """A sanitizer frame's text without its trailing ``(module+0xoffset)`` and ``(BuildId: ...)``
    groups, and the module, or None when it ends with no module group."""
    text = text.rstrip()
    for build in (True, False):
        start = text.rfind("(")
        if start <= 0 or not text[start - 1].isspace():
            return None
        if build and _BUILD_ID.fullmatch(text, start):
            text = text[:start].rstrip()
            continue
        if (m := _MODULE.fullmatch(text, start)) is None:
            return None
        return text[:start].rstrip(), m["module"]
    return None


def _strip_qualifiers(name: str) -> str:
    """``f(int) const &`` -> ``f(int)``: a word at a time from the end, never searching along the line."""
    while True:
        head, sep, word = name.rpartition(" ")
        if not sep or word not in _QUALIFIERS:
            return name
        name = head.rstrip()


def _name(raw: str) -> str:
    """The function a frame names, without its scope, template arguments and parameters:
    ``shop::Cart::total(std::vector<int> const&, int)`` -> ``total``; ``operator new[](unsigned long)``
    -> ``operator new[]``."""
    name = raw.strip().removeprefix("[inlined] ")
    head, sep, offset = name.rpartition(" + ")  # lldb: "_start + 37"
    if sep and offset.isdigit():
        name = head.rstrip()
    if name.startswith("_Z") and (plain := function_name(name)) is not None:
        return plain  # a mangled name, when no symbolizer ran (ADR-50 addendum 5)
    name = _strip_qualifiers(name)
    for _ in range(3):  # parameters, then template arguments: "f<int>(int)"; a name has no more groups
        if not name.endswith((")", ">")) or re.search(r"operator\s*(?:\(\)|<|>|<<|>>|<=|>=|->)$", name[-40:]):
            break
        start = _close(name, len(name) - 1)
        if start <= 0:
            break
        name = name[:start].rstrip()
    depth = 0
    cut = 0
    for i, c in enumerate(name):  # the last "::" outside template arguments
        if c in "<(":
            depth += 1
        elif c in ">)" and depth:
            depth -= 1
        elif c == ":" and depth == 0 and name[i : i + 2] == "::":
            cut = i + 2
    return name[cut:]


def _split(rest: str, at: str) -> tuple[str, str | None]:
    """A frame's text without its location, and the location (``file:line``) when it has one. ``at`` is
    what comes before the location: " at " for debuggers, " " for sanitizers, which may print the module
    after it: "f /p/a.cpp:5:3 (app+0x1234)"."""
    rest = rest.rstrip()
    if at == " " and (found := _module(rest)) is not None:
        rest = found[0]
    head, sep, loc = rest.rpartition(at)
    if sep and _LOC.match(loc):
        return head, loc
    return rest, None


def _frame(rest: str, at: str, module: str | None = None) -> Frame:
    text, loc = _split(rest, at)
    if loc is None:
        if at == " " and (found := _module(rest)) is not None:  # "_start (/p/asan+0x1364)"
            text, module = found
        elif at == " at " and " from " in text:  # gdb: "f () from /lib/x86_64-linux-gnu/libc.so.6"
            text, _, module = text.rpartition(" from ")
    if " [inlined] " in text:  # lldb: "__GI___pthread_kill [inlined] __pthread_kill_implementation(...)"
        text = text.rsplit(" [inlined] ", 1)[1]
    if at == " at " and text.endswith(")") and (start := _close(text, len(text) - 1)) > 0 and text[start - 1] == " ":
        text = text[:start].rstrip()  # gdb prints the arguments after a space: "f (a=1)"
    if loc is None:
        return Frame(f"<{(module or 'unknown').strip().rsplit('/', 1)[-1]}>", 0, _name(text))
    lm = _LOC.match(loc)
    assert lm is not None
    return Frame(lm["file"], int(lm["line"]), _name(text))


def _source(file: str) -> bool:
    """A file as debuggers print it: a path, or a name with an extension ("2024" is neither)."""
    return "/" in file or "\\" in file or "." in file.lstrip(".")


def _gdb_frame(m: re.Match[str]) -> bool:
    """A gdb frame line has an address, a source location or a library: "#12 Fix the bug" and
    "#1 Release at 2024:12" are not one."""
    rest = m["rest"].rstrip()
    if m["addr"] or " from " in rest:
        return True
    head, sep, loc = rest.rpartition(" at ")
    return bool(sep and head and (lm := _LOC.match(loc)) and _source(lm["file"]))


def _runs(lines: list[str], start: int, pattern: re.Pattern[str], at: str) -> list[list[Frame]]:
    """Each run of consecutive frame lines at or after ``start``, its frames outermost first."""
    runs: list[list[Frame]] = []
    run: list[Frame] = []
    for s in [*lines[start:], ""]:
        m = pattern.match(s) if len(s) <= MAX_LINE else None
        if m is not None and pattern is _GDB_FRAME and not _gdb_frame(m):
            m = None
        if m is not None:
            run.append(_frame(m["rest"], at, m.groupdict().get("module")))
        elif run:
            runs.append(run[::-1])
            run = []
    return runs


def _sanitizer(lines: list[str]) -> ParsedError | None:
    for i, s in enumerate(lines):
        if len(s) > MAX_LINE:
            continue
        if m := _SANITIZER.match(s):
            rest = m["rest"].strip()
            kind = re.split(r" on | at | \(|: ", rest, maxsplit=1)[0]
            frames = next(iter(_runs(lines, i + 1, _SAN_FRAME, " ")), [])  # the stack under the header
            first = next((k for k in range(i + 1, len(lines)) if _SAN_FRAME.match(lines[k])), len(lines))
            more = [x.strip() for x in lines[i + 1 : first] if x.strip()]
            return ParsedError(f"{m['tool']}: {kind}", "\n".join([rest, *more]), frames)
        if m := _UBSAN.match(s):
            msg = m["msg"].strip()
            # print_stacktrace=1 puts the stack on the next lines; without it, the line is the one frame
            below = i + 1 < len(lines) and len(lines[i + 1]) <= MAX_LINE and _SAN_FRAME.match(lines[i + 1])
            runs = _runs(lines, i + 1, _SAN_FRAME, " ") if below else []
            frames = runs[0] if runs else [Frame(m["file"], int(m["line"]), "")]
            return ParsedError(f"UndefinedBehaviorSanitizer: {_kind(msg)}", msg, frames)
    return None


def _kind(msg: str) -> str:
    """A UBSan message's kind without the values of one run, so repeats group (TRACE-10):
    "load of misaligned address 0x55d4 for type 'int', ..." -> "load of misaligned address <addr> for
    type 'int'"; "index 7 out of bounds ..." -> "index <n> out of bounds ..."."""
    kind = msg.split(":")[0].split(", ")[0][:200]
    kind = re.sub(r"0x[0-9a-fA-F]+", "<addr>", kind)
    return re.sub(r"(?<![\w<])-?\d+(?![\w>])", "<n>", kind)


def _cause(lines: list[str]) -> tuple[str, str]:
    """The signal or uncaught exception a debugger session shows, or ("backtrace", "") when it shows none."""
    for i, s in enumerate(lines):
        if m := _THROW.match(s):
            what = next((w["msg"] for x in lines[i + 1 : i + 3] if (w := _WHAT.match(x))), "")
            return m["type"], what
    for s in lines:
        if m := _SIGNAL.match(s):
            return m["sig"], m["msg"]
        if "stop reason = " in s and (m := _STOP.search(s)):
            return m["sig"], m["msg"] or ""
    return "backtrace", ""


def _crashed(lines: list[str], runs: list[list[Frame]], pattern: re.Pattern[str]) -> list[Frame]:
    """The stack of the thread that stopped. Both debuggers print the frame they stopped in before the
    backtrace: gdb on the line after "Program received signal ..." (or "Thread N "name" received signal ..."
    when the program has several threads), lldb as a run of one frame under
    "* thread #N, ... stop reason = ...". Of the runs whose innermost frame is that frame, the longest
    (with "thread apply all bt" or "bt all" each thread is a run); else the longest of all; the last of
    equals."""
    stopped: Frame | None = None
    if pattern is _GDB_FRAME:
        at = next((i for i, s in enumerate(lines) if len(s) <= MAX_LINE and _SIGNAL.match(s)), None)
        below = next((s for s in lines[at + 1 :] if s.strip()), "") if at is not None else ""
        if not below.startswith("#") and len(below) <= MAX_LINE and (m := _GDB_FRAME.match("#0  " + below)):
            stopped = _frame(m["rest"], " at ") if _gdb_frame(m) else None
    elif runs and len(runs[0]) == 1 and len(runs) > 1:
        stopped = runs[0][0]
    pick = [r for r in runs if stopped is not None and r[-1] == stopped and len(r) > 1] or runs
    return max(reversed(pick), key=len)


def parse(text: str) -> ParsedError | None:
    """The error a pasted sanitizer report or gdb or lldb backtrace shows, or None when it holds none."""
    lines = text.replace("\r\n", "\n").split("\n")
    if (found := _sanitizer(lines)) is not None:
        return found if found.frames else None
    for pattern in (_LLDB_FRAME, _GDB_FRAME):
        if runs := _runs(lines, 0, pattern, " at "):
            error_type, message = _cause(lines)
            return ParsedError(error_type, message, _crashed(lines, runs, pattern))
    return None
