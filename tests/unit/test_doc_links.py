"""The passages of a project's documents that name a symbol (DOC-08, ADR-91)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.lean import unpack
from codeithax.services import doc_links
from codeithax.services.core import Services
from codeithax.services.doc_links import EXCERPT, read_names

CODE = {
    "app/store.py": (
        "LIMIT = 3\nclass Store:\n    def replace(self): ...\n    def index(self): ...\n\ndef load_all(): ...\n"
    ),
    "app/other.py": "class Cache:\n    def replace(self): ...\n\ndef run(): ...\ndef twice_there(): ...\n",
    "app/more.py": "def twice_there(): ...\n",
    "tests/test_store.py": "def load_all(): ...\n",  # a test's helper is no rival of the project's own code
    "web/store.ts": "export function loadAll() {}\n",
}
GUIDE = """# Guide

Prose may say load_all or index and mean nothing by it.

## Loading

`load_all()` reads every row
and calls `Store.replace` for each.

- first item
- see `app/store.py` for the
  rest of it

```python
load_all()  # `Cache.replace` in an example
```

## How `loadAll` works

It asks the server. The word `index` or `run` is a word; `run()` is a call.

## Names two things have

`replace`, `twice_there` and `store.py:Store.index`.

| Part | Where |
| --- | --- |
| Cache | [the code](../app/other.py#L1), [the web](https://example.org/app/store.py) |
"""


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> Iterator[Services]:
    monkeypatch.setattr(doc_links, "KEEP_SECONDS", 0.0)
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def wid(tmp_path: Path, services: Services) -> str:
    for rel, text in {**CODE, "docs/guide.md": GUIDE}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _docs(services: Services, wid: str, symbol: str) -> list[tuple[str, int, str, str]]:
    out = services.symbol_docs(wid, symbol)
    assert out["total"] == len(out["items"])
    return [(d["path"], d["line"], d["heading"], d["text"]) for d in out["items"]]


def test_a_symbol_lists_the_passages_that_name_it(services: Services, wid: str) -> None:
    loading = "`load_all()` reads every row and calls `Store.replace` for each."
    assert _docs(services, wid, "py:app/store.py:load_all") == [("docs/guide.md", 7, "Loading", loading)]
    assert _docs(services, wid, "py:app/store.py:Store.replace") == [("docs/guide.md", 8, "Loading", loading)]
    # A heading that names it gives what the section says first.
    (section,) = _docs(services, wid, "ts:web/store.ts:loadAll")
    assert section[1:] == (
        18,
        "How loadAll works",
        "It asks the server. The word `index` or `run` is a word; `run()` is a call.",
    )
    assert [d[1] for d in _docs(services, wid, "py:app/other.py:run")] == [20]  # called, so it is code
    # A file: by its path, or by a link that leads to it; only the list item around it.
    assert _docs(services, wid, "py:app/store.py:<module>") == [
        ("docs/guide.md", 11, "Loading", "- see `app/store.py` for the rest of it")
    ]
    (row,) = _docs(services, wid, "py:app/other.py:<module>")
    assert row[1] == 28 and row[3].startswith("| Cache | [the code]")


def test_a_name_that_may_mean_something_else_is_left_out(services: Services, wid: str) -> None:
    assert _docs(services, wid, "py:app/other.py:Cache.replace") == []  # only in an example, or as `replace`
    assert _docs(services, wid, "py:app/more.py:twice_there") == []  # two files have it
    assert _docs(services, wid, "py:app/store.py:LIMIT") == []
    # `index` is a word, unless the file and class are named with it.
    assert [d[1] for d in _docs(services, wid, "py:app/store.py:Store.index")] == [24]
    assert _docs(services, wid, "py:tests/test_store.py:load_all") == []  # the project's own code is meant


def test_documents_are_read_again_when_they_change(services: Services, wid: str, tmp_path: Path) -> None:
    symbol = "py:app/store.py:load_all"
    guide, notes = tmp_path / "docs" / "guide.md", tmp_path / "NOTES.rst"
    guide.write_text("nothing\n")
    assert _docs(services, wid, symbol) == []
    notes.write_text("Loading rows\n------------\n\nUse ``load_all`` once.\n")
    assert _docs(services, wid, symbol) == [("NOTES.rst", 4, "Loading rows", "Use ``load_all`` once.")]
    (tmp_path / ".gitignore").write_text("NOTES.rst\n")
    assert _docs(services, wid, symbol) == []
    (tmp_path / ".gitignore").unlink()
    notes.unlink()
    notes.symlink_to(tmp_path / "app" / "store.py")  # a cloned project chooses its links: never followed
    assert _docs(services, wid, symbol) == []


def test_a_long_row_is_cut_around_the_name_and_a_section_is_listed_once(
    services: Services, wid: str, tmp_path: Path
) -> None:
    row = "| " + "before " * 100 + "`load_all` " + "after " * 100 + "|"
    (tmp_path / "docs" / "guide.md").write_text(
        f"# A\n{row}\n\n`load_all`\n\n# About load_all\n`load_all`\n\n# B\n`load_all`\n"
    )
    first, second, third = _docs(services, wid, "py:app/store.py:load_all")
    assert [first[2], second[2], third[2]] == ["About load_all", "A", "B"]
    assert second[1] == 2 and "`load_all` after" in second[3] and len(second[3]) <= doc_links.EXCERPT + 4
    assert second[3].startswith("… before") and second[3].endswith("after …")
    cut = services.symbol_docs(wid, "py:app/store.py:load_all", limit=1)
    assert cut["total"] == 3 and [d["heading"] for d in cut["items"]] == ["About load_all"]


async def test_symbol_docs_over_rest_and_mcp(services: Services, wid: str) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, build_mcp

    symbol = "py:app/store.py:load_all"
    want: dict[str, Any] = services.symbol_docs(wid, symbol)
    token, port = "t" * 40, 47139
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        auth, at = {"Authorization": f"Bearer {token}"}, f"/api/v1/ws/{wid}/symbol/docs"
        assert c.get(at, headers=auth, params={"id": symbol}).json() == want
        assert c.get(at, headers=auth, params={"id": "py:app/store.py:gone"}).status_code == 404
        assert c.get(at, headers=auth, params={"id": symbol, "limit": 0}).status_code == 400
    res = await build_mcp(LocalBackend(services)).call_tool("get_symbol_docs", {"workspace": wid, "symbol_id": symbol})
    out = unpack(json.loads(res.content[0].text))
    assert [d["heading"] for d in out["items"]] == ["Loading"]
    with pytest.raises(CodeIthaxError):
        services.symbol_docs(wid, symbol, limit=101)


def test_a_paragraph_of_thousands_of_names_is_read_around_each() -> None:
    lines = [f"word `name_{i}` and" for i in range(20_000)]
    names = read_names("log.md", "\n".join(lines))
    assert len(names) == 20_000 and all(len(m.text) <= EXCERPT + 4 for m in names)
    middle = names[10_000].text
    assert middle.startswith("… ") and middle.endswith(" …")
    assert "`name_9999` and word `name_10000` and word `name_10001`" in middle
    (one,) = [m for m in read_names("row.md", "| " + "x " * 5000 + "`a_b` " + "y " * 5000) if m.name == "a_b"]
    assert "x `a_b` y" in one.text and len(one.text) <= EXCERPT + 4


@pytest.mark.parametrize(
    "line",
    ["# a" + " " * 500_000 + "b", "# a" + "#" * 500_000 + "b", "# " + "[" * 500_000, "](" * 250_000, "> " * 250_000,
     "a " + "`" * 500_000 + "a", "``x" * 90_000,
     "- " + " " * 500_000 + "x", "`a" + "/" * 500_000 + "!`", "`" + "a:" * 250_000 + "`", "`a" + "(" * 500_000 + "`",
     "=" * 500_000 + "x", " " * 500_000 + "x", "1" * 500_000],
)  # fmt: skip
def test_no_line_takes_long_to_read(line: str) -> None:
    start = time.monotonic()
    (m,) = [m for m in read_names("a.md", f"{line}\n\n# End ##\n\nSee `go_on`.\n") if m.name == "go_on"]
    assert (m.heading, m.text) == ("End", "See `go_on`.")
    assert time.monotonic() - start < 5  # hours when a pattern backtracks


def test_fenced_examples_are_left_out_and_nothing_else() -> None:
    text = (
        "```inline_one``` starts a line, `after_it` counts.\n\n"
        "```md\n```py\n`in_example`\n```\n\n`after_example`\n\n"
        "1. Step:\n\n    ```sh\n    `in_list`\n    ```\n\n- ~~~\n  `in_item`\n  ~~~\n\n"
        "`the_end` of # C#\n\n# C#\n\n`in_c`\n"
    )
    names = read_names("a.md", text)
    assert [m.name for m in names] == ["after_it", "after_example", "the_end", "in_c"]
    assert names[-1].heading == "C#"


def test_cpp_members_are_named_with_colons(services: Services, tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/store.cpp").write_text(
        "namespace ns {\nclass Store {\n public:\n  void put(int a) {}\n  void put(char* a) {}\n"
        "  void drop() {}\n};\n}\nclass GridStore {\n public:\n  GridStore() {}\n};\n"
        "void load_all(char* a) {}\nvoid load_all(int a) {}\n"
    )
    (tmp_path / "a.md").write_text(
        "# One\n\n`Store::drop`\n\n# Two\n\n`ns::Store::drop()`\n\n# Three\n\n`Store.drop`\n\n"
        "# Four\n\n`src/store.cpp:Store::drop`\n\n# Five\n\n`Other::drop`\n\n# Six\n\n`Store::put`\n\n"
        "# Seven\n\n`GridStore`\n\n# Eight\n\n`load_all`\n"
    )
    (tmp_path / "src/store.h").write_text("void load_all(int a);\n")
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    ids = {
        i["id"] for i in services.search_symbols(wid, "drop")["items"] + services.search_symbols(wid, "put")["items"]
    }
    found = {i: [d["heading"] for d in services.symbol_docs(wid, i)["items"]] for i in ids}
    assert sorted(found.values()) == [["One", "Two", "Three", "Four"], ["Six"], ["Six"]]
    for name, headings in (("GridStore", [[], ["Seven"]]), ("load_all", [["Eight"]] * 3)):
        ids = {i["id"] for i in services.search_symbols(wid, name)["items"] if i["name"] == name}
        assert sorted([d["heading"] for d in services.symbol_docs(wid, i)["items"]] for i in ids) == headings


def test_a_package_is_called_by_its_folders_name(services: Services, tmp_path: Path) -> None:
    for rel, text in {
        "pkg/util/__init__.py": "",
        "pkg/only/__init__.py": "",
        "other/pkg/util.py": "",
        "lib/pkg.py": "def util(): ...\n",
        "a.md": "`pkg.util` and `pkg.only`, `lib.pkg.util`\n",
    }.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    ids = (
        "pkg/util/__init__.py:<module>",
        "pkg/only/__init__.py:<module>",
        "other/pkg/util.py:<module>",
        "lib/pkg.py:util",
    )
    assert [services.symbol_docs(wid, f"py:{i}")["total"] for i in ids] == [0, 1, 0, 1]


@pytest.mark.parametrize("long", ["> " * 400_000 + "x", " " * 900_000 + "x", "x" + " " * 900_000 + "x"])
def test_a_long_line_beside_many_names_is_looked_at_once(long: str) -> None:
    start = time.monotonic()
    assert len(read_names("a.md", f"{long}\n{'`a_b` ' * 5000}\n{long}\n")) == 5000
    assert len(read_names("a.md", f"{' ' * 100_000}{'`a_b` ' * 5000}\n")) == 5000
    assert time.monotonic() - start < 10  # minutes when each name reads the line again


def test_an_underlined_heading_is_a_heading() -> None:
    text = (
        "=====\nTitle\n=====\n\nUsing ``load_all``\n==================\n\nReads the ``row_a``\nof a table.\n\n"
        "Next\n----\nAt once ``row_b``.\n\nOnly ``row_c``\n==============\n"
    )
    assert [(m.name, m.heading, m.text) for m in read_names("a.rst", text)] == [
        ("load_all", "Using load_all", "Reads the ``row_a`` of a table."),
        ("row_a", "Using load_all", "Reads the ``row_a`` of a table."),
        ("row_b", "Next", "At once ``row_b``."),
        ("row_c", "Only row_c", "Only ``row_c``"),
    ]


def test_a_call_means_the_function_and_not_its_module(services: Services, tmp_path: Path) -> None:
    (tmp_path / "deploy.py").write_text("def deploy(): ...\n")
    (tmp_path / "index.py").write_text("def run(): ...\n")
    text = "# A\n\nCall `deploy()`, `index()` and `run()`.\n\n# Pruning\n\n`run()`\n\n# To run\n\n`run()`\n"
    (tmp_path / "a.md").write_text(text)
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)

    def headings(symbol: str) -> list[str]:
        return [d["heading"] for d in services.symbol_docs(wid, f"py:{symbol}")["items"]]

    assert headings("deploy.py:deploy") == ["A"]
    assert headings("deploy.py:<module>") == headings("index.py:<module>") == []
    assert headings("index.py:run") == ["To run", "A", "Pruning"]  # a whole word: not in "Pruning"


def test_restructuredtext_has_no_fences() -> None:
    text = "Title\n=====\n\n``a_a``\n\nSub\n~~~\n\n``b_b``\n\nLonger\n~~~~~~\n\n``c_c``\n\nBack\n````\n\n``d_d``\n"
    assert [(m.name, m.heading) for m in read_names("a.rst", text)] == [
        ("a_a", "Title"), ("b_b", "Sub"), ("c_c", "Longer"), ("d_d", "Back"),
    ]  # fmt: skip
    assert [m.name for m in read_names("a.md", text)] == ["a_a", "c_c"]


def test_sections_of_one_title_and_names_with_an_acronym(
    services: Services, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app.py").write_text(
        "class HTTPServer:\n    def __init__(self): ...\nclass Plain:\n    def __init__(self): ...\n"
        "class README: ...\ndef load_all(): ...\n"
    )
    log = "# 2\n\n## Fixed\n\n- `load_all` is faster\n\n# 1\n\n## Fixed\n\n- `load_all` ends\n\n"
    log += "`HTTPServer`, `Plain`, `README`, `Plain.__init__`, `__init__`\n"
    (tmp_path / "CHANGELOG.md").write_text(log)
    (tmp_path / "other").mkdir()
    (tmp_path / "other/app.py").write_text("def load_all(): ...\n")
    (tmp_path / "other/README.md").write_text("`other.app.load_all`\n\n" * 3)
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    names = ("HTTPServer", "Plain", "README", "Plain.__init__", "load_all")
    assert [services.symbol_docs(wid, f"py:app.py:{n}")["total"] for n in names] == [1, 0, 0, 1, 0]  # two load_all
    (tmp_path / "other/app.py").write_text("")
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    fits = doc_links._fits
    asked: list[str] = []

    def seen(m: Any, s: Any) -> bool:
        asked.append(s.qualname)
        return fits(m, s)

    monkeypatch.setattr(doc_links, "_fits", seen)
    found = services.symbol_docs(wid, "py:app.py:load_all")
    assert [d["text"] for d in found["items"]] == ["- `load_all` is faster", "- `load_all` ends"]
    assert set(asked) == {"load_all"}  # and no constructor


def test_two_cpp_functions_of_one_name_in_two_files_are_two(services: Services, tmp_path: Path) -> None:
    for name in ("a.cpp", "b.cpp"):
        (tmp_path / name).write_text("static int help_me() { return 1; }\nint main() { return help_me(); }\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "mock.h").write_text("int help_me();\n")  # a test's header speaks for no other code
    (tmp_path / "s.h").write_text("int load_all();\n")
    (tmp_path / "s.cpp").write_text("int load_all() { return 1; }\n")
    (tmp_path / "a.md").write_text("`help_me`, `main()` and `load_all`\n")
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    found = {}
    for name in ("help_me", "main", "load_all"):
        ids = {i["id"] for i in services.search_symbols(wid, name)["items"] if i["name"] == name}
        found[name] = [services.symbol_docs(wid, i)["total"] for i in ids if "tests/" not in i]
    assert found == {"help_me": [0, 0], "main": [0, 0], "load_all": [1, 1]}


def test_cpp_definitions_in_two_files_are_one_when_a_header_declares_them(services: Services, tmp_path: Path) -> None:
    (tmp_path / "s.h++").write_text("struct Foo { int do_it(int a); int do_it(char* a); };\nint plat_open();\n")
    (tmp_path / "a.cpp").write_text("int Foo::do_it(int a) { return 1; }\nint plat_open() { return 1; }\n")
    (tmp_path / "b.cpp").write_text("int Foo::do_it(char* a) { return 2; }\nint plat_open() { return 2; }\n")
    (tmp_path / "v.tcc").write_text("int load_tcc();\n")
    (tmp_path / "v.cpp").write_text("int load_tcc() { return 1; }\n")
    (tmp_path / "a.md").write_text("`Foo::do_it`, `plat_open` and `load_tcc`\n")
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    found = {}
    for name in ("do_it", "plat_open", "load_tcc"):
        ids = {i["id"] for i in services.search_symbols(wid, name)["items"] if i["name"] == name}
        found[name] = [services.symbol_docs(wid, i)["total"] for i in ids]
    assert found == {"do_it": [1] * 4, "plat_open": [1] * 3, "load_tcc": [1, 1]}


def test_a_type_stub_is_no_rival_of_what_it_declares(services: Services, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def load_all(): ...\n")
    (tmp_path / "a.pyi").write_text("def load_all() -> None: ...\n")
    (tmp_path / "a.md").write_text("`load_all()`\n")
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert [services.symbol_docs(wid, f"py:{p}:load_all")["total"] for p in ("a.py", "a.pyi")] == [1, 0]


def test_a_passage_without_spaces_is_cut_at_its_length() -> None:
    (m,) = read_names("a.md", "`load_all`" + "\u8aad" * 600)
    assert m.text == "`load_all`" + "\u8aad" * (EXCERPT - 10) + " …"
    (m,) = read_names("a.md", "\u8aad" * 500 + "`load_all`" + "\u8aad" * 600)
    assert m.text.startswith("… \u8aad\u8aad") and "\u8aad`load_all`\u8aad" in m.text and len(m.text) <= EXCERPT + 4
