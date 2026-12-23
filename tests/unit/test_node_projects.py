"""JavaScript tests of projects below the workspace folder (TEST-01, ADR-88), with a stand-in for the runner:
the real ones have their own tests (test_js_test_adapters.py)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from codeithax.core.trust import set_trusted
from codeithax.lang.base import CoverageData, RunOptions, SubProject
from codeithax.lang.base import TestCase as Case
from codeithax.lang.base import TestResult as Result
from codeithax.services import testing
from codeithax.services.core import Services
from codeithax.services.node_projects import NodeProjects, node_folders
from codeithax.tests_sub.js import ADAPTERS
from codeithax.tests_sub.js.adapters import JsAdapter
from codeithax.tests_sub.python_env import PythonEnv


class Runner:
    """Uses vitest when the package.json says so; the word `broken` there makes it fail, `absent` means that
    its packages are not installed."""

    framework = "vitest"

    def __init__(self, top: Path | None = None) -> None:
        self.known: list[str] = []

    def _says(self, project: SubProject, word: str) -> bool:
        manifest = project.root / "package.json"
        return manifest.is_file() and word in manifest.read_text()

    def detect(self, project: SubProject) -> bool:
        return project.kind == "node" and self._says(project, "vitest")

    def installed(self, project: SubProject) -> bool:
        return not self._says(project, "absent")

    def remember(self, project: SubProject, cases: list[Case]) -> None:
        self.known = [f"{c.id} in {c.file}" for c in cases]

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[Case]:
        if self._says(project, "broken"):
            raise RuntimeError("the config is broken")
        return [Case("a.test.ts::adds", "vitest", "a.test.ts", 3, "adds")]

    def run(self, project: SubProject, tests: list[Case], opts: RunOptions) -> Iterator[Result]:
        for c in tests or self.discover(project, opts):
            assert (c.id, c.file) == ("a.test.ts::adds", "a.test.ts")  # as its own runner names it
            if self._says(project, "broken"):
                raise RuntimeError("the config is broken")
            yield Result(c.id, "passed", 2)

    def run_with_coverage(self, project: SubProject, test: Case, opts: RunOptions) -> CoverageData | None:
        assert test.id == "a.test.ts::adds"
        if self._says(project, "unmeasured"):
            raise RuntimeError("no coverage tool")
        return {f"{project.root.name}.ts": [1]}

    def batch_coverage(self, project: SubProject, tests: list[Case], opts: RunOptions) -> None:
        return None

    def executable_lines(self, project: SubProject) -> CoverageData:
        return {f"{project.root.name}.ts": [1, 2]}


def _make(top: Path) -> JsAdapter:
    return cast(JsAdapter, Runner(top))


def _package(root: Path, folder: str, text: str = "vitest") -> None:
    (root / folder).mkdir(parents=True, exist_ok=True)
    (root / folder / "package.json").write_text(f'{{"keywords": ["{text}"]}}')


@pytest.fixture
def root(tmp_path: Path) -> Path:
    at = tmp_path / "proj"
    at.mkdir()
    set_trusted(at, True)
    return at


def _projects(root: Path) -> tuple[NodeProjects, SubProject]:
    return NodeProjects(_make, root, node_folders(root)), SubProject(root, ".", "node")


def _case(id: str) -> Case:
    return Case(id, "vitest", id.split("::")[0], 3, "adds")


OPTS = RunOptions(timeout_s=60)


def test_folders_with_a_package_json_are_found_outer_ones_first(root: Path) -> None:
    for folder in ("web/packages/app", "web", "docs/site"):
        _package(root, folder)
    _package(root, ".")  # the workspace folder itself is not below it
    _package(root, "tests/fixtures/sample")
    _package(root, "web/node_modules/lib")
    _package(root, "out/copy")
    (root / ".gitignore").write_text("out/\n")
    _package(root, "a/b/c/d/e/f")
    _package(root, "a/b/c/d/e/f/g")  # deeper than MAX_DEPTH
    assert node_folders(root) == ["web", "docs/site", "web/packages/app", "a/b/c/d/e/f"]


def test_a_folder_that_is_not_trusted_itself_is_left_out(root: Path) -> None:
    _package(root, "web/inner")
    _package(root, "web")
    _package(root, "tools")
    set_trusted(root / "web", False)
    assert node_folders(root) == ["tools"]


def test_the_number_of_folders_is_limited(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("codeithax.services.node_projects.MAX_FOLDERS", 2)
    for folder in ("a/deep", "b", "c", "d"):
        _package(root, folder)
    assert node_folders(root) == ["b", "c"]  # the outer ones are kept


def test_tests_are_named_from_the_workspace_folder(root: Path) -> None:
    _package(root, "web")
    _package(root, "docs")
    js, project = _projects(root)
    assert js.detect(project)
    assert [(c.id, c.file, c.line) for c in js.discover(project)] == [
        ("docs/a.test.ts::adds", "docs/a.test.ts", 3),
        ("web/a.test.ts::adds", "web/a.test.ts", 3),
    ]
    everything = [r.test_id for r in js.run(project, [], OPTS)]
    assert everything == ["docs/a.test.ts::adds", "web/a.test.ts::adds"]
    assert [r.test_id for r in js.run(project, [_case("web/a.test.ts::adds")], OPTS)] == ["web/a.test.ts::adds"]


def test_the_outermost_project_that_uses_the_framework_has_the_tests(root: Path) -> None:
    _package(root, "web")
    _package(root, "web/packages/app")
    js, project = _projects(root)
    assert [c.id for c in js.discover(project)] == ["web/a.test.ts::adds"]
    _package(root, ".")
    js, project = _projects(root)
    assert [c.id for c in js.discover(project)] == ["a.test.ts::adds"]


def test_a_folder_without_its_packages_is_named_and_not_run(root: Path) -> None:
    _package(root, "web", "vitest absent")
    _package(root, "docs", "jest absent")  # another framework
    js, project = _projects(root)
    assert not js.detect(project) and js.not_installed == ["web"]


def test_one_project_that_cannot_list_its_tests_is_a_broken_test(root: Path) -> None:
    _package(root, "docs", "vitest broken")
    _package(root, "web")
    js, project = _projects(root)
    found = js.discover(project)
    assert [(c.id, c.file, c.error) for c in found] == [
        ("web/a.test.ts::adds", "web/a.test.ts", None),
        ("docs/package.json", "docs/package.json", "the config is broken"),
    ]
    js.remember(project, found)  # the stand-in is no test of docs
    assert [cast(Runner, p.adapter).known for p in js._places] == [[], ["a.test.ts::adds in a.test.ts"]]

    got: list[str] = []
    with pytest.raises(RuntimeError, match=r"^docs: the config is broken$"):
        got.extend(r.test_id for r in js.run(project, [], OPTS))
    assert got == ["web/a.test.ts::adds"]  # the others ran first


def test_when_no_project_can_list_its_tests_the_discovery_fails(root: Path) -> None:
    _package(root, "web", "vitest broken")
    js, project = _projects(root)
    with pytest.raises(RuntimeError, match=r"^web: the config is broken$"):
        js.discover(project)


def test_a_test_whose_project_is_gone_gets_an_error(root: Path) -> None:
    _package(root, "web")
    js, project = _projects(root)
    got = list(js.run(project, [_case("old/a.test.ts::adds"), _case("web/a.test.ts::adds")], OPTS))
    assert [(r.test_id, r.status) for r in got] == [
        ("old/a.test.ts::adds", "error"),
        ("web/a.test.ts::adds", "passed"),
    ]
    assert "no project runs vitest" in str(got[0].message)


def test_a_cancelled_run_starts_no_other_project(root: Path) -> None:
    _package(root, "docs")
    _package(root, "web")
    js, project = _projects(root)
    asked = iter([False, True])
    got = list(js.run(project, [], RunOptions(timeout_s=60, cancelled=lambda: next(asked))))
    assert [r.test_id for r in got] == ["docs/a.test.ts::adds"]


def test_coverage_files_are_named_from_the_workspace_folder(root: Path) -> None:
    _package(root, "docs")
    _package(root, "web")
    js, project = _projects(root)
    assert js.run_with_coverage(project, _case("web/a.test.ts::adds"), OPTS) == {"web/web.ts": [1]}
    assert js.run_with_coverage(project, _case("old/a.test.ts::adds"), OPTS) is None
    assert js.executable_lines(project) == {"docs/docs.ts": [1, 2], "web/web.ts": [1, 2]}


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_runner_counts_as_installed_in_its_project_or_hoisted_to_a_folder_above(
    root: Path, adapter: type[JsAdapter]
) -> None:
    """The real adapters: nothing is started to tell."""
    name = adapter(root).framework
    for folder in ("web", "docs"):
        (root / folder).mkdir()
        (root / folder / "package.json").write_text(json.dumps({"devDependencies": {name: "1"}}))

    def install(at: Path) -> None:
        (at / "node_modules" / name).mkdir(parents=True)
        (at / "node_modules" / name / "package.json").write_text(json.dumps({"bin": {name: "run.js"}}))
        (at / "node_modules" / name / "run.js").write_text("")

    def found() -> tuple[bool, list[str], list[str]]:
        js = NodeProjects(adapter, root, node_folders(root))
        return js.detect(SubProject(root, ".", "node")), [p.prefix for p in js._places], js.not_installed

    assert found() == (False, [], ["docs", "web"])
    install(root / "web")
    assert found() == (True, ["web/"], ["docs"])
    install(root)
    assert found() == (True, ["docs/", "web/"], [])


def test_a_project_that_cannot_measure_is_asked_once(root: Path) -> None:
    _package(root, "docs", "vitest unmeasured")
    _package(root, "web2", "vitest")
    _package(root, "web", "vitest absent")
    js, project = _projects(root)
    assert js.detect(project)
    docs, other = _case("docs/a.test.ts::adds"), _case("web2/a.test.ts::adds")
    assert js.run_with_coverage(project, docs, RunOptions()) is None
    _package(root, "docs")  # it would work now: it is not asked again
    assert js.run_with_coverage(project, docs, RunOptions()) is None
    assert js.run_with_coverage(project, other, RunOptions()) == {"web2/web2.ts": [1]}
    assert js.left_out("web/a.test.ts::adds") == "web" and js.left_out(other.id) is None
    assert js.coverage_failure([docs, other]) == "docs: no coverage tool"


def test_the_workspace_folder_that_cannot_measure_says_only_why(root: Path) -> None:
    _package(root, ".", "vitest unmeasured")
    js, project = _projects(root)
    assert js.detect(project)
    assert js.run_with_coverage(project, _case("a.test.ts::adds"), RunOptions()) is None
    assert js.coverage_failure([]) == "no coverage tool"


@pytest.mark.parametrize("has_python", [False, True])
def test_the_services_find_and_run_the_tests_of_a_subfolder(
    root: Path, monkeypatch: pytest.MonkeyPatch, has_python: bool
) -> None:
    monkeypatch.setattr(testing, "JS_ADAPTERS", (Runner,))
    monkeypatch.setattr(testing, "CPP_ADAPTERS", ())
    python = PythonEnv(Path(sys.executable), "path") if has_python else None  # no Python test here: not to be blamed
    monkeypatch.setattr(testing, "find_python", lambda _root: python)
    _package(root, "web")
    _package(root, "site", "vitest absent")
    (root / "web" / "a.test.ts").write_text('import { test } from "vitest";\n\ntest("adds", () => {});\n')
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])

        def done(job: str) -> dict[str, object]:
            services.jobs.wait(job, timeout=60)
            status = services.job_status(wid, job)
            assert status["state"] == "done", status
            return cast(dict[str, object], status["result"])

        def failure(job: str) -> str:
            services.jobs.wait(job, timeout=60)
            status = services.job_status(wid, job)
            assert status["state"] == "failed", status
            return str(status["result"]["error"])

        found = done(services.start_test_discovery(wid)["job_id"])
        assert found["frameworks"] == {"vitest": {"tests": 1, "broken": 0}}
        assert found["not_installed"] == [{"framework": "vitest", "folder": "site"}]
        assert [t["file"] for t in services.list_tests(wid)["items"]] == ["web/a.test.ts"]
        done(services.start_test_run(wid, ["vitest:web/a.test.ts::adds"])["job_id"])
        assert services.list_tests(wid, last="passed")["total"] == 1

        chosen = "vitest:web/a.test.ts::adds"
        _package(root, "docs", "vitest unmeasured")
        done(services.start_test_discovery(wid)["job_id"])
        assert failure(services.start_test_coverage(wid)["job_id"]) == "vitest: docs: no coverage tool"
        assert services.test_coverage(wid, chosen)["measured"]  # the first project's failure stops only its own
        _package(root, "docs", "vitest absent")
        again = done(services.start_test_discovery(wid)["job_id"])  # counts what it found, and keeps the rest
        assert again["tests"] == 1 and services.list_tests(wid)["total"] == 2
        _package(root, "docs", "nothing")

        _package(root, "web", "vitest absent")  # its packages are gone: its tests stay, and say what to do
        gone = done(services.start_test_discovery(wid)["job_id"])
        assert gone["tests"] == 0 and [t["id"] for t in services.list_tests(wid)["items"]] == [chosen]
        done(services.start_test_run(wid, [chosen])["job_id"])
        assert services.list_tests(wid)["items"][0]["last_message"] == (
            "No result: the packages of web are not installed."
        )
        assert failure(services.start_test_coverage(wid, [chosen])["job_id"]) == (
            "vitest: web: its packages are not installed"
        )

        (root / "web" / "package.json").unlink()  # nothing to run: the job still says what it left out
        left = done(services.start_test_discovery(wid)["job_id"])
        assert left["tests"] == 0 and left["not_installed"] == found["not_installed"]
        for start in (services.start_test_run, services.start_test_coverage):
            job = start(wid)["job_id"]
            services.jobs.wait(job, timeout=60)
            status = services.job_status(wid, job)
            assert status["state"] == "failed"  # and it blames no missing Python
            assert status["result"]["error"] == "the packages of site (vitest) are not installed"

        _package(root, "docs", "vitest broken")
        _package(root, "web")
        done(services.start_test_discovery(wid)["job_id"])
        assert services.list_tests(wid)["total"] == 2  # with the broken test that says docs has a broken config
        _package(root, "docs", "vitest absent")  # it cannot be looked at now: what was wrong then says nothing
        done(services.start_test_discovery(wid)["job_id"])
        assert services.list_tests(wid)["total"] == 1

        _package(root, "docs", "vitest broken")
        (root / "web" / "package.json").unlink()
        job = services.start_test_discovery(wid)["job_id"]
        services.jobs.wait(job, timeout=60)
        assert services.job_status(wid, job)["result"]["error"] == (
            "vitest: docs: the config is broken; not looked for: site (vitest), whose packages are not installed"
        )
    finally:
        services.close()


def test_an_installed_project_inside_one_that_is_not_keeps_its_own_tests(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(testing, "JS_ADAPTERS", (Runner,))
    monkeypatch.setattr(testing, "CPP_ADAPTERS", ())
    monkeypatch.setattr(testing, "find_python", lambda _root: None)
    _package(root, "web", "vitest absent")
    _package(root, "web/app")
    found = [Case("a.test.ts::adds", "vitest", "a.test.ts", 3, "adds"), Case("b", "vitest", "b.test.ts", 1, "b")]
    monkeypatch.setattr(Runner, "discover", lambda *_args: found)
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])

        def done(job: str) -> None:
            services.jobs.wait(job, timeout=60)
            assert services.job_status(wid, job)["state"] == "done", services.job_status(wid, job)

        done(services.start_test_discovery(wid)["job_id"])
        assert services.list_tests(wid)["total"] == 2
        found[:] = [Case("a.test.ts::adds", "vitest", "a.test.ts", 42, "adds")]  # one moved, one was removed
        done(services.start_test_discovery(wid)["job_id"])
        tests = [(t["id"], t["line"]) for t in services.list_tests(wid)["items"]]
        assert tests == [("vitest:web/app/a.test.ts::adds", 42)]
        done(services.start_test_coverage(wid, [tests[0][0]])["job_id"])
    finally:
        services.close()
