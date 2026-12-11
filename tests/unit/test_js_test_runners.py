"""Vitest, Jest and Mocha adapters (TEST-01, TEST-03, TEST-05, TEST-08).

The reports in tests/fixtures/js_tests/reports are real output of Vitest 5.1, Jest 30.5, Mocha 12
and c8 run over tests/fixtures/js_tests/project, with the project path replaced by /work/proj.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PureWindowsPath

import pytest

from codeithax.lang.base import SubProject
from codeithax.lang.base import TestCase as Case
from codeithax.tests_sub.js import RUNNERS, Jest, Mocha, Vitest
from codeithax.tests_sub.js.common import (
    bin_argv,
    istanbul_lines,
    js_escape,
    name_pattern,
    rel_path,
    split_failure,
    uses,
)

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


def test_results_keep_only_the_asked_tests_in_order() -> None:
    cases = Jest().parse_discovery(report("jest-discover.json"), PROJ)
    asked = [cases[3], cases[0]]
    results = Jest().parse_results(report("jest-run.json"), PROJ, asked)
    assert [(r.test_id, r.status) for r in results] == [(cases[3].id, "failed"), (cases[0].id, "passed")]


def test_a_test_the_runner_did_not_report_is_an_error() -> None:
    ghost = Case(id=f"{F}::geometry > gone", framework="jest", file=F, name="gone")
    (res,) = Jest().parse_results(report("jest-run.json"), PROJ, [ghost])
    assert res.status == "error"
    assert res.message == "jest did not report this test"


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
    ],
)
def test_istanbul_coverage_gives_lines_that_ran(name: str, lines: list[int]) -> None:
    cov = Vitest().parse_coverage(report(name), PROJ)
    assert cov["src/geometry.js"] == lines
    # perimeter (5-7) and unused (9-11) did not run in "computes area".
    assert not {6, 10} & set(cov["src/geometry.js"])


def test_coverage_drops_node_modules_and_files_outside_the_project() -> None:
    stmt = {"statementMap": {"0": {"start": {"line": 3, "column": 0}, "end": {"line": 3, "column": 1}}}, "s": {"0": 2}}
    data = {
        "/work/proj/src/a.js": {"path": "/work/proj/src/a.js", **stmt},
        "/work/proj/node_modules/x/i.js": {"path": "/work/proj/node_modules/x/i.js", **stmt},
        "/elsewhere/b.js": {"path": "/elsewhere/b.js", **stmt},
        "/work/proj/src/none.js": {"path": "/work/proj/src/none.js", **stmt, "s": {"0": 0}},
    }
    assert istanbul_lines(data, PROJ.root) == {"src/a.js": [3]}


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


def test_vitest_commands() -> None:
    v = Vitest()
    cases = v.parse_discovery(report("vitest-list.json"), PROJ)
    disc = v.discover_command(PROJ, SCRATCH)
    assert disc.argv[-2:] == ["list", f"--json={SCRATCH / 'report.json'}"]
    assert disc.report == SCRATCH / "report.json" and disc.cwd == PROJ.root and disc.env == {"CI": "true"}
    run = v.run_command(PROJ, cases[:2], SCRATCH)
    assert run.argv[-1] == F and "--reporter=json" in run.argv and f"--outputFile={SCRATCH / 'report.json'}" in run.argv
    pattern = run.argv[run.argv.index("-t") + 1]
    assert re.match(pattern, "geometry > computes area") and re.match(pattern, "geometry perimeter of a square")
    assert not re.match(pattern, "geometry > perimeter > fails")
    cov = v.coverage_command(PROJ, cases[0], SCRATCH)
    assert cov.argv[-1] == F and "--coverage.provider=v8" in cov.argv and "--coverage.reporter=json" in cov.argv
    assert (
        cov.coverage_dir == SCRATCH / "coverage" and f"--coverage.reportsDirectory={SCRATCH / 'coverage'}" in cov.argv
    )


def test_jest_commands() -> None:
    j = Jest()
    cases = j.parse_discovery(report("jest-discover.json"), PROJ)
    disc = j.discover_command(PROJ, SCRATCH)
    assert "--testNamePattern=(?!)" in disc.argv and "--testLocationInResults" in disc.argv and "--ci" in disc.argv
    run = j.run_command(PROJ, [cases[0]], SCRATCH)
    assert run.argv[-2:] == ["--runTestsByPath", F]
    assert run.argv[run.argv.index("-t") + 1] == "^(?:geometry(?: )computes area)$"
    cov = j.coverage_command(PROJ, cases[0], SCRATCH)
    assert cov.argv[-2:] == ["--runTestsByPath", F]
    assert {"--coverage", "--coverageProvider=v8", "--coverageReporters=json"} <= set(cov.argv)


def test_mocha_commands_and_c8() -> None:
    m = Mocha()
    cases = m.parse_discovery(report("mocha-dry.json"), PROJ)
    assert m.discover_command(PROJ, SCRATCH).argv[-1] == "--dry-run"
    run = m.run_command(PROJ, [cases[1]], SCRATCH)
    assert run.argv[-3:] == ["--grep", "^(?:geometry perimeter of a square)$", M]
    assert run.argv[run.argv.index("--reporter-option") + 1] == f"output={SCRATCH / 'report.json'}"
    cov = m.coverage_command(PROJ, cases[1], SCRATCH)
    assert cov.argv[:5] == ["npx", "--no-install", "c8", "--reporter=json", f"--report-dir={SCRATCH / 'coverage'}"]
    assert cov.argv[5:] == run.argv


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


def test_bin_prefers_the_nearest_project_copy_within_the_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    pkg = ws / "packages" / "app"
    pkg.mkdir(parents=True)
    hoisted = ws / "node_modules" / ".bin"
    hoisted.mkdir(parents=True)
    (hoisted / "vitest").write_text("")
    assert bin_argv(pkg, "vitest", ws) == [str(hoisted / "vitest")]
    # Never above the workspace root, and without a copy npx must not download one.
    assert bin_argv(pkg, "vitest", pkg) == ["npx", "--no-install", "vitest"]
    assert bin_argv(pkg, "vitest") == ["npx", "--no-install", "vitest"]
    own = pkg / "node_modules" / ".bin"
    own.mkdir(parents=True)
    (own / "vitest").write_text("")
    assert bin_argv(pkg, "vitest", ws) == [str(own / "vitest")]
