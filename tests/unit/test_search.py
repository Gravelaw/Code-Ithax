"""Symbol search filters by kind and language (NAV-01)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import SymbolKind
from codeithax.index.indexer import index_workspace
from codeithax.mcp.server import RemoteBackend
from codeithax.services.core import Services
from codeithax.store.repo import Store, words

CIRCLE = "py:pkg/geometry.py:Circle"
CIRCLE_METHODS = {
    "py:pkg/geometry.py:Circle.__init__",
    "py:pkg/geometry.py:Circle.area",
    "py:pkg/geometry.py:Circle.describe",
}
# "r" matches the parameter in both signatures: total_area(radii) and Circle.__init__(self, r).
R_FUNCTION = "py:pkg/app.py:total_area"
R_METHOD = "py:pkg/geometry.py:Circle.__init__"


@pytest.fixture
def store(py_small: Path, tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "data")
    index_workspace(py_small, st)
    yield st
    st.close()


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _ws(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    return wid


def _ids(out: dict[str, Any]) -> set[str]:
    return {i["id"] for i in out["items"]}


def test_store_filters_by_kind_and_lang(store: Store) -> None:
    unfiltered = {s.id for s in store.search_symbols("circle")}
    assert unfiltered == {CIRCLE} | CIRCLE_METHODS
    assert [s.id for s in store.search_symbols("circle", kinds=[SymbolKind.CLASS])] == [CIRCLE]
    assert {s.id for s in store.search_symbols("circle", kinds=[SymbolKind.METHOD])} == CIRCLE_METHODS
    assert [s.id for s in store.search_symbols("r", kinds=[SymbolKind.FUNCTION])] == [R_FUNCTION]
    both = {s.id for s in store.search_symbols("r", kinds=[SymbolKind.FUNCTION, SymbolKind.METHOD])}
    assert both == {R_FUNCTION, R_METHOD}
    assert {s.id for s in store.search_symbols("circle", langs=["py"])} == unfiltered
    assert store.search_symbols("circle", langs=["ts"]) == []
    assert store.search_symbols("circle", kinds=[SymbolKind.FUNCTION]) == []


def test_store_filter_applies_before_paging(store: Store) -> None:
    """A filtered page is filled from matching symbols, not cut from an unfiltered page."""
    assert store.search_symbols("circle", limit=1)[0].id == CIRCLE  # the class ranks first unfiltered
    pages = [store.search_symbols("circle", limit=1, offset=i, kinds=[SymbolKind.METHOD]) for i in range(4)]
    assert [len(p) for p in pages] == [1, 1, 1, 0]
    assert {p[0].id for p in pages[:3]} == CIRCLE_METHODS


def test_service_accepts_lists_comma_strings_and_aliases(services: Services, py_small: Path) -> None:
    wid = _ws(services, py_small)
    out = services.search_symbols(wid, "circle", kind=["Class"])
    assert _ids(out) == {CIRCLE} and out["kind"] == ["class"] and out["lang"] == []
    assert _ids(services.search_symbols(wid, "r", kind="function, method")) == {R_FUNCTION, R_METHOD}
    out = services.search_symbols(wid, "circle", lang="python")
    assert out["lang"] == ["py"] and _ids(out) == {CIRCLE} | CIRCLE_METHODS
    # Empty filter values mean no filter.
    assert _ids(services.search_symbols(wid, "circle", kind="", lang=[])) == {CIRCLE} | CIRCLE_METHODS


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"kind": "funcion"}, "unknown kind 'funcion'"),
        ({"lang": "cobol"}, "unknown lang 'cobol'"),
        ({"kind": [1]}, "a filter must be"),
        ({"lang": 3}, "a filter must be"),
    ],
)
def test_service_rejects_bad_filters(services: Services, py_small: Path, params: dict[str, Any], message: str) -> None:
    wid = _ws(services, py_small)
    with pytest.raises(CodeIthaxError, match=message) as e:
        services.search_symbols(wid, "circle", **params)
    assert e.value.code == "bad_request"


def test_service_clamps_negative_offset(services: Services, py_small: Path) -> None:
    wid = _ws(services, py_small)
    out = services.search_symbols(wid, "circle", offset=-5)
    assert out["offset"] == 0 and out["items"]


async def test_remote_backend_sends_filters_as_comma_lists() -> None:
    seen: list[httpx.QueryParams] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params)
        return httpx.Response(200, json={"items": []})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("search_symbols", workspace="w1", query="area", kind=["function", "method"], lang=None)
    await backend.client.aclose()
    assert seen[0]["q"] == "area" and seen[0]["kind"] == "function,method" and "lang" not in seen[0]


def test_a_part_of_an_identifier_finds_it(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "m.py").write_text(
        "def area():\n    pass\n\ndef total_area():\n    pass\n\nclass HTTPServer:\n"
        "    def parseJSONResponse(self):\n        pass\n"
    )
    st = Store(tmp_path / "data")
    try:
        index_workspace(root, st)
        names = [s.name for s in st.search_symbols("area")]
        assert names[:2] == ["area", "total_area"]  # the exact name ranks first
        assert [s.name for s in st.search_symbols("server")] == ["HTTPServer"]
        assert [s.name for s in st.search_symbols("json resp")] == ["parseJSONResponse"]
        assert [s.name for s in st.search_symbols("totalArea")] == []  # a query is not split
        assert [s.name for s in st.search_symbols("total_area")] == ["total_area"]
    finally:
        st.close()


@pytest.mark.parametrize(
    ("ident", "expected"),
    [
        ("total_area", "total area"),
        ("TotalArea", "total area"),
        ("HTTPServer.total_area2", "http server total area 2"),
        ("Circle.__init__", "circle init"),
        ("parseJSONResponse", "parse json response"),
    ],
)
def test_identifier_words(ident: str, expected: str) -> None:
    assert words(ident) == expected


def test_ranking_puts_the_definition_a_reader_means_first(tmp_path: Path) -> None:
    """A same-named definition in code comes before tests, stubs, nested and fuzzy hits, and extra
    stub overloads (``mean~2``) are folded into the first one (NAV-01)."""
    root = tmp_path / "p"
    files = {
        "pkg/__init__.py": "",
        "pkg/stats.py": "def mean(a):\n    '''Arithmetic mean.'''\n    return a\n\ndef meander():\n    pass\n",
        "pkg/stats.pyi": (
            "from typing import overload\n\n@overload\ndef mean(a: int) -> int: ...\n"
            "@overload\ndef mean(a: str) -> str: ...\n@overload\ndef mean(a: float) -> float: ...\n"
        ),
        "pkg/masked.py": "mean = len\n\nclass Masked:\n    def mean(self):\n        pass\n",
        "tests/test_stats.py": "def test_mean():\n    def mean(x):\n        return x\n",
        "bench/bench_stats.py": "class Mean:\n    def time_mean(self):\n        pass\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    st = Store(tmp_path / "d")
    index_workspace(root, st)
    ids = [s.id for s in st.search_symbols("mean")]
    st.close()
    assert ids[0] == "py:pkg/stats.py:mean"
    assert ids.index("py:pkg/masked.py:Masked.mean") < ids.index("py:pkg/stats.pyi:mean")
    assert ids.index("py:pkg/masked.py:mean") < ids.index("py:pkg/stats.pyi:mean")
    assert ids.index("py:pkg/stats.pyi:mean") < ids.index("py:tests/test_stats.py:test_mean.mean")
    assert ids.index("py:pkg/stats.py:mean") < ids.index("py:bench/bench_stats.py:Mean")
    assert ids.index("py:bench/bench_stats.py:Mean") < ids.index("py:pkg/stats.py:meander")
    assert not any("~" in i for i in ids)  # pkg/stats.pyi:mean~2 and ~3 are folded


def test_ranking_and_folding_edges(tmp_path: Path) -> None:
    """Only a trailing collision suffix in a stub is folded; a second runtime definition and what it
    holds stay searchable. Generated files and ``.d.ts`` stubs rank after code; a namespace's or
    module's symbol is top-level, ranked before one nested in a class (NAV-01)."""
    root = tmp_path / "p"
    files = {
        "compat.py": (
            "import sys\n\nif sys.version_info < (3, 12):\n"
            "    class Compat:\n        def old(self):\n            pass\n"
            "else:\n    class Compat:\n        def only_here(self):\n            pass\n\n"
            "if sys.platform == 'win32':\n    def probe():\n        pass\n"
            "else:\n    def probe():\n        pass\n"
        ),
        "gen.py": "# @generated by a tool, do not edit\ndef widget():\n    pass\n",
        "lib/widget.d.ts": (
            "/** gauge: draws a gauge, the gauge of gauges. */\nexport declare function gauge(gauge: number): void;\n"
            "export declare function dial(a: string): void;\nexport declare function dial(a: number): void;\n"
            # declaration merging: a var beside an interface is not an extra overload
            "export interface Knob { size: number }\nexport declare var Knob: { new (): Knob };\n"
        ),
        "app/widget.py": "def widget():\n    pass\n",
        "app/gauge.ts": "export function gauge(): void {}\n",
        "app/geo.ts": "export namespace geo {\n  export function area(): number { return 1; }\n}\n",
        "app/shape.ts": "export class Shape {\n  area(): number { return 2; }\n}\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    st = Store(tmp_path / "d")
    index_workspace(root, st)

    def ids(q: str) -> list[str]:
        return [s.id for s in st.search_symbols(q)]

    assert ids("only_here") == ["py:compat.py:Compat~2.only_here"]
    assert {"py:compat.py:probe", "py:compat.py:probe~2"} <= set(ids("probe"))
    assert ids("widget")[0] == "py:app/widget.py:widget"
    assert "py:gen.py:widget" in ids("widget")
    gauge = ids("gauge")
    assert gauge.index("ts:app/gauge.ts:gauge") < gauge.index("ts:lib/widget.d.ts:gauge")
    assert ids("dial") == ["ts:lib/widget.d.ts:dial"]  # dial~2 folded into the first overload
    assert set(ids("Knob")) == {"ts:lib/widget.d.ts:Knob", "ts:lib/widget.d.ts:Knob~2"}
    area = ids("area")
    assert area.index("ts:app/geo.ts:geo.area") < area.index("ts:app/shape.ts:Shape.area")
    st.close()


def test_files_are_found_by_any_part_of_their_path_best_first(services: Services, tmp_path: Path) -> None:
    root = tmp_path / "shop"
    for path in (
        "shop/orders/repo.py",
        "shop/repo_base.py",
        "shop/old_repo.py",
        "repo/zebra.py",
        "tests/test_repo.py",
        "s/repo.pyi",
        "fixtures/repo.py",
        "shop/100%_done.py",
        "shop/other.py",
        "shop/École.py",
        "bills/pay/x.py",
        "shop/bills/payment.py",
    ):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("x = 1\n")
    wid = _ws(services, root)

    def find(query: str, limit: int = 20) -> list[str]:
        return [i["path"] for i in services.find_files(wid, query, limit)["items"]]

    # Names that start with it (code before fixtures), then names that have it, then a folder of that name.
    assert find("repo") == [
        "s/repo.pyi",
        "shop/repo_base.py",
        "shop/orders/repo.py",
        "fixtures/repo.py",
        "shop/old_repo.py",
        "tests/test_repo.py",
        "repo/zebra.py",
    ]
    # The end of a path as typed comes first, whatever is shorter; every word must be in the path.
    assert find("Repo.py")[:3] == ["shop/orders/repo.py", "fixtures/repo.py", "s/repo.pyi"]
    assert find("orders/repo.py") == ["shop/orders/repo.py"]
    # A path typed in part names the file it starts, before a shorter one in a folder of that name.
    assert find("bills/pay") == ["shop/bills/payment.py", "bills/pay/x.py"]
    assert find("base shop") == ["shop/repo_base.py"]
    # % and _ are themselves, not wildcards.
    assert find("0%_d") == ["shop/100%_done.py"] and find("r%o") == [] and find("t_er") == []
    assert find("repo", 1) == ["s/repo.pyi"]
    # Any case of any letter, and a long pasted text is only a search that finds nothing.
    assert find("École.py") == find("éCOLE") == ["shop/École.py"]
    assert find("word " * 1200) == []
    [hit] = services.find_files(wid, "other")["items"]
    assert hit == {"path": "shop/other.py", "lang": "py", "symbol_id": "py:shop/other.py:<module>"}
    assert services.get_symbol(wid, hit["symbol_id"])["kind"] == "module"
    with pytest.raises(CodeIthaxError, match="query is empty"):
        services.find_files(wid, "  ")
