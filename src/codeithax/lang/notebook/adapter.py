"""Jupyter notebooks as Python (NB-01, NB-02, ADR-61).

A notebook is read as its *virtual file*: the code cells' sources in file order, one after another, with
IPython magics and shell lines blanked so the Python adapter can parse the rest and line numbers stay
put. Outputs, execution counts and metadata are not part of it, so re-running a notebook changes no
symbol, body hash or history (NB-07). Every symbol of a notebook has its lines in the virtual file, and
the server shows that file as the notebook's source; a cell's line ``n`` is virtual line
``cell.start_line + n - 1``.

Each code cell is a ``cell`` symbol, ``cell[<id>]``, named by its nbformat cell ID (format 4.5 and
later), or in older notebooks by a fingerprint of its code. Definitions in a cell
are its children (``cell[<id>].load_data``), and the cell owns the calls of its top-level code. A name
used in one cell and defined in others resolves to the last definition above the use, else the first
below it (cells can run out of order). ``%run`` and ``%load`` of a project file are import edges to its
module.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import posixpath
import re
import shlex
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import tree_sitter_python
from tree_sitter import Language, Parser

from codeithax.core.models import Definition, EdgeKind, FileFacts, Reference, SymbolKind
from codeithax.lang.base import SubProject
from codeithax.lang.common import _body_hash
from codeithax.lang.python.adapter import PythonAdapter, module_name

# Outputs (plots, tables) make notebooks large; only the code is read, so a larger file is still indexed.
NOTEBOOK_MAX_BYTES = 20_000_000
_PARSER = Parser(Language(tree_sitter_python.language()))
_CELL_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # nbformat 4.5's cell ID pattern
# Cell magics whose body is still Python; any other (%%bash, %%html, %%writefile ...) blanks its cell.
_PYTHON_CELL_MAGICS = frozenset({"time", "timeit", "capture", "prun", "debug"})
# `files = !ls` and `out = %who_ls`: a magic or shell line whose output is assigned.
_ASSIGNED = re.compile(r"\s*[A-Za-z_][\w.]*(\s*,\s*[A-Za-z_][\w.]*)*\s*=\s*[%!]")
# `obj?`, `obj??`, `?obj`: IPython help.
_HELP = re.compile(r"\s*(\?\??[A-Za-z_][\w.]*|[A-Za-z_][\w.]*\?\??)\s*$")
_RUN = re.compile(r"\s*%(run|load)\s+(.*)$")


@dataclass(frozen=True, slots=True)
class Cell:
    id: str  # the nbformat cell ID, or before format 4.5 a fingerprint of the cell's code (8 hex digits)
    start_line: int  # first line in the virtual file
    end_line: int
    runs: tuple[tuple[int, str], ...] = ()  # (virtual line, path argument or "-m module") of %run and %load


@dataclass(slots=True)
class Notebook:
    text: str  # the virtual file
    cells: list[Cell] = field(default_factory=list)
    error: str | None = None  # why the file could not be read as a notebook


def _language(nb: dict[str, object]) -> str | None:
    meta = nb.get("metadata")
    if not isinstance(meta, dict):
        return None
    for key, name in (("kernelspec", "language"), ("language_info", "name")):
        part = meta.get(key)
        if isinstance(part, dict) and isinstance(part.get(name), str):
            return str(part[name]).lower()
    return None


def _blank(body: list[str]) -> tuple[list[str], list[tuple[int, str]]]:
    """The cell's lines with magics and shell lines blanked (NB-02), and its %run and %load arguments by
    cell line (0-based). A blanked line inside a block keeps the block valid with ``pass``."""
    first = next((s.lstrip() for s in body if s.strip()), "")
    if first.startswith("%%"):
        name = first[2:].split(maxsplit=1)[0] if first[2:].strip() else ""
        if name not in _PYTHON_CELL_MAGICS:
            return [""] * len(body), []
    out: list[str] = []
    runs: list[tuple[int, str]] = []
    for i, line in enumerate(body):
        rest = line.lstrip()
        if rest.startswith(("%", "!")) or _ASSIGNED.match(line) or _HELP.match(line):
            indent = line[: len(line) - len(rest)]
            out.append(f"{indent}pass" if indent else "")
            run = _RUN.match(line)
            if run:
                runs.append((i, run.group(2)))
        else:
            out.append(line)
    return out, runs


def read(src: bytes) -> Notebook:
    """The virtual file of a notebook and where each code cell sits in it. Never raises."""
    try:
        nb = json.loads(src)
    except (ValueError, UnicodeDecodeError) as e:
        return Notebook("", error=f"not a notebook: {str(e)[:200]}")
    if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list):
        return Notebook("", error="not a notebook of format 4 or later (no cells list)")
    lang = _language(nb)
    if lang is not None and lang != "python":
        return Notebook("")  # a notebook in another language: nothing to index, and nothing wrong
    lines: list[str] = []
    cells: list[Cell] = []
    seen: Counter[str] = Counter()
    for cell in nb["cells"]:
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(s for s in source if isinstance(s, str))
        if not isinstance(source, str):
            source = ""
        body = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if len(body) > 1 and body[-1] == "":
            body.pop()
        code, runs = _blank(body)
        cid = cell.get("id")
        if not (isinstance(cid, str) and _CELL_ID.fullmatch(cid)):
            # Before format 4.5 a cell has no ID: its code's fingerprint stands in, so adding or moving other
            # cells keeps it; editing it gives a new ID, which notes and history follow by likeness.
            cid = hashlib.blake2b(source.encode("utf-8", "replace"), digest_size=4).hexdigest()
        seen[cid] += 1  # a copied cell can repeat an ID; the copies get ~2, ~3 (ADR-16)
        if seen[cid] > 1:
            cid = f"{cid}~{seen[cid]}"
        start = len(lines) + 1
        lines.extend(code)
        cells.append(Cell(cid, start, len(lines), tuple((start + i, arg) for i, arg in runs)))
    return Notebook("\n".join(lines) + "\n" if lines else "", cells)


def source_text(path: str, data: bytes) -> bytes:
    """A file's text as the index reads it and its line numbers count: a notebook's virtual file, any
    other file as it is."""
    return read(data).text.encode("utf-8") if path.endswith(".ipynb") else data


def _run_module(notebook: str, arg: str) -> str | None:
    """The project module a %run or %load argument names, if any: ``-m pkg.mod``, or a ``.py`` path
    relative to the notebook's folder that stays inside the workspace."""
    try:
        words = shlex.split(arg, comments=True)
    except ValueError:
        return None
    if "-m" in words:
        i = words.index("-m")
        return words[i + 1] if i + 1 < len(words) and re.fullmatch(r"[\w.]+", words[i + 1]) else None
    target = next((w for w in words if not w.startswith("-")), None)
    if target is None or not target.endswith(".py") or "://" in target or target.startswith(("/", "~", "$")):
        return None
    path = posixpath.normpath(posixpath.join(posixpath.dirname(notebook), target))
    if path.startswith("../") or path == "..":
        return None
    return module_name(path) or None


class NotebookAdapter:
    """Reads ``.ipynb`` files with the Python adapter, through their virtual file (ADR-61)."""

    lang_id: str = "py"
    file_globs: tuple[str, ...] = ("*.ipynb",)
    max_bytes: int = NOTEBOOK_MAX_BYTES

    def __init__(self) -> None:
        self._python = PythonAdapter()

    def detect_projects(self, root: Path) -> list[SubProject]:
        return []  # notebooks belong to the Python projects around them

    def extract(self, path: str, src: bytes) -> FileFacts:
        nb = read(src)
        facts = self._python.extract(path, nb.text.encode("utf-8"))
        facts.is_test_file = False  # notebooks are not test targets (spec, "Notebooks")
        if nb.error is not None:
            facts.parse_errors = max(facts.parse_errors, 1)
            facts.parse_error = nb.error
        _into_cells(facts, path, nb)
        return facts


def _into_cells(facts: FileFacts, path: str, nb: Notebook) -> None:
    """Make each code cell a symbol and move the file's definitions and top-level code into their cells."""
    starts = [c.start_line for c in nb.cells]
    names = [f"cell[{c.id}]" for c in nb.cells]

    def cell_at(line: int) -> str | None:
        i = bisect.bisect_right(starts, line) - 1
        return names[i] if 0 <= i < len(nb.cells) and line <= nb.cells[i].end_line else None

    module = facts.definitions[0]  # the Python adapter puts the module first
    lines = nb.text.split("\n")
    cells = [
        Definition(
            qualname=name,
            name=name,
            kind=SymbolKind.CELL,
            start_line=c.start_line,
            end_line=c.end_line,
            parent_qualname=module.key,
            signature=next((s.strip() for s in lines[c.start_line - 1 : c.end_line] if s.strip()), "")[:200],
            body_hash=_body_hash(
                _PARSER.parse("\n".join(lines[c.start_line - 1 : c.end_line]).encode("utf-8")).root_node
            ),
        )
        for c, name in zip(nb.cells, names, strict=True)
    ]

    renamed: dict[str, str] = {}
    per_cell: Counter[tuple[str, str]] = Counter()
    tops: dict[str, list[tuple[int, str]]] = {}  # a top-level name -> (line, new key) of its definitions
    for d in facts.definitions[1:]:
        parent = d.parent_qualname
        if parent is None or parent == module.key:
            cell = cell_at(d.start_line)
            if cell is None:
                continue
            base = d.qualname.split("~", 1)[0]
            per_cell[(cell, base)] += 1
            n = per_cell[(cell, base)]
            renamed[d.key] = f"{cell}.{base}" if n == 1 else f"{cell}.{base}~{n}"
            tops.setdefault(base, []).append((d.start_line, renamed[d.key]))
            d.parent_qualname = cell
        elif parent in renamed:
            renamed[d.key] = renamed[parent] + d.key[len(parent) :]
            d.parent_qualname = renamed[parent]
        if d.key in renamed:
            d.qualname = renamed[d.key]

    for r in facts.references:
        old = r.local_target
        if r.src_qualname == module.key:
            r.src_qualname = cell_at(r.line) or module.key
        else:
            r.src_qualname = renamed.get(r.src_qualname, r.src_qualname)
        if old is None:
            continue
        base = old.split("~", 1)[0]
        if old in renamed and base in tops and renamed[old] in {key for _, key in tops[base]}:
            # Cells run in any order: the last definition above the use, else the first below it.
            above = [key for line, key in tops[base] if line <= r.line]
            r.local_target = above[-1] if above else tops[base][0][1]
        else:
            r.local_target = renamed.get(old, old)
    for e in facts.entries:
        if e.target is not None:
            e.target = renamed.get(e.target, e.target)
    for c, name in zip(nb.cells, names, strict=True):
        for line, arg in c.runs:
            mod = _run_module(path, arg)
            if mod:
                facts.references.append(Reference(name, mod, EdgeKind.IMPORTS, line))
    facts.definitions[1:1] = cells
