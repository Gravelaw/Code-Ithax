"""Per-test coverage stored per symbol (TEST-03, ADR-34): the tests.coverage job, GET /tests/coverage."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import ClassVar

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.lang.base import RunOptions, SubProject
from codeithax.lang.base import TestCase as Case
from codeithax.mcp.lean import unpack
from codeithax.services import testing
from codeithax.services.core import Services
from codeithax.store.repo import pack_lines, unpack_lines
from conftest import make_venv

CALC = "def add(a, b):\n    return a + b\n\n\nclass Box:\n    def size(self):\n        return add(1, 1)\n"
TESTS = (
    "from calc import Box, add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\n"
    "def test_box():\n    assert Box().size() == 2\n"
)
JS = "export function twice(x) {\n  return x * 2;\n}\n"


class FakeJest:
    """No batch: one coverage run per test, as the JS adapters do."""

    framework = "jest"
    asked: ClassVar[list[str]] = []

    def __init__(self, top: Path | None = None) -> None:
        self.top = top

    def detect(self, project: SubProject) -> bool:
        return project.kind == "node" and (project.root / "package.json").is_file()

    def discover(self, project: SubProject, opts: RunOptions | None = None) -> list[Case]:
        return [
            Case("t/a.test.js::twice", "jest", "t/a.test.js", 1, "twice"),
            Case("t/a.test.js::none", "jest", "t/a.test.js", 5),
        ]

    def run(self, project: SubProject, tests: list[Case], opts: RunOptions) -> Iterator[object]:
        return iter(())

    def batch_coverage(self, project: SubProject, tests: list[Case], opts: RunOptions) -> None:
        return None

    def remember(self, project: SubProject, cases: list[Case]) -> None:
        pass

    def executable_lines(self, project: SubProject) -> dict[str, list[int]]:
        return {}

    def run_with_coverage(self, project: SubProject, test: Case, opts: RunOptions) -> dict[str, list[int]] | None:
        FakeJest.asked.append(test.id)
        return {"twice.js": [2], "elsewhere.js": [9]} if test.id.endswith("twice") else None


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(testing, "JS_ADAPTERS", (FakeJest,))
    monkeypatch.setattr(FakeJest, "asked", [])
    root = tmp_path / "proj"
    root.mkdir()
    (root / "calc.py").write_text(CALC)
    (root / "test_calc.py").write_text(TESTS)
    (root / "twice.js").write_text(JS)
    (root / "package.json").write_text("{}\n")
    make_venv(root)
    set_trusted(root, True)
    return root


def _done(services: Services, wid: str, job: str) -> dict[str, object]:
    services.jobs.wait(job, timeout=120)
    found = services.job_status(wid, job)
    assert found["state"] == "done", found
    result = found["result"]
    assert isinstance(result, dict)
    return result


def test_lines_are_packed_losslessly() -> None:
    assert unpack_lines(pack_lines([7, 3, 3, 70000])) == [3, 7, 70000]


def test_coverage_is_stored_per_test_and_symbol(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    got = _done(services, wid, services.start_test_coverage(wid)["job_id"])
    assert got["frameworks"] == ["jest", "pytest"] and got["tests"] == 3  # jest's "none" gave no coverage
    assert FakeJest.asked == ["t/a.test.js::twice", "t/a.test.js::none"]  # one run per test

    add = services.test_coverage(wid, "pytest:test_calc.py::test_add")
    assert add["run_id"] and [(i["symbol_id"], i["lines"], i["line_ratio"]) for i in add["items"]] == [
        ("py:calc.py:add", [2], 0.5)  # `def add` ran at import time; line 2 of its two
    ]
    box = {i["symbol_id"]: i["lines"] for i in services.test_coverage(wid, "pytest:test_calc.py::test_box")["items"]}
    assert box == {"py:calc.py:Box.size": [7], "py:calc.py:add": [2]}  # the innermost symbol takes a line
    js = services.test_coverage(wid, "jest:t/a.test.js::twice")["items"]
    assert [(i["symbol_id"], i["lines"]) for i in js] == [("js:twice.js:twice", [2])]  # unindexed file dropped
    assert services.test_coverage(wid, "jest:t/a.test.js::none") == {
        "test_id": "jest:t/a.test.js::none", "run_id": None, "measured": False, "items": []
    }  # fmt: skip  # no coverage that was this test's alone: never measured

    (project / "calc.py").write_text(CALC.replace("return a + b", "return b + a"))  # a chosen test, again
    one = _done(services, wid, services.start_test_coverage(wid, ["pytest:test_calc.py::test_add"])["job_id"])
    assert one["frameworks"] == ["pytest"] and one["tests"] == 1
    assert services.test_coverage(wid, "pytest:test_calc.py::test_add")["run_id"] != add["run_id"]

    with pytest.raises(CodeIthaxError) as e:
        services.test_coverage(wid, "pytest:nope")
    assert e.value.code == "unknown_test"
    with pytest.raises(CodeIthaxError) as e:
        services.start_test_coverage(wid, ["pytest:nope"])
    assert e.value.code == "not_found"


def test_measuring_says_how_many_tests_are_done_as_each_finishes(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    said: list[tuple[float, str]] = []
    publish = services.bus.publish

    def spy(kind: str, workspace: str | None, **data: object) -> object:
        if kind == "job.progress":
            said.append((round(float(str(data["progress"])), 2), str(data["detail"])))
            if len(said) == 1:
                (project / "told").touch()
        return publish(kind, workspace, **data)

    monkeypatch.setattr(services.bus, "publish", spy)
    # Pytest goes first. Its second test ends only once the first one's progress is out, so progress that comes when
    # pytest has ended is too late.
    (project / "test_calc.py").write_text(
        TESTS + "    import pathlib, time\n    here = pathlib.Path(__file__).parent\n    end = time.monotonic() + 30\n"
        "    while not (here / 'told').exists() and time.monotonic() < end:\n        time.sleep(0.02)\n"
        "    (here / ('in_time' if (here / 'told').exists() else 'late')).touch()\n"
    )
    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    assert (project / "in_time").exists() and not (project / "late").exists()
    # Pytest's two in one run, then two Jest tests, each run alone: one count over both frameworks.
    assert said == [(n / 4 if n < 4 else 0.99, f"{n} tests measured") for n in (1, 2, 3, 4)]


def test_coverage_routes(project: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    port, token = 47128, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        wid = c.post("/api/v1/ws", json={"root": str(project)}).json()["id"]
        r = c.get(f"/api/v1/ws/{wid}/tests/coverage", params={"test": "pytest:nope"})
        assert r.status_code == 404 and r.json()["code"] == "unknown_test"
        assert c.get(f"/api/v1/ws/{wid}/tests/links", params={"test": "pytest:nope"}).json()["code"] == "unknown_test"
        job = c.post(f"/api/v1/ws/{wid}/tests/coverage").json()["job_id"]
        services.jobs.wait(job, timeout=120)
        assert services.job_status(wid, job)["state"] == "done"
        assert "tests.coverage" in c.get("/api/v1/hello").json()["capabilities"]
        set_trusted(project, False)
        r = c.post(f"/api/v1/ws/{wid}/tests/coverage", json={"test_ids": None})
        assert r.status_code == 403 and r.json()["code"] == "untrusted_workspace"


def test_a_framework_that_cannot_measure_fails_the_job_after_the_others(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])

    def broken(self: FakeJest, project: SubProject, test: Case, opts: RunOptions) -> None:
        raise RuntimeError("jest could not start")

    monkeypatch.setattr(FakeJest, "run_with_coverage", broken)
    job = services.start_test_coverage(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and failed["result"]["error"] == "jest: jest could not start"
    assert services.test_coverage(wid, "pytest:test_calc.py::test_add")["items"]  # pytest's was stored


def test_coverage_links_tests_to_the_code_they_ran(project: Path, services: Services) -> None:
    (project / "t").mkdir()
    (project / "t" / "a.test.js").write_text("import { twice } from '../twice.js';\ntest('twice', () => twice(1));\n")
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    store = services.workspaces.get(wid).store
    (project / "test_later.py").write_text("from calc import add\n\n\ndef test_later():\n    assert add(0, 0) == 0\n")
    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    assert store.coverage_of("pytest:test_later.py::test_later") == []  # collected after discovery: not stored

    def covers() -> set[tuple[str, str]]:
        rows = store._read("SELECT src, dst FROM idx.v_edges WHERE kind='covers'")
        return {(r[0], r[1]) for r in rows}

    want = {
        ("py:test_calc.py:test_add", "py:calc.py:add"),
        ("py:test_calc.py:test_box", "py:calc.py:add"),
        ("py:test_calc.py:test_box", "py:calc.py:Box.size"),
        ("js:t/a.test.js:<module>", "js:twice.js:twice"),  # a JS test has no symbol: its file's module
    }
    assert covers() == want
    box = {i["id"]: i for i in services.tests_for(wid, "py:calc.py:Box.size")["items"]}["pytest:test_calc.py::test_box"]
    assert box["link_confidence"] == "high" and box["link_types"] == ["coverage", "static"]
    linked = {i["id"]: i["link_types"] for i in services.test_links(wid, "pytest:test_calc.py::test_add")["items"]}
    assert linked["py:calc.py:add"] == ["coverage", "static"]
    assert services.test_status(wid)["symbols"]["py:calc.py:Box.size"] == "not_run"  # linked, never run

    (project / "other.py").write_text("x = 1\n")  # an index pass keeps the covers edges
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert covers() == want
    (project / "test_calc.py").write_text(TESTS.replace("def test_box", "def test_crate"))
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])  # discovery links again
    # test_box is no longer discovered: its coverage gives nothing (not even from its file's module).
    assert covers() == {
        ("py:test_calc.py:test_add", "py:calc.py:add"),
        ("js:t/a.test.js:<module>", "js:twice.js:twice"),
    }


def test_coverage_of_one_js_test_is_not_given_to_its_siblings(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "twice.js").write_text(JS + "export function half(x) {\n  return x / 2;\n}\n")
    (project / "t").mkdir()
    (project / "t" / "a.test.js").write_text("import { half, twice } from '../twice.js';\n")
    cases = [Case("t/a.test.js::twice", "jest", "t/a.test.js", 1), Case("t/a.test.js::half", "jest", "t/a.test.js", 2)]
    monkeypatch.setattr(FakeJest, "discover", lambda self, p, o=None: cases)
    runs = {"t/a.test.js::twice": {"twice.js": [2]}, "t/a.test.js::half": {"twice.js": [5]}}
    monkeypatch.setattr(FakeJest, "run_with_coverage", lambda self, p, test, o: runs[test.id])
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    _done(
        services,
        wid,
        services.start_test_coverage(wid, ["jest:t/a.test.js::twice", "jest:t/a.test.js::half"])["job_id"],
    )
    # Both covers edges start at the file's module (JS tests have no symbol), yet each test keeps its own.
    assert [t["id"] for t in services.tests_for(wid, "js:twice.js:twice")["items"]] == ["jest:t/a.test.js::twice"]
    links = services.test_links(wid, "jest:t/a.test.js::half")["items"]
    assert [(i["id"], i["link_types"]) for i in links] == [("js:twice.js:half", ["coverage"])]
    store = services.workspaces.get(wid).store
    store.record_test_result("r", "jest:t/a.test.js::half", "failed", 1, "no", None, "2026-12-11T00:00:01")
    status = services.test_status(wid)["symbols"]
    assert status["js:twice.js:half"] == "failing" and status["js:twice.js:twice"] == "not_run"


def test_two_frameworks_measuring_one_file_add_up_its_statement_lines(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A file two frameworks measure in one job (a header built into two programs) keeps both lists of lines.
    lines = {"calc.py": [99], "twice.js": [2, 3]}
    monkeypatch.setattr(FakeJest, "executable_lines", lambda self, p: lines, raising=False)
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    store = services.workspaces.get(wid).store
    rows = {r[0]: unpack_lines(r[1]) for r in store._read("SELECT path, lines FROM executable_lines")}
    assert rows["twice.js"] == [2, 3]
    assert 99 in rows["calc.py"] and 2 in rows["calc.py"] and 7 in rows["calc.py"]  # jest's line and pytest's
    # Through the service: jest's run of twice reached line 2 of twice.js, so only line 3 is left.
    untested = {i["path"]: i for i in services.untested_lines(wid)["items"]}
    assert (untested["twice.js"]["executable"], untested["twice.js"]["missing"]) == (2, [3])


def test_coverage_of_a_changed_file_is_stale_until_measured_again(project: Path, services: Services) -> None:
    (project / "t").mkdir()
    (project / "t" / "a.test.js").write_text("import { twice } from '../twice.js';\ntest('twice', () => twice(1));\n")
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    add, twice = "pytest:test_calc.py::test_add", "jest:t/a.test.js::twice"
    store = services.workspaces.get(wid).store

    def covers() -> set[str]:
        return {r[0] for r in store._read("SELECT dst FROM idx.v_edges WHERE kind='covers'")}

    def by_coverage(test_id: str) -> set[str]:
        return {i["id"] for i in services.test_links(wid, test_id)["items"] if "coverage" in i["link_types"]}

    assert [i["stale"] for i in services.test_coverage(wid, add)["items"]] == [False]
    assert by_coverage(add) == {"py:calc.py:add"} and covers() >= {"py:calc.py:add", "js:twice.js:twice"}

    # calc.py changes: its lines may have moved, so its coverage is served as stale and links nothing,
    # while twice.js, unchanged, keeps its coverage.
    (project / "calc.py").write_text("\n\n" + CALC)
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert [(i["lines"], i["stale"]) for i in services.test_coverage(wid, add)["items"]] == [([2], True)]
    assert by_coverage(add) == set()
    assert not any("coverage" in t["link_types"] for t in services.tests_for(wid, "py:calc.py:add")["items"])
    assert covers() == {"js:twice.js:twice"}
    assert [i["stale"] for i in services.test_coverage(wid, twice)["items"]] == [False]

    _done(services, wid, services.start_test_coverage(wid, [add])["job_id"])  # measured again: fresh
    assert [(i["lines"], i["stale"]) for i in services.test_coverage(wid, add)["items"]] == [([4], False)]
    assert by_coverage(add) == {"py:calc.py:add"} and "py:calc.py:add" in covers()


def test_calls_seen_in_a_coverage_run_confirm_and_add_call_edges(project: Path, services: Services) -> None:
    (project / "test_dyn.py").write_text(
        "from calc import Box\n\n\ndef test_dyn():\n    assert getattr(Box(), 'size')() == 2\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    store = services.workspaces.get(wid).store

    def calls() -> dict[tuple[str, str], tuple[str, str, int]]:
        rows = store._read("SELECT src, dst, confidence, resolver, site_count FROM idx.v_edges WHERE kind='calls'")
        return {(r[0], r[1]): (r[2], r[3], r[4]) for r in rows}

    before = calls()
    assert ("py:test_dyn.py:test_dyn", "py:calc.py:Box.size") not in before  # getattr: static reading misses it
    got = _done(services, wid, services.start_test_coverage(wid, ["pytest:test_dyn.py::test_dyn"])["job_id"])
    assert got["calls"] >= 2
    after = calls()
    # A call the run saw confirms the static edge (one site still), and one it alone saw is a new edge.
    assert after[("py:calc.py:Box.size", "py:calc.py:add")] == ("high", "runtime", 1)
    assert before[("py:calc.py:Box.size", "py:calc.py:add")][0] != "high"
    assert after[("py:test_dyn.py:test_dyn", "py:calc.py:Box.size")] == ("high", "runtime", 1)
    refs = services.find_references(wid, "py:calc.py:add", kinds="calls")["items"]
    assert [(r["user_id"], r["line"]) for r in refs if r["user_id"] == "py:calc.py:Box.size"] == [
        ("py:calc.py:Box.size", 7)
    ]  # the run confirms that site; it is not a second one
    # Asked for high confidence only, the low static site is left out and the confirmation stands for it.
    high = services.find_references(wid, "py:calc.py:add", kinds="calls", min_confidence="high")["items"]
    assert [(r["user_id"], r["confidence"], r["resolver"]) for r in high] == [
        ("py:calc.py:Box.size", "high", "runtime")
    ]
    # An edge only the run saw lists that run as its one use.
    dyn = services.find_references(wid, "py:calc.py:Box.size", kinds="calls")["items"]
    assert ("py:test_dyn.py:test_dyn", "runtime") in [(r["user_id"], r["resolver"]) for r in dyn]

    (project / "calc.py").write_text("\n" + CALC)  # the file changes: what the run saw there no longer holds
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert calls()[("py:calc.py:Box.size", "py:calc.py:add")] == before[("py:calc.py:Box.size", "py:calc.py:add")]
    assert ("py:test_dyn.py:test_dyn", "py:calc.py:Box.size") not in calls()

    # The next coverage run drops what was seen in calc.py's old content and records it afresh.
    def seen_in_calc() -> set[tuple[int, str, int]]:
        rows = store._read("SELECT caller_line, caller_name, line FROM observed_calls WHERE caller_path='calc.py'")
        return {(r[0], r[1], r[2]) for r in rows}

    assert (6, "size", 7) in seen_in_calc()
    _done(services, wid, services.start_test_coverage(wid, ["pytest:test_dyn.py::test_dyn"])["job_id"])
    assert (6, "size", 7) not in seen_in_calc() and (7, "size", 8) in seen_in_calc()
    assert calls()[("py:calc.py:Box.size", "py:calc.py:add")] == ("high", "runtime", 1)


def test_coverage_of_a_file_edited_before_indexing_is_stale(project: Path, services: Services) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    (project / "calc.py").write_text("\n\n" + CALC)  # not indexed yet: its lines no longer fit the index
    _done(services, wid, services.start_test_coverage(wid, ["pytest:test_calc.py::test_add"])["job_id"])
    assert all(i["stale"] for i in services.test_coverage(wid, "pytest:test_calc.py::test_add")["items"])


def test_a_test_measured_without_covering_anything_says_so(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeJest, "run_with_coverage", lambda self, p, test, o: {"README.md": [1]})
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    job = services.start_test_coverage(wid, ["jest:t/a.test.js::none"])["job_id"]
    _done(services, wid, job)
    # It ran and was measured, but reached no indexed symbol: a run, no rows.
    assert services.test_coverage(wid, "jest:t/a.test.js::none") == {
        "test_id": "jest:t/a.test.js::none", "run_id": job, "measured": True, "items": []
    }  # fmt: skip
    assert services.test_coverage(wid, "jest:t/a.test.js::twice")["measured"] is False


async def test_mcp_test_tools_and_coverage_gaps(project: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    (project / "util.py").write_text(
        "def unused():\n    return 0\n\n\nclass Shelf:\n    def lonely(self):\n        return 1\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])

    # Gaps: application functions and methods no discovered test reaches; test code is never a gap.
    gaps = services.coverage_gaps(wid)
    ids = ["js:twice.js:twice", "py:util.py:unused", "py:util.py:Shelf.lonely"]  # by path, then line
    assert [i["id"] for i in gaps["items"]] == ids  # no JS test file in the index: twice is untested
    assert gaps["functions"] == 5 and gaps["tested"] == 2 and gaps["total"] == 3  # add and Box.size are tested
    assert services.coverage_gaps(wid, "calc.py")["total"] == 0
    assert [i["id"] for i in services.coverage_gaps(wid, "util.py", limit=1, offset=1)["items"]] == [ids[2]]
    with pytest.raises(CodeIthaxError) as e:
        services.coverage_gaps(wid, limit=0)
    assert e.value.code == "bad_request"

    mcp = build_mcp(LocalBackend(services))
    names = {t.name for t in await mcp.list_tools()}
    assert {"list_tests", "get_tests_for", "get_code_for_test", "coverage_gaps"} <= names
    assert "run_tests" in names and not [n for n in names if "approv" in n]  # agents cannot answer requests

    async def tool(name: str, args: dict[str, object]) -> dict[str, object]:
        res = await mcp.call_tool(name, {"workspace": wid, **args})
        assert not getattr(res, "isError", False), res
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict)
        return out

    listed = await tool("list_tests", {"last": "none"})
    assert "pytest:test_calc.py::test_add" in {t["id"] for t in listed["items"]}  # type: ignore[union-attr]
    linked = await tool("get_tests_for", {"symbol_id": "py:calc.py:add"})
    assert "pytest:test_calc.py::test_add" in {t["id"] for t in linked["items"]}  # type: ignore[union-attr]
    code = await tool("get_code_for_test", {"test_id": "pytest:test_calc.py::test_add"})
    assert "py:calc.py:add" in {s["id"] for s in code["links"]}  # type: ignore[union-attr]
    assert code["coverage"]["measured"] is False  # type: ignore[index]
    assert (await tool("coverage_gaps", {"path_prefix": "util.py"}))["total"] == 2

    # The same tools through the REST proxy that `codeithax mcp` uses.
    port, token = 47129, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        over = await remote.call("coverage_gaps", workspace=wid, path_prefix="util.py", limit=1, offset=0)
        assert over["total"] == 2 and len(over["items"]) == 1
        links = await remote.call("test_links", workspace=wid, test_id="pytest:test_calc.py::test_add")
        assert "py:calc.py:add" in {s["id"] for s in links["items"]}
        cov = await remote.call("test_coverage", workspace=wid, test_id="pytest:test_calc.py::test_add")
        assert cov["measured"] is False
        found = await remote.call("tests_for", workspace=wid, symbol_id="py:calc.py:add")
        assert found["items"] and (await remote.call("list_tests", workspace=wid, limit=1))["total"] >= 2
    finally:
        await remote.client.aclose()


def test_a_seen_call_links_every_callee_with_its_first_line_and_name(tmp_path: Path) -> None:
    """Two C++ overloads written on one line are both the code a frame named (file, first line, name)
    could be: the call confirms an edge to each, from the one innermost caller."""
    from codeithax.services.core import Services as Svc

    root = tmp_path / "cx"
    root.mkdir()
    (root / "lib.cpp").write_text("int g(int a) { return a; } int g(double b) { return 1; }\n")
    (root / "main.cpp").write_text("int g(int a);\nint main() {\n  return g(1);\n}\n")
    s = Svc(workers=1)
    try:
        wid = str(s.open_workspace(root)["id"])
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
        store = s.workspaces.get(wid).store
        lib, main = store.file_hash("lib.cpp"), store.file_hash("main.cpp")
        assert lib and main
        store.record_calls("r1", [("main.cpp", 2, "main", 3, "lib.cpp", 1, "g")], {"lib.cpp": lib, "main.cpp": main})
        store.relink_tests()
        rows = store._read("SELECT src, dst FROM idx.v_edges WHERE kind='calls' AND resolver='runtime'")
        got = sorted((r[0], r[1]) for r in rows)
        overloads = sorted(sid for sid, _, _ in store.symbol_spans(["lib.cpp"])["lib.cpp"] if ":g" in sid)
        assert len(overloads) == 2
        (caller,) = {src for src, _ in got}
        assert caller.startswith("cpp:main.cpp:main") and [dst for _, dst in got] == overloads
    finally:
        s.close()


def test_gaps_leave_out_generated_files_and_count_a_cpp_function_once(tmp_path: Path) -> None:
    """A generated file has no gaps, and a C++ function declared in a header and defined in a .cpp file
    is one function: the bodiless declaration is not counted."""
    from codeithax.services.core import Services as Svc

    root = tmp_path / "gx"
    root.mkdir()
    (root / "made_pb2.py").write_text("# @generated by a tool\ndef made():\n    return 1\n")
    (root / "own.py").write_text("def own():\n    return 2\n")
    (root / "shape.h").write_text("int area(int w);\n")
    (root / "shape.cpp").write_text('#include "shape.h"\nint area(int w) { return w; }\n')
    s = Svc(workers=1)
    try:
        wid = str(s.open_workspace(root)["id"])
        s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
        gaps = s.coverage_gaps(wid)
        assert [(i["path"], i["name"]) for i in gaps["items"]] == [("own.py", "own"), ("shape.cpp", "area")]
        assert gaps["functions"] == 2 and gaps["total"] == 2
    finally:
        s.close()


async def test_agent_test_runs_follow_the_folder_policy(project: Path, services: Services) -> None:
    """run_tests over MCP asks the user by default: the request waits until the user allows it over REST,
    an allowed request runs once, a denied or expired one never runs, and the folder's policy can allow
    or deny agents outright (ADR-37)."""
    import httpx

    from codeithax.api.app import create_app
    from codeithax.core.policy import set_policy
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp
    from codeithax.services import approvals

    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    mcp = build_mcp(LocalBackend(services))
    add = "pytest:test_calc.py::test_add"

    async def run(**args: object) -> dict[str, object]:
        res = await mcp.call_tool("run_tests", {"workspace": wid, **args})
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict), res
        return out

    seq = services.bus.seq
    asked = await run(test_ids=[add])
    assert asked["state"] == "pending" and "job_id" not in asked
    aid = str(asked["approval_id"])
    events = [e for e in services.bus.since(seq) or [] if e.type == "approval.requested"]
    assert [e.data["id"] for e in events] == [aid]
    assert events[0].data["arguments"] == {"symbol_id": None, "test_ids": [add], "with_coverage": False}
    assert (await run(test_ids=[add]))["approval_id"] == aid  # asking again does not queue a second prompt
    assert (await run(test_ids=[add], approval_id=aid))["state"] == "pending"  # not answered yet
    assert [a["id"] for a in services.list_approvals(wid, "pending")["items"]] == [aid]
    assert services.list_tests(wid, last="none")["total"] == services.list_tests(wid)["total"]  # nothing ran
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, ["pytest:test_calc.py::test_box"], approval_id=aid)
    assert e.value.code == "bad_request"  # an approval is for the arguments the user saw

    decided = services.decide_approval(wid, aid, "allow")
    assert decided["state"] == "allowed" and decided["decided_by"] == "user"
    with pytest.raises(CodeIthaxError) as e:
        services.decide_approval(wid, aid, "deny")
    assert e.value.code == "conflict"
    started = await run(test_ids=[add], approval_id=aid)
    assert started["state"] == "started"
    _done(services, wid, str(started["job_id"]))
    assert services.job_status(wid, str(started["job_id"]))["started_by"] == "agent"
    assert [t["id"] for t in services.list_tests(wid, last="passed")["items"]] == [add]
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, [add], approval_id=aid)  # used once
    assert e.value.code == "not_approved" and e.value.extra == {"state": "expired"}
    assert services.list_approvals(wid)["items"][0]["decided_by"] == "user"  # using it keeps who allowed it

    denied = str(services.agent_run_tests(wid, symbol_id="py:calc.py:add")["approval_id"])
    services.decide_approval(wid, denied, "deny")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=denied)
    assert e.value.code == "not_approved" and e.value.extra == {"state": "denied"}

    late = str(services.agent_run_tests(wid)["approval_id"])  # every test
    approvals.EXPIRY = timedelta(seconds=-1)  # everything made so far is past it
    try:
        gone = next(a for a in services.list_approvals(wid)["items"] if a["id"] == late)
        assert gone["state"] == "expired" and gone["decided_by"] == "timeout"
        with pytest.raises(CodeIthaxError) as e:
            services.decide_approval(wid, late, "allow")
        assert e.value.code == "conflict"
    finally:
        approvals.EXPIRY = timedelta(hours=1)

    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, [add], symbol_id="py:calc.py:add")
    assert e.value.code == "bad_request"
    set_policy(project, "run_tests", "deny")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, [add])
    assert e.value.code == "policy_denied"
    set_policy(project.parent, "run_tests", "allow")
    set_policy(project, "run_tests", None)  # the nearest folder that sets one wins: the parent's allow
    covered = services.agent_run_tests(wid, symbol_id="py:calc.py:add", with_coverage=True)
    assert covered["state"] == "started"
    assert services.job_status(wid, str(covered["job_id"]))["type"] == "tests.coverage"
    _done(services, wid, str(covered["job_id"]))
    set_policy(project.parent, "run_tests", None)

    # Through the REST proxy that `codeithax mcp` uses; the user answers over REST.
    port, token = 47131, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        odd = ["pytest:test_calc.py::test_box", add]  # sent as a JSON list, so ids may hold commas
        got = await remote.call("agent_run_tests", workspace=wid, test_ids=odd, with_coverage=False)
        assert got["state"] == "pending" and set(got) == {"state", "approval_id", "detail"}
        r = await remote.client.post(f"/api/v1/ws/{wid}/approvals/{got['approval_id']}", params={"decision": "allow"})
        assert r.status_code == 200 and r.json()["state"] == "allowed"
        r = await remote.client.post(f"/api/v1/ws/{wid}/approvals/{got['approval_id']}", params={"decision": "x"})
        assert r.status_code == 400
        again = await remote.call(
            "agent_run_tests", workspace=wid, test_ids=odd, with_coverage=False, approval_id=got["approval_id"]
        )
        assert again["state"] == "started"
        _done(services, wid, str(again["job_id"]))
        listed = (await remote.client.get(f"/api/v1/ws/{wid}/approvals", params={"state": "expired"})).json()
        assert got["approval_id"] in {a["id"] for a in listed["items"]}
        set_policy(project, "run_tests", "deny")
        with pytest.raises(ToolError, match="policy_denied"):
            await remote.call("agent_run_tests", workspace=wid, test_ids=[add])
    finally:
        await remote.client.aclose()


async def test_lines_no_test_reaches(project: Path, services: Services) -> None:
    """After a coverage run, each measured application file's statement lines that no test ran, under the
    function around them; a file changed since is left out until measured again (TEST-07, ADR-39)."""
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    (project / "util.py").write_text("def used():\n    return 1\n\n\ndef unused():\n    x = 1\n    return x\n")
    (project / "test_util.py").write_text("from util import used\n\n\ndef test_used():\n    assert used() == 1\n")
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert services.untested_lines(wid)["files"] == 0  # nothing measured yet
    before = services.test_summary(wid)
    assert before["measured_files"] == 0 and before["line_share"] is None and before["tests"]["none"] >= 2
    _done(services, wid, services.start_test_coverage(wid)["job_id"])

    got = services.untested_lines(wid)
    assert got["files"] == 2 and got["total"] == 1  # calc.py and util.py; test files are left out
    assert got["executable"] == 5 and got["reached"] == 3  # calc.py: 2 of 2, util.py: 1 of 3
    (item,) = got["items"]
    assert item["path"] == "util.py" and item["missing"] == [6, 7] and item["reached"] == 1
    assert [(s["id"], s["missing"]) for s in item["symbols"]] == [("py:util.py:unused", [6, 7])]
    assert services.untested_lines(wid, "calc.py") == {
        "path_prefix": "calc.py", "files": 1, "executable": 2, "reached": 2, "total": 0, "offset": 0, "items": []
    }  # fmt: skip
    with pytest.raises(CodeIthaxError):
        services.untested_lines(wid, limit=0)

    # Test stats (STATS-05): the same counts as the gaps and unreached views, and tests by last result.
    assert services.test_summary(wid)["tests"]["passed"] == 0  # a coverage run stores no results
    _done(services, wid, services.start_test_run(wid, ["pytest:test_util.py::test_used"])["job_id"])
    stats = services.test_summary(wid)
    gaps = services.coverage_gaps(wid)
    assert (stats["functions"], stats["tested"]) == (gaps["functions"], gaps["functions"] - gaps["total"])
    assert (stats["measured_files"], stats["executable"], stats["reached"]) == (2, 5, 3)
    assert stats["line_share"] == 0.6 and stats["function_share"] == round(stats["tested"] / stats["functions"], 4)
    every = stats["tests"]["discovered"]
    assert every == sum(stats["tests"][k] for k in ("passed", "failed", "skipped", "error", "none"))
    assert every == services.list_tests(wid)["total"] and stats["tests"]["passed"] == 1
    assert stats["tests"]["none"] == every - 1 and stats["tests"]["broken"] == 0
    util = services.test_summary(wid, "/test_util.py/")
    assert util["path_prefix"] == "test_util.py" and util["tests"]["passed"] == 1 and util["tests"]["discovered"] == 1
    assert util["functions"] == 0 and util["function_share"] is None and util["line_share"] is None

    mcp = build_mcp(LocalBackend(services))
    res = await mcp.call_tool("untested_lines", {"workspace": wid, "path_prefix": "util.py"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["items"][0]["missing"] == [6, 7]
    port, token = 47133, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        over = await remote.call("untested_lines", workspace=wid, path_prefix="", limit=1, offset=0)
        assert over["total"] == 1 and over["items"][0]["path"] == "util.py"
        summary = (await remote.client.get(f"/api/v1/ws/{wid}/tests/summary", params={"prefix": "util.py"})).json()
        assert summary["executable"] == 3 and summary["reached"] == 1 and summary["tests"]["discovered"] == 0
    finally:
        await remote.client.aclose()

    # A test that is gone reaches nothing: its stored coverage no longer counts (ADR-34).
    (project / "test_util.py").write_text("def test_nothing():\n    pass\n")
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    assert services.untested_lines(wid, "util.py")["items"][0]["missing"] == [2, 6, 7]
    (project / "test_util.py").write_text("from util import used\n\n\ndef test_used():\n    assert used() == 1\n")
    _done(services, wid, services.start_test_discovery(wid)["job_id"])

    # A test file that fails to collect counts as broken in the stats.
    (project / "test_broken.py").write_text("def test_x(:\n")
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    broken = services.test_summary(wid, "test_broken.py")["tests"]
    assert broken["broken"] == 1 and broken["none"] == 1
    (project / "test_broken.py").unlink()
    _done(services, wid, services.start_test_discovery(wid)["job_id"])

    # The file changes: its lines are positions in old content, so it is out until measured again.
    (project / "util.py").write_text("def used():\n    return 1\n\n\ndef unused():\n    return 2\n")
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    assert services.untested_lines(wid)["files"] == 1
    _done(services, wid, services.start_test_coverage(wid)["job_id"])
    assert services.untested_lines(wid, "util.py")["items"][0]["missing"] == [6]


def test_agent_approvals_hold_across_link_changes_failed_starts_and_racing_asks(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request by symbol runs the tests the user saw even when the links change before the agent calls
    again; a start that fails gives the approval back; two identical asks at once queue one request;
    every outcome is logged (ADR-37)."""
    import threading

    from codeithax.core.trust import set_trusted
    from codeithax.services import testing as testing_mod

    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    store = services.workspaces.get(wid).store
    add = "pytest:test_calc.py::test_add"

    aid = str(services.agent_run_tests(wid, symbol_id="py:calc.py:add")["approval_id"])
    shown = services.list_approvals(wid, "pending")["items"][0]["arguments"]
    assert shown["symbol_id"] == "py:calc.py:add" and add in shown["test_ids"]
    services.decide_approval(wid, aid, "allow")
    real_tests_for = testing_mod.tests_for
    monkeypatch.setattr(testing_mod, "tests_for", lambda ws, sid: {"items": []})  # the links changed
    set_trusted(project, False)
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert e.value.code == "untrusted_workspace"  # refused before the approval is touched
    set_trusted(project, True)

    def busy(*a: object, **k: object) -> dict[str, object]:
        raise CodeIthaxError("busy", "another run")

    real = services.start_test_run
    monkeypatch.setattr(services, "start_test_run", busy)
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert e.value.code == "busy"
    assert services.list_approvals(wid)["items"][0]["state"] == "allowed"  # the user's yes is kept

    def crash(*a: object, **k: object) -> dict[str, object]:
        raise RuntimeError("disk full")

    monkeypatch.setattr(services, "start_test_run", crash)
    with pytest.raises(RuntimeError):
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert services.list_approvals(wid)["items"][0]["state"] == "allowed"  # not only our own errors
    monkeypatch.setattr(services, "start_test_run", real)
    started = services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert started["state"] == "started"
    (params,) = store._read("SELECT params FROM jobs WHERE id=?", (started["job_id"],))[0]
    assert add in json.loads(params)["test_ids"]  # the stored tests, though the symbol now links none
    _done(services, wid, str(started["job_id"]))
    monkeypatch.setattr(testing_mod, "tests_for", real_tests_for)

    many = [f"pytest:t{i}" for i in range(1001)]
    monkeypatch.setattr(testing_mod, "tests_for", lambda ws, sid: {"items": [{"id": i} for i in many]})
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", with_coverage=True)
    assert e.value.code == "bad_request"  # never asked: it could not start
    monkeypatch.setattr(testing_mod, "tests_for", real_tests_for)

    barrier = threading.Barrier(4)
    got: list[str] = []

    def ask() -> None:
        barrier.wait()
        got.append(str(services.agent_run_tests(wid, [add], with_coverage=True)["approval_id"]))

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(got)) == 1 and len(services.list_approvals(wid, "pending")["items"]) == 1
    with pytest.raises(CodeIthaxError):
        services.agent_run_tests(wid, [add], approval_id=got[0])  # without coverage: not what was asked

    outcomes = [r[0] for r in store._read("SELECT outcome FROM agent_activity ORDER BY id")]
    assert outcomes[0].startswith("asked user") and "not started: busy" in outcomes
    assert "not started: RuntimeError" in outcomes
    assert sum(o.startswith("still waiting") for o in outcomes) == 3
    assert outcomes[-1] == f"approval {got[0]} does not match"


def test_old_requests_still_match_and_a_gone_test_spends_the_approval(project: Path, services: Services) -> None:
    """A request stored before requests named their symbol still answers the same call; an allowed request
    whose tests are gone cannot start on any retry, so it is not given back (ADR-37)."""
    from codeithax.services import approvals as approvals_mod

    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    store = services.workspaces.get(wid).store
    add = "pytest:test_calc.py::test_add"
    store.add_approval("old1", "mcp", "run_tests", json.dumps({"test_ids": [add], "with_coverage": False}))
    store.decide_approval("old1", ("pending",), "allowed", "user")
    assert approvals_mod._same(
        {"test_ids": [add], "with_coverage": False}, {"symbol_id": None, "test_ids": [add], "with_coverage": False}
    )
    started = services.agent_run_tests(wid, [add], approval_id="old1")
    assert started["state"] == "started"
    _done(services, wid, str(started["job_id"]))

    aid = str(services.agent_run_tests(wid, symbol_id="py:calc.py:add")["approval_id"])
    services.decide_approval(wid, aid, "allow")
    (project / "test_calc.py").write_text("def test_other():\n    pass\n")
    _done(services, wid, services.start_test_discovery(wid)["job_id"])  # test_add is gone
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert e.value.code == "not_found" and "ask again" in e.value.detail
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_tests(wid, symbol_id="py:calc.py:add", approval_id=aid)
    assert e.value.code == "not_approved"  # spent: no retry could have started it


async def test_flaky_tests_run_history_and_grouped_test_stats(
    project: Path, services: Services, tmp_path: Path
) -> None:
    """A test that passed and failed on the same code is flaky; each run keeps the code it ran on; test
    stats count by state, last result and flaky, per framework, language or folder (TEST-06, STATS-04)."""
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    flip = tmp_path / "flip"  # outside the project: the code stays the same while the result changes
    (project / "test_flip.py").write_text(
        f"import pathlib\n\nP = pathlib.Path({str(flip)!r})\n\n\ndef test_flip():\n"
        "    n = int(P.read_text()) if P.exists() else 0\n    P.write_text(str(n + 1))\n    assert n % 2 == 0\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    one, add = "pytest:test_flip.py::test_flip", "pytest:test_calc.py::test_add"
    _done(services, wid, services.start_test_run(wid, [one, add])["job_id"])
    first = services.test_history(wid, one)
    assert first["flaky"] is False and [r["status"] for r in first["runs"]] == ["passed"]
    assert services.list_tests(wid, "flaky")["total"] == 0
    _done(services, wid, services.start_test_run(wid, [one, add])["job_id"])

    got = services.test_history(wid, one)
    assert got["flaky"] is True and [r["status"] for r in got["runs"]] == ["failed", "passed"]  # newest first
    assert got["runs"][0]["code_rev"] == got["runs"][1]["code_rev"] and got["runs"][0]["code_rev"]
    assert services.test_history(wid, add)["flaky"] is False  # passed twice
    assert [t["id"] for t in services.list_tests(wid, "flaky")["items"]] == [one]
    assert services.test_history(wid, one, limit=1)["runs"][0]["status"] == "failed"

    # A result on other code is not flaky by itself: once calc.py changes, the next run has a new code_rev.
    (project / "calc.py").write_text(CALC + "\n\ndef more():\n    return 1\n")
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_run(wid, [add])["job_id"])
    runs = services.test_history(wid, add)["runs"]
    assert runs[0]["code_rev"] != runs[1]["code_rev"] == runs[2]["code_rev"]

    stats = services.test_summary(wid)["tests"]
    assert (stats["flaky"], stats["failed"], stats["discovered"]) == (1, 1, 5)  # 3 pytest, 2 jest
    assert stats["runnable"] == 5 and stats["broken"] == 0 and stats["passed"] == 1 and stats["none"] == 3
    by_fw = {g["key"]: g["tests"] for g in services.test_summary(wid, group_by="framework")["groups"]}
    assert (by_fw["pytest"]["discovered"], by_fw["pytest"]["flaky"], by_fw["jest"]["none"]) == (3, 1, 2)
    by_lang = {g["key"]: g["tests"]["discovered"] for g in services.test_summary(wid, group_by="language")["groups"]}
    assert by_lang == {"javascript": 2, "python": 3}
    by_folder = {g["key"]: g["tests"]["discovered"] for g in services.test_summary(wid, group_by="folder")["groups"]}
    assert by_folder == {"": 3, "t": 2}  # files at the top under "", t/a.test.js under t
    under_t = services.test_summary(wid, "t", group_by="folder")["groups"]
    assert [(g["key"], g["tests"]["discovered"]) for g in under_t] == [("t", 2)]  # directly in t: under t
    assert "groups" not in services.test_summary(wid)
    with pytest.raises(CodeIthaxError) as e:
        services.test_summary(wid, group_by="color")
    assert e.value.code == "bad_request"
    with pytest.raises(CodeIthaxError) as e:
        services.test_history(wid, "pytest:nope")
    assert e.value.code == "unknown_test"

    mcp = build_mcp(LocalBackend(services))
    res = await mcp.call_tool("get_test_stats", {"workspace": wid, "group_by": "framework"})
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["tests"]["flaky"] == 1 and len(out["groups"]) == 2
    port, token = 47134, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        over = await remote.call("test_history", workspace=wid, test_id=one, limit=50)
        assert over["flaky"] is True and len(over["runs"]) == 2
        grouped = await remote.call("test_summary", workspace=wid, path_prefix="t", group_by="language")
        assert grouped["groups"] == [{"key": "javascript", "tests": grouped["tests"]}]
        flaky = (await remote.client.get(f"/api/v1/ws/{wid}/tests", params={"last": "flaky"})).json()
        assert [t["id"] for t in flaky["items"]] == [one]
        missing = await remote.client.get(f"/api/v1/ws/{wid}/tests/history", params={"test": "pytest:nope"})
        assert missing.status_code == 404
    finally:
        await remote.client.aclose()

    # A result made up for a test that never reported ("No result": here its file is gone, the index not
    # yet told) keeps no code_rev, so it does not make a test that passed on the same code flaky.
    (project / "test_calc.py").unlink()
    _done(services, wid, services.start_test_run(wid, [add])["job_id"])
    after = services.test_history(wid, add)
    assert after["runs"][0]["status"] == "error" and after["runs"][0]["code_rev"] is None
    assert after["runs"][1]["status"] == "passed" and after["flaky"] is False
    assert services.test_summary(wid)["tests"]["flaky"] == 1  # test_flip only


async def test_the_test_map_pairs_code_under_a_path_with_its_tests(project: Path, services: Services) -> None:
    """Test map (TEST-02, TEST-03): the functions under a path on one side, their tests on the other, links
    with confidence and type between; untested functions are kept with no link."""
    import httpx

    from codeithax.api.app import create_app

    (project / "util.py").write_text("def unused():\n    return 0\n")
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])

    whole = services.test_map(wid)
    assert [s["id"] for s in whole["symbols"]] == [
        "py:calc.py:add", "py:calc.py:Box.size", "js:twice.js:twice", "py:util.py:unused",
    ]  # fmt: skip
    assert whole["functions"] == 4 and whole["truncated"] is False
    tests = [t["id"] for t in whole["tests"]]
    assert tests == ["pytest:test_calc.py::test_add", "pytest:test_calc.py::test_box"]  # linked ones only
    pairs = {(lk["test_id"], lk["symbol_id"]) for lk in whole["links"]}
    assert ("pytest:test_calc.py::test_add", "py:calc.py:add") in pairs
    assert ("pytest:test_calc.py::test_box", "py:calc.py:Box.size") in pairs
    assert not {p for p in pairs if p[1] in ("py:util.py:unused", "js:twice.js:twice")}  # untested: no link
    assert all(lk["confidence"] in ("high", "medium", "low") and lk["types"] for lk in whole["links"])

    # A path narrows the code side, and the tests follow it; a limit cuts symbols and says so.
    one = services.test_map(wid, "util.py")
    assert [s["id"] for s in one["symbols"]] == ["py:util.py:unused"] and one["tests"] == [] == one["links"]
    cut = services.test_map(wid, "calc.py", limit=1)
    assert [s["id"] for s in cut["symbols"]] == ["py:calc.py:add"] and cut["truncated"] is True
    assert {lk["symbol_id"] for lk in cut["links"]} == {"py:calc.py:add"}
    with pytest.raises(CodeIthaxError) as e:
        services.test_map(wid, limit=0)
    assert e.value.code == "bad_request"

    # The same over REST.
    port, token = 47130, "t" * 40
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        got = (await client.get(f"/api/v1/ws/{wid}/tests/map", params={"prefix": "calc.py"})).json()
    assert [s["id"] for s in got["symbols"]] == ["py:calc.py:add", "py:calc.py:Box.size"]
    assert len(got["tests"]) == 2 and got["path_prefix"] == "calc.py"


def test_the_test_map_keeps_a_test_for_every_tested_function_past_the_limit(project: Path, services: Services) -> None:
    """With more linked tests than the limit, a function shown with tests never loses them all: the two
    tests of test_a.py come first and test only add, yet Box.size keeps test_box."""
    (project / "test_a.py").write_text(
        "from calc import add\n\n\ndef test_a1():\n    assert add(1, 1) == 2\n\n\n"
        "def test_a2():\n    assert add(2, 2) == 4\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    cut = services.test_map(wid, "calc.py", limit=2)
    assert [s["id"] for s in cut["symbols"]] == ["py:calc.py:add", "py:calc.py:Box.size"]
    assert len(cut["tests"]) == 2 and cut["truncated"] is True
    assert {lk["symbol_id"] for lk in cut["links"]} == {"py:calc.py:add", "py:calc.py:Box.size"}
    assert {t["id"] for t in cut["tests"]} == {"pytest:test_a.py::test_a1", "pytest:test_calc.py::test_box"}


def test_the_test_map_keeps_a_failing_test_of_a_function_past_the_limit(project: Path, services: Services) -> None:
    """A function's kept test is its worst by last result, so a cut never shows a function with a failing
    test as passing: test_a2 fails and comes after test_a1, yet add keeps test_a2."""
    (project / "test_a.py").write_text(
        "from calc import add\n\n\ndef test_a1():\n    assert add(1, 1) == 2\n\n\n"
        "def test_a2():\n    assert add(2, 2) == 5\n"
    )
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    a1, a2 = "pytest:test_a.py::test_a1", "pytest:test_a.py::test_a2"
    _done(services, wid, services.start_test_run(wid, [a1, a2])["job_id"])
    cut = services.test_map(wid, "calc.py", limit=2)
    by_id = {t["id"]: t for t in cut["tests"]}
    assert set(by_id) == {a2, "pytest:test_calc.py::test_box"}
    assert by_id[a2]["last_status"] == "failed"


def test_the_test_map_keeps_a_broken_test_file_of_a_function_past_the_limit(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A test file that fails to collect is kept for the function its module calls, as a failed test would
    be (the map colours it failing): t/b.test.js is broken and comes after t/a.test.js, whose tests have not
    run, yet twice keeps it."""
    (project / "t").mkdir()
    (project / "t" / "a.test.js").write_text("import { twice } from '../twice.js';\ntwice(1);\n")
    (project / "t" / "b.test.js").write_text("import { twice } from '../twice.js';\ntwice(2);\n")
    found = FakeJest.discover(FakeJest(), SubProject(project, ".", "node"))
    broken = Case("t/b.test.js", "jest", "t/b.test.js", error="SyntaxError: not today")
    monkeypatch.setattr(FakeJest, "discover", lambda self, project, opts=None: [*found, broken])
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    _done(services, wid, services.start_test_discovery(wid)["job_id"])
    every = services.test_map(wid, "twice.js", limit=1000)
    assert {lk["test_id"] for lk in every["links"]} >= {"jest:t/a.test.js::twice", "jest:t/b.test.js"}
    cut = services.test_map(wid, "twice.js", limit=1)
    assert [(t["id"], t["state"]) for t in cut["tests"]] == [("jest:t/b.test.js", "broken")]
