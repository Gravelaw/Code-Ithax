"""GoogleTest, Catch2 and CTest TestAdapters (TEST-01, TEST-03, TEST-05; ADR-32).

`run_limited` is replaced by a fake that answers like the real tools, with the reports recorded in
tests/fixtures/cpp_tests/reports (their /tmp/cs paths moved to the test's project folder), and
records each call. The last test builds and runs the fixture project for real when CMake, clang,
GoogleTest and Catch2's amalgamated sources are at hand.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestAdapter as Contract
from codeithax.lang.base import TestCase as Case
from codeithax.runner.limits import RunResult
from codeithax.tests_sub.cpp import ADAPTERS, Catch2Adapter, CTestAdapter, GoogleTestAdapter, adapters

FIXTURES = Path(__file__).parent.parent / "fixtures" / "cpp_tests"
REPORTS = FIXTURES / "reports"


class Fake:
    """Stands in for run_limited: answers each tool from the recorded reports."""

    def __init__(self, root: Path, gtest_run: str = "gtest-run.json") -> None:
        self.root, self.gtest_run = root, gtest_run
        self.calls: list[dict[str, Any]] = []
        self.profile = True  # coverage runs write an LLVM profile (else gcov data)
        self.crash = False  # the test executables die before writing a report
        self.edit: Callable[[dict[str, Any]], None] | None = None  # changes the CTest listing
        self.slow_probe: str | bool = False  # the Catch2 probe hits a limit: "time" or "memory"

    @property
    def runs(self) -> list[dict[str, Any]]:
        """The calls other than CTest's listing (read again before every run)."""
        return [c for c in self.calls if c["cmd"][1:] != ["--show-only=json-v1"]]

    def text(self, name: str) -> bytes:
        root = self.root.as_posix().encode()  # GoogleTest writes "\/" in its JSON
        return (
            (REPORTS / name).read_bytes().replace(b"\\/tmp\\/cs", root.replace(b"/", b"\\/")).replace(b"/tmp/cs", root)
        )

    def __call__(
        self, cmd: list[str], cwd: Path, limits: Any = None, env: Any = None, stop: Callable[[], bool] | None = None
    ) -> RunResult:
        self.calls.append(
            {
                "cmd": cmd,
                "cwd": cwd,
                "env": env,
                "stop": stop,
                "timeout": limits.timeout_s,
                "out": limits.max_output_bytes,
            }
        )
        prog, args = Path(cmd[0]).name, cmd[1:]
        if prog == "ctest" and args == ["--show-only=json-v1"]:
            listing = json.loads(self.text("ctest-list.json"))
            if self.edit is not None:
                self.edit(listing)
            return RunResult(0, json.dumps(listing).encode(), b"")
        if prog == "ctest":
            if env and "LLVM_PROFILE_FILE" in env:
                self._coverage(env)
            Path(args[args.index("--output-junit") + 1]).write_bytes(self.text("ctest-run.xml"))
            return RunResult(8, b"", b"")
        if prog == "llvm-profdata":
            return RunResult(0, b"", b"")
        if prog == "llvm-cov":
            return RunResult(0, self.text("llvm-adds.lcov")[: limits.max_output_bytes], b"")
        if prog == "gcov":
            return RunResult(0, self.text("gcov-adds.json"), b"")
        if env and "LLVM_PROFILE_FILE" in env:
            self._coverage(env)
        out = next((a.split(":", 1)[1] for a in args if a.startswith("--gtest_output=json:")), None)
        if prog == "calc_gtest" and out:
            if not self.crash:
                Path(out).write_bytes(self.text("gtest-list.json" if "--gtest_list_tests" in args else self.gtest_run))
            return RunResult(0 if "--gtest_list_tests" in args else 1, b"", b"")
        if prog == "calc_catch" and self.slow_probe:
            return RunResult(
                None, b"", b"", timed_out=self.slow_probe == "time", killed_for_memory=self.slow_probe == "memory"
            )
        if prog == "calc_catch" and "--list-tests" in args:
            return RunResult(0, self.text("catch-list.json"), b"")
        if prog == "calc_catch" and any(a.startswith("json::out=") for a in args):
            target = next(a for a in args if a.startswith("json::out="))[len("json::out=") :]
            if not self.crash:
                Path(target).write_bytes(self.text("catch-run.json"))
            return RunResult(42, b"", b"")
        return RunResult(1, b"", b"error: unknown option")  # Catch2 refuses --gtest_* options

    def _coverage(self, env: dict[str, str]) -> None:
        if self.profile:
            Path(env["LLVM_PROFILE_FILE"].replace("%p", "1")).write_bytes(b"profile")
            return
        data = Path(env["GCOV_PREFIX"] + (self.root / "build/CMakeFiles/calc.dir/src/calc.cpp.gcda").as_posix())
        data.parent.mkdir(parents=True, exist_ok=True)
        data.write_bytes(b"gcda")


@pytest.fixture
def project(tmp_path: Path) -> SubProject:
    root = tmp_path / "cs"
    build = root / "build"
    (build / "CMakeFiles/calc.dir/src").mkdir(parents=True)
    for name in ("compile_commands.json", "CTestTestfile.cmake", "calc_gtest", "calc_catch"):
        (build / name).write_text("[]" if name.endswith(".json") else "x")
    (build / "CMakeFiles/calc.dir/src/calc.cpp.gcno").write_bytes(b"gcno")
    adapters._PROBES.clear()
    return SubProject(root, ".", "cmake")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, project: SubProject) -> Fake:
    f = Fake(project.root)
    monkeypatch.setattr(adapters, "run_limited", f)
    monkeypatch.setattr(adapters, "_tool", lambda name: name)
    monkeypatch.setattr(adapters.shutil, "which", lambda name: name)
    return f


def test_the_adapters_meet_the_contract(tmp_path: Path) -> None:
    assert [a().framework for a in ADAPTERS] == ["googletest", "catch2", "ctest"]
    assert all(isinstance(a(tmp_path), Contract) for a in ADAPTERS)


def test_detect_needs_a_cmake_build_folder_with_tests(project: SubProject, tmp_path: Path) -> None:
    assert all(a(project.root).detect(project) for a in ADAPTERS)
    assert not GoogleTestAdapter().detect(SubProject(project.root, ".", "node"))
    (project.root / "build" / "CTestTestfile.cmake").unlink()
    assert not CTestAdapter().detect(project)
    with pytest.raises(RuntimeError, match="no CMake build folder"):
        GoogleTestAdapter().discover(project)


def test_discover_sorts_executables_between_the_frameworks(fake: Fake, project: SubProject) -> None:
    stop = lambda: False  # noqa: E731
    opts = RunOptions(timeout_s=7, cancelled=stop)
    g = GoogleTestAdapter(project.root).discover(project, opts)
    assert [c.id for c in g][:2] == ["build/calc_gtest::Calc.Adds", "build/calc_gtest::Calc.DividesBadly"]
    assert (g[0].file, g[0].line, g[0].framework) == ("tests/calc_gtest.cpp", 4, "googletest")
    c = Catch2Adapter(project.root).discover(project, opts)
    assert [x.id for x in c] == [
        "build/calc_catch::adds two numbers",
        "build/calc_catch::divides by zero",
        "build/calc_catch::skips for now",
        "build/calc_catch::throws unexpectedly",
    ]
    t = CTestAdapter(project.root).discover(project, opts)
    assert [x.id for x in t] == ["ctest::plain_ok"]  # the others run GoogleTest or Catch2 executables
    assert (t[0].file, t[0].line) == ("CMakeLists.txt", 16)
    # Every command ran in the build folder with the limits and the stop signal asked for.
    assert {call["cwd"] for call in fake.calls} == {project.root / "build"}
    assert {call["timeout"] for call in fake.calls} <= {7}
    assert all(call["stop"] is stop for call in fake.calls)
    # Each executable was probed once (GoogleTest options first) and the probe is kept.
    probes = [call["cmd"][1:] for call in fake.calls if Path(call["cmd"][0]).name == "calc_catch"]
    assert probes[0][0] == "--gtest_list_tests" and probes[1][0] == "--list-tests"
    assert len(probes) == 3  # two probes, then the listing


def test_run_yields_one_result_per_asked_test(fake: Fake, project: SubProject) -> None:
    opts = RunOptions(timeout_s=9)
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project, opts)
    fake.calls.clear()
    results = list(g.run(project, cases[:2], opts))
    assert [(r.test_id, r.status) for r in results] == [(cases[0].id, "passed"), (cases[1].id, "failed")]
    (call,) = fake.runs
    assert call["cmd"][1] == "--gtest_filter=Calc.Adds:Calc.DividesBadly"
    assert Path(call["cmd"][0]) == project.root / "build" / "calc_gtest"
    everything = list(g.run(project, [], opts))  # discovered afresh, then the whole executable
    assert len(everything) == 7 and {r.status for r in everything} == {"passed", "failed", "skipped"}
    assert not any(a.startswith("--gtest_filter") for a in fake.calls[-1]["cmd"])
    c = Catch2Adapter(project.root)
    statuses = [r.status for r in c.run(project, [], opts)]
    assert statuses == ["passed", "failed", "skipped", "failed"]
    t = CTestAdapter(project.root)
    (only,) = t.run(project, [], opts)
    assert (only.test_id, only.status) == ("ctest::plain_ok", "passed")
    assert fake.calls[-1]["cmd"][1:3] == ["-R", "^(plain_ok)$"]


def test_a_crashed_executable_gives_errors_never_passes(fake: Fake, project: SubProject) -> None:
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    fake.crash = True
    results = list(g.run(project, cases[:3], RunOptions()))
    assert [r.status for r in results] == ["error"] * 3
    assert "wrote no report" in (results[0].message or "")
    assert [r.status for r in Catch2Adapter(project.root).run(project, [], RunOptions())] == ["error"] * 4
    # A broken test (an executable that could not list its tests) is an error at once, and is not run.
    broken = Case("build/x", "googletest", "build/x", None, "build/x", {"executable": "build/x"}, "listing failed")
    assert [(r.status, r.message) for r in g.run(project, [broken], RunOptions())] == [("error", "listing failed")]


def test_an_executable_that_cannot_list_is_a_broken_test(fake: Fake, project: SubProject) -> None:
    fake.crash = True  # the listing writes nothing
    (case,) = GoogleTestAdapter(project.root).discover(project)
    assert (case.id, case.file, case.error is not None) == ("build/calc_gtest", "build/calc_gtest", True)


def test_coverage_of_one_test_from_an_llvm_profile(fake: Fake, project: SubProject) -> None:
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    fake.calls.clear()
    fake.gtest_run = "gtest-one.json"
    assert g.run_with_coverage(project, cases[0], RunOptions()) == {"src/calc.cpp": [4, 5, 6]}
    assert g.executable_lines(project) == {"src/calc.cpp": [4, 5, 6, 8, 9, 10, 11, 12, 13]}  # ADR-39
    run, merge, export = fake.runs
    assert run["env"]["LLVM_PROFILE_FILE"].endswith("prof-%p.profraw")
    assert run["cmd"][1] == "--gtest_filter=Calc.Adds"
    assert merge["cmd"][:3] == ["llvm-profdata", "merge", "-sparse"]
    assert export["cmd"][:2] == ["llvm-cov", "export"] and export["cmd"][-1] == str(project.root / "build/calc_gtest")
    # The project's build folder gets no profile: it went to the scratch folder. The LLVM tools run
    # in the build folder, inside the workspace (ADR-18).
    assert not list((project.root / "build").glob("*.profraw"))
    assert merge["cwd"] == export["cwd"] == project.root / "build" and export["out"] == adapters.LCOV_MAX_BYTES


def test_coverage_cut_short_is_none(fake: Fake, project: SubProject, monkeypatch: pytest.MonkeyPatch) -> None:
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    fake.gtest_run = "gtest-one.json"
    monkeypatch.setattr(adapters, "LCOV_MAX_BYTES", len(fake.text("llvm-adds.lcov")))  # the answer fills it
    assert g.run_with_coverage(project, cases[0], RunOptions()) is None  # never a partial set of lines


def test_coverage_is_none_when_another_test_ran(fake: Fake, project: SubProject) -> None:
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    assert g.run_with_coverage(project, cases[0], RunOptions()) is None  # the report ran all of them
    c = Catch2Adapter(project.root)
    assert c.run_with_coverage(project, c.discover(project)[0], RunOptions()) is None


@pytest.mark.skipif(os.name == "nt", reason="gcov data paths are POSIX paths under GCOV_PREFIX")
def test_coverage_from_gcov_data_in_the_scratch_folder(fake: Fake, project: SubProject) -> None:
    fake.profile = False
    fake.gtest_run = "gtest-one.json"
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    fake.calls.clear()
    assert g.run_with_coverage(project, cases[0], RunOptions()) == {"src/calc.cpp": [4, 5]}
    assert g.executable_lines(project) == {"src/calc.cpp": [4, 5, 8, 9, 10, 12]}
    run, gcov = fake.runs
    data = Path(gcov["cmd"][-1])
    assert gcov["cmd"][:3] == ["gcov", "--json-format", "--stdout"]
    assert data.as_posix().startswith(run["env"]["GCOV_PREFIX"])  # never in the project's build folder
    assert run["env"]["GCOV_PREFIX_STRIP"] == "0"


def _plain(listing: dict[str, Any], command: list[str]) -> None:
    for t in listing["tests"]:
        if t["name"] == "plain_ok":
            t["command"] = command


def test_ctest_coverage_reads_the_tests_executable(fake: Fake, project: SubProject) -> None:
    t = CTestAdapter(project.root)
    (case,) = t.discover(project)
    fake.calls.clear()
    assert t.run_with_coverage(project, case, RunOptions()) is None  # cmake -E true: a tool outside the project
    assert all(c["cmd"][1:] == ["--show-only=json-v1"] for c in fake.calls)  # so nothing was run
    program = project.root / "build" / "calc_plain"
    program.write_text("x")
    fake.edit = lambda listing: _plain(listing, [str(program)])
    fake.calls.clear()
    # CTest does not say which sources of a plain program are tests, so they stay in.
    assert t.coverage(project, case, RunOptions()) == {"src/calc.cpp": [4, 5, 6], "tests/calc_gtest.cpp": [4, 5, 6]}
    run, merge, export = (c for c in fake.calls if c["cmd"][1:] != ["--show-only=json-v1"])
    assert run["cmd"][1:3] == ["-R", "^(plain_ok)$"] and run["env"]["LLVM_PROFILE_FILE"].endswith("prof-%p.profraw")
    assert merge["cmd"][1] == "merge" and export["cmd"][-1] == str(program)
    assert t.batch_coverage(project, [case], RunOptions()) is None


def test_a_full_ctest_run_with_nothing_of_its_own_runs_nothing(fake: Fake, project: SubProject) -> None:
    fake.edit = lambda listing: listing.update(tests=[x for x in listing["tests"] if x["name"] != "plain_ok"])
    t = CTestAdapter(project.root)
    assert list(t.run(project, [], RunOptions())) == []
    assert all(c["cmd"][1:] == ["--show-only=json-v1"] for c in fake.calls if Path(c["cmd"][0]).name == "ctest")


def test_executables_run_where_and_how_ctest_runs_them(fake: Fake, project: SubProject) -> None:
    work = project.root / "data"
    work.mkdir()

    def place(listing: dict[str, Any]) -> None:
        for t in listing["tests"]:
            if t["command"][0].endswith("calc_gtest"):
                t["properties"] = [
                    {"name": "WORKING_DIRECTORY", "value": str(work)},
                    {"name": "ENVIRONMENT", "value": ["DATA_DIR=fixtures", "junk"]},
                ]

    fake.edit = place
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    listing = next(c for c in fake.calls if "--gtest_list_tests" in c["cmd"] and c["cmd"][0].endswith("calc_gtest"))
    assert listing["cwd"] == work and listing["env"] == {"DATA_DIR": "fixtures"}
    fake.calls.clear()
    list(g.run(project, cases[:1], RunOptions()))
    (call,) = fake.runs
    assert call["cwd"] == work and call["env"] == {"DATA_DIR": "fixtures"}
    # A fresh adapter given tests found earlier reads where CTest runs them first.
    fake.calls.clear()
    list(GoogleTestAdapter(project.root).run(project, cases[:1], RunOptions()))
    ctest, run = fake.calls
    assert ctest["cmd"][1:] == ["--show-only=json-v1"] and (run["cwd"], run["env"]) == (work, {"DATA_DIR": "fixtures"})


def _gtest_tests(listing: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for t in listing["tests"] if t["command"][0].endswith("calc_gtest")]


def _ids(project: SubProject) -> tuple[int, int, list[str]]:
    """How many tests GoogleTest and Catch2 find, and which CTest keeps, from fresh adapters."""
    g = GoogleTestAdapter(project.root).discover(project)
    c = Catch2Adapter(project.root).discover(project)
    return len(g), len(c), [x.name for x in CTestAdapter(project.root).discover(project)]


def test_an_executable_run_in_two_ways_is_left_to_ctest(fake: Fake, project: SubProject) -> None:
    other = project.root / "data"
    other.mkdir()
    fake.edit = lambda listing: _gtest_tests(listing)[0]["properties"].append(
        {"name": "WORKING_DIRECTORY", "value": str(other)}
    )
    n_gtest, n_catch, plain = _ids(project)
    assert (n_gtest, n_catch) == (0, 4) and len(plain) == 8 and "Calc.Adds" in plain
    fake.edit = lambda listing: _gtest_tests(listing)[0]["properties"].append(
        {"name": "ENVIRONMENT", "value": ["MODE=slow"]}
    )
    assert _ids(project)[0] == 0  # another environment for one of its tests


def test_an_executable_whose_folder_is_outside_the_project_is_left_to_ctest(
    fake: Fake, project: SubProject, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    def move(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(outside)}]

    fake.edit = move
    assert _ids(project)[0] == 0
    assert all(c["cwd"] != outside for c in fake.calls)  # not even probed there (ADR-18)


@pytest.mark.parametrize(
    ("args", "kept"),
    [
        (["--gtest_filter=Calc.Adds", "--gtest_also_run_disabled_tests", "--gtest_output=xml:x.xml"], True),
        (["--gtest_filter=Fast.*"], False),  # CTest runs only some of its tests
        (["--gtest_filter=Calc.Adds", "data/input.txt"], False),  # a custom main's data path
    ],
)
def test_gtest_commands_that_do_more_than_pick_tests_are_left_to_ctest(
    fake: Fake, project: SubProject, args: list[str], kept: bool
) -> None:
    def give(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            if "DISABLED_" not in " ".join(t["command"]):  # gtest_discover_tests' disabled test keeps its own
                t["command"] = [t["command"][0], *args]

    fake.edit = give
    assert (_ids(project)[0] > 0) is kept


@pytest.mark.parametrize(
    ("args", "kept"),
    [
        (["adds two numbers", "", ""], True),  # as catch_discover_tests writes it without REPORTER or OUTPUT_DIR
        (["adds two numbers", "--reporter junit", "--out out/adds.xml"], True),  # and with them
        (["adds two numbers", "--reporter", "console", "--out=x.txt"], True),
        (["adds two numbers", "--data-dir fixtures"], False),
        (["--data-dir", "fixtures"], False),
    ],
)
def test_catch2_commands_that_do_more_than_pick_tests_are_left_to_ctest(
    fake: Fake, project: SubProject, args: list[str], kept: bool
) -> None:
    def give(listing: dict[str, Any]) -> None:
        for t in listing["tests"]:
            if t["command"][0].endswith("calc_catch"):
                t["command"] = [t["command"][0], *args]

    fake.edit = give
    assert (_ids(project)[1] > 0) is kept


def test_a_wrapper_script_with_gtest_options_is_not_taken_for_googletest(fake: Fake, project: SubProject) -> None:
    wrapper = project.root / "build" / "run_tests.sh"
    wrapper.write_text('#!/bin/sh\nexec ./calc_gtest "$@"\n')

    def wrap(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["command"][0] = str(wrapper)

    fake.edit = wrap
    n_gtest, _, plain = _ids(project)
    assert n_gtest == 0 and "Calc.Adds" in plain  # its probe found no framework: CTest runs it
    wrapper.write_text("x")  # a binary that cannot list its tests is still a broken GoogleTest one
    adapters._PROBES.clear()
    assert _ids(project)[0] == 1


def test_where_ctest_runs_an_executable_is_read_again_on_discovery(fake: Fake, project: SubProject) -> None:
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    work = project.root / "data"
    work.mkdir()

    def move(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(work)}]

    fake.edit = move
    g.discover(project)
    fake.calls.clear()
    list(g.run(project, cases[:1], RunOptions()))
    assert [c["cwd"] for c in fake.runs] == [work]


@pytest.mark.parametrize("limit", ["time", "memory"])
def test_a_probe_cut_by_a_limit_is_asked_again(fake: Fake, project: SubProject, limit: str) -> None:
    fake.slow_probe = limit
    assert Catch2Adapter(project.root).discover(project) == []
    fake.slow_probe = False
    assert len(Catch2Adapter(project.root).discover(project)) == 4  # not kept as "no framework"


def _have_toolchain() -> bool:
    if os.name == "nt" or not all(shutil.which(t) for t in ("cmake", "ninja", "clang++", "llvm-profdata", "llvm-cov")):
        return False
    return Path("/usr/include/gtest/gtest.h").is_file() and bool(os.environ.get("CODEITHAX_CATCH2_AMALGAMATED"))


@pytest.mark.skipif(not _have_toolchain(), reason="needs CMake, clang, GoogleTest and CODEITHAX_CATCH2_AMALGAMATED")
def test_the_fixture_project_for_real(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    shutil.copytree(FIXTURES / "project", root)
    amalgamated = Path(os.environ["CODEITHAX_CATCH2_AMALGAMATED"])
    for ext in ("hpp", "cpp"):
        shutil.copy(amalgamated / f"catch_amalgamated.{ext}", root / "tests")
    flags = "-fprofile-instr-generate -fcoverage-mapping"
    subprocess.run(
        [
            "cmake",
            "-S",
            ".",
            "-B",
            "build",
            "-G",
            "Ninja",
            "-DCMAKE_CXX_COMPILER=clang++",
            f"-DCMAKE_CXX_FLAGS={flags}",
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )
    subprocess.run(["cmake", "--build", "build"], cwd=root, check=True, capture_output=True)
    adapters._PROBES.clear()
    project = SubProject(root, ".", "cmake")
    g, c, t = (cls(root) for cls in ADAPTERS)
    gcases = g.discover(project)
    assert len(gcases) == 7 and gcases[0].id == "build/calc_gtest::Calc.Adds"
    assert [r.status for r in g.run(project, gcases[:2], RunOptions())] == ["passed", "failed"]
    assert g.run_with_coverage(project, gcases[0], RunOptions()) == {"src/calc.cpp": [4, 5, 6]}
    ccases = c.discover(project)
    assert [r.status for r in c.run(project, [], RunOptions())] == ["passed", "failed", "skipped", "failed"]
    cov = c.run_with_coverage(project, ccases[0], RunOptions())
    assert cov is not None and cov["src/calc.cpp"] == [4, 5, 6]
    assert [x.id for x in t.discover(project)] == ["ctest::plain_ok"]


def test_stored_tests_are_checked_again_before_they_run(fake: Fake, project: SubProject, tmp_path: Path) -> None:
    cases = GoogleTestAdapter(project.root).discover(project)
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    def move(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(outside)}]

    fake.edit = move  # the build changed after discovery: CTest now runs it outside the project
    fresh = GoogleTestAdapter(project.root)  # as the service runs stored tests: no discovery first
    fake.calls.clear()
    (result,) = fresh.run(project, cases[:1], RunOptions())
    assert result.status == "error" and "discover again" in (result.message or "")
    assert fresh.run_with_coverage(project, cases[0], RunOptions()) is None
    assert all(c["cwd"] != outside for c in fake.calls) and not [r for r in fake.runs if "calc_gtest" in r["cmd"][0]]


def test_an_unreadable_program_is_not_a_script(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    program = tmp_path / "exec_only"
    program.write_text("#!/bin/sh\n")

    def refuse(*a: Any, **k: Any) -> Any:
        raise PermissionError("execute-only")

    monkeypatch.setattr(Path, "open", refuse)
    assert adapters._script(program) is False


def test_the_project_root_as_working_folder_is_inside(fake: Fake, project: SubProject) -> None:
    def root(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(project.root)}]  # ${CMAKE_SOURCE_DIR}

    fake.edit = root
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    assert cases
    fake.calls.clear()
    list(g.run(project, cases[:1], RunOptions()))
    assert [r["cwd"] for r in fake.runs] == [project.root]


@pytest.mark.parametrize("spec", ["[fast]", "~[slow]", "adds*", "adds two numbers,divides by zero"])
def test_catch2_specs_that_pick_some_tests_are_left_to_ctest(fake: Fake, project: SubProject, spec: str) -> None:
    def give(listing: dict[str, Any]) -> None:
        for t in listing["tests"]:
            if t["command"][0].endswith("calc_catch"):
                t["command"] = [t["command"][0], spec]

    fake.edit = give
    assert _ids(project)[1] == 0
    assert adapters._selects("catch2", [r"needs \[escaping\]\, really"])  # catch_discover_tests escapes names


def test_ctest_and_stored_tests_may_spell_the_executable_differently(fake: Fake, project: SubProject) -> None:
    def roundabout(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["command"][0] = str(project.root / "build" / ".." / "build" / "calc_gtest")

    fake.edit = roundabout
    g = GoogleTestAdapter(project.root)
    cases = g.discover(project)
    assert cases and cases[0].params["executable"] == "build/calc_gtest"
    results = list(GoogleTestAdapter(project.root).run(project, cases[:2], RunOptions()))
    assert [r.status for r in results] == ["passed", "failed"]  # not "ctest no longer runs it"


def test_two_spellings_of_one_program_are_one_executable(fake: Fake, project: SubProject) -> None:
    work = project.root / "data"
    work.mkdir()

    def spell(listing: dict[str, Any], where: Path) -> None:
        first = _gtest_tests(listing)[0]
        first["command"][0] = str(project.root / "build" / ".." / "build" / "calc_gtest")
        first["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(where)}]

    fake.edit = lambda listing: spell(listing, project.root / "build")  # same place: still one GoogleTest program
    ids = [c.id for c in GoogleTestAdapter(project.root).discover(project)]
    assert ids and len(ids) == len(set(ids))
    fake.edit = lambda listing: spell(listing, work)  # another place: two ways, left to ctest
    n_gtest, _, plain = _ids(project)
    assert n_gtest == 0 and "Calc.Adds" in plain and "Calc.DividesBadly" in plain


@pytest.mark.parametrize(
    "prop",
    [
        {"name": "WILL_FAIL", "value": True},
        {"name": "PASS_REGULAR_EXPRESSION", "value": ["all good"]},
        {"name": "FAIL_REGULAR_EXPRESSION", "value": ["LEAK"]},
        {"name": "SKIP_RETURN_CODE", "value": 77},
        {"name": "SKIP_RETURN_CODE", "value": 0},  # every clean exit is a skip
        {"name": "SKIP_RETURN_CODE", "value": 4},  # GoogleTest never says so itself
        {"name": "WILL_FAIL", "value": "yes"},
        {"name": "DISABLED", "value": True},  # on a test whose name has no DISABLED_: CTest leaves it out
        {"name": "TIMEOUT", "value": 5.0},
        {"name": "REQUIRED_FILES", "value": ["data/input.txt"]},
        {"name": "FIXTURES_REQUIRED", "value": ["db"]},
        {"name": "ENVIRONMENT_MODIFICATION", "value": ["PATH=path_list_prepend:/x"]},
    ],
)
def test_ctest_properties_that_change_results_leave_the_executable_to_ctest(
    fake: Fake, project: SubProject, prop: dict[str, Any]
) -> None:
    fake.edit = lambda listing: _gtest_tests(listing)[0]["properties"].append(prop)
    n_gtest, _, plain = _ids(project)
    assert n_gtest == 0 and "Calc.Adds" in plain


def test_gtest_discover_tests_skip_expression_keeps_the_executable(fake: Fake, project: SubProject) -> None:
    for off in (False, "off", "No", "0", "IGNORE"):
        fake.edit = lambda listing, v=off: _gtest_tests(listing)[0]["properties"].append(
            {"name": "WILL_FAIL", "value": v}
        )
        assert _ids(project)[0] > 0  # the fixture's SKIP_REGULAR_EXPRESSION, and a WILL_FAIL that is off


def test_a_skip_expression_of_the_users_own_leaves_the_executable_to_ctest(fake: Fake, project: SubProject) -> None:
    def gtest(listing: dict[str, Any]) -> None:
        for p in _gtest_tests(listing)[0]["properties"]:
            if p["name"] == "SKIP_REGULAR_EXPRESSION":
                p["value"] = ["NOT READY"]

    fake.edit = gtest
    assert _ids(project)[0] == 0

    def catch(listing: dict[str, Any]) -> None:
        for t in listing["tests"]:
            if t["command"][0].endswith("calc_catch"):
                t["properties"].append({"name": "SKIP_REGULAR_EXPRESSION", "value": ["\\[  SKIPPED \\]"]})

    fake.edit = catch  # GoogleTest's expression means nothing to Catch2: the user set it
    assert _ids(project)[1] == 0


def test_catch_discover_tests_skip_code_keeps_a_catch2_executable(fake: Fake, project: SubProject) -> None:
    def code(listing: dict[str, Any], value: int) -> None:
        for t in listing["tests"]:
            if t["command"][0].endswith("calc_catch"):
                t["properties"].append({"name": "SKIP_RETURN_CODE", "value": value})

    fake.edit = lambda listing: code(listing, 4)  # as catch_discover_tests sets it without SKIP_IS_FAILURE
    assert _ids(project)[1] == 4
    fake.edit = lambda listing: code(listing, 77)
    n_catch, plain = _ids(project)[1:]
    assert n_catch == 0 and "catch_all" in plain


def test_a_stored_run_probes_only_its_executables_and_names_a_cut_probe(fake: Fake, project: SubProject) -> None:
    cases = Catch2Adapter(project.root).discover(project)
    adapters._PROBES.clear()  # as after a restart
    fake.calls.clear()
    list(Catch2Adapter(project.root).run(project, cases[:1], RunOptions()))
    assert not [c for c in fake.calls if c["cmd"][0].endswith("calc_gtest")]  # not needed: not probed
    adapters._PROBES.clear()
    fake.slow_probe = "time"
    (result,) = Catch2Adapter(project.root).run(project, cases[:1], RunOptions())
    assert result.status == "error" and "cut short" in (result.message or "")


def test_a_probe_answer_is_kept_per_place(fake: Fake, project: SubProject) -> None:
    assert _ids(project)[0] > 0
    work = project.root / "data"
    work.mkdir()

    def move(listing: dict[str, Any]) -> None:
        for t in _gtest_tests(listing):
            t["properties"] = [{"name": "WORKING_DIRECTORY", "value": str(work)}]

    fake.edit = move
    fake.calls.clear()
    GoogleTestAdapter(project.root).discover(project)
    probes = [c for c in fake.calls if c["cmd"][0].endswith("calc_gtest") and "--gtest_list_tests" in c["cmd"]]
    assert len(probes) == 2 and {c["cwd"] for c in probes} == {work}  # asked again there, then listed


def test_a_stored_test_gets_back_the_name_it_runs_by() -> None:
    # The store keeps a test's ID, not its name: a chosen run or a coverage run passes it without one.
    gtest = Case("build/t::Calc.Adds", "googletest", "t.cpp", 2, params={"executable": "build/t"})
    assert adapters._named(gtest).name == "Calc.Adds"
    catch = Case("build/c::a::b", "catch2", "c.cpp", 2, params={"executable": "build/c"})
    assert adapters._named(catch).name == "a::b"  # a Catch2 name may hold "::" itself
    assert adapters._named(Case("ctest::adds", "ctest", "CMakeLists.txt", 9)).name == "adds"
    named = Case("build/t::X.Y", "googletest", "t.cpp", 2, name="X.Y", params={"executable": "build/t"})
    assert adapters._named(named) is named


def test_stored_tests_without_names_run_and_measure_by_name(fake: Fake, project: SubProject) -> None:
    """The services pass stored tests back with no name (``services.testing._case``): each adapter's run
    and coverage run still select the test by its name, taken from the ID."""
    opts = RunOptions()
    stored = {cls: [replace(c, name="") for c in cls(project.root).discover(project, opts)] for cls in ADAPTERS}
    g = GoogleTestAdapter(project.root)
    fake.calls.clear()
    assert [r.status for r in g.run(project, stored[GoogleTestAdapter][:1], opts)] == ["passed"]
    assert fake.runs[-1]["cmd"][1] == "--gtest_filter=Calc.Adds"
    fake.gtest_run = "gtest-one.json"
    assert g.run_with_coverage(project, stored[GoogleTestAdapter][0], opts) == {"src/calc.cpp": [4, 5, 6]}
    c = Catch2Adapter(project.root)
    fake.calls.clear()
    list(c.run(project, stored[Catch2Adapter][:1], opts))
    assert "adds two numbers" in fake.runs[-1]["cmd"]
    fake.calls.clear()
    c.run_with_coverage(project, stored[Catch2Adapter][0], opts)
    (measured,) = [r["cmd"] for r in fake.runs if any(a.startswith("json::out=") for a in r["cmd"])]
    assert "adds two numbers" in measured
    t = CTestAdapter(project.root)
    fake.calls.clear()
    assert [r.status for r in t.run(project, stored[CTestAdapter], opts)] == ["passed"]
    assert fake.calls[-1]["cmd"][1:3] == ["-R", "^(plain_ok)$"]
    program = project.root / "build" / "calc_plain"  # a program inside the project, so coverage is read
    program.write_text("x")
    fake.edit = lambda listing: _plain(listing, [str(program)])
    assert t.run_with_coverage(project, stored[CTestAdapter][0], opts) is not None
    assert fake.runs[-3]["cmd"][1:3] == ["-R", "^(plain_ok)$"]  # then llvm-profdata and llvm-cov
