"""Graph changes between two versions (HIST-06, ADR-56)."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from test_history import Repo

from codeithax.core.errors import CodeIthaxError
from codeithax.history import source
from codeithax.mcp.lean import unpack
from codeithax.services import history
from codeithax.services.core import Services

HELP = "def helper(x):\n    return x * 2\n"
CALC = (
    "from lib import helper\n\n\ndef total(a, b):\n    return helper(a) + b\n\n\ndef other():\n    return total(1, 2)\n"
)


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture(params=["pygit2", "git"])
def via(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "git":
        monkeypatch.setattr(history, "open_source", lambda root: source._GitProgram(root, "forced"))
    return str(request.param)


def _index(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _edges(rows: list[dict[str, Any]]) -> list[tuple[str, str, str | None, str, str | None]]:
    return [(r["source"], r["kind"], r["target"], r["name"], r["resolved"]) for r in rows]


def test_edges_added_and_removed_between_commits(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP + "\n\ndef spare():\n    return 0\n", "calc.py": CALC})
    # total stops calling helper and calls spare; other is renamed to again and still calls total
    calc = CALC.replace("helper(a) + b", "spare() + a + b").replace("import helper", "import spare")
    r.commit("second", {"calc.py": calc.replace("def other", "def again")})
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid)
    assert got["files"] == 1 and not got["truncated"]
    assert _edges(got["added"]) == [
        ("py:calc.py:<module>", "imports", None, "lib.spare", None),
        ("py:calc.py:total", "calls", "py:lib.py:spare", "spare", "import"),
    ]
    assert _edges(got["removed"]) == [
        ("py:calc.py:<module>", "imports", None, "lib.helper", None),
        ("py:calc.py:total", "calls", "py:lib.py:helper", "helper", "import"),
    ]
    assert got["total"] == 4
    # nothing between a commit and itself; the other way round swaps added and removed
    assert services.graph_changes(wid, "HEAD", "HEAD")["total"] == 0
    back = services.graph_changes(wid, "HEAD", "HEAD~1")
    assert _edges(back["added"]) == _edges(got["removed"])
    assert services.graph_changes(wid, path_prefix="lib")["total"] == 0
    capped = services.graph_changes(wid, limit=1)
    assert capped["truncated"] and len(capped["added"]) + len(capped["removed"]) == 1
    for bad in ("--all", "main", "HEAD:calc.py"):
        with pytest.raises(CodeIthaxError, match="revision"):
            services.graph_changes(wid, bad)
    with pytest.raises(CodeIthaxError, match="no commit"):
        services.graph_changes(wid, "HEAD~5")
    with pytest.raises(CodeIthaxError, match="limit"):
        services.graph_changes(wid, limit=0)


def test_graph_changes_in_the_working_folder(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    (tmp_path / "calc.py").write_text(CALC.replace("return total(1, 2)", "return helper(3)"))
    (tmp_path / "new.py").write_text("from calc import total\n\n\ndef use():\n    return total(0, 0)\n")
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid, "HEAD", "working")
    assert got["to_rev"] is None and got["files"] == 2
    assert _edges(got["added"]) == [
        ("py:calc.py:other", "calls", "py:lib.py:helper", "helper", "import"),
        ("py:new.py:<module>", "imports", None, "calc.total", None),
        ("py:new.py:use", "calls", "py:calc.py:total", "total", "import"),
    ]
    assert _edges(got["removed"]) == [("py:calc.py:other", "calls", "py:calc.py:total", "total", "file")]


def test_names_no_symbol_or_many_symbols_have_stay_names(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"a.py": "def f():\n    return g()\n", "b.py": "def h():\n    return 1\n"})
    r.commit(
        "second",
        {
            "a.py": "def f():\n    return nowhere()\n",
            "b.py": "def g():\n    return 3\n",
            "c.py": "def g():\n    return 4\n",
        },
    )
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid, include_outside=True)
    assert _edges(got["added"]) == [("py:a.py:f", "calls", None, "nowhere", None)]
    assert _edges(got["removed"]) == [("py:a.py:f", "calls", None, "g", None)]


def test_what_was_deleted_since_is_the_projects_own_under_any_name(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    a = "from b import LIMIT\nfrom b import helper as h\n\n\ndef f():\n    return h() + LIMIT\n"
    r.commit("first", {"a.py": a, "b.py": "LIMIT = 3\n\n\ndef helper():\n    return 1\n"})
    r.commit("second", {"a.py": "def f():\n    return len('')\n", "b.py": "x = 1\n"})
    got = services.graph_changes(_index(services, tmp_path))
    assert {(e["kind"], e["name"]) for e in got["removed"]} >= {("calls", "h"), ("reads", "LIMIT")}
    assert (got["added"], got["outside"]) == ([], 1)  # len


def test_a_name_from_a_file_that_was_not_compared_is_the_projects_own(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit(
        "first",
        {
            "a.py": "def f():\n    pass\n",
            "b.py": "def helper():\n    return 1\n\n\nclass Box:\n    def make(self): ...\n",
        },
    )
    calls = "    helper()\n    Box.make()\n    other()\n    Other.make()\n"
    r.commit("second", {"a.py": f"from b import Box, helper\nfrom lib import Other, other\n\n\ndef f():\n{calls}"})
    r.commit("third", {"a.py": "def f():\n    pass\n", "b.py": "x = 1\n"})
    wid = _index(services, tmp_path)
    older = services.graph_changes(wid, "HEAD~2", "HEAD~1")
    assert {"helper", "Box.make"} <= {e["name"] for e in older["added"] if e["kind"] == "calls"}
    assert older["outside"] == 2, older  # other, Other.make
    one = services.graph_changes(wid, path_prefix="a.py")
    assert {"helper", "Box.make"} <= {e["name"] for e in one["removed"] if e["kind"] == "calls"}
    assert one["outside"] == 2


def test_a_default_export_under_another_name_is_the_projects_own(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"a.js": "export function f() {}\n", "b.js": "export default function helper() {}\n"})
    calls = "import h from './b';\nimport o from 'lib';\nexport function f() { h(); o(); }\n"
    r.commit("second", {"a.js": calls})
    got = services.graph_changes(_index(services, tmp_path), "HEAD~1", "HEAD")
    assert ("calls", "h") in {(e["kind"], e["name"]) for e in got["added"]}
    assert got["outside"] == 1  # o


def test_uses_of_names_outside_the_project_are_counted_and_left_out(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    first = "import os\n\n\ndef f(o):\n    return gone() + len(o)\n"
    b = "def g(o):\n    return 1\n\n\ndef h(o):\n    return 2\n"
    r.commit("first", {"a.py": first, "b.py": b, "c.py": "def gone():\n    return 1\n"})
    second = (
        "import os\nimport enum\n\n\nclass E(enum.Enum):\n    A = 1\n\n\n"
        "def f(o):\n    o.append(os.sep)\n    o.h()\n    return g(o)\n"
    )
    r.commit("second", {"a.py": second, "c.py": "def kept():\n    pass\n"})
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid)
    # A new import and a new base say something about the project; a method called h may be b.py's.
    assert _edges(got["added"]) == [
        ("py:a.py:<module>", "imports", None, "enum", None),
        ("py:a.py:E", "inherits", None, "enum.Enum", None),
        ("py:a.py:f", "calls", None, "o.h", None),
        ("py:a.py:f", "calls", "py:b.py:g", "g", "name"),
    ]
    assert [(e["kind"], e["name"]) for e in got["removed"]] == [("calls", "gone")]  # deleted since, but ours
    assert (got["total"], got["outside"]) == (5, 3)  # append, os.sep, len
    every = services.graph_changes(wid, include_outside=True)
    assert (every["total"], every["outside"]) == (8, 3)
    assert {e["name"] for e in every["added"]} >= {"o.append", "os.sep"}


def test_what_a_method_is_called_on_by_an_imported_name_is_not_listed_twice(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"tools.py": "def run(): ...\n", "a.py": "from pkg import tools\ndef f(): ...\n"})
    r.commit("second", {"a.py": "from pkg import tools\ndef f():\n    tools.run()\n"})
    got = services.graph_changes(_index(services, tmp_path), include_outside=True)
    # `tools` may be a module, which one file cannot tell: the call shows its use, and there is no read.
    assert [(e["kind"], e["name"]) for e in got["added"]] == [("calls", "tools.run")]


async def test_graph_changes_over_rest_and_mcp(tmp_path: Path, services: Services) -> None:
    import httpx

    from codeithax.api.app import create_app
    from codeithax.mcp.server import RemoteBackend, build_mcp

    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    r.commit("second", {"calc.py": CALC.replace("helper(a) + b", "a + b")})
    wid = _index(services, tmp_path)
    port, token = 47131, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    res = await build_mcp(remote).call_tool("graph_changes", {"workspace": wid, "path_prefix": "calc"})
    assert not getattr(res, "isError", False), res
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert [(e["source"], e["target"]) for e in out["removed"]] == [("py:calc.py:total", "py:lib.py:helper")]
    assert out["outside"] == 0
    bad = await remote.client.get(f"/api/v1/ws/{wid}/history/graph", params={"from_rev": "-x"})
    assert bad.status_code == 400
    await remote.client.aclose()


def test_walked_count_agrees_with_the_snapshot_it_is_read_in(tmp_path: Path, services: Services) -> None:
    Repo(tmp_path).commit("first", {"lib.py": HELP})
    wid = _index(services, tmp_path)
    store = services.workspaces.get(wid).store
    with store.snapshot():
        before = store.walked_count()
        t = threading.Thread(target=store.record_history, args=([("r" * 40, None, 0, "t", "a", "m")], [], "now"))
        t.start()
        t.join()
        assert store.walked_count() == before  # #206 review: it read the writer's newer count
    assert store.walked_count() == before + 1


def test_unread_files_are_left_out_and_unchanged_files_are_not_read(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC, "big.py": CALC.replace("total", "big")})
    r.commit("second", {"big.py": CALC.replace("total", "big") + "#" * (source.MAX_BLOB + 1)})
    wid = _index(services, tmp_path)
    # #208 review: a blob too large on one side took all its edges for removed
    assert services.graph_changes(wid)["total"] == 0
    (tmp_path / "calc.py").write_text(CALC + "#" * (source.MAX_BLOB + 1))  # too large on disk
    (tmp_path / "lib.py").write_bytes(HELP.replace("\n", "\r\n").encode())  # line endings only
    reads: list[str] = []
    real = history.open_source

    def counting(root: Path) -> source.GitSource:
        src = real(root)
        blob = src.blob

        def read(oid: str, limit: int = source.MAX_BLOB) -> bytes | None:
            reads.append(oid)
            return blob(oid, limit)

        src.blob = read  # type: ignore[method-assign]
        return src

    monkeypatch.setattr(history, "open_source", counting)
    got = services.graph_changes(wid, "HEAD", "working")
    assert got["files"] == 0 and got["total"] == 0
    assert len(reads) == 1  # lib.py's HEAD blob, to see the change is line endings only; calc.py, big.py unread


def test_moves_ignored_files_submodules_failures_and_the_file_cap(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pygit2

    r = Repo(tmp_path)
    app = tmp_path / "app"
    r.commit(
        "first",
        {"app/.codeithaxignore": "skip/\n", "app/lib.py": HELP, "app/calc.py": CALC, "app/skip/x.py": CALC},
    )
    # total moves to another file and keeps its call; an ignored file changes; a submodule under the workspace
    moved = CALC.replace("def total(a, b):\n    return helper(a) + b\n\n\n", "")
    r.commit(
        "second",
        {
            "app/calc.py": moved.replace("def other", "from mover import total\n\n\ndef other"),
            "app/mover.py": "from lib import helper\n\n\ndef total(a, b):\n    return helper(a) + b\n",
            "app/skip/x.py": "def z():\n    return 1\n",
            "app/zz.py": "def zz():\n    return 0\n",  # a third changed file, with no edges
        },
    )
    index = r.repo.index
    index.read()
    index.add(pygit2.IndexEntry("app/vendor", pygit2.Oid(hex="1" * 40), pygit2.enums.FileMode.COMMIT))
    index.write()
    who = pygit2.Signature("Dev", "dev@example.invalid", 1_800_000_000, 0)
    r.repo.create_commit("HEAD", who, who, "submodule", index.write_tree(), [r.repo.head.target])
    (app / "vendor").mkdir()
    (app / "vendor" / ".git").write_text("gitdir: ../../.git/modules/vendor\n")
    (app / "vendor" / "v.py").write_text("def v():\n    return helper(1)\n")
    wid = _index(services, app)
    got = services.graph_changes(wid, "HEAD~2", "HEAD")
    assert _edges(got["added"]) == [
        ("py:calc.py:<module>", "imports", None, "mover.total", None),
        ("py:mover.py:<module>", "imports", None, "lib.helper", None),
    ]  # total's call to helper is not removed and added again
    assert _edges(got["removed"]) == []  # calc.py still imports helper
    working = services.graph_changes(wid, "HEAD", "working")
    assert working["total"] == 0  # vendor/v.py is the submodule's
    # one version an adapter fails on leaves its file out; past the file cap, truncated
    real = history.extract
    monkeypatch.setattr(history, "extract", lambda rel, src, ad: None if rel == "mover.py" else real(rel, src, ad))
    failed = services.graph_changes(wid, "HEAD~2", "HEAD")
    assert failed["files"] == 2 and not any(e["source"].startswith("py:mover.py") for e in failed["added"])
    monkeypatch.setattr(history, "extract", real)
    monkeypatch.setattr(history, "MAX_GRAPH_FILES", 1)
    reads: list[str] = []
    open_real = history.open_source

    def counting(root: Path) -> source.GitSource:
        src = open_real(root)
        blob = src.blob
        src.blob = lambda oid, limit=source.MAX_BLOB: reads.append(oid) or blob(oid, limit)  # type: ignore[method-assign]
        return src

    monkeypatch.setattr(history, "open_source", counting)
    capped = services.graph_changes(wid, "HEAD~2", "HEAD")
    assert capped["files"] == 1 and capped["truncated"]
    assert len(reads) == 3  # calc.py's two blobs and mover.py's one; zz.py, past one over the cap, is not read


def test_qualified_names_are_not_resolved_by_name_alone(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    r.commit(
        "first", {"util.py": "def dumps(x):\n    return x\n", "a.py": "import json\n\n\ndef f(o):\n    return 1\n"}
    )
    r.commit("second", {"a.py": "import json\n\n\ndef f(o):\n    return json.dumps(o) + self_dumps(o)\n"})
    wid = _index(services, tmp_path)
    assert _edges(services.graph_changes(wid, include_outside=True)["added"]) == [
        ("py:a.py:f", "calls", None, "json.dumps", None),  # #208 review: it took util.dumps
        ("py:a.py:f", "calls", None, "self_dumps", None),
    ]


def test_a_comparison_does_not_hold_the_stores_read_lock(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    r.commit("second", {"calc.py": CALC.replace("helper(a) + b", "a + b")})
    wid = _index(services, tmp_path)
    store = services.workspaces.get(wid).store
    inside, go_on = threading.Event(), threading.Event()
    real = history.extract

    def slow(rel: str, src: bytes, ad: Any) -> Any:
        inside.set()
        go_on.wait(10)
        return real(rel, src, ad)

    monkeypatch.setattr(history, "extract", slow)
    t = threading.Thread(target=services.graph_changes, args=(wid,))
    t.start()
    assert inside.wait(10)
    done = threading.Event()
    reader = threading.Thread(target=lambda: (store.walked_count(), done.set()))
    reader.start()
    try:
        assert done.wait(5)  # #208 review: a read waited for the whole comparison
    finally:
        go_on.set()
        t.join()
        reader.join()


def test_names_an_import_binds_resolve_only_through_that_module(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    util = "def loads(x):\n    return x\n\n\ndef helper(x):\n    return x\n"
    r.commit("first", {"util.py": util, "lib.py": HELP, "a.py": "def f(o):\n    return 1\n"})
    a = (
        "from json import loads\nfrom lib import helper\nimport lib\n\n\n"
        "def f(o):\n    return loads(o) + helper(o) + lib.helper(o)\n"
    )
    r.commit("second", {"a.py": a})
    wid = _index(services, tmp_path)
    calls = [e for e in services.graph_changes(wid)["added"] if e["kind"] == "calls"]
    # helper() and lib.helper() are one edge; two helpers in the project, the import says which one
    assert [(e["name"], e["target"], e["resolved"]) for e in calls] == [
        ("loads", None, None),  # #208 review: it took util.loads for json's
        ("helper", "py:lib.py:helper", "import"),
    ]


def test_an_import_matches_its_module_exactly_or_below_a_source_root(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    nested = "def loads(x):\n    return x\n"
    util = "def helper(x):\n    return x\n"
    files = {"mypkg/utils/json.py": nested, "src/pkg/__init__.py": "", "src/pkg/util.py": util}
    # a package under a folder that is no source root is named from its package root, as the index does
    files |= {"backend/myapp/__init__.py": "", "backend/myapp/models.py": "class Model:\n    pass\n"}
    r.commit("first", {**files, "a.py": "def f(o):\n    return 1\n"})
    a = (
        "from json import loads\nfrom pkg.util import helper\nfrom myapp.models import Model\n\n\n"
        "def f(o):\n    return loads(o) + helper(o) + Model()\n"
    )
    r.commit("second", {"a.py": a})
    wid = _index(services, tmp_path)
    calls = [e for e in services.graph_changes(wid)["added"] if e["kind"] == "calls"]
    assert [(e["name"], e["target"], e["resolved"]) for e in calls] == [
        ("loads", None, None),  # #208 review: mypkg/utils/json.py is not the json the import names
        ("Model", "py:backend/myapp/models.py:Model", "import"),  # #210 review: myapp is a package root
        ("helper", "py:src/pkg/util.py:helper", "import"),  # pkg.util below the src/ source root
    ]


def _commit_with_link(r: Repo, files: dict[str, str], links: dict[str, str], parents: list[str]) -> str:
    """A commit of ``files`` and symbolic links (path -> target), in git's object store only."""
    index = pygit2.Index()
    for name, text in files.items():
        index.add(pygit2.IndexEntry(name, r.repo.create_blob(text.encode()), pygit2.enums.FileMode.BLOB))
    for name, target in links.items():
        index.add(pygit2.IndexEntry(name, r.repo.create_blob(target.encode()), pygit2.enums.FileMode.LINK))
    r.time += 1
    who = pygit2.Signature("Dev", "dev@example.invalid", r.time, 0)
    tree = index.write_tree(r.repo)
    return str(r.repo.create_commit("HEAD", who, who, "link", tree, [pygit2.Oid(hex=p) for p in parents]))


def test_committed_symbolic_links_are_no_files(tmp_path: Path, services: Services, via: str) -> None:
    r = Repo(tmp_path)
    first = r.commit("first", {"lib.py": HELP, "calc.py": CALC})
    # a link whose target path parses as code (helper(1)), and calc.py turned into a link
    second = _commit_with_link(r, {"lib.py": HELP}, {"alias.py": "helper(1)", "calc.py": "lib.py"}, [first])
    # and back: calc.py a file again, alias.py a link under another name
    _commit_with_link(r, {"lib.py": HELP, "calc.py": CALC}, {"other.py": "helper(1)"}, [second])
    src = history.open_source(tmp_path)
    try:
        assert sorted(src.tree("HEAD~1") or {}) == ["lib.py"]
        assert sorted(src.tree("HEAD") or {}) == ["calc.py", "lib.py"]
        back, there = src.line()[:2]
        assert [(c.old_path, c.new_path) for c in src.changes(there)] == [("calc.py", None)]
        assert [(c.old_path, c.new_path) for c in src.changes(back)] == [(None, "calc.py")]
    finally:
        src.close()
    wid = _index(services, tmp_path)
    got = services.graph_changes(wid, "HEAD~2", "HEAD~1")
    # calc.py reads as deleted; alias.py adds nothing
    assert got["added"] == [] and {e["source"] for e in got["removed"]} == {
        "py:calc.py:<module>",
        "py:calc.py:total",
        "py:calc.py:other",
    }


def test_javascript_imports_match_the_whole_path_never_below_a_source_root(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    lib = "export function helper(x) { return x; }\nexport function format(x) { return x; }\n"
    near = "export function near(x) { return x; }\n"
    r.commit(
        "first", {"src/pkg/util.ts": lib, "src/util.ts": lib, "web/near.ts": near, "a.ts": "export const k = 1;\n"}
    )
    a = (
        'import { helper } from "./pkg/util";\nimport { format } from "util";\nimport { near } from "./web/near";\n\n'
        "export function f(o: number) { return helper(o) + format(o) + near(o); }\n"
    )
    r.commit("second", {"a.ts": a})
    wid = _index(services, tmp_path)
    calls = sorted(
        (e["name"], e["target"], e["resolved"]) for e in services.graph_changes(wid)["added"] if e["kind"] == "calls"
    )
    # source roots are Python's rule: below src/, pkg/util.ts is pkg.util and util.ts is util, yet neither
    # a relative ./pkg/util (the missing pkg/util.ts) nor the package util is that file
    assert calls == [
        ("format", None, None),  # #210 review
        ("helper", None, None),  # #210 review
        ("near", "ts:web/near.ts:near", "import"),  # ./web/near is web/near.ts, the whole path
    ]


def test_import_bindings_stay_within_their_language(tmp_path: Path, services: Services) -> None:
    r = Repo(tmp_path)
    py = "def helper(x):\n    return x\n"
    ts = "export function near(x) { return x; }\n"
    r.commit(
        "first",
        {
            "pkg/__init__.py": "",
            "pkg/util.py": py,
            "web/near.ts": ts,
            "a.py": "x = 1\n",
            "b.ts": "export const k = 1;\n",
        },
    )
    r.commit(
        "second",
        {
            "a.py": "from web.near import near\n\n\ndef f(o):\n    return near(o)\n",
            "b.ts": 'import { helper } from "pkg/util";\nexport function g(o: number) { return helper(o); }\n',
        },
    )
    wid = _index(services, tmp_path)
    calls = sorted(
        (e["name"], e["target"], e["resolved"]) for e in services.graph_changes(wid)["added"] if e["kind"] == "calls"
    )
    # #210 review: a Python import never names a TypeScript file, nor the other way round
    assert calls == [("helper", None, None), ("near", None, None)]


def test_names_and_module_files_are_read_in_one_snapshot(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Repo(tmp_path)
    r.commit("first", {"lib.py": HELP, "calc.py": "x = 1\n"})
    r.commit("second", {"calc.py": CALC})
    wid = _index(services, tmp_path)
    store = services.workspaces.get(wid).store
    seen: list[tuple[str, int]] = []
    for method in ("ids_named", "module_files"):
        real = getattr(type(store), method)

        def spy(self: Any, *args: Any, _real: Any = real, _name: str = method) -> Any:
            seen.append((_name, self._rdepth))
            return _real(self, *args)

        monkeypatch.setattr(type(store), method, spy)
    assert services.graph_changes(wid)["total"] > 0
    # #212 review: both read inside one outer snapshot, so an index pass between them changes neither
    assert seen and all(depth >= 1 for _, depth in seen)
    assert {name for name, _ in seen} == {"ids_named", "module_files"}
