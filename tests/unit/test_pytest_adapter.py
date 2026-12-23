"""The pytest adapter and the project-interpreter finder (TEST-01, TEST-05, TEST-08; ADR-32)."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestAdapter as Adapter
from codeithax.lang.base import TestCase as Case
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter
from codeithax.tests_sub.python_env import _ours, find_python
from conftest import make_venv

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script")


def venv_python(root: Path) -> Path:
    return root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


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


def make_project(root: Path) -> Path:
    root.mkdir()
    (root / "calc.py").write_text(CALC)
    (root / "test_calc.py").write_text(TESTS)
    (root / "test_broken.py").write_text("def test_x(:\n")
    (root / "conftest.py").write_text("")
    make_venv(root)
    return root


def test_find_python_prefers_the_project_venv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    py = make_venv(tmp_path)
    env = find_python(tmp_path)
    assert env is not None and env.python == py and env.how == "venv"
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    assert find_python(tmp_path / "nothing") is None


@posix_only
def test_find_python_never_picks_code_ithax_own_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    own = tmp_path / "own"  # the server's venv, first on PATH and active, as under `uv run`
    own_py = make_venv(own)
    other = tmp_path / "usr" / "bin"
    other.mkdir(parents=True)
    (other / "python3").symlink_to(own_py)  # resolves into our venv, but is another environment's path
    monkeypatch.setattr(sys, "prefix", str(own / ".venv"))
    monkeypatch.setenv("PATH", os.pathsep.join([str(own / ".venv" / "bin"), str(other)]))
    monkeypatch.setenv("VIRTUAL_ENV", str(own / ".venv"))
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    project = tmp_path / "proj"
    project.mkdir()
    env = find_python(project)
    assert env is not None and env.python == other / "python3" and env.how == "path"
    monkeypatch.setenv("PATH", str(own / ".venv" / "bin"))
    assert find_python(project) is None


def test_detect_ignores_tests_inside_environments_and_hidden_folders(tmp_path: Path) -> None:
    for rel in (".venv/lib/site/pkg/tests/test_x.py", "env2/lib/a/b/c/d/e/f/test_y.py", "node_modules/m/test_z.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("")
    (tmp_path / "env2" / "pyvenv.cfg").write_text("")
    adapter = PytestAdapter(Path(sys.executable))
    assert not adapter.detect(SubProject(tmp_path, ".", "python"))
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "calc_test.py").write_text("")
    assert adapter.detect(SubProject(tmp_path, ".", "python"))


def test_discover_and_run(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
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


def test_results_stream_and_a_stopped_run_reports_the_rest(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "test_slow.py").write_text(
        "import time\n\n\ndef test_quick():\n    pass\n\n\ndef test_slow():\n    time.sleep(60)\n"
    )
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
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


def test_one_result_per_test_and_stopping_early_stops_pytest(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "test_teardown.py").write_text(
        "import pytest\n\n\n@pytest.fixture\ndef res():\n    yield 1\n    raise RuntimeError('cleanup')\n\n\n"
        "def test_uses(res):\n    assert res == 1\n"
    )
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
    got = list(adapter.run(project, [Case("test_teardown.py::test_uses", "pytest", "test_teardown.py")], RunOptions()))
    assert [(r.test_id, r.status) for r in got] == [("test_teardown.py::test_uses", "error")]
    assert "cleanup" in (got[0].message or "")

    pid = tmp_path / "pid"
    slow = (
        "import os\nimport time\n\n\ndef test_quick():\n    pass\n\n\ndef test_slow():\n"
        f"    open({str(pid)!r}, 'w').write(str(os.getpid()))\n    time.sleep(60)\n"
    )
    (root / "test_slow.py").write_text(slow)
    tests = [Case(f"test_slow.py::{n}", "pytest", "") for n in ("test_quick", "test_slow")]
    it = adapter.run(project, tests, RunOptions(timeout_s=120))
    assert next(it).status == "passed"
    deadline = time.monotonic() + 30
    while not pid.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    it.close()  # the caller stops early: the generator stops pytest and waits for it to end
    try:  # Windows ends a killed process a moment later; it is still gone well before the 60 s sleep
        psutil.Process(int(pid.read_text())).wait(timeout=10)
    except psutil.NoSuchProcess:
        pass
    assert not psutil.pid_exists(int(pid.read_text()))


@posix_only
def test_a_failed_run_is_an_error_and_runs_in_the_project_environment(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
    seen = tmp_path / "env.txt"
    (root / "test_env.py").write_text(
        "import os\n\n\ndef test_env():\n    first = os.environ['PATH'].split(os.pathsep)[0]\n"
        f"    open({str(seen)!r}, 'w').write(os.environ['VIRTUAL_ENV'] + '|' + first)\n"
    )
    got = list(adapter.run(project, [Case("test_env.py::test_env", "pytest", "")], RunOptions()))
    assert [r.status for r in got] == ["passed"]
    venv, first = seen.read_text().split("|")
    assert venv == str(root / ".venv") and first == str(root / ".venv" / "bin")

    (root / "conftest.py").write_text("import not_a_module_anywhere\n")
    with pytest.raises(RuntimeError, match="not_a_module_anywhere"):
        list(adapter.run(project, [], RunOptions()))

    bare = tmp_path / "bare"  # an environment without pytest
    bare.mkdir()
    (bare / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    (bare / "python").chmod(0o755)
    with pytest.raises(RuntimeError, match="No module named pytest"):
        list(PytestAdapter(bare / "python").run(project, [], RunOptions()))
    with pytest.raises(RuntimeError, match="could not start"):
        list(PytestAdapter(tmp_path / "gone" / "python").run(project, [], RunOptions()))


def test_a_stale_or_odd_test_id_gets_its_own_error(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
    tests = [
        Case("test_calc.py::test_add", "pytest", ""),
        Case("test_calc.py::test_gone", "pytest", ""),  # renamed since discovery
        Case("--rootdir=/", "pytest", ""),  # never read as an option
    ]
    got = {r.test_id: r for r in adapter.run(project, tests, RunOptions())}
    assert got["test_calc.py::test_add"].status == "passed"
    assert got["test_calc.py::test_gone"].status == "error" and got["--rootdir=/"].status == "error"
    assert len(got) == 3  # only what was asked: the rest of test_calc.py did not run


def test_a_teardown_error_keeps_the_test_failure(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "test_both.py").write_text(
        "import pytest\n\n\n@pytest.fixture\ndef res():\n    yield 1\n    raise RuntimeError('cleanup')\n\n\n"
        "def test_uses(res):\n    assert res == 2, 'wrong value'\n"
    )
    adapter = PytestAdapter(venv_python(root))
    (got,) = adapter.run(SubProject(root, ".", "python"), [Case("test_both.py::test_uses", "pytest", "")], RunOptions())
    assert got.status == "error" and "wrong value" in (got.message or "") and "cleanup" in (got.message or "")


def test_an_environment_below_ours_is_not_ours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "conda"
    (base / "envs" / "proj" / "bin").mkdir(parents=True)
    (base / "bin").mkdir()
    monkeypatch.setattr(sys, "prefix", str(base))
    monkeypatch.setattr(sys, "executable", str(base / "bin" / "python"))
    assert _ours(base / "bin" / "python3") and _ours(base / "python.exe")
    assert not _ours(base / "envs" / "proj" / "bin" / "python")


def test_a_full_run_stopped_before_collection_is_an_error(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    adapter = PytestAdapter(venv_python(root))
    with pytest.raises(RuntimeError, match="before pytest collected"):
        list(adapter.run(SubProject(root, ".", "python"), [], RunOptions(cancelled=lambda: True)))


def test_an_xdist_worker_writes_no_results(tmp_path: Path) -> None:
    """Under pytest-xdist the controller writes each result; a worker (a config with ``workerinput``)
    writes none, or every test would be reported twice."""
    root = make_project(tmp_path / "p")
    (root / "conftest.py").write_text(
        "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_configure(config):\n"
        "    config.workerinput = {'workerid': 'gw0'}\n"
    )
    adapter = PytestAdapter(venv_python(root))
    got = list(
        adapter.run(SubProject(root, ".", "python"), [Case("test_calc.py::test_add", "pytest", "")], RunOptions())
    )
    assert [(r.status, (r.message or "").startswith("No result")) for r in got] == [("error", True)]
    (root / "conftest.py").write_text("")
    got = list(
        adapter.run(SubProject(root, ".", "python"), [Case("test_calc.py::test_add", "pytest", "")], RunOptions())
    )
    assert [r.status for r in got] == ["passed"]


def test_a_chosen_run_that_fails_as_a_whole_reports_each_test(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "conftest.py").write_text("import not_a_module_anywhere\n")
    adapter = PytestAdapter(venv_python(root))
    tests = [Case("test_calc.py::test_add", "pytest", ""), Case("test_calc.py::test_fail", "pytest", "")]
    got = list(adapter.run(SubProject(root, ".", "python"), tests, RunOptions()))
    assert [r.status for r in got] == ["error", "error"]
    assert all("not_a_module_anywhere" in (r.stack or "") for r in got)


def test_a_long_selection_runs_only_the_chosen_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import codeithax.tests_sub.adapters.pytest_adapter as mod

    monkeypatch.setattr(mod, "_ARGS_LIMIT", 0)  # every selection is "too long" for the command line
    root = make_project(tmp_path / "p")
    adapter = PytestAdapter(venv_python(root))
    tests = [Case("test_calc.py::test_add", "pytest", ""), Case("test_calc.py::TestCalc::test_zero", "pytest", "")]
    got = {r.test_id: r.status for r in adapter.run(SubProject(root, ".", "python"), tests, RunOptions())}
    assert got == {"test_calc.py::test_add": "passed", "test_calc.py::TestCalc::test_zero": "passed"}


SHAPES = """from calc import add


def double(x):
    return add(x, x)


def unused():
    return 0
"""


def test_per_test_coverage_from_one_run(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "shapes.py").write_text(SHAPES)
    (root / "test_shapes.py").write_text(
        "import pytest\nfrom shapes import double\n\n\n@pytest.fixture\ndef two():\n    return double(1)\n\n\n"
        "def test_double(two):\n    assert two == 2\n\n\ndef test_three(three):\n    assert three == 3\n"
    )
    (root / "conftest.py").write_text("import pytest\n\n\n@pytest.fixture\ndef three():\n    return 3\n")
    (root / "tests").mkdir()
    (root / "tests" / "helpers.py").write_text("def one():\n    return 1\n")
    (root / "test_helped.py").write_text(
        "import sys\nsys.path.insert(0, 'tests')\nfrom helpers import one\n\n\ndef test_one():\n    assert one() == 1\n"
    )
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
    got = adapter.batch_coverage(project, [], RunOptions())
    assert got is not None
    assert got["test_calc.py::test_add"] == {"calc.py": [2]}  # `def add` ran at import time: no test's
    assert got["test_calc.py::TestCalc::test_later"] == {}  # skipped: ran no project code
    # A fixture's code counts for the test that used it; test files are never in the coverage.
    assert got["test_shapes.py::test_double"] == {"calc.py": [2], "shapes.py": [5]}
    assert got["test_shapes.py::test_three"] == {}  # a conftest fixture is test code
    assert got["test_helped.py::test_one"] == {}  # so is a helper under tests/
    assert "test_broken.py" not in got and not (root / ".coverage").exists()
    # What a test could reach (ADR-39): coverage.py's statements less the lines that ran at import time
    # (`def`, `from`), per measured project file; test code and helpers under tests/ are left out.
    assert adapter.executable_lines(project) == {"calc.py": [2], "shapes.py": [5, 9]}
    # The same run saw the calls between project functions (ADR-35), test code included, each side named
    # by its code's file, first line (decorators included) and name; nothing from the environment,
    # pytest or the standard library (whose frozen modules have no file).
    calls = {(c.caller_file, c.caller_line, c.caller_name, c.line, c.callee_file, c.callee_line, c.callee_name)
             for c in adapter.observed_calls(project)}  # fmt: skip
    assert ("shapes.py", 4, "double", 5, "calc.py", 1, "add") in calls
    assert ("test_shapes.py", 5, "two", 7, "shapes.py", 4, "double") in calls  # a fixture, from its decorator
    assert ("test_calc.py", 5, "test_add", 6, "calc.py", 1, "add") in calls  # a test's own call
    assert all(not c[0].startswith((".venv", "<")) and not c[4].startswith((".venv", "<")) for c in calls)
    assert {c[0] for c in calls} | {c[4] for c in calls} <= {
        "calc.py", "shapes.py", "test_calc.py", "test_shapes.py", "conftest.py", "test_helped.py", "tests/helpers.py"
    }  # fmt: skip
    double = Case("test_shapes.py::test_double", "pytest", "test_shapes.py")
    assert adapter.run_with_coverage(project, double, RunOptions()) == {"calc.py": [2], "shapes.py": [5]}
    nope = Case("test_calc.py::nope", "pytest", "test_calc.py")
    assert adapter.run_with_coverage(project, nope, RunOptions()) is None
    assert isinstance(adapter, Adapter)


def test_coverage_needs_coverage_py_in_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_project(tmp_path / "p")
    block = tmp_path / "block" / "coverage"
    block.mkdir(parents=True)
    (block / "__init__.py").write_text("raise ImportError('not here')\n")  # found first on PYTHONPATH
    monkeypatch.setenv("PYTHONPATH", str(block.parent))
    adapter = PytestAdapter(venv_python(root))
    with pytest.raises(RuntimeError, match=r"coverage\.py is not installed"):
        adapter.batch_coverage(SubProject(root, ".", "python"), [], RunOptions())
    monkeypatch.delenv("PYTHONPATH")
    (root / "conftest.py").write_text("import not_a_module_anywhere\n")  # pytest stops before the plugin starts
    with pytest.raises(RuntimeError, match=r"(?s)wrote no coverage \(exit \d+\): .*not_a_module_anywhere"):
        adapter.batch_coverage(SubProject(root, ".", "python"), [], RunOptions())


def test_multi_line_statements_count_on_their_first_line(tmp_path: Path) -> None:
    """A statement over several lines ran when any of its lines ran, and counts on its first line, as
    coverage.py's statements do: per-test lines and statement lines share one line space (ADR-39)."""
    root = make_project(tmp_path / "p")
    (root / "test_broken.py").unlink()
    (root / "multi.py").write_text(
        "def f(a, b):\n    if (\n        a\n        and b\n    ):\n        return g(\n            1,\n        )\n"
        "    return 0\n\n\ndef g(x):\n    return x\n"
    )
    (root / "test_multi.py").write_text("from multi import f\n\n\ndef test_f():\n    assert f(1, 2) == 1\n")
    project = SubProject(root, ".", "python")
    adapter = PytestAdapter(venv_python(root))
    got = adapter.batch_coverage(project, [Case("test_multi.py::test_f", "pytest", "test_multi.py")], RunOptions())
    assert got is not None and got["test_multi.py::test_f"] == {"multi.py": [2, 6, 13]}
    assert adapter.executable_lines(project)["multi.py"] == [2, 6, 9, 13]  # only `return 0` is left


def test_coverage_of_xdist_workers_is_merged(tmp_path: Path) -> None:
    from codeithax.tests_sub.adapters.pytest_adapter import _coverage

    (tmp_path / "coverage").write_text("")  # the controller ran no test
    (tmp_path / "coverage.gw0").write_text(
        '{"tests": {"t.py::a": {"m.py": [2, 3]}}, "executable": {"m.py": [2, 3, 5]}}'
    )
    (tmp_path / "coverage.gw1").write_text(
        '{"tests": {"t.py::b": {"m.py": [3]}, "t.py::a": {"m.py": [1]}}, "executable": {"m.py": [1, 3], "n.py": [4]}}'
    )
    executable: dict[str, list[int]] = {}
    assert _coverage(tmp_path, executable=executable) == {"t.py::a": {"m.py": [1, 2, 3]}, "t.py::b": {"m.py": [3]}}
    assert executable == {"m.py": [1, 2, 3, 5], "n.py": [4]}  # each worker's statement lines, joined
    (tmp_path / "coverage.gw1").write_text('{"error": "coverage.py is not installed"}')
    with pytest.raises(RuntimeError, match="not installed"):
        _coverage(tmp_path)
    for f in tmp_path.glob("coverage*"):
        f.write_text("")
    with pytest.raises(RuntimeError, match="wrote no coverage"):
        _coverage(tmp_path)


def test_a_module_with_doctests_is_still_code_under_test(tmp_path: Path) -> None:
    root = make_project(tmp_path / "p")
    (root / "test_broken.py").unlink()
    (root / "calc.py").write_text('def add(a, b):\n    """>>> add(1, 1)\n    2\n    """\n    return a + b\n')
    (root / "pytest.ini").write_text("[pytest]\naddopts = --doctest-modules\n")
    got = PytestAdapter(venv_python(root)).batch_coverage(SubProject(root, ".", "python"), [], RunOptions())
    assert got is not None and got["test_calc.py::test_add"] == {"calc.py": [5]}
    assert got["calc.py::calc.add"] == {"calc.py": [5]}  # the doctest ran add too


def test_only_tests_that_ran_count_as_measured(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "pytest.ini").write_text("[pytest]\naddopts = -x\n")
    (root / "test_stop.py").write_text(
        "def test_a(): ...\n\n\ndef test_b():\n    assert False\n\n\ndef test_c(): ...\n"
    )
    make_venv(root)
    told: list[int] = []
    opts = RunOptions(on_test=lambda: told.append(1))
    got = PytestAdapter(venv_python(root)).batch_coverage(SubProject(root, ".", "python"), [], opts)
    assert set(got or {}) == {"test_stop.py::test_a", "test_stop.py::test_b"}  # -x: test_c never ran
    assert len(told) == 2
