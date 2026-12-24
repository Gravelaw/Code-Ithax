"""Start here: the reading order a folder's README gives (VIEW-01, ADR-80)."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.services.core import Services
from codeithax.services.start_here import _about


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _open(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"
    return wid


README = """\
# Learn

![logo](img/logo.png) See [the site](https://example.com) and [usage](#usage).

1. [What is it](docs/intro.md)
2. [**Variables**](src/basics/test_variables.py)
3. [Operators](src/operators/) and [again](./src/basics/test_variables.py#L3)
4. [Loops](<src/basics/loops.py> "the loops")
5. [Outside](../elsewhere.py), [missing](src/nope.py), [Escaped](src/basics/my%20file.py)
"""


@pytest.mark.parametrize(
    ("readme", "about"),
    [
        ("# Shop\n\n[![CI](b.svg)](https://ci) ![logo](l.png)\n\nA **tiny** [shop](docs/a.md)\nin `Python`.\n\nMore.\n",
         "A tiny shop in Python."),
        ("# Shop\nSells apples.\n", "Sells apples."),  # right under its heading
        ("Shop\n====\n\n<p>hi</p>\n\n- a\n- b\n\n> quote\n\n```\ncode here\n\nmore code\n```\n\nSells pears.\n",
         "Sells pears."),
        ("<!-- note\n\nhidden -->\n\nSells figs.\n", "Sells figs."),
        ("# Only a title\n", ""),
        ("Shop\n====\nSells apples.\n", "Sells apples."),  # under an underlined heading
        ("Sells apples.\n## Install\nRun pip.\n", "Sells apples."),
        ("Sells apples:\n- red\n- green\n", "Sells apples:"),
        ("[ci]: https://x\n[shop]: y\n\nSells apples.\n", "Sells apples."),
        ("Use `__init__` and snake__case, 2 * 3.\n", "Use __init__ and snake__case, 2 * 3."),
        ("*Shop* sells _figs_ and **`a_b`**.\n", "Shop sells figs and a_b."),
        ("See [apples](https://x/a_(b)), ripe.\n", "See apples, ripe."),
        ("word " * 100, ("word " * 60).strip() + "…"),
    ],
)  # fmt: skip
def test_about_is_the_readmes_first_paragraph_of_prose(readme: str, about: str) -> None:
    assert _about(readme) == about


@pytest.mark.parametrize("piece", ["[", "![", "<!--", "[a](", "`", "*", "_a", "```\n"])
def test_a_hostile_readme_takes_no_time(piece: str) -> None:
    start = time.perf_counter()
    _about(piece * (64_000 // len(piece)))
    assert time.perf_counter() - start < 1  # 13 s before the patterns were bounded


def test_steps_follow_the_readme_and_keep_only_indexed_files_and_folders(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "learn"
    (root / "src" / "basics").mkdir(parents=True)
    (root / "src" / "operators").mkdir()
    (root / "docs").mkdir()
    (root / "README.md").write_text(README)
    (root / "docs" / "intro.md").write_text("# Intro\n")
    (root / "src" / "basics" / "test_variables.py").write_text("def test_x():\n    assert 1\n")
    (root / "src" / "basics" / "loops.py").write_text("def loop():\n    pass\n")
    (root / "src" / "basics" / "my file.py").write_text("X = 1\n")
    (root / "src" / "operators" / "test_add.py").write_text("def test_add():\n    assert 1 + 1 == 2\n")
    (root / "src" / "operators" / "README.md").write_text("Read [add](test_add.py) first.\n")
    wid = _open(services, root)

    out = services.start_here(wid)
    assert out["found"] and out["doc_path"] == "README.md" and not out["truncated"]
    assert [(s["label"], s["path"], s["kind"]) for s in out["steps"]] == [
        ("Variables", "src/basics/test_variables.py", "file"),
        ("Operators", "src/operators", "folder"),
        ("Loops", "src/basics/loops.py", "file"),
        ("Escaped", "src/basics/my file.py", "file"),
    ]
    assert out["steps"][0]["symbol_id"] == "py:src/basics/test_variables.py:<module>"
    assert out["steps"][1]["symbol_id"] is None

    # A folder's own README links relative to that folder.
    inner = services.start_here(wid, "src/operators/")
    assert inner["path"] == "src/operators" and inner["doc_path"] == "src/operators/README.md"
    assert inner["about"] == "Read add first."
    assert [s["path"] for s in inner["steps"]] == ["src/operators/test_add.py"]

    # No README: found is false and there are no steps.
    assert services.start_here(wid, "src/basics") == {
        "path": "src/basics", "doc_path": "src/basics/README.md", "found": False, "about": "", "source": "readme",
        "steps": [],
        "truncated": False,
    }  # fmt: skip
    with pytest.raises(CodeIthaxError, match="relative"):
        services.start_here(wid, "../x")


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_readme_reached_through_a_link_is_not_read(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("X = 1\n")
    outside = tmp_path / "outside.md"
    outside.write_text("[a](a.py)\n")
    try:
        (root / "README.md").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not allowed here")
    out = services.start_here(_open(services, root))
    assert not out["found"] and out["steps"] == []


def test_more_than_the_cap_is_truncated(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "many"
    root.mkdir()
    for i in range(102):
        (root / f"m{i}.py").write_text("X = 1\n")
    (root / "README.md").write_text("\n".join(f"[m{i}](m{i}.py)" for i in range(102)))
    wid = _open(services, root)
    out = services.start_here(wid)
    assert len(out["steps"]) == 100 and out["truncated"]
    # A 101st link to a file the index does not hold is no step, so the list is whole.
    (root / "README.md").write_text("\n".join([*(f"[m{i}](m{i}.py)" for i in range(100)), "[doc](notes.md)"]))
    whole = services.start_here(wid)
    assert len(whole["steps"]) == 100 and not whole["truncated"]


FILES = {
    "README.md": "# Tool\n\nSee [the site](https://example.com).\n",
    "tool/__init__.py": "",
    "tool/base.py": "X = 1\nY = 2\n\n\ndef again():\n    import tool.base\n",  # its own import is no use
    "tool/deep.py": "import tool.base\nfrom tool.base import X\nfrom tool.base import Y\n",
    "tool/pair.py": "from tool.once import Z\n",
    "tool/once.py": "Z = 1\n",
    "tool/cli.py": (
        "import click\nimport tool.base\nimport tool.deep\n\n\n@click.command()\ndef build():\n    pass\n"
        "\n\n@click.command()\ndef check():\n    pass\n"
    ),
    # Three commands but one import: a small script, after the application.
    "scripts/one.py": "import click\nimport tool.base\n"
    + "".join(f"\n\n@click.command()\ndef go{i}():\n    pass\n" for i in range(3)),
    "a_first.py": 'if __name__ == "__main__":\n    pass\n',
    "tests/test_tool.py": "import tool.deep\n\n\ndef test_x():\n    pass\n",
    "tests/test_more.py": "import tool.deep\n\n\ndef test_y():\n    pass\n",
    "fixtures/app/run.py": "import tool.base\nimport tool.deep\nimport tool.once\n"
    'if __name__ == "__main__":\n    pass\n',
    "made.py": "# @generated\nimport tool.base\nimport tool.deep\nimport tool.once\n"
    'if __name__ == "__main__":\n    pass\n',
}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def test_a_readme_without_steps_leaves_the_places_the_code_gives(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "tool"
    _write(root, FILES)
    wid = _open(services, root)
    out = services.start_here(wid)
    assert out["found"] and out["source"] == "code"
    # Neither the sample project, the generated file nor the tests count, as a start or as an importer.
    assert [(s["path"], s["why"]) for s in out["steps"]] == [
        ("tool/cli.py", {"kind": "cli", "name": "build", "count": 2}),
        ("scripts/one.py", {"kind": "cli", "name": "go0", "count": 3}),
        ("a_first.py", {"kind": "main", "name": "__main__", "count": 1}),
        ("tool/base.py", {"kind": "imported", "name": None, "count": 3}),
    ]
    assert out["steps"][0]["symbol_id"] == "py:tool/cli.py:<module>" and out["steps"][0]["label"] == "cli.py"
    inner = services.start_here(wid, "tool")  # only the project as a whole gets them
    assert inner["steps"] == [] and inner["source"] == "readme"

    (root / "README.md").write_text("Read [the base](tool/base.py).\n")
    linked = services.start_here(wid)
    assert linked["source"] == "readme" and [(s["path"], s["why"]) for s in linked["steps"]] == [("tool/base.py", None)]
    (root / "README.md").unlink()
    none = services.start_here(wid)
    assert not none["found"] and none["source"] == "code" and len(none["steps"]) == 4


def test_what_only_a_test_registers_is_no_start(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "web"
    app = "const express = require('express');\nconst {{ {0} }} = require('{1}');\nconst app = express();\n{2}"
    _write(
        root,
        {
            "src/handlers.js": "function list(q, r) {}\nfunction spare(q, r) {}\nmodule.exports = { list, spare };\n",
            "src/only.js": "function probe(req, res) {}\nmodule.exports = { probe };\n",
            "index.js": app.format("list", "./src/handlers", "app.get('/u', list);\n"),
            "tests/server.test.js": app.format("list, spare", "../src/handlers", "app.get('/users', spare);\n"),
            "tests/probe.test.js": app.format("probe", "../src/only", "app.get('/probe', probe);\n"),
        },
    )
    wid = _open(services, root)
    assert services.entry_points(wid)["total"] == 3
    starts = [(s["path"], s["why"]) for s in services.start_here(wid)["steps"] if s["why"]["kind"] != "imported"]
    assert starts == [("src/handlers.js", {"kind": "route", "name": "GET /u", "count": 1})]


def test_a_start_that_others_import_is_listed_once_and_three_of_each_at_most(
    tmp_path: Path, services: Services
) -> None:
    root = tmp_path / "many"
    guard = '\nif __name__ == "__main__":\n    pass\n'
    files = {f"m{i}.py": "import core, util, more\n" + ("import last\n" if i else "") + guard for i in range(4)}
    core = "import util, more, last, m0, m1\n" + guard
    _write(root, {**files, "core.py": core, "util.py": "import core\n", "more.py": "", "last.py": ""})
    steps = services.start_here(_open(services, root))["steps"]
    assert [(s["path"], s["why"]["kind"]) for s in steps] == [
        ("core.py", "main"),  # imports most; it is imported most too, and leaves the three places below to others
        ("m1.py", "main"),
        ("m2.py", "main"),
        ("more.py", "imported"),
        ("util.py", "imported"),
        ("last.py", "imported"),
    ]
