"""Vitest, Jest and Mocha adapters (TEST-01, TEST-03, TEST-05, TEST-08).

The reports in tests/fixtures/js_tests/reports are real output of Vitest 5.1, Jest 30.5, Mocha 12
and c8 run over tests/fixtures/js_tests/project, with the project path replaced by /work/proj.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PureWindowsPath

import pytest

from codeithax.lang.base import SubProject
from codeithax.lang.base import TestCase as Case
from codeithax.lang.base import TestResult as Res
from codeithax.tests_sub.js import RUNNERS, Jest, JsRunner, Mocha, Vitest, runners
from codeithax.tests_sub.js.common import (
    RunnerMissing,
    bin_argv,
    istanbul_lines,
    js_escape,
    name_pattern,
    rel_path,
    split_failure,
    uses,
)
from codeithax.tests_sub.js.runners import LIVE, glob_literal, with_teardown

REPORTS = Path(__file__).parent.parent / "fixtures" / "js_tests" / "reports"
PROJ = SubProject(Path("/work/proj"), "proj", "node")
SCRATCH = Path("/scratch")
F = "test/geometry.test.js"
M = "mtest/geometry.spec.js"


def report(name: str) -> bytes:
    return (REPORTS / name).read_bytes()


def test_vitest_discovery_has_ids_lines_and_one_each_template() -> None:
    cases = Vitest().parse_discovery(report("vitest-list.json"), PROJ)
    assert [(c.id, c.line, c.name) for c in cases] == [
        (f"{F}::geometry > computes area", 4, "computes area"),
        (f"{F}::geometry > perimeter > of a square", 9, "of a square"),
        (f"{F}::geometry > perimeter > fails", 13, "fails"),
        (f"{F}::area(%i, %i) = %i", 19, "area(%i, %i) = %i"),
    ]
    assert {c.framework for c in cases} == {"vitest"}
    assert {c.file for c in cases} == {F}


def test_vitest_results_fold_each_rows_into_their_template() -> None:
    cases = Vitest().parse_discovery(report("vitest-list.json"), PROJ)
    results = Vitest().parse_results(report("vitest-run.json"), PROJ, cases)
    got = {r.test_id: r.status for r in results}
    assert got == {
        f"{F}::geometry > computes area": "passed",
        f"{F}::geometry > perimeter > of a square": "passed",
        f"{F}::geometry > perimeter > fails": "failed",
        f"{F}::area(%i, %i) = %i": "passed",
    }
    failed = next(r for r in results if r.status == "failed")
    assert failed.message == "AssertionError: expected 4 to be 5 // Object.is equality"
    assert failed.stack is not None and failed.stack.lstrip().startswith("at /work/proj/test/geometry.test.js:14:31")


def test_jest_discovery_expands_each_rows_and_keeps_skipped() -> None:
    cases = Jest().parse_discovery(report("jest-discover.json"), PROJ)
    assert [(c.id, c.line) for c in cases] == [
        (f"{F}::geometry > computes area", 4),
        (f"{F}::geometry > perimeter > of a square", 9),
        (f"{F}::geometry > perimeter > skipped one", 12),
        (f"{F}::geometry > perimeter > fails", 13),
        (f"{F}::area(1, 1) = 1", 19),
        (f"{F}::area(2, 3) = 6", 19),
    ]


def test_jest_results() -> None:
    cases = Jest().parse_discovery(report("jest-discover.json"), PROJ)
    results = Jest().parse_results(report("jest-run.json"), PROJ, cases)
    assert [r.status for r in results] == ["passed", "passed", "skipped", "failed", "passed", "passed"]
    failed = results[3]
    assert failed.message is not None and failed.message.startswith("Error: expect(received).toBe(expected)")
    assert "Expected: 5" in failed.message
    assert failed.stack is not None and "geometry.test.js:14:31" in failed.stack


def test_mocha_discovery_and_results() -> None:
    cases = Mocha().parse_discovery(report("mocha-dry.json"), PROJ)
    assert [(c.id, c.line) for c in cases] == [
        (f"{M}::geometry computes area", None),
        (f"{M}::geometry perimeter of a square", None),
        (f"{M}::geometry perimeter skipped one", None),
        (f"{M}::geometry perimeter fails", None),
    ]
    results = Mocha().parse_results(report("mocha-run.json"), PROJ, cases)
    assert [r.status for r in results] == ["passed", "passed", "skipped", "failed"]
    assert results[3].message == "Expected values to be strictly equal:\n\n4 !== 5\n"
    assert results[3].stack is not None and "geometry.spec.js:14:14" in results[3].stack
    # the stack as Node printed it, whose head names the type err.message leaves out
    assert results[3].stack.startswith("AssertionError [ERR_ASSERTION]: Expected values")


def test_results_keep_only_the_asked_tests_in_order() -> None:
    cases = Jest().parse_discovery(report("jest-discover.json"), PROJ)
    asked = [cases[3], cases[0]]
    results = Jest().parse_results(report("jest-run.json"), PROJ, asked)
    assert [(r.test_id, r.status) for r in results] == [(cases[3].id, "failed"), (cases[0].id, "passed")]


def test_a_test_the_runner_did_not_report_is_an_error() -> None:
    ghost = Case(id=f"{F}::geometry > gone", framework="jest", file=F, name="gone")
    (res,) = Jest().parse_results(report("jest-run.json"), PROJ, [ghost])
    assert res.status == "error"
    assert res.message == "No result: jest did not report this test."


def test_a_file_that_failed_to_load_fails_each_of_its_tests() -> None:
    data = {
        "testResults": [
            {
                "name": f"/work/proj/{F}",
                "status": "failed",
                "assertionResults": [],
                "message": "SyntaxError: x\n    at y",
            }
        ]
    }
    case = Case(id=f"{F}::geometry > computes area", framework="vitest", file=F, name="computes area")
    (res,) = Vitest().parse_results(json.dumps(data), PROJ, [case])
    assert (res.test_id, res.status, res.message, res.stack) == (case.id, "error", "SyntaxError: x", "    at y")


def test_a_failing_each_row_fails_its_template() -> None:
    data = json.loads(report("vitest-run.json"))
    rows = data["testResults"][0]["assertionResults"]
    row = next(a for a in rows if a["title"] == "area(2, 3) = 6")
    row["status"], row["failureMessages"] = "failed", ["Error: no"]
    template = Case(id=f"{F}::area(%i, %i) = %i", framework="vitest", file=F, name="area(%i, %i) = %i")
    (res,) = Vitest().parse_results(json.dumps(data), PROJ, [template])
    assert (res.status, res.message) == ("failed", "Error: no")


def test_crashed_runner_output_is_not_parsed_as_a_pass() -> None:
    with pytest.raises(ValueError):
        Vitest().parse_results(b"Error: Cannot find module 'vitest'", PROJ, [])


# Coverage


@pytest.mark.parametrize(
    ("name", "lines"),
    [
        ("coverage-vitest.json", [2, 13]),
        # V8 through v8-to-istanbul: one statement per line of each range that ran.
        ("coverage-jest.json", [1, 2, 3, 4, 8, 12, 13]),
        ("coverage-c8.json", [1, 2, 3, 4, 8, 12, 13]),
        # nyc 18 instruments the source: only the statements of "area" that ran.
        ("coverage-nyc.json", [2, 13]),
    ],
)
def test_istanbul_coverage_gives_lines_that_ran(name: str, lines: list[int]) -> None:
    cov = Vitest().parse_coverage(report(name), PROJ)
    assert cov["src/geometry.js"] == lines
    # perimeter (5-7) and unused (9-11) did not run in "computes area".
    assert not {6, 10} & set(cov["src/geometry.js"])


@pytest.mark.parametrize(
    ("name", "statements", "unreached"),
    [
        ("coverage-vitest.json", [2, 6, 10, 13], [6, 10]),
        # V8: every line with code is a statement; perimeter and unused never ran, headers included.
        ("coverage-jest.json", [1, 2, 3, 5, 6, 7, 9, 10, 11, 13], [5, 6, 7, 9, 10, 11]),
        ("coverage-c8.json", [1, 2, 3, 5, 6, 7, 9, 10, 11, 13], [5, 6, 7, 9, 10, 11]),
        ("coverage-nyc.json", [2, 6, 10, 13], [6, 10]),
    ],
)
def test_istanbul_statements_are_what_a_test_could_reach(
    tmp_path: Path, name: str, statements: list[int], unreached: list[int]
) -> None:
    """Statement lines (ADR-39) and covered lines share one line space, so the lines no test reached are
    the statements less the covered lines: the functions that never ran. Blank lines hold none."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "geometry.js").write_text((REPORTS.parent / "project" / "src" / "geometry.js").read_text())
    raw = report(name).decode().replace("/work/proj", str(tmp_path).replace("\\", "/"))
    proj = SubProject(tmp_path, "proj", "node")
    tests = ["mtest/geometry.spec.js"]
    got = Vitest().parse_statements(raw, proj, tests)
    assert got == {"src/geometry.js": statements}
    covered = Vitest().parse_coverage(raw, proj, tests)["src/geometry.js"]
    assert sorted(set(statements) - set(covered)) == unreached


def test_coverage_drops_node_modules_and_files_outside_the_project() -> None:
    stmt = {"statementMap": {"0": {"start": {"line": 3, "column": 0}, "end": {"line": 3, "column": 1}}}, "s": {"0": 2}}
    data = {
        "/work/proj/src/a.js": {"path": "/work/proj/src/a.js", **stmt},
        "/work/proj/node_modules/x/i.js": {"path": "/work/proj/node_modules/x/i.js", **stmt},
        "/elsewhere/b.js": {"path": "/elsewhere/b.js", **stmt},
        "/work/proj/src/none.js": {"path": "/work/proj/src/none.js", **stmt, "s": {"0": 0}},
    }
    assert istanbul_lines(data, PROJ.root) == {"src/a.js": [3]}


def test_line_by_line_v8_coverage_keeps_only_code_that_ran(tmp_path: Path) -> None:
    """c8's report for a test that called add but not sub (recorded with c8 12 on the G2 sample,
    tests/fixtures/g2/mocha): V8 turned into Istanbul's form line by line counts the blank line 4 and
    sub's header line 5, because the module's range ran."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "calc.js").write_text((REPORTS.parent.parent / "g2" / "mocha" / "src" / "calc.js").read_text())

    def loc(a: int, b: int) -> dict[str, dict[str, int]]:
        return {"start": {"line": a, "column": 0}, "end": {"line": b, "column": 1}}

    entry = {
        "path": str(src / "calc.js"),
        "statementMap": {str(i): loc(i + 1, i + 1) for i in range(7)},
        "s": {"0": 1, "1": 1, "2": 1, "3": 1, "4": 1, "5": 0, "6": 0},
        "fnMap": {"0": {"name": "add", "loc": loc(1, 3)}, "1": {"name": "sub", "loc": loc(5, 7)}},
        "f": {"0": 1, "1": 0},
    }
    assert istanbul_lines({entry["path"]: entry}, tmp_path) == {"src/calc.js": [1, 2, 3]}
    # A comment line, and a function with no call count, are read the same way.
    (src / "calc.js").write_text("// add\nfunction add() {}\n")
    entry = {"path": str(src / "calc.js"), "statementMap": {"0": loc(1, 1), "1": loc(2, 2)}, "s": {"0": 1, "1": 1}}
    entry["fnMap"] = {"0": {"name": "add", "loc": loc(2, 2)}}
    assert istanbul_lines({entry["path"]: entry}, tmp_path) == {"src/calc.js": [2]}


@pytest.mark.parametrize(
    ("report", "source", "lines"), [("c8.json", "cb.mjs", [1, 4, 5, 6, 12]), ("nyc.json", "cb.cjs", [1, 5, 12])]
)
def test_a_callback_that_never_ran_keeps_the_code_on_its_line(
    tmp_path: Path, report: str, source: str, lines: list[int]
) -> None:
    """Real c8 (line form) and nyc (instrumented) reports of one test that called none and total,
    whose callbacks chk and (i) => i.ok, and the function unused, never ran: a line keeps the code that
    ran beside an uncalled callback; unused's lines, blank lines and the comment go."""
    here = REPORTS.parent / "callbacks"
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "cb.js").write_text((here / source).read_text())
    data = json.loads((here / report).read_text().replace("/work/proj", json.dumps(tmp_path.as_posix())[1:-1]))
    assert istanbul_lines(data, tmp_path) == {"src/cb.js": lines}


@pytest.mark.parametrize(
    ("report", "source", "lines"), [("c8.json", "k.mjs", [1, 6, 7, 9, 10, 11]), ("nyc.json", "k.cjs", [7, 12])]
)
def test_an_uncalled_static_method_and_a_callback_end_line(
    tmp_path: Path, report: str, source: str, lines: list[int]
) -> None:
    """Real c8 and nyc reports of a test that called K().size() but never K.make or the callback cb:
    make's `static make() {` header is not covered; `}).concat([7]).length;`, where cb ends and code that
    ran follows, is (c8 makes it one whole-line statement starting inside cb)."""
    here = REPORTS.parent / "classes"
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "k.js").write_text((here / source).read_text())
    data = json.loads((here / report).read_text().replace("/work/proj", json.dumps(tmp_path.as_posix())[1:-1]))
    assert istanbul_lines(data, tmp_path) == {"src/k.js": lines}


@pytest.mark.parametrize(
    ("prefix", "covered"),
    [("private async ", False), ("public static override get ", False), ("getset; ", True), ("asyncstatic; ", True)],
)
def test_keywords_before_an_uncalled_header_are_whole_words(tmp_path: Path, prefix: str, covered: bool) -> None:
    """A line-form statement on the header line of a method that never ran, whose range V8 starts at its
    name: modifiers before the name leave no code; a name made of such words (`getset`,
    `asyncstatic`) is code that ran."""
    header = "  " + prefix + "helper() {"
    (tmp_path / "a.ts").write_text(header + "\n    return 1;\n  }\n")
    entry = {
        "path": str(tmp_path / "a.ts"),
        "statementMap": {"0": {"start": {"line": 1, "column": 0}, "end": {"line": 1, "column": len(header)}}},
        "s": {"0": 1},
        "fnMap": {"0": {"loc": {"start": {"line": 1, "column": 2 + len(prefix)}, "end": {"line": 3, "column": 3}}}},
        "f": {"0": 0},
    }
    assert istanbul_lines({entry["path"]: entry}, tmp_path) == ({"a.ts": [1]} if covered else {})


def test_vitest_coverage_run_flags_another_test_that_ran() -> None:
    cases = Vitest().parse_discovery(report("vitest-list.json"), PROJ)
    data = json.loads(report("vitest-run.json"))
    alone = json.loads(json.dumps(data))
    for a in alone["testResults"][0]["assertionResults"]:
        if a["title"] != "computes area":
            a["status"] = "skipped"
    assert Vitest().ran_alone(json.dumps(alone), PROJ, cases[0])
    assert not Vitest().ran_alone(json.dumps(data), PROJ, cases[0])


def test_mocha_coverage_run_flags_a_test_its_rc_spec_added() -> None:
    # Real Mocha 12 output: `--grep '^(?:g t)$' m2/a.spec.js` with `.mocharc.json` spec
    # `m2/**/*.spec.js` also ran m2/b.spec.js.
    raw = report("mocha-rc-spec.json")
    a = Case(id="m2/a.spec.js::g t", framework="mocha", file="m2/a.spec.js", name="g t")
    assert not Mocha().ran_alone(raw, PROJ, a)
    assert [r.status for r in Mocha().parse_results(raw, PROJ, [a])] == ["passed"]
    data = json.loads(raw)
    data["passes"] = [t for t in data["passes"] if t["file"].endswith("a.spec.js")]
    assert Mocha().ran_alone(json.dumps(data), PROJ, a)


def test_jest_coverage_run_flags_tests_its_name_filter_also_matched() -> None:
    def suite(*titles: list[str]) -> str:
        rows = [{"ancestorTitles": t[:-1], "title": t[-1], "status": "passed"} for t in titles]
        return json.dumps({"testResults": [{"name": f"/work/proj/{F}", "assertionResults": rows}]})

    area = Case(id=f"{F}::area", framework="jest", file=F, name="area")
    xy = Case(id=f"{F}::x > y", framework="jest", file=F, name="y")
    # `-t` ignores case, and its space may be a title's own.
    assert not Jest().ran_alone(suite(["area"], ["Area"]), PROJ, area)
    assert not Jest().ran_alone(suite(["x", "y"], ["x y"]), PROJ, xy)
    assert Jest().ran_alone(suite(["x", "y"], ["other"]), PROJ, xy) is False
    assert Jest().ran_alone(suite(["x", "y"]), PROJ, xy)


# Commands


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every runner resolves to `node /nm/<package>.js` (bin_argv has its own test below)."""
    monkeypatch.setattr(runners, "bin_argv", lambda root, package, top=None: ["node", f"/nm/{package}.js"])


@pytest.mark.usefixtures("installed")
def test_vitest_commands() -> None:
    v = Vitest()
    cases = v.parse_discovery(report("vitest-list.json"), PROJ)
    disc = v.discover_command(PROJ, SCRATCH)
    assert disc.argv[-2:] == ["list", f"--json={SCRATCH / 'report.json'}"]
    assert disc.report == SCRATCH / "report.json" and disc.cwd == PROJ.root and disc.env["CI"] == "true"
    run = v.run_command(PROJ, cases[:2], SCRATCH)
    assert run.argv[-1] == F and "--reporter=json" in run.argv and f"--outputFile={SCRATCH / 'report.json'}" in run.argv
    pattern = run.argv[run.argv.index("-t") + 1]
    assert re.match(pattern, "geometry > computes area") and re.match(pattern, "geometry perimeter of a square")
    assert not re.match(pattern, "geometry > perimeter > fails")
    cov = v.coverage_command(PROJ, cases[0], SCRATCH)
    assert cov.argv[-1] == F and "--coverage.provider=v8" in cov.argv and "--coverage.reporter=json" in cov.argv
    # Without it a failing test writes no coverage (Vitest's default).
    assert "--coverage.reportOnFailure" in cov.argv
    assert disc.argv[:2] == run.argv[:2] == cov.argv[:2] == ["node", "/nm/vitest.js"]
    assert (
        cov.coverage_dir == SCRATCH / "coverage" and f"--coverage.reportsDirectory={SCRATCH / 'coverage'}" in cov.argv
    )


@pytest.mark.usefixtures("installed")
def test_jest_commands() -> None:
    j = Jest()
    cases = j.parse_discovery(report("jest-discover.json"), PROJ)
    disc = j.discover_command(PROJ, SCRATCH)
    assert "--testNamePattern=(?!)" in disc.argv and "--testLocationInResults" in disc.argv and "--ci" in disc.argv
    run = j.run_command(PROJ, [cases[0]], SCRATCH)
    assert run.argv[-2:] == ["--runTestsByPath", F]
    assert run.argv[run.argv.index("-t") + 1] == "^(?:geometry(?: > | )computes area)$"
    cov = j.coverage_command(PROJ, cases[0], SCRATCH)
    assert cov.argv[-2:] == ["--runTestsByPath", F]
    assert {"--coverage", "--coverageProvider=v8", "--coverageReporters=json"} <= set(cov.argv)


@pytest.mark.usefixtures("installed")
def test_mocha_commands_and_c8() -> None:
    m = Mocha()
    cases = m.parse_discovery(report("mocha-dry.json"), PROJ)
    assert m.discover_command(PROJ, SCRATCH).argv[-1] == "--dry-run"
    run = m.run_command(PROJ, [cases[1]], SCRATCH)
    assert run.argv[-3:] == ["--grep", "^(?:geometry perimeter of a square)$", M]
    assert run.argv[:2] == ["node", "/nm/mocha.js"]
    assert run.argv[run.argv.index("--reporter-option") + 1] == f"output={SCRATCH / 'report.json'}"
    cov = m.coverage_command(PROJ, cases[1], SCRATCH)
    assert cov.argv[:4] == ["node", "/nm/c8.js", "--reporter=json", f"--report-dir={SCRATCH / 'coverage'}"]
    assert cov.argv[4:] == run.argv


def test_mocha_coverage_uses_nyc_when_the_project_has_no_c8(monkeypatch: pytest.MonkeyPatch) -> None:
    have = {"mocha", "nyc"}

    def bin_argv(root: Path, package: str, top: Path | None = None) -> list[str]:
        if package not in have:
            raise RunnerMissing(package)
        return ["node", f"/nm/{package}.js"]

    monkeypatch.setattr(runners, "bin_argv", bin_argv)
    m = Mocha()
    case = m.parse_discovery(report("mocha-dry.json"), PROJ)[0]
    cov = m.coverage_command(PROJ, case, SCRATCH)
    tool = ["node", "/nm/nyc.js", "--no-cache", "--reporter=json", f"--report-dir={SCRATCH / 'coverage'}"]
    assert cov.argv[:6] == [*tool, f"--temp-dir={SCRATCH / 'nyc'}"]
    assert cov.argv[6:] == m.run_command(PROJ, [case], SCRATCH).argv
    assert cov.coverage_dir == SCRATCH / "coverage"
    have.discard("nyc")
    with pytest.raises(RunnerMissing, match="neither c8 nor nyc"):
        m.coverage_command(PROJ, case, SCRATCH)


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize("runner", [Jest, Mocha])
def test_a_title_with_the_separator_in_it_is_still_selected(runner: type[JsRunner]) -> None:
    # Jest and Mocha join titles with a space; the ID splits a title holding " > " in two.
    case = Case(id=f"{F}::suite > a > b", framework=runner.framework, file=F, name="b")
    argv = runner().run_command(PROJ, [case], SCRATCH).argv
    pattern = argv[argv.index("-t" if runner is Jest else "--grep") + 1]
    assert re.match(pattern, "suite a > b") and re.match(pattern, "suite a b")


def test_mocha_coverage_drops_the_test_files() -> None:
    cov = Mocha().parse_coverage(report("coverage-c8.json"), PROJ, test_files=[M])
    assert list(cov) == ["src/geometry.js"]


def test_name_patterns_escape_and_match_each_placeholders() -> None:
    pat = name_pattern([["a.b (c)", "x[1] | y/$z", "row %s: ${a.b} %% done"]])
    assert re.match(pat, "a.b (c) > x[1] | y/whatever > row 7: 8 % done")
    assert re.match(pat, "a.b (c) x[1] | y/q row x: y % done")
    assert not re.match(pat, "a.b (c) > x[1] | y/whatever > row 7: 8 % done!")
    assert not re.match(pat, "aXb (c) > x[1] | y/q > row 7: 8 % done")
    rows = name_pattern([["row %$ of %#: %p"]])
    assert re.match(rows, "row 1 of 0: 'a'") and "%" not in rows
    # Only JavaScript syntax characters are escaped: `\#` is an error under the `u` flag.
    assert js_escape("#&~ -") == "#&~ -"


def test_split_failure() -> None:
    assert split_failure("Boom\nmore\n    at f (a.js:1:2)\n    at g") == ("Boom\nmore", "    at f (a.js:1:2)\n    at g")
    assert split_failure("only a message") == ("only a message", None)


def test_rel_path() -> None:
    root = Path("/work/proj")
    assert rel_path("/work/proj/src/a.ts", root) == "src/a.ts"
    assert rel_path("file:///work/proj/src/a.ts", root) == "src/a.ts"
    assert rel_path("src/a.ts", root) == "src/a.ts"
    assert rel_path("/work/other/a.ts", root) is None
    assert rel_path("/work/proj/node_modules/x/a.js", root) is None
    assert rel_path("../a.ts", root) is None
    # Windows: backslashes, file URLs and either case of the drive letter.
    win = PureWindowsPath("D:\\a\\proj")
    assert rel_path("d:\\a\\proj\\src\\a.ts", win) == "src/a.ts"
    assert rel_path("file:///D:/a/proj/src/a.ts", win) == "src/a.ts"
    assert rel_path("D:\\a\\project\\a.ts", win) is None
    assert rel_path("/work/projx/a.ts", root) is None


# Detection and the project's own binaries (TEST-08)


def _project(tmp_path: Path, pkg: dict[str, object] | None = None, files: tuple[str, ...] = ()) -> SubProject:
    if pkg is not None:
        (tmp_path / "package.json").write_text(json.dumps(pkg))
    for f in files:
        (tmp_path / f).write_text("")
    return SubProject(tmp_path, "p", "node")


def test_detect_from_dependencies_config_key_and_config_files(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    c = tmp_path / "c"
    for d in (a, b, c):
        d.mkdir()
    pa = _project(a, {"devDependencies": {"vitest": "^5"}})
    pb = _project(b, {"name": "b", "jest": {"testEnvironment": "node"}})
    pc = _project(c, {"name": "c"}, files=(".mocharc.yml",))
    assert [[r().detect(p) for r in RUNNERS] for p in (pa, pb, pc)] == [
        [True, False, False],
        [False, True, False],
        [False, False, True],
    ]
    assert not Vitest().detect(SubProject(a, "a", "python"))


def test_detect_survives_a_broken_package_json(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{not json")
    assert not uses(tmp_path, "jest", ())
    assert uses(tmp_path, "jest", ("jest.config.js",)) is False
    (tmp_path / "jest.config.js").write_text("")
    assert uses(tmp_path, "jest", ("jest.config.js",))


def _install(at: Path, package: str, bin_field: object, entry: str) -> Path:
    pkg = at / "node_modules" / package
    (pkg / entry).parent.mkdir(parents=True, exist_ok=True)
    (pkg / entry).write_text("")
    (pkg / "package.json").write_text(json.dumps({"name": package, "bin": bin_field}))
    return pkg / entry


def test_bin_runs_the_nearest_project_copy_with_node(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    app = ws / "packages" / "app"
    app.mkdir(parents=True)
    hoisted = _install(ws, "vitest", {"vitest": "./vitest.mjs"}, "vitest.mjs")
    # The entry runs with node, never a .bin shim: on Windows that is a .cmd file run by cmd.exe.
    assert bin_argv(app, "vitest", ws) == ["node", str(hoisted)]
    own = _install(app, "vitest", {"vitest": "./vitest.mjs"}, "vitest.mjs")
    assert bin_argv(app, "vitest", ws) == ["node", str(own)]
    jest = _install(ws, "jest", "./bin/jest.js", "bin/jest.js")  # `bin` as a string
    assert bin_argv(app, "jest", ws) == ["node", str(jest)]


def test_a_missing_runner_is_never_downloaded(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    app = ws / "app"
    app.mkdir(parents=True)
    _install(tmp_path, "vitest", {"vitest": "./vitest.mjs"}, "vitest.mjs")  # above the workspace
    with pytest.raises(RunnerMissing, match="vitest is not installed"):
        bin_argv(app, "vitest", ws)
    with pytest.raises(RunnerMissing):
        bin_argv(app, "vitest")
    _install(app, "mocha", {"other": "./x.js"}, "x.js")  # no bin entry named after the package
    with pytest.raises(RunnerMissing):
        bin_argv(app, "mocha", ws)


# Review minors from #94


def test_a_template_does_not_absorb_a_sibling_test_that_fits_its_placeholders() -> None:
    # Real Vitest 5.1: `-t '^(?:adds .*?)$'` for the template `adds %i` also ran the failing
    # sibling `adds negative numbers` (tests/fixtures/js_tests/project/each/adds.test.js).
    v = Vitest()
    cases = v.parse_discovery(report("vitest-each-list.json"), PROJ)
    template, sibling = cases
    assert (template.name, sibling.name) == ("adds %i", "adds negative numbers")
    known = {c.id for c in cases}
    raw = report("vitest-each-run.json")
    (res,) = v.parse_results(raw, PROJ, [template], known)
    assert (res.status, res.message) == ("passed", None)
    assert not v.ran_alone(raw, PROJ, template, known)
    # Without the discovered IDs the sibling reads as a row: why the wrapper passes them.
    assert v.parse_results(raw, PROJ, [template])[0].status == "failed"
    assert v.parse_results(raw, PROJ, [sibling], known)[0].status == "failed"


def test_a_mocha_hook_failure_fails_the_tests_it_blocked_with_its_error() -> None:
    # Real Mocha 12 (project/mh/hook.spec.js): a throwing beforeEach in "h" reports only the
    # hook; "h t" and "h u" never run, "ok v" passes.
    m = Mocha()
    f = "mh/hook.spec.js"
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in ("h t", "h u", "ok v")]
    results = m.parse_results(report("mocha-hook.json"), PROJ, cases)
    assert [r.status for r in results] == ["error", "error", "passed"]
    assert results[0].message == 'h "before each" hook for "t": setup broke'
    assert results[1].message == results[0].message
    assert results[0].stack is not None and "hook.spec.js:2" in results[0].stack
    # A test outside the hook's suite that went unreported is still "did not report".
    other = Case(id=f"{f}::okay w", framework="mocha", file=f, name="okay w")
    unreported = m.parse_results(report("mocha-hook.json"), PROJ, [other])[0]
    assert unreported.message == "No result: mocha did not report this test."


def test_a_failing_mocha_teardown_turns_the_test_it_followed_into_an_error() -> None:
    # Real Mocha 12 (project/mh/teardown.spec.js): afterEach throws after "h t", which Mocha
    # still reports as passed, then skips "h u"; `after` throws after "k w" (the last test).
    m = Mocha()
    f = "mh/teardown.spec.js"
    names = ("h t", "h u", "k v", "k w")
    cases = [Case(id=f"{f}::{t}", framework="mocha", file=f, name=t) for t in names]
    results = m.parse_results(report("mocha-teardown.json"), PROJ, cases)
    assert [r.status for r in results] == ["error", "error", "passed", "error"]
    assert results[0].message == 'h "after each" hook for "t": teardown broke'
    assert results[1].message == results[0].message
    assert results[3].message == 'k "after all" hook for "w": after all broke'


def test_mocha_ignores_a_broken_file_by_a_glob_that_matches_only_its_name() -> None:
    # Checked against Mocha 12: each of these names, given raw to --ignore, fails to match
    # itself, so the broken file loaded again; the escaped form leaves it out.
    m = Mocha()
    assert m.exclude_args(["t/[id].spec.js", "t/p(q)*?.js", "t/{x,y}!.js"]) == [
        "--ignore",
        "t/[[]id[]].spec.js",
        "--ignore",
        "t/p[(]q[)][*][?].js",
        "--ignore",
        "t/?x,y?!.js",
    ]
    pattern = glob_literal("t/[id].spec.js")
    assert fnmatch.fnmatchcase("t/[id].spec.js", pattern)
    assert not fnmatch.fnmatchcase("t/i.spec.js", pattern)


def test_a_teardown_after_a_failing_test_keeps_its_own_failure_first() -> None:
    own = Res("f::t", "failed", 3, "own failure", "    at t.js:1")
    hook = Res("f::t", "error", 0, "teardown broke", "    at t.js:2")
    assert with_teardown(own, hook) == Res("f::t", "error", 3, "own failure\nteardown broke", "    at t.js:1")
    passed = Res("f::t", "passed", 3)
    assert with_teardown(passed, hook) == Res("f::t", "error", 3, "teardown broke", "    at t.js:2")


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize("selected", [True, False])
def test_runs_load_the_live_reporters(selected: bool) -> None:
    case = Case(id=f"{F}::geometry > computes area", framework="vitest", file=F, name="computes area")
    tests = [case] if selected else []
    for name in ("vitest.mjs", "jest.cjs", "mocha.cjs"):
        assert (LIVE / name).is_file()
    vitest = Vitest().run_command(PROJ, tests, SCRATCH).argv
    assert "--reporter=json" in vitest and f"--reporter={LIVE / 'vitest.mjs'}" in vitest
    jest = Jest().run_command(PROJ, tests, SCRATCH).argv
    i = jest.index(f"--reporters={LIVE / 'jest.cjs'}")
    assert jest[i - 1] == "--reporters=default" and "--json" in jest
    # Jest's --reporters takes every bare word after it: the files must not follow it.
    assert i == len(jest) - 1 or jest[i + 1].startswith("-")
    mocha = Mocha().run_command(PROJ, tests, SCRATCH).argv
    r = mocha.index("--reporter")
    assert mocha[r + 1 : r + 4] == [str(LIVE / "mocha.cjs"), "--reporter-option", f"output={SCRATCH / 'report.json'}"]
    assert "json" not in mocha  # the live reporter is Mocha's JSON reporter, extended


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_jest_and_vitest_reporters_write_lines_and_never_throw(tmp_path: Path) -> None:
    # The reporters need nothing but node: call them as Jest and Vitest do, with a failure value
    # JSON cannot hold (a BigInt), and with nowhere to write. Neither may throw into the run.
    out = tmp_path / "live.jsonl"
    script = f"""
    const Jest = require({json.dumps(str(LIVE / "jest.cjs"))});
    const big = {{ ancestorTitles: ["s"], title: "t", status: "failed", duration: 1,
                   failureMessages: ["Error: no"], failureDetails: [{{ actual: 1n }}] }};
    const j = new Jest();
    j.onTestCaseResult({{ path: "/p/a.test.js" }}, big);
    j.onTestResult({{ path: "/p/a.test.js" }});
    import({json.dumps((LIVE / "vitest.mjs").as_uri())}).then(({{ default: Vitest }}) => {{
      const suite = {{ type: "suite", name: "s", parent: {{ type: "module" }} }};
      const test = {{ name: "u", parent: suite, module: {{ moduleId: "/p/b.test.js" }},
                     result: () => ({{ state: "failed", errors: [{{ message: "no", stack: "Error: no", v: 1n }}] }}),
                     diagnostic: () => ({{ duration: 2 }}) }};
      const v = new Vitest();
      v.onTestCaseResult(test);
      v.onTestCaseResult({{ name: "broken" }});  // a shape it does not expect
      v.onTestModuleEnd({{ moduleId: "/p/b.test.js" }});
    }});
    """
    env = {**os.environ, "CODEITHAX_JS_LIVE": str(out)}  # node on Windows needs SYSTEMROOT and the like
    subprocess.run([NODE, "-e", script], check=True, env=env, timeout=60)
    lines = [json.loads(x) for x in out.read_text().splitlines()]
    assert lines == [
        {
            "name": "/p/a.test.js",
            "assertionResults": [
                {
                    "ancestorTitles": ["s"],
                    "title": "t",
                    "status": "failed",
                    "duration": 1,
                    "failureMessages": ["Error: no"],
                }
            ],
        },
        {"fileEnd": "/p/a.test.js"},
        {
            "name": "/p/b.test.js",
            "assertionResults": [
                {
                    "ancestorTitles": ["s"],
                    "title": "u",
                    "status": "failed",
                    "duration": 2,
                    "failureMessages": ["Error: no"],
                }
            ],
        },
        {"fileEnd": "/p/b.test.js"},
    ]
    env["CODEITHAX_JS_LIVE"] = str(tmp_path / "no" / "such" / "dir" / "live.jsonl")
    subprocess.run([NODE, "-e", script], check=True, env=env, timeout=60)  # nowhere to write: no throw


def test_mocha_does_not_ignore_a_broken_file_by_a_glob_that_matches_a_neighbour(tmp_path: Path) -> None:
    # `?` stands for a leading `!` or a brace group's braces: "?b.spec.js" would also leave out
    # the healthy "ab.spec.js".
    for name in ("!b.spec.js", "ab.spec.js", "[id].spec.js", "c{d,e}.spec.js"):
        (tmp_path / name).write_text("")
    m = Mocha()
    files = ["!b.spec.js", "[id].spec.js", "c{d,e}.spec.js"]
    assert m.exclude_args(files, tmp_path) == ["--ignore", "[[]id[]].spec.js", "--ignore", "c?d,e?.spec.js"]
    assert m.exclude_args(files) == [a for f in sorted(files) for a in ("--ignore", glob_literal(f))]


def test_mocha_does_not_ignore_by_a_glob_whose_folder_part_matches_a_neighbour(tmp_path: Path) -> None:
    # "t{a,b}/a.spec.js" -> "t?a,b?/a.spec.js", which would also leave out the healthy "txa,bx/a.spec.js".
    for folder in ("t{a,b}", "txa,bx", "u{v,w}"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.spec.js").write_text("")
    assert Mocha().exclude_args(["t{a,b}/a.spec.js", "u{v,w}/a.spec.js"], tmp_path) == [
        "--ignore",
        "u?v,w?/a.spec.js",
    ]


def test_mocha_tests_get_the_line_where_the_file_writes_their_title() -> None:
    # Mocha's JSON gives no line: a title written once as a literal in its file gives it.
    root = REPORTS.parent / "project"
    raw = report("mocha-dry.json").replace(b"/work/proj", root.as_posix().encode())
    cases = Mocha().parse_discovery(raw, SubProject(root, "proj", "node"))
    assert [c.line for c in cases] == [5, 9, 12, 13]


def test_mocha_lines_reads_each_literal_once_and_gives_up_on_repeated_titles() -> None:
    source = "\n".join(
        [
            'describe("A", () => {',
            '  it("same", () => {});',
            "  it.only('it\\'s \"quoted\"', () => {});",
            "  specify(`a\\nb`, () => {});",
            "  submit('not a test');",
            '  expect(/x/.test("same")).toBe(true); obj.it("member"); obj. test("spaced");',
            '  foo.\n    it("chained");',
            '  xit("pending"); xspecify("also pending");',
            '  it("caf\\u00e9 \\x41\\u{1F600}\\0"); it("bad \\u12");',
            "  // Checks the area.",
            '  it("after a comment", () => {}); // done.',
            '  it("after another", () => {});',
            "});",
            'describe("B", () => { test.skip("same", () => {}); it("t\\\\x", () => {}); });',
        ]
    )
    assert runners.mocha_lines(source) == {
        "same": None,
        'it\'s "quoted"': 3,
        "a\nb": 4,
        "pending": 9,
        "also pending": 9,
        "caf\u00e9 A\U0001f600\x00": 10,
        "after a comment": 12,
        "after another": 13,
        "t\\x": 15,
    }


def test_mocha_lines_counts_lines_in_one_pass_over_a_large_file() -> None:
    n = 30_000
    source = "\n".join(f'it("t{i}", () => {{}});' for i in range(n))
    lines = runners.mocha_lines(source)
    assert len(lines) == n and lines["t0"] == 1 and lines[f"t{n - 1}"] == n


def test_mocha_discovery_without_a_readable_or_small_enough_file_gives_no_lines(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The report names files under /work/proj, which do not exist under tmp_path: no lines.
    raw = report("mocha-dry.json").replace(b"/work/proj", tmp_path.as_posix().encode())
    project = SubProject(tmp_path, "proj", "node")
    cases = Mocha().parse_discovery(raw, project)
    assert len(cases) == 4 and {c.line for c in cases} == {None}
    # A file over the size cap is not read either.
    (tmp_path / "mtest").mkdir()
    shutil.copy(REPORTS.parent / "project" / "mtest" / "geometry.spec.js", tmp_path / "mtest")
    assert [c.line for c in Mocha().parse_discovery(raw, project)] == [5, 9, 12, 13]
    monkeypatch.setattr(runners, "_MAX_SOURCE", 10)
    assert {c.line for c in Mocha().parse_discovery(raw, project)} == {None}


def test_mocha_lines_reads_strings_and_comments_whole() -> None:
    # A `//` in a string is not a comment, and a call in a comment or a string is not a test;
    # a `.` before a call makes it a member call even across a line or a comment, but a
    # number's own `.` does not.
    source = "\n".join(
        [
            'const s = "a.//b";',
            'it("real");',
            'chain("http://x").',
            ' it("member");',
            '// it("commented") ends.',
            '/* it("block") */',
            "let q = 'it(\"in string\")';",
            "foo. // a comment.",
            ' it("chained"); x = 1.',
            'it("after a number")',
        ]
    )
    assert runners.mocha_lines(source) == {"real": 2, "after a number": 10}


@pytest.mark.parametrize("typescript", [False, True])
def test_mocha_lines_skips_regex_literals(typescript: bool) -> None:
    # A regex holding `/*`, a backtick or a quote is no comment or string start.
    source = "\n".join(
        [
            's.replace(/\\/*$/, "");',
            "const re = /[`'\"]/;",
            "const re2 = /[/*]/;",
            'it("one", () => {});',
            "it(`two`, () => {}); it(`t${x}`, () => {});",
        ]
    )
    if typescript:
        source += '\nconst n: number = 1 as number;\nit("three", (): void => {});'
    want = {"one": 4, "two": 5} | ({"three": 7} if typescript else {})
    assert runners.mocha_lines(source, "ts" if typescript else "js") == want


def test_mocha_discovery_parses_typescript_files_with_their_grammar(tmp_path: Path) -> None:
    # TS-only syntax before a test (a type assertion, an enum, generics) would make the JS
    # grammar lose the tests after it; .ts and .tsx files are parsed as TypeScript, and .tsx as
    # TSX, where `it("x")` inside JSX is text, not a test.
    ts = [
        "const v = <number>foo;",
        "enum E { A }",
        'it("a", () => {});',
        "let s: Map<string, number[]>;",
        'it("b", () => {});',
    ]
    tsx = [
        "function wrap<T extends object>(v: T): T { return v; }",
        "enum E { A }",
        "let s: Map<string, number[]>;",
        'const el = <div>it("x")</div>;',
        'it("a", () => {});',
        'it("b", () => {});',
    ]
    (tmp_path / "t.spec.ts").write_text("\n".join(ts))
    (tmp_path / "t.spec.tsx").write_text("\n".join(tsx))
    (tmp_path / "t.spec.mts").write_text('it(\n  "a long title",\n  () => {},\n);')  # Prettier's split call
    titles = {"t.spec.ts": ("a", "b"), "t.spec.tsx": ("a", "b", "x"), "t.spec.mts": ("a long title",)}
    tests = [{"title": t, "fullTitle": t, "file": (tmp_path / f).as_posix()} for f, ts in titles.items() for t in ts]
    raw = json.dumps({"stats": {}, "tests": tests, "pending": [], "failures": [], "passes": []})
    cases = Mocha().parse_discovery(raw, SubProject(tmp_path, "proj", "node"))
    lines = [(c.file, c.line) for c in cases]
    assert lines == [
        ("t.spec.ts", 3),
        ("t.spec.ts", 5),
        ("t.spec.tsx", 5),
        ("t.spec.tsx", 6),
        ("t.spec.tsx", None),
        ("t.spec.mts", 1),
    ]
