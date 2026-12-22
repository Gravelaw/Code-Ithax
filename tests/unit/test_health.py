"""Health counts (STATS-07, ADR-44)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.lean import unpack
from codeithax.services.core import Services
from codeithax.services.health import cycles


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _index(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"
    return wid


def test_cycles_are_groups_of_two_or_more_files_largest_first() -> None:
    links = [("a", "b"), ("b", "c"), ("c", "a"), ("d", "e"), ("e", "d"), ("c", "d"), ("f", "g")]
    assert cycles(links) == [["a", "b", "c"], ["d", "e"]]
    assert cycles([]) == []
    chain = [(str(i), str(i + 1)) for i in range(5000)] + [("5000", "0")]  # deep: no recursion limit
    assert len(cycles(chain)[0]) == 5001


async def test_health_counts(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("from pkg import b\n\n\ndef used():\n    return b.helper()\n")
    (root / "pkg" / "b.py").write_text(
        "from pkg import a\n\n\ndef helper():\n    return 1\n\n\ndef lonely():\n    return 2\n\n\n"
        "class K:\n    def __init__(self):\n        self.x = 1\n\n    def method(self):\n        return 2\n\n"
        "    def run(self):\n        return 3\n\n\n"
        "def caller(x):\n    return x.run()\n\n\n"  # `run` on a value of unknown type: K.run may be it
        "@property\ndef framework_calls_me():\n    return 4\n\n\n"
        "def main():\n    return caller(K()) + a.used()\n"
    )
    (root / "pkg" / "handed.py").write_text(  # what `service` is, only Jedi can say: Service.fetch may be meant
        "class Service:\n    def fetch(self):\n        return 1\n\n    def spare(self):\n        return 2\n\n\n"
        "def handing(service, call):\n    return call(service.fetch)\n\n\nhanding(Service(), print)\n"
    )
    (root / "other.py").write_text("def stray():\n    return 0\n")
    (root / "broken.py").write_text("def bad(:\n    pass\n")
    (root / "test_b.py").write_text("def test_nothing():\n    pass\n")  # test code is never unused
    (root / "f.h").write_text("int f(int x);\nint g(int x);\n")
    (root / "f.cpp").write_text('#include "f.h"\nint f(int x) { return x + 1; }\nint g(int x) { return x; }\n')
    (root / "main.cpp").write_text('#include "f.h"\nint main() { return f(1); }\n')  # f through its declaration
    (root / "types.d.ts").write_text("export declare function declared(): void;\n")
    wid = _index(services, root)

    h = services.project_health(wid)
    assert h["path_prefix"] == ""
    assert h["cycles"] == {"count": 1, "files": 2, "items": [{"files": ["pkg/a.py", "pkg/b.py"]}]}
    unused = [(i["path"], i["qualname"]) for i in h["unused"]["items"]]
    assert unused == [
        ("broken.py", "bad"),
        ("f.cpp", "g"),
        ("other.py", "stray"),
        ("pkg/b.py", "lonely"),
        ("pkg/b.py", "K.method"),
        ("pkg/handed.py", "Service.spare"),
    ]  # by path and line
    assert h["unused"]["count"] == 6
    assert h["unreadable"] == {
        "count": 1,
        "failed": 0,
        "items": [{"path": "broken.py", "state": "indexed", "parse_errors": 1}],
    }
    assert h["notes_needing_review"] == 0

    ws = services.workspaces.get(wid)
    with ws.store.tx() as c:
        c.execute(
            "INSERT INTO notes(id, body, created_at, updated_at, anchor_symbol, anchor_state) "
            "VALUES ('n1', 'x', 't', 't', 'py:pkg/b.py:gone', 'needs_review')"
        )
    inside = services.project_health(wid, path_prefix="pkg/", limit=1)
    assert inside["path_prefix"] == "pkg" and inside["cycles"]["count"] == 1
    assert inside["unused"]["count"] == 3 and len(inside["unused"]["items"]) == 1  # limit cuts the list only
    assert inside["unreadable"]["count"] == 0 and inside["notes_needing_review"] == 1
    assert services.project_health(wid, path_prefix="other.py")["unused"]["count"] == 1
    assert services.project_health(wid, path_prefix="other.py")["notes_needing_review"] == 0  # a note in pkg/
    assert services.project_health(wid, path_prefix="other.py")["notes_needing_review"] == 0  # a note in pkg/
    with pytest.raises(CodeIthaxError) as e:
        services.project_health(wid, limit=0)
    assert e.value.code == "bad_request"

    from codeithax.mcp.server import LocalBackend, build_mcp

    res = await build_mcp(LocalBackend(services)).call_tool(
        "get_project_health", {"workspace": wid, "path_prefix": "pkg", "limit": 5}
    )
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["unused"]["count"] == 3 and out["cycles"]["files"] == 2

    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    token, port = "t" * 40, 47136
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.get(
            f"/api/v1/ws/{wid}/stats/health", params={"prefix": "pkg"}, headers={"Authorization": f"Bearer {token}"}
        ).json()
    assert got["unused"]["count"] == 3 and got["notes_needing_review"] == 1


def test_an_import_inside_a_function_makes_no_cycle(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("import b\n\n\ndef f():\n    return b.g()\n")
    (root / "b.py").write_text("def g():\n    import a\n\n    return a\n")  # deferred: no load-order loop
    wid = _index(services, root)
    assert services.project_health(wid)["cycles"]["count"] == 0
    (root / "b.py").write_text("import a\n\n\ndef g():\n    return a\n")
    _index(services, root)
    assert services.project_health(wid)["cycles"]["files"] == 2


def test_overrides_constructors_and_framework_hooks_are_not_unused(tmp_path: Path, services: Services) -> None:
    """A method that overrides one of a base class (at any depth) may run through a call on the base;
    `new` runs a constructor; pytest and Jupyter call their hooks; VS Code calls activate/deactivate."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "shapes.py").write_text(
        "class Base:\n    def area(self):\n        return 0\n\n    def spare(self):\n        return 1\n\n"
        "    def describe(self):\n        return self.area()\n\n\n"  # binds to Base.area only
        "class Mid(Base):\n    pass\n\n\n"
        "class Square(Mid):\n    def area(self):\n        return 4\n\n    def extra(self):\n        return 5\n\n\n"
        "def main():\n    return Square().describe()\n"
    )
    (root / "conftest.py").write_text("def pytest_configure(config):\n    pass\n")
    (root / "ext.py").write_text("def _load_jupyter_server_extension(app):\n    pass\n")
    (root / "extension.ts").write_text(
        "export class Box {\n  constructor(public n: number) {}\n  unusedMethod(): number { return 1; }\n}\n"
        "export function activate(): Box { return new Box(1); }\nexport function deactivate(): void {}\n"
    )
    wid = _index(services, root)
    unused = sorted(i["qualname"] for i in services.project_health(wid, limit=100)["unused"]["items"])
    # Square.area overrides Base.area through Mid; Base.spare and Square.extra override nothing.
    assert unused == ["Base.spare", "Box.unusedMethod", "Square.extra"]


def test_a_call_a_parameter_hides_is_no_use_of_a_function_of_that_name(tmp_path: Path, services: Services) -> None:
    """``key(3)`` calls the parameter: it neither binds to nor keeps alive the module's ``key``."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text(
        "def key():\n    return 0\n\n\ndef main():\n    return shadow(len)\n\n\ndef shadow(key):\n    return key(3)\n"
    )
    wid = _index(services, root)
    unused = sorted(i["qualname"] for i in services.project_health(wid, limit=100)["unused"]["items"])
    assert unused == ["key"]


def test_unused_functions_walks_bases_by_index_never_by_a_scan(tmp_path: Path, services: Services) -> None:
    """On NumPy the inherited-member check ran 70 s: the planner built an automatic index on every edge
    for each method, and matched members by name (thousands of ``__init__``) before their class. The walk
    goes from each base to its own edges (edges by src) and to its own members (symbols by parent)."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "m.py").write_text(
        "class A:\n    def run(self):\n        return 1\n\n\nclass B(A):\n    def run(self):\n        return 2\n\n\n"
        "class C(B):\n    def run(self):\n        return 3\n"
    )
    wid = _index(services, root)
    store = services.workspaces.get(wid).store
    seen: list[tuple[str, tuple[object, ...]]] = []
    read = store._read

    def spy(sql: str, params: object = ()) -> object:
        seen.append((sql, tuple(params)))  # type: ignore[arg-type]
        return read(sql, params)  # type: ignore[arg-type]

    store._read = spy  # type: ignore[method-assign]
    try:
        unused = store.unused_functions("")
    finally:
        del store._read
    # B.run and C.run override a member of a base (A.run through B for C); nothing calls A.run
    assert [s.qualname for s in unused] == ["A.run"]
    sql, params = seen[0]
    plan = " | ".join(str(r[3]) for r in store._reader.execute("EXPLAIN QUERY PLAN " + sql, params))
    assert "AUTOMATIC" not in plan, plan
    assert "symbols_parent" in plan, plan


def test_asv_benchmarks_in_a_benchmarks_folder_are_not_unused(tmp_path: Path, services: Services) -> None:
    """asv finds time_*, mem_*, peakmem_*, track_* and timeraw_* benchmarks and their setup and teardown by
    name in the benchmarks folder; elsewhere the same names count like any other function."""
    root = tmp_path / "proj"
    (root / "benchmarks").mkdir(parents=True)
    (root / "benchmarks" / "bench_core.py").write_text(
        "class Core:\n    def setup(self):\n        pass\n\n    def time_add(self):\n        pass\n\n"
        "    def peakmem_add(self):\n        pass\n\n    def helper(self):\n        pass\n\n\n"
        "def track_size():\n    return 1\n\n\ndef timeraw_import():\n    return 'import x'\n"
    )
    (root / "clock.py").write_text("def time_it():\n    return 0\n\n\ndef setup():\n    pass\n")
    wid = _index(services, root)
    unused = sorted(i["qualname"] for i in services.project_health(wid, limit=100)["unused"]["items"])
    assert unused == ["Core.helper", "setup", "time_it"]


def test_a_function_only_disputed_calls_reach_is_counted_apart_from_unused(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("def lonely():\n    return 1\n\n\ndef doubted():\n    return 2\n")
    (root / "b.py").write_text("from a import doubted\n\n\ndef main():\n    return doubted()\n")
    wid = _index(services, root)
    assert services.project_health(wid)["unused"]["count"] == 1  # lonely; main calls doubted
    with services.workspaces.get(wid).store.tx() as c:  # a precise indexer could not confirm the call
        c.execute("UPDATE idx.edges SET state=1 WHERE dst=(SELECT id FROM idx.strs WHERE s='py:a.py:doubted')")
    unused = services.project_health(wid)["unused"]
    assert [i["name"] for i in unused["items"]] == ["lonely"]
    assert (unused["count"], unused["disputed"]) == (1, 1)
    assert [i["name"] for i in unused["disputed_items"]] == ["doubted"]
    # The Overview's overlay marks the same one (ADR-86).
    marks = services.module_graph(wid, level="file", overlay="unused")["overlay"]["marks"]
    assert [(m["id"], m["marked"], m["total"]) for m in marks] == [("a.py", 1, 2), ("b.py", 0, 1)]
