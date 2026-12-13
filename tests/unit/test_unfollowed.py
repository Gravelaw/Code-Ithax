"""Calls the index could not follow are counted where a graph would otherwise look complete (IDX-03,
NAV-02, ADPT-03): symbol detail, the call hierarchy and Impact (REST in tests/integration/test_api.py)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.services.core import Services
from codeithax.store.repo import Store

FILES = {
    # two functions named mean: a call to `x.mean()` cannot be bound to either
    "stats/a.py": "def mean(a):\n    return helper(a)\n\ndef helper(a):\n    return a\n",
    "stats/b.py": "def mean(a):\n    return a\n",
    "app.py": (
        "import os\n\ndef use(x):\n    x.mean()\n    x.mean()\n    missing(1)\n    os.getcwd()\n\n"
        "def lone():\n    pass\n\n"
        # bare calls to Python built-ins went to Python; `x.len()` on an unknown value is still a gap
        "def builtins_only(x):\n    print(len(x), sorted(range(3)))\n    x.len()\n"
    ),
    "tool.js": "function mean() {}\nfunction go(o) { o.mean(); }\n",
    # a second JavaScript mean leaves `o.mean()` unbound; TypeScript calls may reach JavaScript names, as
    # the name tier binds them
    "lib.js": "function mean() {}\n",
    "web.ts": "function go2(o: any) { o.mean(); }\n",
    # a generated bundle's calls are never bound by name, so they are not counted either
    "app.bundle.js": "function go3(o) { o.mean(); }\n",
}
MEAN = "py:stats/a.py:mean"


def _project(root: Path) -> Path:
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "d")
    index_workspace(_project(tmp_path / "p"), st)
    yield st
    st.close()


def test_store_counts_unbound_calls_by_name_and_from_a_symbol(store: Store) -> None:
    # two `x.mean()` calls in Python; the JavaScript `o.mean()` is another language and not counted
    assert store.unfollowed_calls([MEAN]) == (2, 0)
    # `missing(1)` and the two `x.mean()` are unbound; `os.getcwd()` is a library call, followed as far as
    # the project goes
    assert store.unfollowed_calls(["py:app.py:use"]) == (0, 3)
    # a bound call (helper, called by name in its file) and an unknown id count nothing
    assert store.unfollowed_calls(["py:stats/a.py:helper"]) == (0, 0)
    assert store.unfollowed_calls(["py:nowhere.py:x"]) == (0, 0)
    assert store.unfollowed_calls([]) == (0, 0)
    assert store.unfollowed_calls([MEAN, "py:app.py:use"]) == (2, 3)
    # print, len, sorted and range are Python's own; only `x.len()` is left
    assert store.unfollowed_calls(["py:app.py:builtins_only"]) == (0, 1)
    # the JavaScript mean: `o.mean()` in tool.js and in web.ts
    assert store.unfollowed_calls(["js:tool.js:mean"]) == (2, 0)


def test_counts_start_from_the_symbols_not_from_every_unresolved_ref(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count runs on every symbol detail (inspector, VS Code hover): each query must reach refs through
    the symbols' names (refs_name) or their own refs (refs_src), never by walking every unbound ref."""
    seen: list[tuple[str, tuple[object, ...]]] = []
    read = store._read

    def spy(sql: str, params: object = ()) -> object:
        seen.append((sql, tuple(params)))  # type: ignore[arg-type]
        return read(sql, params)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "_read", spy)
    store.unfollowed_calls([MEAN, "py:app.py:use"])
    plans = [
        " | ".join(str(r[3]) for r in store._reader.execute("EXPLAIN QUERY PLAN " + sql, params))
        for sql, params in seen
        if "idx.refs" in sql
    ]
    assert len(plans) == 2
    assert all("refs_dst" not in p and "SCAN r" not in p for p in plans), plans
    assert "refs_name" in plans[0] and "refs_src" in plans[1]


def test_services_report_unfollowed_calls(tmp_path: Path) -> None:
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(_project(tmp_path / "p"))["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        detail = services.get_symbol(wid, MEAN)
        assert detail["unfollowed"] == {"calls_in": 2, "calls_out": 0}
        assert services.get_symbol(wid, "py:app.py:lone")["unfollowed"] == {"calls_in": 0, "calls_out": 0}
        assert services.call_hierarchy(wid, MEAN, "in")["unfollowed"] == 2
        assert services.call_hierarchy(wid, "py:app.py:use", "out")["unfollowed"] == 3
        # depth 2 out from mean reaches helper, which makes no unbound call
        assert services.call_hierarchy(wid, MEAN, "out", depth=2)["unfollowed"] == 0
        impact = services.impact(wid, MEAN)
        assert impact["affected"] == []
        assert impact["unfollowed"] == 2
        assert services.impact(wid, "py:app.py:lone")["unfollowed"] == 0
    finally:
        services.close()
