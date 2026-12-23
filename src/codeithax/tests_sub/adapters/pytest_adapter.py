"""pytest, and unittest through pytest (TEST-01, TEST-05, TEST-08; ADR-32).

Runs ``python -m pytest`` with the project's interpreter, in the project's folder, through
``run_limited`` (allowlisted environment, time and memory limits). Our plugin is loaded with
``-p codeithax_pytest`` from its own folder on PYTHONPATH and reports collected items and results as
JSON lines; the cache plugin is off so a run leaves no ``.pytest_cache`` behind, and ``--rootdir .``
makes node ids relative to the project folder, where the run starts. An adapter: it returns
facts and never touches the store. The caller checks workspace trust first (ADR-18).
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from codeithax.lang.base import CoverageData, ObservedCall, RunOptions, SubProject, TestCase, TestResult
from codeithax.runner.limits import Limits, RunResult, run_limited

PLUGIN_DIR = Path(__file__).parent / "pytest_plugin"
_ARGS_LIMIT = 20_000
_CONFIGS = ("pytest.ini", "conftest.py", "tox.ini", "setup.cfg")


class PytestAdapter:
    framework = "pytest"

    def __init__(self, python: Path) -> None:
        self._calls: set[ObservedCall] = set()
        self._executable: CoverageData = {}
        self.python = python

    def detect(self, project: SubProject) -> bool:
        root = project.root
        if any((root / n).is_file() for n in _CONFIGS[:2]):
            return True
        if any("[tool:pytest]" in _text(root / n) or "[pytest]" in _text(root / n) for n in _CONFIGS[2:]):
            return True
        if "[tool.pytest" in _text(root / "pyproject.toml"):
            return True
        return _has_test_file(root)

    def _pytest(self, project: SubProject, args: list[str], out: Path, opts: RunOptions) -> RunResult:
        """Run pytest; when ``ids.json`` sits beside ``out``, the plugin keeps only those tests, and when
        ``coverage`` does, it measures per-test coverage into files named ``coverage*`` there."""
        cmd = [
            str(self.python),
            "-m",
            "pytest",
            "-p",
            "codeithax_pytest",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            ".",
            *args,
        ]
        return run_limited(cmd, project.root, Limits(timeout_s=opts.timeout_s), self._env(out), stop=opts.cancelled)

    def _env(self, out: Path) -> dict[str, str]:
        """The project's environment comes first: its interpreter's folder leads PATH, and VIRTUAL_ENV and
        CONDA_PREFIX name it (or nothing), never the server's own (TEST-08). Our plugin's folder is added
        before any PYTHONPATH the server was given."""
        prefix = Path(os.path.abspath(self.python)).parent.parent
        path = os.pathsep.join(p for p in (str(Path(os.path.abspath(self.python)).parent), os.environ.get("PATH")) if p)
        pythonpath = os.pathsep.join(p for p in (str(PLUGIN_DIR), os.environ.get("PYTHONPATH")) if p)
        return {
            "PATH": path,
            "PYTHONPATH": pythonpath,
            "VIRTUAL_ENV": str(prefix) if (prefix / "pyvenv.cfg").is_file() else "",
            "CONDA_PREFIX": str(prefix) if (prefix / "conda-meta").is_dir() else "",
            "CODEITHAX_PYTEST_OUT": str(out),
            "CODEITHAX_PYTEST_IDS": str(out.parent / "ids.json") if (out.parent / "ids.json").exists() else "",
            "CODEITHAX_PYTEST_COVERAGE": str(out.parent / "coverage") if (out.parent / "coverage").exists() else "",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[TestCase]:
        with tempfile.TemporaryDirectory(prefix="codeithax-pytest-") as tmp:
            out = Path(tmp) / "out.jsonl"
            res = self._pytest(project, ["--collect-only", "-q"], out, opts or RunOptions(timeout_s=120))
            lines = _read(out)
        cases = [
            TestCase(e["id"], self.framework, e["file"], e["line"], e["name"], e["params"])
            for e in lines
            if e["t"] == "item"
        ]
        for e in lines:
            if e["t"] == "error":
                file = e["id"].split("::")[0]
                cases.append(TestCase(e["id"] or file, self.framework, file, None, file, {}, e["message"]))
        if not cases and res.returncode not in (0, 5):  # 5: no tests collected
            why = "timed out" if res.timed_out else res.stderr.decode("utf-8", "replace")[-2000:]
            why = why or res.stdout.decode("utf-8", "replace")[-2000:]
            raise RuntimeError(f"pytest could not collect tests: {why}")
        return cases

    def run(
        self,
        project: SubProject,
        tests: list[TestCase],
        opts: RunOptions,
        coverage: list[dict[str, CoverageData]] | None = None,
    ) -> Iterator[TestResult]:
        """Run ``tests``, or every test of the project when the list is empty, yielding results as they come.
        A caller that stops iterating stops pytest too. With ``coverage`` (a list to fill) the run also
        measures each test's coverage; once the results are read, the list holds one map of node id to
        covered lines, or the run raised."""
        closed = threading.Event()
        user_stop = opts.cancelled

        def stop() -> bool:
            return closed.is_set() or (user_stop is not None and user_stop())

        run_opts = RunOptions(opts.timeout_s, opts.with_coverage, stop)
        if tests and not any((project.root / t.id.split("::")[0]).is_file() for t in tests):
            for t in tests:  # every chosen file is gone: nothing to run, and no reason to collect everything
                yield TestResult(t.id, "error", 0, "No result: its test file no longer exists.", None)
            return
        with tempfile.TemporaryDirectory(prefix="codeithax-pytest-") as tmp:
            out = Path(tmp) / "out.jsonl"
            out.touch()
            done: list[RunResult] = []
            failed: list[BaseException] = []

            def work() -> None:
                try:
                    done.append(self._pytest(project, args, out, run_opts))
                except Exception as e:  # the interpreter is gone, say: the caller hears of it below
                    failed.append(e)

            # Given tests are chosen by the plugin from a file of node ids, and only their files go on the
            # command line: a stale id then just gets no result instead of failing the run, an id can't be
            # read as an option, and a long selection fits a command line.
            files = sorted({t.id.split("::")[0] for t in tests if (project.root / t.id.split("::")[0]).is_file()})
            if tests:
                (Path(tmp) / "ids.json").write_text(json.dumps([t.id for t in tests]), "utf-8")
            if coverage is not None:
                (Path(tmp) / "coverage").touch()  # the plugin writes here; its presence turns coverage on
            if sum(len(f) + 1 for f in files) > _ARGS_LIMIT:  # Windows caps a command line at 32,767 characters
                files = []
            args = ["-q", "--continue-on-collection-errors", "--", *files]
            worker = threading.Thread(target=work, daemon=True)
            worker.start()
            expected = [t.id for t in tests]
            seen: set[str] = set()
            collected: set[str] = set()
            buf = b""
            try:
                with out.open("rb") as fh:
                    while True:
                        finished = not worker.is_alive()
                        *lines, buf = (buf + fh.read()).split(b"\n")  # the last piece may be half written
                        for r in filter(None, map(_line, lines)):
                            if r["t"] == "item" and not tests and r["id"] not in collected:
                                collected.add(r["id"])
                                expected.append(r["id"])  # a full run expects what it collected
                            elif r["t"] == "result":
                                seen.add(r["id"])
                                yield TestResult(r["id"], r["status"], r["duration_ms"], r["message"], r["stack"])
                        if finished:
                            break
                        time.sleep(0.05)
            finally:
                closed.set()  # a no-op once pytest has finished
                worker.join()
            if coverage is not None and not failed:
                self._calls, self._executable = set(), {}
                coverage.append(_coverage(Path(tmp), done[0] if done else None, self._calls, self._executable))
        if failed:
            raise RuntimeError(f"pytest could not start: {failed[0]}")
        res = done[0]
        tail = (res.stderr or res.stdout).decode("utf-8", "replace").strip()[-2000:]
        if not seen and not tests and res.timed_out and not expected:
            raise RuntimeError("the run was stopped or timed out before pytest collected the tests")
        if not seen and not tests and not res.timed_out and res.returncode not in (0, 5):
            raise RuntimeError(f"pytest failed (exit {res.returncode}): {tail}")
        why = "the run was stopped or timed out" if res.timed_out else f"pytest exited first (exit {res.returncode})"
        for test_id in expected:  # requested tests that did not run, a stale node id among them, get the output
            if test_id not in seen:
                seen.add(test_id)
                yield TestResult(test_id, "error", 0, f"No result: {why}.", None if res.timed_out else tail or None)

    def observed_calls(self, project: SubProject) -> list[ObservedCall]:
        """The calls between project functions that the last coverage run saw (ADR-35)."""
        return sorted(self._calls, key=lambda c: (c.caller_file, c.line, c.callee_file, c.callee_line, c.callee_name))

    def executable_lines(self, project: SubProject) -> CoverageData:
        """The statement lines of each project file the last coverage run measured, as coverage.py counts
        them: the lines a test could reach (TEST-07, ADR-39)."""
        return {path: list(lines) for path, lines in self._executable.items()}

    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None:
        """The lines one test runs (TEST-03); None when it did not run."""
        return (self.batch_coverage(project, [test], opts) or {}).get(test.id)

    def batch_coverage(
        self, project: SubProject, tests: list[TestCase], opts: RunOptions
    ) -> dict[str, CoverageData] | None:
        """Every test's covered lines from one run of ``tests`` (all when empty) with coverage.py's
        dynamic contexts: {node id: {file: [lines]}}, a test that ran but reached no project code
        mapping to {}. Needs coverage.py in the project's environment; without it, or when pytest wrote
        no coverage (it was stopped), raises RuntimeError. A test file's own lines are left out."""
        found: list[dict[str, CoverageData]] = []
        ran: list[str] = []
        for r in self.run(project, tests, opts, coverage=found):
            if (r.message or "").startswith("No result"):
                continue
            ran.append(r.test_id)
            if opts.on_test is not None:
                opts.on_test()
        per_test: dict[str, CoverageData] = {t: {} for t in ran}
        if found:
            per_test.update({t: c for t, c in found[0].items() if t in per_test})
        return per_test


def _text(p: Path) -> str:
    try:
        return p.read_text("utf-8", "replace") if p.is_file() else ""
    except OSError:
        return ""


_SKIP = {"node_modules", "venv", "env", "site-packages", "__pycache__", "build", "dist"}


def _has_test_file(root: Path) -> bool:
    """A ``test_*.py`` or ``*_test.py`` outside hidden folders, environments and dependencies."""
    for here, dirs, files in os.walk(root):
        if any((f.startswith("test_") and f.endswith(".py")) or f.endswith("_test.py") for f in files):
            return True
        dirs[:] = [
            d for d in dirs if not d.startswith(".") and d not in _SKIP and not (Path(here, d) / "pyvenv.cfg").exists()
        ]
    return False


def _line(raw: bytes | str) -> dict[str, Any] | None:
    """One record, or None for a line two pytest-xdist workers wrote into each other."""
    try:
        r = json.loads(raw)
    except ValueError:
        return None
    return r if isinstance(r, dict) and "t" in r and "id" in r else None


def _read(out: Path) -> list[dict[str, Any]]:
    """The records of a finished pytest, each item once (every xdist worker collects them all)."""
    if not out.is_file():
        return []
    seen: set[tuple[str, str]] = set()
    found = []
    for r in map(_line, out.read_text("utf-8").splitlines()):
        if r is not None and (r["t"], r["id"]) not in seen:
            seen.add((r["t"], r["id"]))
            found.append(r)
    return found


def _coverage(
    folder: Path,
    res: RunResult | None = None,
    calls: set[ObservedCall] | None = None,
    executable: CoverageData | None = None,
) -> dict[str, CoverageData]:
    """Merge what each pytest process wrote (one file, or one per xdist worker), add the calls each saw
    to ``calls`` and the statement lines of each measured file to ``executable``. With none written, the
    error says how pytest ended (a broken conftest, a usage error, a coverage.py too old to load)."""
    merged: dict[str, CoverageData] = {}
    files = [f for f in folder.glob("coverage*") if f.stat().st_size]
    if not files:
        why = "the run was stopped or timed out" if res is None or res.timed_out else f"exit {res.returncode}"
        tail = "" if res is None else (res.stderr or res.stdout).decode("utf-8", "replace").strip()[-2000:]
        raise RuntimeError(f"pytest wrote no coverage ({why}){': ' + tail if tail else ''}")
    for f in files:
        try:
            data = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise RuntimeError(f"unreadable coverage from pytest: {e}") from e
        if "error" in data:
            raise RuntimeError(str(data["error"]))
        for row in data.get("calls", []):
            if calls is not None and isinstance(row, list) and len(row) == 7:
                calls.add(
                    ObservedCall(
                        str(row[0]), int(row[1]), str(row[2]), int(row[3]), str(row[4]), int(row[5]), str(row[6])
                    )
                )
        for path, lines in data.get("executable", {}).items():
            if executable is not None and isinstance(lines, list):
                executable[str(path)] = sorted(set(executable.get(str(path), [])) | {int(n) for n in lines})
        for test_id, by_file in data.get("tests", {}).items():
            into = merged.setdefault(test_id, {})
            for path, lines in by_file.items():
                into[path] = sorted(set(into.get(path, [])) | set(lines))
    return merged
