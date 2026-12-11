"""Gate G2: every test framework, end to end on a small real project (TEST-01, TEST-03, TEST-04,
TEST-05, TEST-08).

Each sample project in ``tests/fixtures/g2/`` holds one module with ``add`` and ``sub`` and three tests:
one that passes and runs ``add``, one that fails on purpose, and one skipped on purpose. Each is copied,
indexed, trusted, then discovered, run and measured through the services, as the REST and MCP layers
start them, with the real runner.

A framework is skipped when its tools are missing: the JS runners come from a ``node_modules`` folder
named by ``CODEITHAX_E2E_NODE_MODULES`` (one with vitest, @vitest/coverage-v8, jest, mocha and c8), the
C++ ones need CMake, Ninja, clang with its LLVM tools, and GoogleTest or Catch2 3.7 where CMake finds them (a
sample that does not build here is skipped with the build output).
``scripts/g2_check.sh`` runs this file and fails when anything was skipped.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from codeithax.core.trust import set_trusted
from codeithax.services.core import Services
from conftest import make_venv

FIXTURES = Path(__file__).parent.parent / "fixtures" / "g2"
NODE_MODULES = os.environ.get("CODEITHAX_E2E_NODE_MODULES", "")


@dataclass(frozen=True)
class Sample:
    framework: str
    module: str  # the file that defines add and sub
    passed: str  # runner ids
    failed: str
    skipped: str
    add: str  # the symbol id of add


SAMPLES = {
    "pytest": Sample(
        "pytest",
        "calc.py",
        "test_calc.py::test_add",
        "test_calc.py::test_sub",
        "test_calc.py::test_later",
        "py:calc.py:add",
    ),
    "unittest": Sample(  # unittest.TestCase tests, run through the pytest adapter
        "pytest",
        "calc.py",
        "test_calc.py::CalcTest::test_add",
        "test_calc.py::CalcTest::test_sub",
        "test_calc.py::CalcTest::test_later",
        "py:calc.py:add",
    ),
    "vitest": Sample(
        "vitest",
        "src/calc.js",
        "test/calc.test.js::calc > adds",
        "test/calc.test.js::calc > subs",
        "test/calc.test.js::calc > later",
        "js:src/calc.js:add",
    ),
    "jest": Sample(
        "jest",
        "src/calc.js",
        "test/calc.test.js::calc > adds",
        "test/calc.test.js::calc > subs",
        "test/calc.test.js::calc > later",
        "js:src/calc.js:add",
    ),
    "mocha": Sample(
        "mocha",
        "src/calc.js",
        "test/calc.spec.js::calc adds",
        "test/calc.spec.js::calc subs",
        "test/calc.spec.js::calc later",
        "js:src/calc.js:add",
    ),
    "googletest": Sample(
        "googletest",
        "src/calc.cpp",
        "build/calc_gtest::Calc.Adds",
        "build/calc_gtest::Calc.Subs",
        "build/calc_gtest::Calc.Later",
        "cpp:src/calc.cpp:add#4e21",
    ),
    "catch2": Sample(
        "catch2",
        "src/calc.cpp",
        "build/calc_catch::adds",
        "build/calc_catch::subs",
        "build/calc_catch::later",
        "cpp:src/calc.cpp:add#4e21",
    ),
    "ctest": Sample("ctest", "src/calc.cpp", "ctest::adds", "ctest::subs", "ctest::later", "cpp:src/calc.cpp:add#4e21"),
}

CPP = ("googletest", "catch2", "ctest")
JS_PACKAGES = {"vitest": ("vitest", "@vitest/coverage-v8"), "jest": ("jest",), "mocha": ("mocha", "c8")}


def _missing(framework: str) -> str | None:
    """Why this framework cannot run here, or None."""
    if framework in JS_PACKAGES:
        if shutil.which("node") is None:
            return "node is not installed"
        lacking = [p for p in JS_PACKAGES[framework] if not (Path(NODE_MODULES) / p / "package.json").is_file()]
        return f"CODEITHAX_E2E_NODE_MODULES lacks {', '.join(lacking)}" if not NODE_MODULES or lacking else None
    if framework in CPP:
        tools = ("cmake", "ninja", "clang++", "llvm-profdata", "llvm-cov")
        lacking = [t for t in tools if shutil.which(t) is None]
        return f"{', '.join(lacking)} not installed" if lacking else None
    return None


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _build_cpp(root: Path) -> str | None:
    """Configure and build with clang's coverage instrumentation; why it failed, or None."""
    flags = "-fprofile-instr-generate -fcoverage-mapping"
    configure = ["cmake", "-S", ".", "-B", "build", "-G", "Ninja", "-DCMAKE_CXX_COMPILER=clang++"]
    for cmd in ([*configure, f"-DCMAKE_CXX_FLAGS={flags}"], ["cmake", "--build", "build"]):
        res = subprocess.run(cmd, cwd=root, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            return res.stdout[-1500:] + res.stderr[-1500:]
    return None


def _project(tmp_path: Path, framework: str) -> Path:
    why = _missing(framework)
    if why:
        pytest.skip(why)
    root = tmp_path / framework
    shutil.copytree(FIXTURES / framework, root)
    if framework in ("pytest", "unittest"):
        make_venv(root)
    elif framework in JS_PACKAGES:
        (root / "node_modules").symlink_to(Path(NODE_MODULES).resolve(), target_is_directory=True)
    else:
        failed = _build_cpp(root)
        if failed:  # GoogleTest or Catch2 not where CMake looks, or a clang this machine's C++ library refuses
            pytest.skip(f"the {framework} sample does not build here (g2_check.sh fails on this): {failed[-600:]}")
    set_trusted(root, True)
    return root


def _done(services: Services, wid: str, job: str) -> dict[str, object]:
    services.jobs.wait(job, timeout=600)
    found = services.job_status(wid, job)
    assert found["state"] == "done", found
    result = found["result"]
    assert isinstance(result, dict)
    return result


@pytest.mark.parametrize("framework", sorted(SAMPLES))
def test_discover_run_and_measure_a_real_project(tmp_path: Path, services: Services, framework: str) -> None:
    s = SAMPLES[framework]
    root = _project(tmp_path, framework)
    wid = str(services.open_workspace(root)["id"])
    _done(services, wid, services.start_index(wid)["job_id"])

    # Vitest lists only the tests that would run: its skipped test is not discovered (a known limit,
    # architecture.md), so its run stores two results.
    skips = framework != "vitest"
    found = _done(services, wid, services.start_test_discovery(wid)["job_id"])
    # A CMake build folder is used by all three C++ frameworks; each test belongs to one of them.
    others = {f: {"tests": 0, "broken": 0} for f in CPP if f != framework} if framework in CPP else {}
    assert found["frameworks"] == {s.framework: {"tests": 2 + skips, "broken": 0}, **others}, found
    ids = {key: f"{s.framework}:{runner_id}" for key, runner_id in (("p", s.passed), ("f", s.failed), ("s", s.skipped))}
    if not skips:
        del ids["s"]
    listed = {t["id"] for t in services.list_tests(wid, limit=100)["items"]}
    assert listed == set(ids.values()), listed

    ran = _done(services, wid, services.start_test_run(wid)["job_id"])
    assert ran["counts"] == {"passed": 1, "failed": 1, "skipped": int(skips), "error": 0}, ran
    last = {t["id"]: t["last_status"] for t in services.list_tests(wid, limit=100)["items"]}
    status = {"p": "passed", "f": "failed", "s": "skipped"}
    assert last == {tid: status[key] for key, tid in ids.items()}, last

    # A chosen test runs alone, as the service passes it back from the store.
    alone = _done(services, wid, services.start_test_run(wid, [ids["f"]])["job_id"])
    assert alone["counts"] == {"passed": 0, "failed": 1, "skipped": 0, "error": 0}, alone

    passed = ids["p"]
    measured = _done(services, wid, services.start_test_coverage(wid, [passed])["job_id"])
    assert measured["tests"] == 1, measured
    lines = {i["symbol_id"]: i for i in services.test_coverage(wid, passed)["items"]}
    assert s.add in lines, lines
    assert lines[s.add]["line_ratio"] > 0, lines
    assert not any(":sub" in sid for sid in lines), lines  # the test that runs add never runs sub
    linked = {t["id"]: t["link_types"] for t in services.tests_for(wid, s.add)["items"]}
    assert "coverage" in linked.get(passed, []), linked
