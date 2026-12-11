"""GoogleTest, Catch2 and CTest reports and commands (tests_sub/cpp/formats.py).

The reports in tests/fixtures/cpp_tests/reports were written by real runs of the project in
tests/fixtures/cpp_tests/project (GoogleTest 1.14, Catch2 3.7.1, CMake 3.28, clang 18, gcc 13),
built in /tmp/cs; see the README there.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from codeithax.lang.base import TestCase as Case
from codeithax.tests_sub.cpp import formats as f

REPORTS = Path(__file__).parent.parent / "fixtures" / "cpp_tests" / "reports"
ROOT = Path("/tmp/cs")
S = Path("/s")  # a scratch folder, in the OS's own spelling


def _read(name: str) -> bytes:
    return (REPORTS / name).read_bytes()


def test_rel_keeps_paths_inside_the_root() -> None:
    assert f.rel("/tmp/cs/src/calc.cpp", PurePosixPath("/tmp/cs")) == "src/calc.cpp"
    assert f.rel("/tmp/cs/build/../src/calc.cpp", PurePosixPath("/tmp/cs")) == "src/calc.cpp"
    assert f.rel("/tmp/csx/a.cpp", PurePosixPath("/tmp/cs")) is None
    assert f.rel("/usr/include/gtest/gtest.h", PurePosixPath("/tmp/cs")) is None
    assert f.rel("/tmp/cs", PurePosixPath("/tmp/cs")) is None
    assert f.rel("c:\\ws\\src\\a.cpp", PureWindowsPath("C:/ws")) == "src/a.cpp"


def test_googletest_listing() -> None:
    cases = f.parse_gtest_list(_read("gtest-list.json"), ROOT, "build/calc_gtest")
    assert [(c.id, c.file, c.line) for c in cases] == [
        ("build/calc_gtest::Calc.Adds", "tests/calc_gtest.cpp", 4),
        ("build/calc_gtest::Calc.DividesBadly", "tests/calc_gtest.cpp", 8),
        ("build/calc_gtest::Calc.DISABLED_Later", "tests/calc_gtest.cpp", 12),
        ("build/calc_gtest::Calc.Skips", "tests/calc_gtest.cpp", 16),
        ("build/calc_gtest::Calc.Throws", "tests/calc_gtest.cpp", 26),
        ("build/calc_gtest::Small/Fixture.Positive/0", "tests/calc_gtest.cpp", 21),
        ("build/calc_gtest::Small/Fixture.Positive/1", "tests/calc_gtest.cpp", 21),
    ]
    assert {c.framework for c in cases} == {"googletest"}
    assert cases[5].params == {"executable": "build/calc_gtest", "value_param": "1"}
    assert cases[0].name == "Calc.Adds"
    # A source outside the project (a test from a library) is named by its executable.
    elsewhere = f.parse_gtest_list(_read("gtest-list.json"), Path("/elsewhere"), "build/calc_gtest")
    assert (elsewhere[0].id, elsewhere[0].file, elsewhere[0].line) == (
        "build/calc_gtest::Calc.Adds",
        "build/calc_gtest",
        None,
    )


def test_googletest_results() -> None:
    cases = f.parse_gtest_list(_read("gtest-list.json"), ROOT, "build/calc_gtest")
    gone = Case("build/calc_gtest::Calc.Gone", "googletest", "tests/calc_gtest.cpp", 1, "Calc.Gone")
    results = {r.test_id.split("::")[1]: r for r in f.parse_gtest_results(_read("gtest-run.json"), [*cases, gone])}
    assert {k: r.status for k, r in results.items()} == {
        "Calc.Adds": "passed",
        "Calc.DividesBadly": "failed",
        "Calc.DISABLED_Later": "skipped",
        "Calc.Skips": "skipped",
        "Calc.Throws": "failed",
        "Small/Fixture.Positive/0": "passed",
        "Small/Fixture.Positive/1": "passed",
        "Calc.Gone": "error",  # not in the report: never a pass
    }
    bad = results["Calc.DividesBadly"]
    assert bad.message == "Expected equality of these values:" and bad.stack is not None and "Which is: 3" in bad.stack
    assert results["Calc.Throws"].message == 'C++ exception with description "divide by zero" thrown in the test body.'
    # The same source built into a second executable gives other tests.
    other = f.parse_gtest_list(_read("gtest-list.json"), ROOT, "build-asan/calc_gtest")
    assert other[0].id == "build-asan/calc_gtest::Calc.Adds" and other[0].file == cases[0].file
    # Only the wanted tests come back, in the order asked.
    only = f.parse_gtest_results(_read("gtest-run.json"), [cases[1], cases[0]])
    assert [r.test_id for r in only] == [cases[1].id, cases[0].id]


def test_googletest_commands() -> None:
    cases = f.parse_gtest_list(_read("gtest-list.json"), ROOT, "build/calc_gtest")
    assert f.gtest_list_args(S / "l.json") == ["--gtest_list_tests", f"--gtest_output=json:{S / 'l.json'}"]
    assert f.gtest_run_args([], S / "r.json") == [f"--gtest_output=json:{S / 'r.json'}"]
    assert f.gtest_run_args(cases[:3], S / "r.json") == [
        "--gtest_filter=Calc.Adds:Calc.DividesBadly:Calc.DISABLED_Later",
        "--gtest_also_run_disabled_tests",
        f"--gtest_output=json:{S / 'r.json'}",
    ]


def test_catch2_listing_and_results() -> None:
    cases = f.parse_catch_list(_read("catch-list.json"), ROOT, "build/calc_catch")
    assert [(c.id, c.line, c.params.get("tags")) for c in cases] == [
        ("build/calc_catch::adds two numbers", 4, "calc"),
        ("build/calc_catch::divides by zero", 8, "!throws,calc"),
        ("build/calc_catch::skips for now", 21, None),
        ("build/calc_catch::throws unexpectedly", 25, None),
    ]  # the hidden "[.]" test is not listed
    assert {c.framework for c in cases} == {"catch2"} and cases[0].params["executable"] == "build/calc_catch"
    results = f.parse_catch_results(_read("catch-run.json"), cases)
    assert [r.status for r in results] == ["passed", "failed", "skipped", "failed"]
    assert results[1].message == "Failed: calc_catch.cpp:13 (wrong on purpose)"
    assert results[3].message == "Failed: calc_catch.cpp:26"
    gone = Case("x::gone", "catch2", "x", None, "gone")
    assert f.parse_catch_results(_read("catch-run.json"), [gone])[0].status == "error"


def test_catch2_commands_match_names_exactly() -> None:
    case = Case("a::x", "catch2", "a", None, "x, [y] *z~")
    assert f.catch_spec("adds two numbers") == "adds two numbers"
    assert f.catch_spec(case.name) == "x\\, \\[y\\] \\*z\\~"
    assert f.catch_run_args([case, case], S / "r.json") == [
        "x\\, \\[y\\] \\*z\\~,x\\, \\[y\\] \\*z\\~",
        "--reporter",
        f"json::out={S / 'r.json'}",
    ]
    assert f.catch_run_args([], S / "r.json") == ["--reporter", f"json::out={S / 'r.json'}"]
    assert f.catch_list_args() == ["--list-tests", "--reporter", "json", "--verbosity", "high"]


def test_ctest_listing_and_junit() -> None:
    entries = f.parse_ctest_list(_read("ctest-list.json"), ROOT)
    by_name = {e.name: e for e in entries}
    assert list(by_name) == [
        "Calc.Adds",
        "Calc.DividesBadly",
        "Calc.Later",
        "Calc.Skips",
        "Calc.Throws",
        "Small/Fixture.Positive/1",
        "Small/Fixture.Positive/2",
        "catch_all",
        "plain_ok",
    ]
    assert by_name["catch_all"] == f.CTestEntry(
        "catch_all", ["/tmp/cs/build/calc_catch"], "/tmp/cs/build", "CMakeLists.txt", 15
    )
    assert by_name["Calc.Adds"].file is None  # gtest_discover_tests leaves no backtrace
    assert by_name["Calc.Adds"].command[1:] == ["--gtest_filter=Calc.Adds", "--gtest_also_run_disabled_tests"]
    cases = [f.ctest_case(e) for e in entries]
    assert cases[7] == Case("ctest::catch_all", "ctest", "CMakeLists.txt", 15, "catch_all")
    results = {
        r.test_id: r
        for r in f.parse_junit(_read("ctest-run.xml"), [*cases, Case("ctest::gone", "ctest", "", None, "gone")])
    }
    assert {k: r.status for k, r in results.items()} == {
        "ctest::Calc.Adds": "passed",
        "ctest::Calc.DividesBadly": "failed",
        "ctest::Calc.Later": "skipped",
        "ctest::Calc.Skips": "skipped",
        "ctest::Calc.Throws": "failed",
        "ctest::Small/Fixture.Positive/1": "passed",
        "ctest::Small/Fixture.Positive/2": "passed",
        "ctest::catch_all": "failed",
        "ctest::plain_ok": "passed",
        "ctest::gone": "error",
    }
    assert "Which is: 3" in (results["ctest::Calc.DividesBadly"].stack or "")
    assert results["ctest::Calc.Adds"].duration_ms == 4


def test_ctest_commands() -> None:
    assert f.ctest_list_args() == ["--show-only=json-v1"]
    assert f.ctest_run_args([], S / "j.xml") == ["--output-junit", f"{S / 'j.xml'}"]
    assert f.ctest_run_args(["a.b", "c+"], S / "j.xml") == ["-R", "^(a\\.b|c\\+)$", "--output-junit", f"{S / 'j.xml'}"]


def test_broken_reports_raise_value_error() -> None:
    for parse in (
        lambda raw: f.parse_gtest_list(raw, ROOT, "x"),
        lambda raw: f.parse_catch_list(raw, ROOT, "x"),
        lambda raw: f.parse_ctest_list(raw, ROOT),
        lambda raw: f.parse_junit(raw, []),
        lambda raw: f.parse_gcov(raw, ROOT),
    ):
        with pytest.raises(ValueError):
            parse(b"{not json")
        with pytest.raises(ValueError):
            parse(b"[1, 2]")  # JSON, but not a report (and not XML)


def test_llvm_and_gcov_coverage() -> None:
    lcov = _read("llvm-adds.lcov").decode()
    assert f.parse_lcov(lcov, ROOT) == {"src/calc.cpp": [4, 5, 6], "tests/calc_gtest.cpp": [4, 5, 6]}
    assert f.parse_lcov(lcov, ROOT, drop={"tests/calc_gtest.cpp"}) == {"src/calc.cpp": [4, 5, 6]}
    assert f.parse_lcov(lcov, Path("/elsewhere")) == {}
    assert f.parse_gcov(_read("gcov-adds.json"), ROOT) == {"src/calc.cpp": [4, 5]}
    # Every line the tool lists, run or not, is a line a test could reach (ADR-39); dropped files are not.
    listed: dict[str, set[int]] = {}
    f.parse_lcov(lcov, ROOT, drop={"tests/calc_gtest.cpp"}, lines_of=listed)
    assert listed == {"src/calc.cpp": {4, 5, 6, 8, 9, 10, 11, 12, 13}}
    gcov_listed: dict[str, set[int]] = {}
    assert f.parse_gcov(_read("gcov-adds.json"), ROOT, lines_of=gcov_listed) == {"src/calc.cpp": [4, 5]}
    assert gcov_listed == {"src/calc.cpp": {4, 5, 8, 9, 10, 12}}  # lines that never ran too
    with pytest.raises(ValueError):
        f.parse_gcov('{"files": [1]}', ROOT)
    with pytest.raises(ValueError):
        f.parse_gcov('{"files": {"a": 1}}', ROOT)
    odd = '{"files": [{"file": "/tmp/cs/a.cpp", "lines": [{"count": 1}, 7, {"line_number": "2", "count": 1}]}]}'
    assert f.parse_gcov(odd, ROOT) == {}  # entries without a line number are passed over
    assert f.parse_lcov("SF:/tmp/cs/a.cpp\nDA:x,1\nDA:3\nDA:4,2\nend_of_record\n", ROOT) == {"a.cpp": [4]}
    relative = (
        '{"current_working_directory": "/tmp/cs/build", "files": [{"file": "../src/a.cpp", "lines": '
        '[{"line_number": 3, "count": 2}, {"line_number": 4, "count": 0}]}]}'
    )
    assert f.parse_gcov(relative, ROOT) == {"src/a.cpp": [3]}


def test_sources_relative_to_the_build_folder_and_catch2_skips() -> None:
    listing = '{"testsuites": [{"name": "S", "testsuite": [{"name": "T", "file": "../tests/s.cpp", "line": 3}]}]}'
    (case,) = f.parse_gtest_list(listing, ROOT, "build/s", ROOT / "build")  # __FILE__ as Meson passes it
    assert (case.file, case.line) == ("tests/s.cpp", 3)
    (alone,) = f.parse_gtest_list(listing, ROOT, "build/s")  # no build folder: not placed
    assert (alone.file, alone.line) == ("build/s", None)
    catch = '{"listings": {"tests": [{"name": "n", "source-location": {"filename": "../t.cpp", "line": 2}}]}}'
    assert f.parse_catch_list(catch, ROOT, "build/t", ROOT / "build")[0].file == "t.cpp"
    # Catch2 counts a test that skipped and failed nothing as skipped, whatever passed before the skip.
    run = (
        '{"test-run": {"test-cases": [{"test-info": {"name": "n"}, '
        '"totals": {"assertions": {"passed": 2, "failed": 0, "skipped": 1}}}]}}'
    )
    assert f.parse_catch_results(run, [Case("build/t::n", "catch2", "t.cpp", 2, "n")])[0].status == "skipped"
    assert f.catch_ran(run) == ["n"]
