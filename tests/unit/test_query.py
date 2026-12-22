"""query_graph (ADR-51 addendum 2): one read-only SELECT over the documented views, with row and time caps."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import RemoteBackend
from codeithax.services.core import Services

FILES = {
    "app/__init__.py": "",
    "app/api.py": (
        "from fastapi import FastAPI\nfrom app.store import save\napp = FastAPI()\n\n"
        '@app.get("/items")\ndef items():\n    return save()\n'
    ),
    "app/store.py": "def save():\n    return write()\n\ndef write():\n    return 1\n",
}


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[tuple[Services, str]]:
    root = tmp_path / "p"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    yield services, wid
    services.close()


def test_selects_over_the_views(proj: tuple[Services, str]) -> None:
    services, wid = proj
    out = services.query_graph(
        wid, "SELECT dst, count(*) AS n FROM v_edges WHERE kind = 'calls' GROUP BY dst ORDER BY dst"
    )
    assert out["columns"] == ["dst", "n"]
    assert out["rows"] == [["py:app/store.py:save", 1], ["py:app/store.py:write", 1]]
    assert out["truncated"] is False
    entry = services.query_graph(wid, "SELECT id, kind, framework, detail, declared_path FROM v_entry_points")
    assert entry["rows"] == [["py:app/api.py:items", "route", "fastapi", "GET /items", "app/api.py"]]
    files = services.query_graph(wid, "SELECT path, lang FROM v_files WHERE path LIKE 'app/%' ORDER BY path")
    assert [r[0] for r in files["rows"]] == ["app/__init__.py", "app/api.py", "app/store.py"]
    # a recursive walk of callees, joined to symbols
    walk = services.query_graph(
        wid,
        """WITH RECURSIVE r(id, d) AS (SELECT 'py:app/api.py:items', 0 UNION
             SELECT e.dst, r.d + 1 FROM v_edges e JOIN r ON e.src = r.id WHERE e.kind = 'calls' AND r.d < 5)
           SELECT s.name, r.d FROM r JOIN v_symbols s ON s.id = r.id ORDER BY r.d""",
    )
    assert walk["rows"] == [["items", 0], ["save", 1], ["write", 2]]
    capped = services.query_graph(wid, "SELECT id FROM v_symbols ORDER BY id", limit=2)
    assert len(capped["rows"]) == 2 and capped["truncated"] is True


@pytest.mark.parametrize(
    ("sql", "match"),
    [
        ("SELECT * FROM strs", "not the table strs"),
        ('SELECT * FROM "Symbols"', "not the table symbols"),
        ("WITH v_symbols AS (SELECT * FROM refs) SELECT * FROM v_symbols", "names a view"),
        ("SELECT name FROM sqlite_master", "not the table sqlite_master"),
        ("SELECT * FROM pragma_table_info('v_edges')", "query refused"),
        ("SELECT load_extension('x')", "query refused"),
        ("SELECT randomblob(10)", "query refused"),
        ("DELETE FROM v_edges", "query refused"),
        ("PRAGMA user_version", "query refused"),
        ("ATTACH DATABASE 'x.db' AS x", "query refused"),
        ("SELECT 1; SELECT 2", "query refused"),
        ("SELECT * FROM missing_view", "query refused"),
        ("", "empty"),
    ],
)
def test_anything_but_a_select_over_the_views_is_refused(proj: tuple[Services, str], sql: str, match: str) -> None:
    services, wid = proj
    with pytest.raises(CodeIthaxError, match=match) as e:
        services.query_graph(wid, sql)
    assert e.value.code == "bad_request"


def test_a_long_query_is_stopped(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    sql = "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r"
    with pytest.raises(CodeIthaxError, match="ran over"):
        ws.store.query(sql, seconds=0.2)
    # a string that names a table is a value, not a table
    assert services.query_graph(wid, "SELECT 'strs' AS t")["rows"] == [["strs"]]


async def test_mcp_rest_and_the_stdio_proxy_serve_queries(proj: tuple[Services, str]) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, build_mcp

    services, wid = proj
    res = await build_mcp(LocalBackend(services)).call_tool(
        "query_graph", {"workspace": wid, "sql": "SELECT count(*) FROM v_symbols WHERE kind = 'function'"}
    )
    sc = getattr(res, "structuredContent", None)
    out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
    assert out["rows"] == [[3]]
    token, port = "t" * 40, 47153
    h = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        got = c.post(
            f"/api/v1/ws/{wid}/query", json={"sql": "SELECT name FROM v_symbols WHERE name = 'save'"}, headers=h
        )
        assert got.status_code == 200 and got.json()["rows"] == [["save"]]
        assert c.post(f"/api/v1/ws/{wid}/query", json={"sql": "SELECT * FROM edges"}, headers=h).status_code == 400

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    backend = RemoteBackend("http://127.0.0.1:1", "tok")
    backend.client = httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(handler))
    await backend.call("query_graph", workspace="w", sql="SELECT 1, 2", limit=5)
    await backend.client.aclose()
    assert seen[0].method == "POST" and seen[0].url.path == "/api/v1/ws/w/query"
    assert json.loads(seen[0].content) == {"sql": "SELECT 1, 2", "limit": 5}


@pytest.mark.parametrize(
    ("sql", "match"),
    [
        # A quote inside a comment must not hide the names after it.
        ("WITH v_symbols AS (SELECT * -- '\nFROM strs --'\n) SELECT * FROM v_symbols", "names a view"),
        ("WITH v_symbols(a, b) AS MATERIALIZED (SELECT 1, 2) SELECT * FROM v_symbols", "names a view"),
        ("SELECT 1 -- '\n, (SELECT count(*) FROM codes) --'", "not the table codes"),
        ("SELECT 1 /* ' */, (SELECT count(*) FROM \"strs\") /* ' */", "not the table strs"),
        ("WITH 'v_symbols' AS (SELECT * FROM 'strs') SELECT * FROM v_symbols", "names a view"),
        ("SELECT count(*) FROM 'meta'", "not the table meta"),
        # Over-strict by design: a select-list string after a comma is read as a table name.
        ("SELECT kind, 'edges' AS t FROM v_edges", "not the table edges"),
        ("WITH t(s) AS (SELECT 'a') SELECT s FROM t JOIN 'strs' USING (s)", "not the table strs"),
        ("WITH t(s) AS (SELECT 'a') SELECT s FROM t, 'strs' USING (s)", "not the table strs"),
        ("WITH t(id) AS (SELECT 1) SELECT id FROM t NATURAL JOIN ('strs')", "not the table strs"),
        ("SELECT 1 FROM v_files WHERE path IN (SELECT 1 FROM v_files, 'strs' USING (path))", "not the table strs"),
        ("SELECT count(*) FROM ('meta')", "not the table meta"),
        ("SELECT count(*) FROM v_files JOIN (('meta'))", "not the table meta"),
        ("SELECT count(*) FROM v_files a JOIN v_files b ON 1, 'meta'", "not the table meta"),
        ("SELECT count(*) FROM v_files a JOIN v_files b USING (path), 'meta'", "not the table meta"),
        ("SELECT count(*) FROM v_files a JOIN v_files b ON (1), 'meta'", "not the table meta"),
        ("SELECT count(*) FROM v_files AS \"where\", 'meta'", "not the table meta"),
        ("SELECT count(*) FROM v_files [select], 'meta'", "not the table meta"),
        ("SELECT count(*) FROM v_files window, 'sqlite_master'", "not the table sqlite_master"),
        ("SELECT * FROM v_files, 'sqlite_master'", "not the table sqlite_master"),
        ("SELECT length(replace(printf('%.*c', 500000, 'x'), 'x', 'xxxx'))", "too big"),
    ],
)
def test_comments_view_named_ctes_and_huge_strings_are_refused(
    proj: tuple[Services, str], sql: str, match: str
) -> None:
    services, wid = proj
    with pytest.raises(CodeIthaxError, match=match):
        services.query_graph(wid, sql)


def _never_built(services: Services, wid: str, sql: str) -> None:
    """A string past the length cap: printf gives NULL, or (older SQLite) the query is refused."""
    try:
        assert services.query_graph(wid, sql)["rows"] == [[None]]
    except CodeIthaxError as e:
        assert "too big" in str(e)


def test_an_alias_may_share_a_tables_name(proj: tuple[Services, str]) -> None:
    services, wid = proj
    out = services.query_graph(wid, "SELECT dst, count(*) AS edges FROM v_edges GROUP BY dst ORDER BY dst LIMIT 1")
    assert out["columns"] == ["dst", "edges"]
    # A string that only reads like a table name is a value.
    assert services.query_graph(wid, "SELECT 'files' AS kind, 'v_symbols' AS v")["rows"] == [["files", "v_symbols"]]
    # In an IN list or a call, a string equal to a table's name is a value.
    listed = "SELECT count(*) FROM v_edges WHERE kind IN ('imports') OR kind IN ('x', 'files') OR upper('meta') = kind"
    imports = services.query_graph(wid, "SELECT count(*) FROM v_edges WHERE kind = 'imports'")["rows"]
    assert services.query_graph(wid, listed)["rows"] == imports
    # count(*) over a view is flattened into a column-less read of a table it reads: allowed.
    assert services.query_graph(wid, "SELECT count(*) FROM v_symbols")["rows"][0][0] > 0
    _never_built(services, wid, "SELECT length(printf('%.*c', 300000000, 'x'))")
    named = services.query_graph(wid, "WITH s AS (SELECT * FROM v_symbols) SELECT count(*) AS n FROM s AS symbols")
    assert named["rows"][0][0] > 0


def test_a_few_rows_of_large_values_are_cut_by_size(proj: tuple[Services, str]) -> None:
    services, wid = proj
    ws = services.workspaces.get(wid)
    big = (
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 60) "
        "SELECT printf('%.*c', 900000, 'x') FROM r"
    )
    out = ws.store.query(big, limit=1000)
    assert out["truncated"] is True and 0 < len(out["rows"]) <= 9  # 8 MB of 0.9 MB values
    # A value past the 1 MB cap is not built at all.
    _never_built(services, wid, "SELECT printf('%.*c', 2000000, 'x')")


def test_the_authorizer_allows_column_less_reads_only_of_tables_a_view_reads() -> None:
    import sqlite3

    from codeithax.store.query import _authorizer

    check = _authorizer({"meta", "symbols"}, {"symbols"})
    assert check(sqlite3.SQLITE_READ, "symbols", "", "main", None) == sqlite3.SQLITE_OK  # count(*) over a view
    assert check(sqlite3.SQLITE_READ, "meta", "", None, None) == sqlite3.SQLITE_DENY
    assert check(sqlite3.SQLITE_READ, "r", "", None, None) == sqlite3.SQLITE_OK  # a CTE
    assert check(sqlite3.SQLITE_READ, "symbols", "name", "main", None) == sqlite3.SQLITE_DENY
