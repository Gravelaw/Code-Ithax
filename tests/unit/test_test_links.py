"""Static and naming links from tests to code, and test status per symbol (TEST-02, VIEW-05)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from codeithax.core.models import EdgeKind
from codeithax.index.indexer import index_workspace
from codeithax.services import testing
from codeithax.services.core import Services
from codeithax.store.repo import Store
from codeithax.store.repo import TestRow as Row
from codeithax.store.test_links import _reached, code_names, file_stem
from codeithax.tests_sub.adapters.pytest_adapter import PytestAdapter, _read

GEOMETRY = """import math


def area(w, h):
    return w * h


def hyp(a, b):
    return math.sqrt(square(a) + square(b))


def square(x):
    return x * x


def unused():
    return 0


class Shape:
    def size(self):
        return area(1, 2)
"""
TESTS = """from pkg.geometry import Shape, area, hyp


def helper():
    return hyp(3, 4)


def test_area():
    assert area(2, 3) == 6


def test_hyp():
    assert helper() == 5


class TestShape:
    def test_size(self):
        assert Shape().size() == 2
"""
T = "py:tests/test_geometry.py:"
G = "py:pkg/geometry.py:"


def links(store: Store) -> set[tuple[str, str, str, str]]:
    rows = store._read("SELECT src, dst, confidence, resolver FROM idx.v_edges WHERE kind='tests'")
    return {(r[0], r[1], r[2], r[3]) for r in rows}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "geometry.py").write_text(GEOMETRY)
    (root / "tests" / "test_geometry.py").write_text(TESTS)
    return root


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    s = Store(tmp_path / "data")
    yield s
    s.close()


def test_tests_link_to_what_they_reach_and_to_their_names(project: Path, store: Store) -> None:
    index_workspace(project, store)
    assert links(store) == {
        (f"{T}test_area", f"{G}area", "medium", "treesitter"),  # a call, and its name
        (f"{T}test_hyp", f"{G}hyp", "medium", "treesitter"),  # through a helper in the test file: two steps
        (f"{T}TestShape.test_size", f"{G}Shape", "medium", "treesitter"),
        (f"{T}TestShape.test_size", f"{G}Shape.size", "low", "treesitter"),  # a method call by name
        (f"{T}TestShape.test_size", f"{G}area", "low", "treesitter"),  # two steps: the lower confidence
        (f"{T}TestShape", f"{G}Shape", "low", "naming"),
        (f"{T}<module>", f"{G}<module>", "low", "naming"),  # test_geometry.py names geometry.py
    }  # square is three steps from test_hyp, and unused and the helper are never reached from code


def test_links_follow_the_index_as_it_changes(project: Path, store: Store) -> None:
    index_workspace(project, store)
    ids = store._read("SELECT id FROM idx.edges WHERE kind=? ORDER BY id", (int(EdgeKind.TESTS),))
    (project / "pkg" / "other.py").write_text("def other():\n    return 1\n")
    index_workspace(project, store)
    assert store._read("SELECT id FROM idx.edges WHERE kind=? ORDER BY id", (int(EdgeKind.TESTS),)) == ids  # kept
    (project / "tests" / "test_geometry.py").write_text(TESTS.replace("assert area(2, 3) == 6", "assert True"))
    index_workspace(project, store)
    assert (f"{T}test_area", f"{G}area", "low", "naming") in links(store)  # only the name is left
    (project / "pkg" / "geometry.py").write_text(GEOMETRY.replace("def area(", "def surface("))
    index_workspace(project, store)
    assert not [link for link in links(store) if link[1] == f"{G}area"]
    full = Store(project.parent / "full")
    index_workspace(project, full)
    assert links(full) == links(store)  # incremental links as a full pass does
    full.close()


def test_a_disputed_call_links_nothing(project: Path, store: Store) -> None:
    index_workspace(project, store)
    store._conn.execute(
        "UPDATE idx.edges SET state=1 WHERE src=(SELECT id FROM idx.strs WHERE s=?) AND kind=?",
        (f"{T}test_hyp", int(EdgeKind.CALLS)),
    )
    store.relink_tests()
    got = [link for link in links(store) if link[0] == f"{T}test_hyp"]
    assert got == [(f"{T}test_hyp", f"{G}hyp", "low", "naming")]  # the call through helper no longer counts


def test_a_precise_job_links_tests_again(project: Path, store: Store) -> None:
    import threading

    from codeithax.index.upgrade import upgrade_calls

    index_workspace(project, store)
    upgrade_calls(project, store, threading.Lock())
    got = links(store)
    assert (f"{T}test_area", f"{G}area", "high", "jedi") in got  # Jedi confirmed the call: so is the link
    assert (f"{T}test_hyp", f"{G}hyp", "high", "jedi") in got  # both steps confirmed


def test_python_helpers_in_test_folders_are_not_tests(project: Path, store: Store) -> None:
    (project / "tests" / "__init__.py").write_text("")
    (project / "tests" / "conftest.py").write_text("from pkg.geometry import square\n\nSIDE = square(2)\n")
    (project / "tests" / "test_unused.py").write_text("def check():\n    return 1\n")
    (project / "tests" / "helpers.py").write_text("def check():\n    return 1\n")
    (project / "pkg" / "helpers.py").write_text("def check():\n    return 1\n")
    (project / "pkg" / "unused.py").write_text("")
    index_workspace(project, store)
    got = {(a, b) for a, b, *_ in links(store)}
    assert not [a for a, _ in got if "conftest" in a or "__init__" in a or "unused" in a or "helpers" in a]
    assert (f"{T}<module>", f"{G}<module>") in got  # a test file still names its code file


def test_cpp_test_macros_link_to_what_they_call(tmp_path: Path, store: Store) -> None:
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "geo.cpp").write_text("int area(int w, int h) { return w * h; }\nint side() { return 1; }\n")
    (root / "tests" / "geo_test.cpp").write_text(
        "int area(int, int);\nint side();\nTEST(Geo, Area) { EXPECT_EQ(area(2, 3), 6); }\n"
        "static int helper() { return side(); }\n"
    )
    index_workspace(root, store)
    got = {(a.split("#")[0], b.split("#")[0]) for a, b, *_ in links(store)}
    assert got == {
        ("cpp:tests/geo_test.cpp:TEST", "cpp:src/geo.cpp:area"),  # the macro's body calls area
        ("cpp:tests/geo_test.cpp:<module>", "cpp:src/geo.cpp:<module>"),  # by file name
    }  # a helper no test calls links nothing


def test_javascript_tests_link_from_their_module(store: Store) -> None:
    index_workspace(Path(__file__).parents[1] / "fixtures" / "js_tests" / "project", store)
    got = {(a, b, c) for a, b, c, _ in links(store) if a.startswith("js:test/")}
    assert got == {
        ("js:test/geometry.test.js:<module>", "js:src/geometry.js:<module>", "low"),
        ("js:test/geometry.test.js:<module>", "js:src/geometry.js:area", "medium"),
        ("js:test/geometry.test.js:<module>", "js:src/geometry.js:perimeter", "medium"),
    }


def test_a_name_links_only_when_one_symbol_or_file_has_it(tmp_path: Path, store: Store) -> None:
    root = tmp_path / "p"
    for d in ("a", "b", "tests", "src", "include"):
        (root / d).mkdir(parents=True)
    (root / "a" / "geo.py").write_text("def area():\n    return 1\n")
    (root / "b" / "geo.py").write_text("def area():\n    return 2\n")
    (root / "tests" / "test_geo.py").write_text("def test_area():\n    assert True\n")
    (root / "src" / "vec.cpp").write_text('#include "vec.hpp"\nint len() { return 1; }\n')
    (root / "include" / "vec.hpp").write_text("int len();\n")
    (root / "tests" / "vec_test.cpp").write_text("int t() { return 0; }\n")
    index_workspace(root, store)
    assert {(a, b) for a, b, *_ in links(store)} == {
        ("cpp:tests/vec_test.cpp:<module>", "cpp:src/vec.cpp:<module>"),  # a header and its source are one
        ("cpp:tests/vec_test.cpp:<module>", "cpp:include/vec.hpp:<module>"),
    }  # two geo.py files and two area functions: no link by name


def test_the_best_of_several_ways_from_a_test_to_code_counts() -> None:
    """The weakest step of a way is its confidence; the strongest way wins, and of equal ones the better resolver."""
    c = sqlite3.connect(":memory:")
    c.executescript("""ATTACH ':memory:' AS idx;
        CREATE TABLE idx.files(id INTEGER PRIMARY KEY, is_test_file INT);
        CREATE TABLE idx.symbols(sid INTEGER PRIMARY KEY, file_id INT);
        CREATE TABLE idx.edges(src INT, dst INT, kind INT, state INT, confidence INT, resolver INT);
        INSERT INTO idx.files VALUES (1, 1), (2, 0);
        INSERT INTO idx.symbols VALUES (10, 1), (11, 1), (20, 2), (21, 2), (22, 2);""")
    calls = int(EdgeKind.CALLS)
    ways = [
        (10, 11, 3, 2),
        (10, 20, 1, 3),
        (11, 20, 2, 1),
        (20, 21, 3, 3),
        (10, 22, 2, 1),
        (11, 22, 2, 2),
        (21, 22, 3, 3),
    ]
    c.executemany(f"INSERT INTO idx.edges VALUES (?, ?, {calls}, 0, ?, ?)", ways)
    c.execute(f"INSERT INTO idx.edges VALUES (10, 21, {calls}, 1, 3, 3)")  # disputed: no way
    # 20: by the helper 11 (2), not directly (1). 21: through 20 only. 22: both ways are 2, the better resolver wins.
    assert _reached(c, [10]) == {(10, 20): (2, 1), (10, 21): (1, 3), (10, 22): (2, 2)}


def test_names_and_file_stems() -> None:
    assert code_names("test_area", 4) == ["area"] and code_names("test_", 4) == [] and code_names("area", 4) == []
    assert code_names("TestShape", 2) == ["Shape"] and code_names("ShapeTests", 2) == ["Shape"]
    assert code_names("ShapeTest", 2) == ["Shape"] and code_names("Test", 2) == [] and code_names("Shape", 2) == []
    assert file_stem("t/test_geo.py") == "geo" and file_stem("geo_test.cpp") == "geo"
    assert file_stem("geo_unittest.cc") == "geo" and file_stem("src/geo.spec.ts") == "geo"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def test_status_per_symbol_and_tests_for_a_symbol(project: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    store = services.workspaces.get(wid).store
    rows = [
        Row(f"pytest:tests/test_geometry.py::{n}", f"{T}{n.replace('::', '.')}", f"tests/test_geometry.py::{n}",
                "tests/test_geometry.py", line, {}, "runnable")
        for n, line in (("test_area", 8), ("test_hyp", 12), ("TestShape::test_size", 17))
    ]  # fmt: skip
    store.replace_tests("pytest", ".", rows)
    assert services.test_status(wid)["symbols"][f"{G}area"] == "not_run"
    store.record_test_result("r1", rows[0].id, "passed", 1, None, None, "2026-12-11T00:00:01")
    store.record_test_result("r1", rows[1].id, "passed", 1, None, None, "2026-12-11T00:00:01")
    store.record_test_result("r1", rows[2].id, "failed", 1, "no", None, "2026-12-11T00:00:01")
    got = services.test_status(wid)["symbols"]
    assert got[f"{G}hyp"] == "passing"
    assert got[f"{G}area"] == "failing"  # test_size reaches area too, and it failed
    assert got[f"{G}Shape"] == "failing"  # through the TestShape class, by name
    assert got[f"{G}<module>"] == "failing"  # every test of test_geometry.py, by file name
    assert f"{G}square" not in got and f"{G}unused" not in got  # untested
    port, token = 47126, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        assert c.get(f"/api/v1/ws/{wid}/tests/status").json()["symbols"] == got
        items = c.get(f"/api/v1/ws/{wid}/tests/for", params={"id": f"{G}area"}).json()["items"]
        assert [(t["id"], t["link_confidence"], t["last_status"]) for t in items] == [
            (rows[0].id, "medium", "passed"),
            (rows[2].id, "low", "failed"),
        ]
        assert c.get(f"/api/v1/ws/{wid}/tests/for", params={"id": "nope"}).json()["code"] == "bad_symbol_id"


def test_a_run_cancelled_before_collection_is_cancelled_not_failed(project: Path, services: Services) -> None:
    ws = SimpleNamespace(trusted=True, root=project, store=None)

    def boom(*_: object) -> Iterator[object]:
        raise RuntimeError("the run was stopped or timed out before pytest collected the tests")
        yield

    ctx = SimpleNamespace(cancelled=lambda: True, job_id="j", progress=lambda *_: None)
    mp = pytest.MonkeyPatch()
    pytest_fw = SimpleNamespace(adapter=SimpleNamespace(run=boom, detect=lambda _p: True), project=None)
    mp.setattr(testing, "frameworks", lambda _ws: ({"pytest": pytest_fw}, "python"))
    mp.setattr(testing, "now", lambda: "t")
    ws.store = SimpleNamespace(tests=lambda *a, **k: ([], 1), code_rev=lambda: "rev")
    try:
        assert testing.run(ws, ctx, services.bus, None)["counts"] == dict.fromkeys(testing.LAST[:4], 0)  # type: ignore[arg-type]
    finally:
        mp.undo()


def test_chosen_tests_whose_files_are_gone_do_not_start_pytest(tmp_path: Path) -> None:
    from codeithax.lang.base import RunOptions, SubProject, TestCase

    adapter = PytestAdapter(tmp_path / "no-such-python")  # starting it would fail the run as a whole
    got = list(adapter.run(SubProject(tmp_path, ".", "python"), [TestCase("gone.py::t", "pytest", "")], RunOptions()))
    assert [(r.test_id, r.status, r.message) for r in got] == [
        ("gone.py::t", "error", "No result: its test file no longer exists.")
    ]


def test_records_two_xdist_workers_wrote_into_each_other_are_skipped(tmp_path: Path) -> None:
    out = tmp_path / "out.jsonl"
    item = '{"t": "item", "id": "t.py::a", "file": "t.py", "line": 1, "name": "a", "params": {}}'
    out.write_text(f'{item}\n{{"t": "item", "id": "t.py::b{item}\n{item}\n[1]\n')
    assert [r["id"] for r in _read(out)] == ["t.py::a"]  # torn line and duplicate dropped


def test_references_by_test_state_and_links_of_a_test(project: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.core.errors import CodeIthaxError

    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    store = services.workspaces.get(wid).store
    rows = [
        Row(f"pytest:tests/test_geometry.py::{n}", f"{T}{n.replace('::', '.')}", f"tests/test_geometry.py::{n}",
                "tests/test_geometry.py", line, {}, "runnable")
        for n, line in (("test_area", 8), ("test_hyp", 12), ("TestShape::test_size", 17))
    ]  # fmt: skip
    store.replace_tests("pytest", ".", rows)
    store.record_test_result("r1", rows[2].id, "failed", 1, "no", None, "2026-12-11T00:00:01")

    def users(states: str) -> list[str]:
        got = services.find_references(wid, f"{G}area", test_states=states)
        assert got["total"] == len(got["items"])
        return sorted({i["user_id"] for i in got["items"]})

    every = users("")
    assert f"{G}Shape.size" in every and f"{T}test_area" in every
    assert users("failing") == [f"{G}Shape.size"]  # test_size reaches size and failed
    assert users("passing,not_run") == []
    assert users("untested") == [u for u in every if u != f"{G}Shape.size"]
    assert users("untested,failing") == every
    with pytest.raises(CodeIthaxError, match="unknown test state"):
        users("green")

    port, token = 47127, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        r = c.get(f"/api/v1/ws/{wid}/references", params={"id": f"{G}area", "test_states": "failing"}).json()
        assert [i["user_id"] for i in r["items"]] == [f"{G}Shape.size"]
        got = c.get(f"/api/v1/ws/{wid}/tests/links", params={"test": rows[2].id}).json()
        linked = {i["id"]: i["link_confidence"] for i in got["items"]}
        assert got["test_id"] == rows[2].id
        # From the test itself (Shape() medium, .size() and area through it low), its class TestShape (by
        # name: Shape, low, below the call's medium) and its file's module (by file name). Not test_hyp's hyp.
        assert linked == {f"{G}Shape": "medium", f"{G}Shape.size": "low", f"{G}area": "low", f"{G}<module>": "low"}
        assert c.get(f"/api/v1/ws/{wid}/tests/links", params={"test": "pytest:nope"}).status_code == 404
        # The Tests table's Covers column: the same links, counted, the strongest two named
        listed = {t["id"]: t["covers"] for t in c.get(f"/api/v1/ws/{wid}/tests").json()["items"]}
        size = listed[rows[2].id]
        assert size["count"] == 4 and len(size["first"]) == 2
        assert size["first"][0] == {"id": f"{G}Shape", "name": "Shape"}  # medium beats low
        # the three low links have one link type each, so the ID decides: "<module>" sorts first
        assert size["first"][1] == {"id": f"{G}<module>", "name": "geometry"}
        assert all(cov["count"] == len(services.test_links(wid, tid)["items"]) for tid, cov in listed.items())


def test_covers_names_the_strongest_links_first() -> None:
    from codeithax.services.testing import _covers

    linked = {
        "py:m.py:b": (1, {"static"}),
        "py:m.py:a": (1, {"static"}),
        "py:m.py:c": (1, {"static", "naming"}),  # same confidence, more link types: before a and b
        "py:m.py:gone": (3, {"static"}),  # strongest, but no longer indexed: counted, not named
        "py:m.py:d": (2, {"naming"}),
    }
    names = {"py:m.py:a": "a", "py:m.py:b": "b", "py:m.py:c": "c", "py:m.py:d": "d"}
    got = _covers(linked, names.get)
    assert got == {"count": 5, "first": [{"id": "py:m.py:d", "name": "d"}, {"id": "py:m.py:c", "name": "c"}]}


def test_a_page_of_tests_reads_the_links_once(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    store = services.workspaces.get(wid).store
    rows = [
        Row(f"pytest:tests/test_geometry.py::{n}", f"{T}{n}", f"tests/test_geometry.py::{n}",
                "tests/test_geometry.py", line, {}, "runnable")
        for n, line in (("test_area", 8), ("test_hyp", 12))
    ]  # fmt: skip
    store.replace_tests("pytest", ".", rows)
    calls: list[str] = []
    for name in ("test_links", "coverage_pairs"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda *a, _r=real, _n=name, **k: (calls.append(_n), _r(*a, **k))[1])
    got = services.list_tests(wid, limit=100)
    assert len(got["items"]) == 2 and all(i["covers"]["count"] > 0 for i in got["items"])
    assert sorted(calls) == ["coverage_pairs", "test_links"]  # once per page, not once per test
