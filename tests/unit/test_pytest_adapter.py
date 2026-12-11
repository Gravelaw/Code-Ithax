"""The pytest adapter and the project-interpreter finder (TEST-01, TEST-05, TEST-08; ADR-32)."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestAdapter as Adapter
from codeithax.lang.base import TestCase as Case
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter
from codeithax.tests_sub.python_env import find_python

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake venv is a shell script")

CALC = "def add(a, b):\n    return a + b\n"
TESTS = """import pytest
from calc import add


def test_add():
    assert add(1, 2) == 3


def test_fail():
    assert add(1, 1) == 3, "one and one"


@pytest.mark.parametrize("n", [1, 2])
def test_param(n):
    assert add(n, 0) == n


class TestCalc:
    def test_zero(self):
        assert add(0, 0) == 0

    @pytest.mark.skip(reason="later")
    def test_later(self):
        pass
"""


def make_venv(root: Path) -> Path:
    """A project venv whose python is this interpreter (which has pytest), as a wrapper script."""
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "pyvenv.cfg").write_text("home = /usr\n")
    py = root / ".venv" / "bin" / "python"
    py.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    py.chmod(0o755)
    return py


def make_project(root: Path) -> Path:
    root.mkdir()
    (root / "calc.py").write_text(CALC)
    (root / "test_calc.py").write_text(TESTS)
    (root / "test_broken.py").write_text("def test_x(:\n")
    (root / "conftest.py").write_text("")
    make_venv(root)
    return root


@posix_only
def test_find_python_prefers_the_project_venv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    py = make_venv(tmp_path)
    env = find_python(tmp_path)
    assert env is not None and env.python == py and env.how == "venv"
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    assert find_python(tmp_path / "nothing") is None  # never Code-Ithax's own interpreter


@posix_only
def test_discover_and_run(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(root / ".venv" / "bin" / "python")
    assert isinstance(adapter, Adapter) and adapter.detect(project)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert not adapter.detect(SubProject(empty, ".", "python"))

    cases = {c.id: c for c in adapter.discover(project)}
    assert set(cases) == {
        "test_calc.py::test_add",
        "test_calc.py::test_fail",
        "test_calc.py::test_param[1]",
        "test_calc.py::test_param[2]",
        "test_calc.py::TestCalc::test_zero",
        "test_calc.py::TestCalc::test_later",
        "test_broken.py",
    }
    add = cases["test_calc.py::test_add"]
    assert (add.file, add.line, add.name, add.error) == ("test_calc.py", 5, "test_add", None)
    assert cases["test_calc.py::test_param[2]"].params == {"n": "2"}
    assert "SyntaxError" in (cases["test_broken.py"].error or "")
    assert not (root / ".pytest_cache").exists() and not (root / "__pycache__").exists()

    every = {r.test_id: r for r in adapter.run(project, [], RunOptions(timeout_s=120))}
    assert {k: r.status for k, r in every.items()} == {
        "test_calc.py::test_add": "passed",
        "test_calc.py::test_fail": "failed",
        "test_calc.py::test_param[1]": "passed",
        "test_calc.py::test_param[2]": "passed",
        "test_calc.py::TestCalc::test_zero": "passed",
        "test_calc.py::TestCalc::test_later": "skipped",
    }  # the broken file does not stop the rest
    fail = every["test_calc.py::test_fail"]
    assert "one and one" in (fail.message or "") and "assert" in (fail.stack or "")
    one = list(adapter.run(project, [Case("test_calc.py::test_add", "pytest", "test_calc.py")], RunOptions()))
    assert [(r.test_id, r.status) for r in one] == [("test_calc.py::test_add", "passed")]


@posix_only
def test_results_stream_and_a_stopped_run_reports_the_rest(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "test_slow.py").write_text(
        "import time\n\n\ndef test_quick():\n    pass\n\n\ndef test_slow():\n    time.sleep(60)\n"
    )
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(root / ".venv" / "bin" / "python")
    stop = threading.Event()
    tests = [Case(f"test_slow.py::{n}", "pytest", "test_slow.py") for n in ("test_quick", "test_slow")]
    start = time.monotonic()
    got = []
    for r in adapter.run(project, tests, RunOptions(timeout_s=120, cancelled=stop.is_set)):
        got.append((r.test_id, r.status, r.message))
        stop.set()  # the first result arrived while pytest still runs: stop the rest
    assert got[0][:2] == ("test_slow.py::test_quick", "passed")
    assert got[1][:2] == ("test_slow.py::test_slow", "error") and "stopped or timed out" in (got[1][2] or "")
    assert time.monotonic() - start < 30
