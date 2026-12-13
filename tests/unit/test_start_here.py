"""Start here: the reading order a folder's README gives (VIEW-01, ADR-80)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.services.core import Services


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
    assert [s["path"] for s in inner["steps"]] == ["src/operators/test_add.py"]

    # No README: found is false and there are no steps.
    assert services.start_here(wid, "src/basics") == {
        "path": "src/basics", "doc_path": "src/basics/README.md", "found": False, "steps": [], "truncated": False,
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
