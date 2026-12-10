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
