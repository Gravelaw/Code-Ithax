"""Where the project's documents name a symbol (DOC-08, ADR-91): the decision record that says why it is so, the
guide that shows how to use it.

A document is a Markdown or reStructuredText file of the workspace that git does not ignore. Its names are what it
sets as code (`Store.replace`, ``store/repo.py``) and the project files its links point to, outside fenced
examples. A name counts for a symbol only when it can mean no other: a path or a dotted name that ends the
symbol's own, held by one symbol of the project, or a bare name that looks like code (`resolve_imports`, `go()`)
and that one symbol has. Prose is never searched for names: `index` is a word before it is a function.

Documents are read when asked for and kept in memory while they stay the same on disk. Nothing is stored.
"""

from __future__ import annotations

import os
import posixpath
import re
import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from codeithax.index.ignore import IgnoreRules
from codeithax.lang.cpp.adapter import HEADER_EXTENSIONS
from codeithax.services import repo_files
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow

SUFFIXES = (".md", ".markdown", ".rst")
MAX_DOCS = 3000
MAX_BYTES = 2_000_000
KEEP_SECONDS = 5.0  # how long the list of documents stands before the folders are walked again
EXCERPT = 400
WORD = 40  # an excerpt is cut at a space if there is one this near: Chinese and Japanese write none
MAX_HEADING = 300
MAX_NAMES = 50_000  # of one document

# Every pattern here runs over whole lines, which may be megabytes long: none may backtrack over a run.
_FENCE = re.compile(r"\s*(?:>\s?)*(?:(?:[-*+]|\d+[.)])\s+)?(`{3,}|~{3,})")
_CODE = re.compile(r"(?<!`)(``?)(?!`)([^`\n]+?)\1(?!`)")
_LINK = re.compile(r"\]\(\s*<?([^)\s>#?]+)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_ROW = re.compile(r"\s*\|")
_UNDERLINE = re.compile(r"^([=\-~^\"'`#*+.])\1{2,}\s*$")
_STUBS = (".pyi", ".d.ts", ".d.mts", ".d.cts")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
# A path, a dotted name (in C++ joined by `::`), or both joined by `:` or `::`, and maybe a call's brackets.
_NAME = re.compile(r"((?:[\w@.-]+/)*[\w@.-]+)(?:(::?)([A-Za-z_$][\w$.]*(?:::[A-Za-z_][\w.]*)*))?(\(.*\))?")


@dataclass(slots=True)
class Mention:
    path: str
    line: int
    heading: str
    section: int  # the line of its heading: a change log has many a "Fixed"
    text: str  # the paragraph, list item or table row that has the name
    name: str  # `store/repo.py`, `Store.replace` or `replace`
    inside: str = ""  # `Store` in `store/repo.py:Store`
    called: bool = False
    linked: bool = False  # the name is the whole path of a file, from a link


@dataclass(slots=True)
class _Doc:
    stamp: tuple[int, int]
    names: list[Mention]


@dataclass(slots=True)
class DocIndex:
    """The documents of one workspace, by the last part of each name in them."""

    docs: dict[str, _Doc] = field(default_factory=dict)
    by_name: dict[str, list[Mention]] = field(default_factory=dict)
    looked: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def refresh(self, root: Path) -> dict[str, list[Mention]]:
        with self.lock:
            if self.looked and time.monotonic() - self.looked < KEEP_SECONDS:
                return self.by_name
            docs: dict[str, _Doc] = {}
            for rel in _documents(root):
                try:
                    stat = (root / rel).stat()
                except OSError:
                    continue
                stamp = stat.st_mtime_ns, stat.st_size
                kept = self.docs.get(rel)
                if kept is None or kept.stamp != stamp:
                    data = repo_files.read(root / rel, MAX_BYTES)
                    kept = _Doc(
                        stamp,
                        [] if data is None else read_names(rel, data.decode("utf-8", "replace").replace("\0", "")),
                    )
                docs[rel] = kept
            if docs != self.docs:
                by_name: dict[str, list[Mention]] = defaultdict(list)
                for rel in sorted(docs):
                    for m in docs[rel].names:
                        by_name[_last(m.inside or m.name)].append(m)
                self.docs, self.by_name = docs, dict(by_name)
            self.looked = time.monotonic()
            return self.by_name


def _documents(root: Path) -> Iterator[str]:
    rules = IgnoreRules(root)
    found = 0
    for here, dirs, files in os.walk(root):  # follows no link to a folder
        base = Path(here).relative_to(root).as_posix()
        base = "" if base == "." else base + "/"
        dirs[:] = sorted(d for d in dirs if not rules.match(base + d, True))
        for name in sorted(files):
            if name.lower().endswith(SUFFIXES) and not rules.match(base + name, False):
                yield base + name
                if (found := found + 1) >= MAX_DOCS:
                    return


def _last(name: str) -> str:
    """`repo.py` of `store/repo.py`, `replace` of `Store.replace`: what a symbol's names are looked up by."""
    tail = name.rsplit("/", 1)[-1]
    return tail if "/" in name else tail.rsplit(".", 1)[-1]


def read_names(rel: str, text: str) -> list[Mention]:
    """Every name a document sets as code, and every file of the project it links to, in order."""
    lines = [line.rstrip() for line in text.splitlines()]
    kinds = _kinds(lines, fences=not rel.lower().endswith(".rst"))
    out: list[Mention] = []
    heading, section = "", 0
    for i, line in enumerate(lines):
        if kinds[i] in (_END, _CODE_LINE):
            continue
        if kinds[i] == _TITLE:
            heading, section = _title(line), i + 1
        found = [(m.start(), n) for m in _CODE.finditer(line) if (n := _name(m[2]))]
        found += [(m.start(), n) for m in _LINK.finditer(line) if (n := _target(rel, m[1]))]
        out += [Mention(rel, i + 1, heading, section, _passage(lines, kinds, i, column), *n) for column, n in found]
        if len(out) >= MAX_NAMES:
            break
    return out


# What a line is. Told once for each line: a passage looks at the lines around it once for each name.
_TEXT, _BEGIN, _TABLE, _TITLE, _END, _CODE_LINE = range(6)  # _BEGIN: a list item; _END: blank, or a heading's underline


def _kinds(lines: list[str], fences: bool) -> list[int]:
    """``fences``: whether the format has fenced examples. In reStructuredText `~~~~` underlines a heading."""
    out: list[int] = []
    fence = ""
    for i, line in enumerate(lines):
        mark = _fence(line) if fences else ""
        if fence:
            if mark.startswith(fence) and line.endswith(mark):  # `line` has no space at its end
                fence = ""
            out.append(_CODE_LINE)
        elif mark:
            fence = mark
            out.append(_CODE_LINE)
        elif not line or _UNDERLINE.match(line):
            out.append(_END)
        elif _HEADING.match(line):
            out.append(_TITLE)
        elif _ROW.match(line):
            out.append(_TABLE)
        elif _ITEM.match(line):
            out.append(_BEGIN)
        else:
            out.append(_TITLE if i + 1 < len(lines) and _UNDERLINE.match(lines[i + 1]) else _TEXT)
    return out


def _title(line: str) -> str:
    m = _HEADING.match(line)
    if m is None:  # underlined
        return _plain(line[:MAX_HEADING])
    title = line[m.end() : m.end() + MAX_HEADING].strip()
    bare = title.rstrip("#")  # `## Title ##`, but `# C#`
    return _plain(bare if bare != bare.rstrip() else title)


def _fence(line: str) -> str:
    """The mark of a line that opens or closes a fenced example, else "". A line that begins with code between
    three backticks opens none."""
    m = _FENCE.match(line)
    return m[1] if m and (m[1][0] == "~" or line.find("`", m.end()) < 0) else ""


def _plain(text: str) -> str:
    return re.sub(r"\[([^\[\]]*)\]\([^()]*\)", r"\1", text).replace("`", "").replace("**", "").strip()


def _name(code: str) -> tuple[str, str, bool, bool] | None:
    m = _NAME.fullmatch(code.strip())
    if m is None:
        return None
    name, joint, inside = m[1].removeprefix("./"), m[2], (m[3] or "").replace("::", ".")
    if joint == "::" and "/" not in name and "." not in name:  # `Store::replace`, no file
        name, inside = f"{name}.{inside}", ""
    return name, inside, bool(m[4]), False


def _target(rel: str, link: str) -> tuple[str, str, bool, bool] | None:
    """The project file a relative link points to."""
    if ":" in link or link.startswith("/"):
        return None
    path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), unquote(link)))
    return None if path.startswith("..") or path.lower().endswith(SUFFIXES) else (path, "", False, True)


def _passage(lines: list[str], kinds: list[int], at: int, column: int) -> str:
    """The paragraph, list item or table row around a name, on one line, cut to ``EXCERPT`` around the name."""
    if kinds[at] == _TITLE:  # what the section says first, not its title again
        after = next((i for i in range(at + 1, min(at + 5, len(lines))) if kinds[i] != _END), at)
        if kinds[after] not in (_TITLE, _CODE_LINE):
            at, column = after, 0
    first = last = at
    if kinds[at] in (_TEXT, _BEGIN):
        # No further than the excerpt can show: a generated paragraph may hold thousands of names.
        size = 0
        while size < 2 * EXCERPT and first > 0 and kinds[first] == _TEXT and kinds[first - 1] in (_TEXT, _BEGIN):
            first -= 1
            size += len(lines[first]) + 1
        size = 0
        while size < 2 * EXCERPT and last + 1 < len(lines) and kinds[last + 1] == _TEXT:
            last += 1
            size += len(lines[last]) + 1
    near = lines[at][max(0, column - 2 * EXCERPT) : column] + "\0" + lines[at][column : column + 2 * EXCERPT]
    marked = [*(x[-EXCERPT:] for x in lines[first:at]), near, *(x[:EXCERPT] for x in lines[at + 1 : last + 1])]
    before, _, rest = " ".join(" ".join(marked).split()).partition("\0")
    if len(before) + len(rest) <= EXCERPT:
        return before + rest
    if len(before) > EXCERPT // 3:
        before = before[-EXCERPT // 3 :]
        before = "… " + before[before.find(" ", 0, WORD) + 1 :]
    text = before + rest
    if len(text) <= EXCERPT:
        return text
    space = text.rfind(" ", EXCERPT - WORD, EXCERPT)
    return text[: space if space > 0 else EXCERPT] + " …"


def _dotted(s: SymbolRow) -> str:
    """`codeithax.store.repo.Store.replace`, from the path and the name in the file."""
    stem = posixpath.splitext(s.path)[0].removesuffix("/__init__").replace("/", ".")
    return stem if s.kind == "module" else f"{stem}.{_qualname(s)}"


def _qualname(s: SymbolRow) -> str:
    return s.qualname.replace("::", ".")


def _ends(whole: str, tail: str, sep: str) -> bool:
    return whole == tail or whole.endswith(sep + tail)


def _fits(m: Mention, s: SymbolRow) -> bool:
    """Whether a name in a document can mean this symbol."""
    if m.called and s.kind == "module":  # `deploy()` is the function of deploy.py
        return False
    file = m.name == s.path if m.linked else _ends(s.path, m.name, "/")
    if m.inside:  # `store/repo.py:Store.replace`
        return file and s.kind != "module" and _ends(_qualname(s), m.inside, ".")
    if s.kind == "module" and file:
        return True
    if m.linked or not _ends(_dotted(s), m.name, "."):
        return False
    # A bare name must look like code: `go()`, `go_on`, `goOn`.
    return "." in m.name or m.called or "_" in m.name.strip("_") or _capitals_inside(m.name)


def _capitals_inside(name: str) -> bool:
    """`goOn` and `HTTPServer`, not `Store` or `README`."""
    return any(map(str.isupper, name[1:])) and any(map(str.islower, name))


def _in_header(s: SymbolRow) -> bool:
    return s.lang == "cpp" and s.path.lower().endswith(HEADER_EXTENSIONS)


def _same_cpp(symbol: SymbolRow, other: SymbolRow, declared: bool) -> bool:
    """Whether a C++ name means both: overloads, a declaration and its definition, a class and its constructor.
    ``declared`` says that a header has the symbol's name."""
    same = (symbol.qualname, f"{symbol.qualname}::{symbol.name}")
    if symbol.lang != "cpp" or other.lang != "cpp" or other.qualname not in same:
        return False
    # Two source files may each have a function of their own by that name, unless a header declares it for both.
    return declared or symbol.path == other.path or _in_header(other)


def docs_for(ws: Workspace, index: DocIndex, symbol: SymbolRow, limit: int) -> dict[str, Any]:
    """The passages that name ``symbol``: one per section of a document, those under a heading that has the name
    first. ``total`` counts the sections."""
    by_name = index.refresh(ws.root)
    file = posixpath.basename(symbol.path)
    own = _dotted(symbol).rsplit(".", 1)[-1]
    keys = {own} | ({file, posixpath.splitext(file)[1][1:]} if symbol.kind == "module" else set())
    hits = [m for key in keys for m in by_name.get(key, []) if _fits(m, symbol)]
    if hits:
        # What another symbol may be called too is left out. A name means the project's own code before a test,
        # a sample, a generated file or a type stub of that name.
        aside = ws.store.aside_files()
        aside |= {s.path for s in ws.store.symbols_called(symbol.name) if s.path.endswith(_STUBS)}
        declared = any(
            _in_header(s) and s.qualname == symbol.qualname and (symbol.path in aside or s.path not in aside)
            for s in ws.store.symbols_called(symbol.name)
        )
        named = [
            s
            for name in {symbol.name, own, "__init__"}  # a package is called by its folder's name
            for s in ws.store.symbols_called(name)
            if s.id != symbol.id
            and not _same_cpp(symbol, s, declared)
            and (name != "__init__" or name in (symbol.name, own) or s.kind == "module")  # not every constructor
        ]
        rivals = named if symbol.path in aside else [s for s in named if s.path not in aside]
        # Asked once for each way to write the name, however many passages write it so.
        ways = {(m.name, m.inside, m.called, m.linked): m for m in hits}
        clear = {way for way, m in ways.items() if not any(_fits(m, s) for s in rivals)}
        hits = [m for m in hits if (m.name, m.inside, m.called, m.linked) in clear]
    sections: dict[tuple[str, int], Mention] = {}
    for m in sorted(hits, key=lambda m: (m.path, m.line)):
        sections.setdefault((m.path, m.section), m)
    name = re.compile(rf"(?<!\w)(?:{re.escape(own)}|{re.escape(file)})(?!\w)")
    ranked = sorted(sections.values(), key=lambda m: (not name.search(m.heading), m.path, m.line))
    return {
        "items": [{"path": m.path, "line": m.line, "heading": m.heading, "text": m.text} for m in ranked[:limit]],
        "total": len(ranked),
    }
