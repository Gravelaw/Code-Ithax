"""Notebooks indexed as Python (NB-01, NB-02, NB-03, NB-07; ADR-61)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest

from codeithax.core.models import EdgeKind, SymbolKind
from codeithax.history import walker as walker_module
from codeithax.history.walker import walk
from codeithax.index.indexer import default_adapters, index_workspace
from codeithax.lang.notebook import NotebookAdapter, read, source_text
from codeithax.services.core import Services


def cell(
    source: str | list[str], cid: str | None = None, outputs: list[Any] | None = None, n: int = 1
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "cell_type": "code",
        "metadata": {},
        "execution_count": n,
        "outputs": outputs or [],
        "source": source,
    }
    if cid is not None:
        out["id"] = cid
    return out


def notebook(*cells: dict[str, Any], lang: str = "python") -> str:
    meta = {"kernelspec": {"name": "k", "language": lang}}
    # One line, as some tools save it: a reader that took the JSON for code would find nothing alike.
    return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": meta, "cells": list(cells)})


def test_the_virtual_file_holds_the_code_cells_with_magics_blanked() -> None:
    md = {"cell_type": "markdown", "id": "m", "metadata": {}, "source": "# not code"}
    nb = read(
        notebook(
            md,
            cell(["import os\n", "%matplotlib inline\n", "def f():\n", "    !ls\n", "    return 1\n"], "a"),
            cell("files = !ls\nx, y = %who_ls\nf?\n??f\nos.path??\ny = f()", "b"),
            cell("%%bash\necho hi\ndef not_python(): pass", "c"),
            cell("%%time\nz = f()", "d"),
            cell("", "e"),
        ).encode()
    )
    assert nb.error is None
    assert nb.text.split("\n") == [
        "import os", "", "def f():", "    pass", "    return 1",  # a shell line in a block keeps it valid
        "", "", "", "", "", "y = f()",
        "", "", "",  # a %%bash cell is not Python: all of it is blanked
        "", "z = f()",  # %%time runs its body as Python
        "",  # an empty cell still has a line
        "",
    ]  # fmt: skip
    assert [(c.id, c.start_line, c.end_line) for c in nb.cells] == [
        ("a", 1, 5), ("b", 6, 11), ("c", 12, 14), ("d", 15, 16), ("e", 17, 17),
    ]  # fmt: skip


def test_outputs_and_execution_counts_are_not_part_of_the_code() -> None:
    plain = notebook(cell("x = 1\n", "a", n=1))
    ran = notebook(cell("x = 1\n", "a", outputs=[{"output_type": "stream", "name": "stdout", "text": "1"}], n=7))
    assert read(plain.encode()).text == read(ran.encode()).text == "x = 1\n"
    assert source_text("n.ipynb", ran.encode()) == b"x = 1\n" and source_text("n.py", b"x") == b"x"


def test_cell_ids_and_their_stand_ins() -> None:
    old = read(notebook(cell("a = 1"), cell("b = 2"), cell("a = 1")).encode())
    first, second, copy = (c.id for c in old.cells)
    assert len(first) == 8 and first != second and copy == f"{first}~2"  # a fingerprint of the code
    shifted = read(notebook(cell("new = 0"), cell("a = 1"), cell("b = 2")).encode())
    assert [c.id for c in shifted.cells][1:] == [first, second]  # adding a cell renames no other
    assert [c.id for c in read(notebook(cell("a", "x"), cell("b", "x")).encode()).cells] == ["x", "x~2"]
    bad = read(notebook(cell("a", "bad id!")).encode()).cells[0].id
    assert bad == read(notebook(cell("a")).encode()).cells[0].id  # an ID nbformat would refuse is not used


def test_files_that_are_not_python_notebooks() -> None:
    assert read(b"{not json").error is not None
    assert read(b'{"nbformat": 3, "worksheets": []}').error is not None
    r = read(notebook(cell("x <- 1", "a"), lang="R").encode())
    assert (r.error, r.text, r.cells) == (None, "", [])
    facts = NotebookAdapter().extract("bad.ipynb", b"[1, 2")
    assert facts.parse_errors == 1 and facts.parse_error and facts.parse_error.startswith("not a notebook")
    assert [d.kind for d in facts.definitions] == [SymbolKind.MODULE]


def test_cells_are_symbols_that_own_their_definitions_and_code() -> None:
    src = notebook(
        cell("from pkg.geo import area\ndef load(p):\n    return area(p)\n", "a"),
        cell(
            [
                "%run helpers.py\n",
                "%run -m pkg.tools\n",
                "%load ../../outside.py\n",
                "class K:\n",
                "    def m(self):\n",
                "        return self.n()\n",
                "    def n(self):\n",
                "        return load(1)\n",
                "data = load('x')\n",
            ],
            "b",
        ),
        cell("def load(p):\n    return 2\nload(3)\n", "c"),
    )
    facts = NotebookAdapter().extract("notebooks/eda.ipynb", src.encode())
    assert facts.lang == "py" and not facts.is_test_file
    defs = {d.qualname: (d.kind, d.parent_qualname, d.start_line, d.end_line) for d in facts.definitions}
    assert defs == {
        "<module>": (SymbolKind.MODULE, None, 1, defs["<module>"][3]),
        "cell[a]": (SymbolKind.CELL, "<module>", 1, 3),
        "cell[b]": (SymbolKind.CELL, "<module>", 4, 12),
        "cell[c]": (SymbolKind.CELL, "<module>", 13, 15),
        "cell[a].load": (SymbolKind.FUNCTION, "cell[a]", 2, 3),
        "cell[b].K": (SymbolKind.CLASS, "cell[b]", 7, 11),
        "cell[b].K.m": (SymbolKind.METHOD, "cell[b].K", 8, 9),
        "cell[b].K.n": (SymbolKind.METHOD, "cell[b].K", 10, 11),
        "cell[b].data": (SymbolKind.VARIABLE, "cell[b]", 12, 12),
        "cell[c].load": (SymbolKind.FUNCTION, "cell[c]", 13, 14),  # one name in two cells: two symbols
    }
    refs = {(r.kind, r.src_qualname, r.name, r.line, r.local_target) for r in facts.references}
    # Top-level code belongs to its cell; a name resolves to the last definition above the use.
    assert (EdgeKind.CALLS, "cell[b]", "load", 12, "cell[a].load") in refs
    assert (EdgeKind.CALLS, "cell[c]", "load", 15, "cell[c].load") in refs
    assert (EdgeKind.CALLS, "cell[b].K.m", "n", 9, "cell[b].K.n") in refs
    assert (EdgeKind.CALLS, "cell[a].load", "area", 3, None) in refs  # through the import
    # %run of a project file or module is an import of it; a path out of the workspace is not.
    imports = sorted((r.src_qualname, r.name, r.line) for r in facts.references if r.kind == EdgeKind.IMPORTS)
    assert imports == [("cell[a]", "area", 1), ("cell[b]", "notebooks.helpers", 4), ("cell[b]", "pkg.tools", 5)]


def test_a_use_above_every_definition_takes_the_first_below() -> None:
    facts = NotebookAdapter().extract(
        "n.ipynb", notebook(cell("f()", "a"), cell("def f(): pass", "b"), cell("def f(): return 1", "c")).encode()
    )
    assert [r.local_target for r in facts.references if r.name == "f"] == ["cell[b].f"]


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _project(root: Path) -> None:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "geo.py").write_text("def area(r):\n    return 3 * r * r\n")
    (root / "notebooks").mkdir()
    big = [{"output_type": "display_data", "data": {"image/png": "A" * 3_000_000}, "metadata": {}}]
    (root / "notebooks" / "eda.ipynb").write_text(
        notebook(
            cell("from pkg.geo import area\n%matplotlib inline\n", "imports"),
            cell("def load_data(r):\n    return area(r)\n", "3f2a9b1c", outputs=big),  # a plot: over 2 MB
            cell("df = load_data(2)\n", "use"),
        )
    )


def test_a_notebook_in_the_index(services: Services, tmp_path: Path) -> None:
    _project(tmp_path)
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    nb = "py:notebooks/eda.ipynb"
    sym = services.get_symbol(wid, f"{nb}:cell[3f2a9b1c].load_data")
    assert (sym["kind"], sym["start_line"], sym["end_line"]) == ("function", 3, 4)
    assert services.get_symbol(wid, f"{nb}:cell[3f2a9b1c]")["kind"] == "cell"
    out = services.symbol_edges(wid, f"{nb}:cell[3f2a9b1c].load_data", "out", ["calls"])
    assert [e["other_id"] for e in out["items"]] == ["py:pkg/geo.py:area"]
    into = services.symbol_edges(wid, f"{nb}:cell[3f2a9b1c].load_data", "in", ["calls"])
    assert [(e["other_id"], e["confidence"]) for e in into["items"]] == [(f"{nb}:cell[use]", "medium")]
    # The server shows a notebook as its virtual file, the lines its symbols count.
    text = services.file_source(wid, "notebooks/eda.ipynb")["lines"]
    assert text == ["from pkg.geo import area", "", "def load_data(r):", "    return area(r)", "df = load_data(2)"]


def test_notes_on_cells_stay_with_the_cell(services: Services, tmp_path: Path) -> None:
    _project(tmp_path)
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    nb = "py:notebooks/eda.ipynb"
    on_cell = services.add_note(wid, f"{nb}:cell[use]", "check the radius")
    on_def = services.add_note(wid, f"{nb}:cell[3f2a9b1c].load_data", "cache this")
    # A new cell above both moves their lines; the cell IDs keep the notes where they were.
    path = tmp_path / "notebooks" / "eda.ipynb"
    data = json.loads(path.read_text())
    data["cells"].insert(0, cell("import math\nimport sys\n", "top"))
    path.write_text(json.dumps(data))
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    for note, sid in ((on_cell, f"{nb}:cell[use]"), (on_def, f"{nb}:cell[3f2a9b1c].load_data")):
        got = services.get_note(wid, note["id"])
        assert (got["anchor_symbol"], got["anchor_state"]) == (sid, "attached")


class Repo:
    def __init__(self, root: Path) -> None:
        self.root, self.repo, self.time = root, pygit2.init_repository(str(root)), 1_700_000_000

    def commit(self, message: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.root / name).write_text(text)
        self.repo.index.add_all()
        self.repo.index.write()
        self.time += 1
        who = pygit2.Signature("Dev", "dev@example.invalid", self.time, 0)
        parents = [] if self.repo.head_is_unborn else [self.repo.head.target]
        self.repo.create_commit("HEAD", who, who, message, self.repo.index.write_tree(), parents)


def test_a_cell_has_history_of_its_code_only(tmp_path: Path) -> None:
    r = Repo(tmp_path)
    one = cell("def f(x):\n    y = x + 1\n    return y\n", "a")
    r.commit("first", {"n.ipynb": notebook(one)})
    ran = dict(one, outputs=[{"output_type": "stream", "name": "stdout", "text": "2"}], execution_count=9)
    r.commit("re-ran it", {"n.ipynb": notebook(ran)})
    r.commit("edited it", {"n.ipynb": notebook(cell("def f(x):\n    y = x + 2\n    return y\n", "a"))})
    changes = [
        (c.message, ch.change, ch.symbol_id) for c in walk(tmp_path, default_adapters(), set(), 10) for ch in c.changes
    ]
    assert changes == [
        ("edited it", "modified", "py:n.ipynb:cell[a]"),
        ("edited it", "modified", "py:n.ipynb:cell[a].f"),
        ("first", "added", "py:n.ipynb:cell[a]"),
        ("first", "added", "py:n.ipynb:cell[a].f"),
    ]  # re-running the notebook changed nothing


def test_a_note_on_a_cell_of_an_old_notebook_follows_its_code(services: Services, tmp_path: Path) -> None:
    """Before format 4.5 a cell is named by its code's fingerprint: an edit renames it, and the note
    finds it again by likeness of the cell's code (not of the notebook's JSON)."""
    body = "total = 0\nfor row in rows:\n    total = total + row.price * row.count\nprint(total)\n"
    path = tmp_path / "old.ipynb"
    path.write_text(notebook(cell("rows = []\n"), cell(body)))
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    old = [s for s in ws.store.symbols_in_file("old.ipynb") if s.kind == "cell"][1].id
    note = services.add_note(wid, old, "use a sum")
    path.write_text(notebook(cell("rows = []\n"), cell(body.replace("print(total)", "print(total, 'EUR')"))))
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    got = services.get_note(wid, note["id"])
    new = [s for s in ws.store.symbols_in_file("old.ipynb") if s.kind == "cell"][1].id
    assert new != old and (got["anchor_symbol"], got["anchor_state"]) == (new, "moved")


def test_project_health_reads_a_notebook_as_its_code(services: Services, tmp_path: Path) -> None:
    """A decorated function may be called by its framework: health reads the decorator from the cell."""
    (tmp_path / "n.ipynb").write_text(
        notebook(
            cell("import functools\n"),
            cell("@functools.cache\ndef cached():\n    return 1\n\ndef unused():\n    return 2\n", "b"),
        )
    )
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    assert [s["qualname"] for s in services.project_health(wid)["unused"]["items"]] == ["cell[b].unused"]


BIG = [{"output_type": "display_data", "data": {"image/png": "A" * 2_500_000}, "metadata": {}}]  # over 2 MB


@pytest.mark.parametrize("via", ["pygit2", "git"])
def test_a_notebook_with_large_outputs_still_has_history(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch, via: str
) -> None:
    from codeithax.history import source
    from codeithax.services import history

    if via == "git":  # the git program, as for a SHA-256 repository
        monkeypatch.setattr(history, "open_source", lambda root: source._GitProgram(root, "forced"))
        monkeypatch.setattr(walker_module, "open_source", lambda root: source._GitProgram(root, "forced"))
    r = Repo(tmp_path)
    r.commit("first", {"n.ipynb": notebook(cell("def f(x):\n    return x\n", "a", outputs=BIG))})
    edited = "def g():\n    return 1\n\ndef f(x):\n    return x + g()\n"
    r.commit("edited", {"n.ipynb": notebook(cell(edited, "a", outputs=BIG))})
    changes = [
        (c.message, ch.change, ch.symbol_id) for c in walk(tmp_path, default_adapters(), set(), 10) for ch in c.changes
    ]
    assert ("edited", "modified", "py:n.ipynb:cell[a].f") in changes
    # Uncommitted changes read the large notebook on disk and at HEAD too.
    (tmp_path / "n.ipynb").write_text(notebook(cell("def f(x):\n    return x + 2\n", "a", outputs=BIG)))
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    got = services.uncommitted_changes(wid)
    assert {(i["symbol_id"], i["change"]) for i in got["items"]} >= {("py:n.ipynb:cell[a].f", "modified")}
    # A symbol's versions and the graph's changes between commits read it as well.
    diff = services.diff_symbol(wid, "py:n.ipynb:cell[a].f", "HEAD~1", "HEAD")
    assert "+    return x + g()" in diff["diff"].splitlines()
    added = services.graph_changes(wid, "HEAD~1", "HEAD")["added"]
    assert [(e["source"], e["kind"], e["target"]) for e in added] == [
        ("py:n.ipynb:cell[a].f", "calls", "py:n.ipynb:cell[a].g")
    ]


def test_editor_links_open_a_notebook_itself(services: Services, tmp_path: Path) -> None:
    """A notebook symbol's lines count its code cells; an editor opens the notebook, so no line is given."""
    _project(tmp_path)
    wid = str(services.open_workspace(tmp_path)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    got = services.editor_links(wid, "py:notebooks/eda.ipynb:cell[use]")
    assert (got["line"], got["column"]) == (1, 1) and got["links"]["vscode"].endswith("eda.ipynb:1:1")
