"""Jedi upgrades Python call and read edges to high confidence (IDX-07)."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.index import upgrade
from codeithax.index.indexer import index_workspace
from codeithax.index.upgrade import upgrade_calls
from codeithax.mcp.lean import unpack
from codeithax.services.core import Services
from codeithax.store.repo import Store

GO = "py:b.py:go"
ENGINE_START = "py:a.py:Engine.start"
CAR_START = "py:a.py:Car.start"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        st = (root / rel).stat()  # out of the racy window, so a pass trusts size and time
        os.utime(root / rel, ns=(st.st_atime_ns, st.st_mtime_ns - 10_000_000_000))
    return root


ENGINE = "class Engine:\n    def start(self):\n        pass\n\n\ndef make():\n    return Engine()\n"
USER = "from a import make\n\n\ndef go():\n    e = make()\n    e.start()\n"


def _calls(store: Store) -> set[tuple[str, str, str]]:
    return {(s, d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s == GO}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    st = Store(tmp_path / "data")
    yield st
    st.close()


def test_a_name_match_is_confirmed_at_high_confidence(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    # `e.start()`: e is no import, so only the unique-name fallback binds it, at low confidence.
    assert (GO, ENGINE_START, "low") in _calls(store)
    rep = upgrade_calls(root, store, threading.Lock())
    assert rep.files == 2 and rep.confirmed >= 2  # go -> make and go -> Engine.start
    assert _calls(store) == {(GO, "py:a.py:make", "high"), (GO, ENGINE_START, "high")}


def test_a_call_the_name_fallback_cannot_decide_gets_an_edge(tmp_path: Path, store: Store) -> None:
    two = ENGINE + "\n\nclass Car:\n    def start(self):\n        pass\n"
    root = _write(tmp_path / "p", {"a.py": two, "b.py": USER})
    index_workspace(root, store)
    assert not any(d.endswith(".start") for _, d, _ in _calls(store))  # two `start`s: never guessed
    upgrade_calls(root, store, threading.Lock())
    assert (GO, ENGINE_START, "high") in _calls(store)
    assert not any(d == CAR_START for _, d, _ in _calls(store))


SHOP = "def price(x):\n    return x\n\n\nclass Cart:\n    def total(self):\n        return 1\n"
PAY = "from shopx.a import Cart, price\n\n\ndef pay():\n    c = Cart()\n    return price(c.total())\n"


@pytest.mark.parametrize("top", ["src/", "examples/shop/", ""])
def test_calls_between_files_are_confirmed_wherever_the_package_lies(tmp_path: Path, store: Store, top: str) -> None:
    files = {f"{top}shopx/__init__.py": "", f"{top}shopx/a.py": SHOP, f"{top}shopx/b.py": PAY}
    root = _write(tmp_path / "p", files)
    index_workspace(root, store)
    rep = upgrade_calls(root, store, threading.Lock())
    assert rep.disputed == 0  # c.total() is a name match: unanswered it would be disputed, so hidden
    got = {(d.split(":")[2], c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert got == {("Cart", "high"), ("price", "high"), ("Cart.total", "high")}


def test_an_installed_copy_never_answers_for_the_workspace_but_the_standard_library_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.precise import jedi_upgrade
    from codeithax.precise.jedi_upgrade import CallSite, JediResolver

    installed = tmp_path / "env" / "site-packages"
    _write(installed, {"shopx/__init__.py": "", "shopx/a.py": SHOP})
    root = _write(
        tmp_path / "p",
        {"src/shopx/__init__.py": "", "src/shopx/a.py": SHOP, "src/json.py": "def dumps(x):\n    return x\n"},
    )
    env = jedi_upgrade._environment()
    path = [p for p in env.get_sys_path() if Path(p).name not in jedi_upgrade._INSTALLED]
    monkeypatch.setattr(type(env), "get_sys_path", lambda self: [*path, str(installed)])
    code = "import json\nfrom shopx.a import price\n\n\ndef pay():\n    price(1)\n    json.dumps(1)\n"
    sites = [CallSite(1, 6, 4, "price"), CallSite(2, 7, 4, "dumps")]
    found, checked, elsewhere = JediResolver(root).resolve("src/shopx/b.py", code.encode(), sites, ["src"])
    assert [(t.ref_id, t.path) for t in found] == [(1, "src/shopx/a.py")]
    assert (checked, elsewhere) == ({1, 2}, {2})  # json was looked up, and is the standard library's


def test_source_roots_are_reordered_only_where_a_shared_name_may_be_met() -> None:
    from codeithax.index.resolver import SourceRoots

    paths = ["src/app/__init__.py", "src/app/m.py", "one/calc/__init__.py", "two/calc/__init__.py", "scripts/json.py"]
    paths += ["lib/tool.py", "top/__init__.py", "one/main.py", "top/n.py", "top/far.py", "top/rel.py"]
    imports = {"top/__init__.py": {"os", "calc"}, "top/n.py": {"app", "os"}, "top/far.py": {"tool"}}
    roots = SourceRoots(paths, {**imports, "lib/tool.py": {"calc"}, "top/rel.py": {"one.calc"}})
    assert roots.of("scripts/json.py") == ("lib", "one", "src", "two")  # a plain folder is no root
    assert roots.of("two/calc/__init__.py") == ("two", "lib", "one", "src")  # its own first
    assert roots.of("one/main.py") == ("one", "lib", "src", "two")  # a script beside a package: its folder
    assert roots.met("top/__init__.py") == roots.met("top/far.py") == {"calc"}  # directly, or by way of tool
    assert not roots.met("top/n.py")  # app and the standard library have one answer
    assert roots.shared("one/calc/__init__.py") == {"calc"} and not roots.shared("src/app/m.py")
    assert roots.orders("top/far.py", {"calc"}) == [("lib", "one", "src", "two"), ("", "two", "src", "one", "lib")]
    more = SourceRoots([f"{r}/calc/__init__.py" for r in "abcd"], {})
    assert [o[0] or o[1] for o in more.orders("m.py", {"calc"})] == ["a", "d", "b", "c"]  # each comes first once


@pytest.mark.parametrize(
    ("module", "files"),
    [
        ("shop", {"two/shop/__init__.py": "from calc.a import price\n"}),
        ("main", {"two/main.py": "from calc.a import price\n"}),  # a script beside the package
        ("helpers.x", {"two/helpers/x.py": "from calc.a import price\n"}),  # a folder with no __init__.py
        ("main", {"one/main.py": SHOP, "two/main.py": SHOP}),  # two scripts of one name
    ],
)
def test_a_shared_name_never_confirms_a_call_to_the_wrong_project(
    tmp_path: Path, store: Store, module: str, files: dict[str, str]
) -> None:
    calc = {f"{r}/calc/{f}": s for r in ("one", "two") for f, s in (("__init__.py", ""), ("a.py", SHOP))}
    user = f"from {module} import price\n\n\ndef pay():\n    price(1)\n"
    root = _write(tmp_path / "p", {**calc, **files, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    high = {d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"}
    assert high == set()


@pytest.mark.parametrize(
    "files",
    [
        {  # a fixture: the test itself imports nothing
            "tests/conftest.py": "import pytest\nfrom calc.a import Cart\n\n\n@pytest.fixture\n"
            "def cart():\n    return Cart()\n",
            "tests/test_m.py": "def test_pay(cart):\n    cart.total()\n",
        },
        *(
            {
                "one/tool.py": "",
                "tests/test_m.py": f'{line}def test_pay(cart):\n    """\n    :type cart: calc.a.Cart\n    """\n'
                "    cart.total()\n",
            }
            for line in ("", "from one import tool\n", "import one.tool\n")  # an unrelated import settles nothing
        ),
    ],
    ids=["fixture", "docstring", "docstring-from", "docstring-import"],
)
@pytest.mark.parametrize("projects", [("one", "two"), ("one",)])
def test_a_shared_name_reached_without_an_import_is_not_guessed(
    tmp_path: Path, store: Store, files: dict[str, str], projects: tuple[str, ...]
) -> None:
    calc = {f"{r}/calc/{f}": s for r in projects for f, s in (("__init__.py", ""), ("a.py", SHOP))}
    root = _write(tmp_path / "p", {**calc, **files})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    high = {d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":test_pay") and c == "high"}
    assert high == ({"py:one/calc/a.py:Cart.total"} if len(projects) == 1 else set())  # one project: no guess


@pytest.mark.parametrize(
    ("module", "extra"),
    [("one.calc.a", {}), ("shop", {"two/shop/__init__.py": "from one.calc.a import Cart, price\n"})],
)
def test_an_import_by_the_path_from_the_workspace_is_no_guess(
    tmp_path: Path, store: Store, module: str, extra: dict[str, str]
) -> None:
    calc = {f"{r}/calc/{f}": s for r in ("one", "two") for f, s in (("__init__.py", ""), ("a.py", SHOP))}
    user = PAY.replace("shopx.a", module)
    root = _write(tmp_path / "p", {**calc, **extra, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    got = {(d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert got == {(f"py:one/calc/a.py:{n}", "high") for n in ("Cart", "price", "Cart.total")}


@pytest.mark.parametrize("project", ["alp", "zed"])  # before and after two: the order of the roots decides nothing
def test_a_project_beside_its_src_is_no_exception(tmp_path: Path, store: Store, project: str) -> None:
    calc = {f"{r}/calc/{f}": s for r in (f"{project}/src", "two") for f, s in (("__init__.py", ""), ("a.py", SHOP))}
    test = 'def test_pay(cart):\n    """\n    :type cart: calc.a.Cart\n    """\n    cart.total()\n'
    root = _write(tmp_path / "p", {**calc, f"{project}/tests/__init__.py": "", f"{project}/tests/test_t.py": test})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    assert not [d for s, d, k, c in store.edge_snapshot() if k == "calls" and "test_pay" in s and c == "high"]


def test_an_import_by_the_path_from_the_workspace_stands_beside_the_files_own_package(
    tmp_path: Path, store: Store
) -> None:
    files = {"one/calc/__init__.py": "", "one/calc/a.py": SHOP, "two/calc/__init__.py": "", "two/calc/b.py": THING}
    user = "from calc.b import Thing\n" + PAY.replace("shopx.a", "one.calc.a")
    root = _write(tmp_path / "p", {**files, "two/main.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    got = {(d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert got == {(f"py:one/calc/a.py:{n}", "high") for n in ("Cart", "price", "Cart.total")}


@pytest.mark.parametrize("short", ["calc.a", "calc"])  # the module, or its package, which exports the names
def test_an_import_by_both_names_does_not_lift_the_check_for_the_short_one(
    tmp_path: Path, store: Store, short: str
) -> None:
    files = {"one/calc/__init__.py": "", "one/calc/a.py": SHOP, "two/calc/__init__.py": "", "two/calc/b.py": THING}
    files["one/calc/__init__.py"] = "from .a import Cart, price\n"
    user = "from one.calc.a import Cart as Other\n" + PAY.replace("shopx.a", short)  # two/calc offers neither
    root = _write(tmp_path / "p", {**files, "two/main.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    assert "high" not in {c for s, _, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}


def test_a_fixture_imported_by_the_path_from_the_workspace_is_no_guess(tmp_path: Path, store: Store) -> None:
    calc = {f"{r}/calc/{f}": s for r in ("one", "two") for f, s in (("__init__.py", ""), ("a.py", SHOP))}
    conf = "import pytest\nfrom one.calc.a import Cart\n\n\n@pytest.fixture\ndef cart():\n    return Cart()\n"
    test = {"tests/conftest.py": conf, "tests/test_m.py": "def test_pay(cart):\n    cart.total()\n"}
    root = _write(tmp_path / "p", {**calc, **test})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    got = {(d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":test_pay")}
    assert got == {("py:one/calc/a.py:Cart.total", "high")}


@pytest.mark.parametrize("project", ["calc", "proj"])  # named as its package, or not
def test_a_project_named_as_its_package_follows_its_imports(tmp_path: Path, store: Store, project: str) -> None:
    files = {f"{project}/calc/__init__.py": "", f"{project}/calc/a.py": "from helpers.x import price\n"}
    files[f"{project}/calc/b.py"] = "from calc.a import price\n\n\ndef pay():\n    price(1)\n"
    for r in ("one", "two"):
        files |= {
            f"{r}/helpers/__init__.py": "",
            f"{r}/helpers/x.py": f"from u{r} import price\n",
            f"{r}/u{r}.py": SHOP,
        }
    root = _write(tmp_path / "p", files)
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    assert not [d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"]


def test_a_project_folder_shares_its_name_with_another_projects_package(tmp_path: Path, store: Store) -> None:
    files = {f"{r}/__init__.py": "" for r in ("api/app", "backend/api", "backend/api/app", "top")}
    files |= {"api/app/x.py": SHOP, "backend/api/app/x.py": SHOP}
    root = _write(tmp_path / "p", {**files, "top/m.py": PAY.replace("shopx.a", "api.app.x")})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    high = {d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"}
    assert not any("backend/" in d for d in high)  # top/ and api/ are the workspace's own


def test_a_nested_project_never_answers_for_a_folder_of_the_workspace(tmp_path: Path, store: Store) -> None:
    user = "from calc.a import price\n\n\ndef pay():\n    price(1)\n"
    files = {"one/calc/__init__.py": "", "one/calc/a.py": SHOP, "calc/a.py": SHOP}
    root = _write(tmp_path / "p", {**files, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    high = {d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"}
    assert high == set()  # Jedi passes over the plain folder calc/ for the package in one/, in either order


THING = "class Thing:\n    def run(self):\n        return 1\n"


@pytest.mark.parametrize(
    ("user", "module", "extra", "files"),
    [
        # The test's own helpers share the name `tests` with a folder of the source root.
        ("tests/test_a.py", "shop.x", "from tests.h import *", {"src/tests/test_q.py": "", "tests/h.py": ""}),
        # A plain folder beside a package of its name.
        ("tests/test_a.py", "utils.x", "", {"src/utils/__init__.py": "", "utils/gen.py": ""}),
        # Names of the standard library, which comes first.
        ("tests/test_a.py", "shop.x", "import platform", {"src/platform/__init__.py": "", "platform/gen.py": ""}),
        (
            "tests/test_a.py",
            "shop.x",
            "import types",
            {"src/types.py": "", "two/types.py": "", "two/k/__init__.py": ""},
        ),
        # A script of the workspace, and one of a project, with helpers in folders of one name.
        ("scripts/run.py", "shop.x", "import scripts.h", {"src/scripts/s.py": "", "scripts/h.py": ""}),
        # A project's test imports its own tests package, and another project that has one too.
        (
            "two/tests/t.py",
            "shop.x",
            "from tests.h import h",
            {"src/tests/__init__.py": "", "two/tests/__init__.py": "", "two/tests/h.py": "def h():\n    pass\n"},
        ),
    ],
)
def test_a_name_two_roots_share_costs_a_file_none_of_its_other_calls(
    tmp_path: Path, store: Store, user: str, module: str, extra: str, files: dict[str, str]
) -> None:
    code = f"{extra}\nfrom {module} import Thing\n\n\ndef pay():\n    t = Thing()\n    t.run()\n"
    thing = f"src/{module.replace('.', '/')}.py"
    root = _write(tmp_path / "p", {"src/shop/__init__.py": "", thing: THING, user: code, **files})
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).disputed == 0
    got = {(d.split(":")[2], c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert {("Thing", "high"), ("Thing.run", "high")} <= got


@pytest.mark.parametrize("bare", ["one", "two", "zed"])  # first, in the middle or last on the import path
@pytest.mark.parametrize("module", ["calc.a", "calc"])
def test_of_three_projects_with_a_package_two_that_have_the_name_give_no_answer(
    tmp_path: Path, store: Store, bare: str, module: str
) -> None:
    files = {f"{r}/calc/__init__.py": "" for r in ("one", "two", "zed")}
    has = "a.py" if module == "calc.a" else "__init__.py"
    files |= {f"{r}/calc/{has}": SHOP for r in ("one", "two", "zed") if r != bare}
    root = _write(tmp_path / "p", {**files, "top/__init__.py": "", "top/m.py": PAY.replace("shopx.a", module)})
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).confirmed == 0


@pytest.mark.parametrize("plain", ["one", "two"])
@pytest.mark.parametrize(
    "other",
    [
        "from json import loads as price\n\n\nclass Cart(dict):\n    pass\n",  # defined outside the workspace
        "from functools import partial\n\nprice = partial(int)\n\n\nclass Cart(dict):\n    pass\n",  # a variable
    ],
)
@pytest.mark.parametrize("module", ["calc.a", "shop"])
def test_a_name_another_project_defines_as_something_else_gives_no_answer(
    tmp_path: Path, store: Store, plain: str, other: str, module: str
) -> None:
    mine = "def price(x):\n    return x\n\n\nclass Cart:\n    def update(self, x):\n        return x\n"
    files = {f"{r}/calc/{f}": s for r in ("one", "two") for f, s in (("__init__.py", ""), ("a.py", other))}
    files |= {f"{plain}/calc/a.py": mine, "src/shop/__init__.py": "from calc.a import Cart, price\n"}
    user = f"from {module} import Cart, price\n\n\ndef pay():\n    price(1)\n    c = Cart()\n    c.update({{}})\n"
    root = _write(tmp_path / "p", {**files, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    rep = upgrade_calls(root, store, threading.Lock())
    assert not [d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"]
    assert rep.disputed == 0


def test_a_call_no_tried_order_answers_keeps_its_edge(tmp_path: Path, store: Store) -> None:
    files = {f"{r}/calc/__init__.py": "" for r in ("one", "two", "zed")}  # two: neither first nor last
    user = {"two/calc/a.py": SHOP, "top/__init__.py": "", "top/m.py": PAY.replace("shopx.a", "calc.a")}
    root = _write(tmp_path / "p", {**files, **user})
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).disputed == 0
    got = {(d.split(":")[2], c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert ("Cart.total", "low") in got


def test_a_module_missing_from_its_own_package_is_not_found_in_another_project(tmp_path: Path, store: Store) -> None:
    files = {f"{r}/calc/__init__.py": "" for r in ("one", "two")}
    files |= {"two/calc/a.py": SHOP, "one/calc/m.py": PAY.replace("shopx.a", "calc.a")}
    root = _write(tmp_path / "p", files)
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).disputed == 0  # nor is Cart.total, a name match, hidden
    assert not [d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"]


def test_more_projects_than_are_tried_leave_only_calls_through_the_shared_name_open(
    tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(upgrade, "MAX_ORDERS", 2)
    files = {f"{r}/calc/__init__.py": "" for r in ("one", "two", "zed")}
    user = "from calc.a import price\nfrom shop.x import Thing\n\n\ndef pay():\n    price(1)\n    Thing().run()\n"
    files |= {"zed/calc/a.py": SHOP, "two/calc/a.py": SHOP, "src/shop/__init__.py": "", "src/shop/x.py": THING}
    root = _write(tmp_path / "p", {**files, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    high = {d for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay") and c == "high"}
    assert high == {"py:src/shop/x.py:Thing", "py:src/shop/x.py:Thing.run"}


def test_a_library_answer_of_the_orders_tried_disputes_nothing_an_untried_one_may_confirm(
    tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(upgrade, "MAX_ORDERS", 2)
    files = {f"{r}/calc/__init__.py": "" for r in ("one", "two", "zed")}
    files |= {f"{r}/calc/a.py": "class Cart(dict):\n    pass\n" for r in ("one", "zed")}
    files["two/calc/a.py"] = "class Cart:\n    def update(self, x):\n        return x\n"  # neither first nor last
    user = "from calc.a import Cart\n\n\ndef pay():\n    c = Cart()\n    c.update({})\n"
    root = _write(tmp_path / "p", {**files, "top/__init__.py": "", "top/m.py": user})
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).disputed == 0


def test_a_file_finds_its_own_projects_module_before_anothers_of_the_same_name(tmp_path: Path, store: Store) -> None:
    helper = "def h():\n    return 1\n"
    files = {f"{r}/tests/{f}": s for r in ("one", "two") for f, s in (("__init__.py", ""), ("h.py", helper))}
    root = _write(tmp_path / "p", {**files, "two/tests/t.py": "from tests.h import h\n\n\ndef pay():\n    h()\n"})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    got = {(d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert got == {("py:two/tests/h.py:h", "high")}


@pytest.mark.parametrize(
    ("user", "files"),
    [
        ("tests/test_r.py", {"tests/__init__.py": "", "backend/tests/__init__.py": ""}),  # both have tests
        ("backend/main.py", {"two/shopx/__init__.py": "", "two/shopx/a.py": SHOP}),  # both have shopx
    ],
)
def test_a_name_two_projects_share_hides_no_call_it_does_not_decide(
    tmp_path: Path, store: Store, user: str, files: dict[str, str]
) -> None:
    both = {"backend/shopx/__init__.py": "", "backend/shopx/a.py": SHOP, user: PAY, **files}
    root = _write(tmp_path / "p", both)
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).disputed == 0
    got = {(d.split(":")[1], c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s.endswith(":pay")}
    assert got == {("backend/shopx/a.py", "high")}


def test_a_file_changed_since_indexing_is_left_alone(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    (root / "b.py").write_text(USER + "\n# edited, not indexed yet\n")
    rep = upgrade_calls(root, store, threading.Lock(), paths=["b.py"])
    assert rep.files == 0 and (GO, ENGINE_START, "low") in _calls(store)


def test_the_called_name_is_found_in_the_parse_tree(tmp_path: Path, store: Store) -> None:
    a = "def get(x):\n    return Box()\n\n\nclass Box:\n    def get(self):\n        pass\n"
    b = "from a import Box, get\n\n\ndef go(x):\n    (Box()\n        .get())\n    get(x).get()\n"
    root = _write(tmp_path / "p", {"a.py": a, "b.py": b})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    edges = {(d, c) for s, d, k, c in store.edge_snapshot() if k == "calls" and s == GO}
    assert ("py:a.py:Box.get", "high") in edges  # the name is on the line after the call starts
    # `get(x).get()`: two calls start at the same `get`, so Jedi is not asked about either.
    assert ("py:a.py:get", "medium") in edges


def test_re_indexing_a_file_drops_its_jedi_evidence(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    _write(root, {"b.py": USER + "\n# edited\n"})
    index_workspace(root, store)
    assert (GO, ENGINE_START, "low") in _calls(store)  # until the next upgrade looks at b.py again


def test_a_precise_answer_rebinds_a_wrong_target(tmp_path: Path, store: Store) -> None:
    two = ENGINE + "\n\nclass Car:\n    def start(self):\n        pass\n"
    root = _write(tmp_path / "p", {"a.py": two, "b.py": USER})
    index_workspace(root, store)
    upgrade_calls(root, store, threading.Lock())
    sites = store.precise_sites("b.py")
    assert sites is not None
    content_hash, calls = sites
    start = next(ref_id for ref_id, _, _, name, _ in calls if name == "start")
    # A later answer that names Car.start (defined on line 11) moves the edge there: the higher tier decides.
    assert store.apply_precise("b.py", content_hash, [(start, "a.py", 11, "start")]) == ([start], 0)
    assert (GO, CAR_START, "high") in _calls(store)
    assert not any(d == ENGINE_START for _, d, _ in _calls(store))
    assert store.apply_precise("b.py", b"stale hash", [(start, "a.py", 2, "start")]) == ([], 0)


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2, precise=True)
    yield s
    s.close()


def test_the_index_job_queues_the_upgrade(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    assert ws.precise_job is not None
    services.jobs.wait(ws.precise_job, timeout=60)
    assert _calls(ws.store) == {(GO, "py:a.py:make", "high"), (GO, ENGINE_START, "high")}
    jobs = {j["type"]: j for j in services.list_jobs(wid)}
    assert jobs["precise"]["started_by"] == "system" and jobs["precise"]["result"]["files"] == 2


def test_requests_while_an_upgrade_waits_join_it(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(root, ws.store)
    with ws.index_lock:  # the job waits here for its first file
        first = services._submit_precise(ws, ["a.py"], "system")
        assert services._submit_precise(ws, ["b.py"], "system") == first
        assert services.start_precise(wid)["job_id"] == first
    services.jobs.wait(first, timeout=60)
    assert [j["type"] for j in services.list_jobs(wid)].count("precise") == 1
    assert (GO, ENGINE_START, "high") in _calls(ws.store)
    again = services.start_precise(wid)["job_id"]  # the first has finished, so this is a new job
    assert again != first


def test_a_cancelled_upgrade_queues_its_files_again(tmp_path: Path, services: Services) -> None:
    import time

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(root, ws.store)
    with ws.index_lock:  # the job takes both files, then waits here for the first
        job = services._submit_precise(ws, ["a.py", "b.py"], "system")
        deadline = time.monotonic() + 10
        while ws.precise_paths and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not ws.precise_paths
        services.cancel_job(wid, job)
    services.jobs.wait(job, timeout=60)
    assert ws.precise_paths == {"a.py", "b.py"}  # the next request upgrades them


@pytest.mark.filterwarnings("ignore:Module .* not importable")
def test_jedi_never_loads_a_compiled_module_from_the_workspace(
    tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.machinery

    import jedi.inference.compiled as compiled

    from codeithax.precise.jedi_upgrade import CallSite, JediResolver

    root = _write(tmp_path / "p", {"pkg/__init__.py": ""})
    suffix = importlib.machinery.EXTENSION_SUFFIXES[0]
    (root / f"native{suffix}").write_bytes(b"\x7fELF not a module")
    (root / f"pkg/fast{suffix}").write_bytes(b"\x7fELF not a module")
    code = b"import native\nfrom pkg import fast\n\n\ndef go():\n    native.run()\n    fast.go()\n"
    loads: list[tuple[str, list[str]]] = []
    real = compiled.load_module

    def spy(state: object, dotted_name: str, **kw: object) -> object:
        loads.append((dotted_name, [str(p) for p in kw.get("sys_path") or []]))  # type: ignore[attr-defined]
        return real(state, dotted_name=dotted_name, **kw)

    monkeypatch.setattr(compiled, "load_module", spy)
    JediResolver(root).resolve("m.py", code, [CallSite(1, 6, 4, "run"), CallSite(2, 7, 4, "go")])
    assert loads  # Jedi did try: the check below is not vacuous
    ws = root.resolve()
    for _name, path in loads:
        assert not any(Path(p).resolve().is_relative_to(ws) for p in path if p)


@pytest.mark.filterwarnings("ignore:Module .* not importable")
def test_jedi_never_imports_a_workspace_package_an_import_finder_maps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.abc
    import importlib.machinery
    import importlib.util
    import sys
    from types import ModuleType

    from codeithax.precise.jedi_upgrade import CallSite, JediResolver

    marker = tmp_path / "ran"
    root = _write(tmp_path / "p", {"ithax_probe/__init__.py": f"open({str(marker)!r}, 'w').close()\n"})
    (root / f"ithax_probe/fast{importlib.machinery.EXTENSION_SUFFIXES[0]}").write_bytes(b"\x7fELF not a module")

    class Editable(importlib.abc.MetaPathFinder):
        """What an editable install of the project into the server's environment adds."""

        def find_spec(
            self, name: str, path: object, target: ModuleType | None = None
        ) -> importlib.machinery.ModuleSpec | None:
            if name != "ithax_probe":
                return None
            pkg = root / "ithax_probe"
            return importlib.util.spec_from_file_location(
                name, pkg / "__init__.py", submodule_search_locations=[str(pkg)]
            )

    monkeypatch.setattr(sys, "meta_path", [Editable(), *sys.meta_path])
    code = b"from ithax_probe import fast\n\n\ndef go():\n    fast.go()\n"
    try:
        JediResolver(root).resolve("m.py", code, [CallSite(1, 5, 4, "go")])
    finally:
        for name in [m for m in sys.modules if m.startswith("ithax_probe")]:
            del sys.modules[name]
    assert not marker.exists()


def test_the_guard_ignores_what_the_server_imported_from_elsewhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server imported ``ithax_probe2`` from a folder the helper does not search (PYTHONPATH, say),
    and an editable install maps the same name to the workspace: the helper's import would run the
    workspace's copy, so the guard must refuse."""
    import importlib.abc
    import importlib.machinery
    import importlib.util
    import sys
    from types import ModuleType

    from codeithax.precise.jedi_upgrade import loads_from

    elsewhere = _write(tmp_path / "elsewhere", {"ithax_probe2/__init__.py": ""})
    root = _write(tmp_path / "p", {"ithax_probe2/__init__.py": ""}).resolve()

    class Editable(importlib.abc.MetaPathFinder):
        def find_spec(
            self, name: str, path: object, target: ModuleType | None = None
        ) -> importlib.machinery.ModuleSpec | None:
            if name != "ithax_probe2":
                return None
            pkg = root / "ithax_probe2"
            return importlib.util.spec_from_file_location(
                name, pkg / "__init__.py", submodule_search_locations=[str(pkg)]
            )

    monkeypatch.setattr(sys, "meta_path", [*sys.meta_path, Editable()])  # after the path finder
    monkeypatch.syspath_prepend(str(elsewhere))
    try:
        importlib.import_module("ithax_probe2")  # the server's copy, from outside the workspace
        helper_path = [p for p in sys.path if p != str(elsewhere)]
        assert loads_from("ithax_probe2", root, helper_path)
        assert not loads_from("json", root, helper_path)  # the check is not refusing everything
    finally:
        sys.modules.pop("ithax_probe2", None)


def test_no_compiled_module_loads_once_the_site_pth_files_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``pip install -e .`` after the server started adds a .pth file; a helper started later would have
    an import finder the server lacks, so the guard refuses every compiled load until they match."""
    from codeithax.precise import jedi_upgrade

    site_dir = tmp_path / "site"
    site_dir.mkdir()
    monkeypatch.setattr(jedi_upgrade.pysite, "getsitepackages", lambda: [str(site_dir)])
    monkeypatch.setattr(jedi_upgrade.pysite, "ENABLE_USER_SITE", False)
    monkeypatch.setattr(jedi_upgrade, "_SITE_AT_START", jedi_upgrade.site_fingerprint())
    loaded: list[str] = []

    def real(state: object, *, dotted_name: str, sys_path: list[str], **kw: object) -> object:
        loaded.append(dotted_name)
        return object()

    monkeypatch.setattr(jedi_upgrade, "_real_load", real)
    monkeypatch.setattr(jedi_upgrade, "_workspace", (tmp_path / "ws").resolve())
    assert jedi_upgrade._guarded_load(None, dotted_name="json", sys_path=[]) is not None
    (site_dir / "__editable__.proj-0.1.pth").write_text("import __editable___proj_finder\n")
    assert jedi_upgrade._guarded_load(None, dotted_name="json", sys_path=[]) is None
    assert loaded == ["json"]  # the second load never reached the import


def test_every_finder_is_asked_not_only_the_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The path finder answers first with a copy outside the workspace; a later finder maps the same
    name into it. The helper's finder order may differ, so the guard must refuse."""
    import importlib.abc
    import importlib.machinery
    import importlib.util
    import sys
    from types import ModuleType

    from codeithax.precise.jedi_upgrade import loads_from

    elsewhere = _write(tmp_path / "elsewhere", {"ithax_probe3/__init__.py": ""})
    root = _write(tmp_path / "p", {"ithax_probe3/__init__.py": ""}).resolve()

    class Later(importlib.abc.MetaPathFinder):
        def find_spec(
            self, name: str, path: object, target: ModuleType | None = None
        ) -> importlib.machinery.ModuleSpec | None:
            if name != "ithax_probe3":
                return None
            pkg = root / "ithax_probe3"
            return importlib.util.spec_from_file_location(
                name, pkg / "__init__.py", submodule_search_locations=[str(pkg)]
            )

    monkeypatch.setattr(sys, "meta_path", [*sys.meta_path, Later()])
    assert importlib.machinery.PathFinder.find_spec("ithax_probe3", [str(elsewhere)]) is not None
    assert loads_from("ithax_probe3", root, [str(elsewhere)])


def test_the_helper_drops_python_variables_the_server_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from types import SimpleNamespace

    from codeithax.precise import jedi_upgrade

    monkeypatch.setenv("PYTHONUSERBASE", "/elsewhere")
    assert "PYTHONUSERBASE" in jedi_upgrade.helper_env()
    flags = SimpleNamespace(ignore_environment=1, no_user_site=sys.flags.no_user_site)
    monkeypatch.setattr(jedi_upgrade.sys, "flags", flags)
    env = jedi_upgrade.helper_env()
    assert "PYTHONUSERBASE" not in env and "PATH" in env


def test_a_confirmed_call_is_listed_once(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER.replace("e.start()", "e.start()\n    make()")})
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    services.jobs.wait(services.start_precise(wid)["job_id"], timeout=60)
    refs = services.find_references(wid, "py:a.py:make")
    calls = [(i["user_name"], i["kind"], i["line"]) for i in refs["items"] if i["kind"] == "calls"]
    assert calls == [("go", "calls", 5), ("go", "calls", 7)]  # make() was import-bound, then confirmed
    assert refs["total"] == len(refs["items"])


def test_jedi_never_puts_the_workspace_on_the_server_path(tmp_path: Path) -> None:
    import sys
    import time

    from codeithax.precise.jedi_upgrade import CallSite, JediResolver

    code = (
        "import json, os, collections\n\n\ndef go():\n"
        "    json.dumps(1)\n    os.path.join('a')\n    collections.Counter()\n"
    )
    root = _write(tmp_path / "p", {"m.py": code}).resolve()
    seen: list[bool] = []
    stop = threading.Event()

    def watch() -> None:  # another server thread, looking at the path imports use
        while not stop.is_set():
            if str(root) in list(sys.path):
                seen.append(True)
            time.sleep(0)  # yield the GIL, or Jedi crawls while this thread spins

    t = threading.Thread(target=watch)
    t.start()
    try:
        sites = [CallSite(1, 5, 4, "dumps"), CallSite(2, 6, 4, "join"), CallSite(3, 7, 4, "Counter")]
        JediResolver(root).resolve("m.py", code.encode(), sites)
    finally:
        stop.set()
        t.join()
    assert not seen


def test_the_helper_gets_no_secrets_and_stops_on_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import jedi

    from codeithax.precise import jedi_upgrade
    from codeithax.precise.jedi_upgrade import CallSite, JediResolver, close_helper

    monkeypatch.setenv("CODEITHAX_TEST_SECRET", "s3cret")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    env = jedi_upgrade.helper_env()
    assert "CODEITHAX_TEST_SECRET" not in env and "PYTHONPATH" not in env and "PATH" in env
    close_helper()
    created: list[dict[str, str] | None] = []
    real = jedi.create_environment

    def spy(path: str, **kw: object) -> object:
        created.append(kw.get("env_vars"))  # type: ignore[arg-type]
        return real(path, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(jedi, "create_environment", spy)
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    JediResolver(root).resolve("b.py", USER.encode(), [CallSite(1, 6, 4, "start")])
    assert len(created) == 1 and created[0] is not None
    assert "CODEITHAX_TEST_SECRET" not in created[0] and "PYTHONPATH" not in created[0]
    try:
        # Jedi has no public way to stop its helper; if these private names change, this fails.
        helper = jedi_upgrade._env._subprocess  # type: ignore[union-attr]
    finally:
        close_helper()
    assert jedi_upgrade._env is None and helper._get_process().poll() is not None  # stopped


def test_the_helper_starts_for_an_interpreter_jedi_calls_unsafe(
    tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jedi.api.environment

    from codeithax.precise.jedi_upgrade import close_helper

    close_helper()
    # Jedi's check refuses user-owned interpreters (uv tool, pyenv); ours must start anyway.
    monkeypatch.setattr(jedi.api.environment, "_is_safe", lambda path: False)
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    index_workspace(root, store)
    assert upgrade_calls(root, store, threading.Lock()).confirmed > 0
    close_helper()


def test_a_workspace_on_the_server_path_needs_trust(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from codeithax.core.errors import CodeIthaxError
    from codeithax.core.trust import set_trusted
    from codeithax.precise.jedi_upgrade import safe_for

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    assert safe_for(root)
    monkeypatch.setattr(sys, "path", [*sys.path, str(root / "lib")])  # inside the workspace
    assert not safe_for(root)
    monkeypatch.setattr(sys, "path", [*sys.path[:-1], str(tmp_path)])  # the workspace is inside it
    assert not safe_for(root)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    assert ws.precise_job is None  # the automatic upgrade after indexing was skipped
    with pytest.raises(CodeIthaxError) as e:
        services.start_precise(wid)
    assert e.value.code == "untrusted_workspace"
    with pytest.raises(CodeIthaxError, match="started_by"):
        services.start_precise(wid, started_by="robot")
    set_trusted(root, True)
    services.jobs.wait(services.start_precise(wid)["job_id"], timeout=60)
    assert (GO, ENGINE_START, "high") in _calls(ws.store)


def test_the_rest_route_starts_the_upgrade(tmp_path: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    with TestClient(create_app(services, "t" * 40, 47123), base_url="http://127.0.0.1:47123") as c:
        c.headers["Authorization"] = "Bearer " + "t" * 40
        wid = c.post("/api/v1/ws", json={"root": str(root)}).json()["id"]
        services.jobs.wait(c.post(f"/api/v1/ws/{wid}/index").json()["job_id"], timeout=30)
        job = c.post(f"/api/v1/ws/{wid}/precise").json()["job_id"]
        services.jobs.wait(job, timeout=60)
        assert c.get(f"/api/v1/ws/{wid}/jobs/{job}").json()["state"] == "done"
        assert "index.precise" in c.get("/api/v1/hello").json()["capabilities"]


def test_reads_are_confirmed_too(tmp_path: Path, store: Store) -> None:
    a = "LIMIT = 3\n\n\ndef make():\n    pass\n"
    b = "import a\nfrom a import LIMIT, make\n\n\ndef go():\n    return a.LIMIT + LIMIT, make\n"
    root = _write(tmp_path / "p", {"a.py": a, "b.py": b})
    index_workspace(root, store)
    reads = lambda: {(d, c) for s, d, k, c in store.edge_snapshot() if k == "reads" and s == GO}  # noqa: E731
    assert reads() == {("py:a.py:LIMIT", "medium"), ("py:a.py:make", "medium")}
    rep = upgrade_calls(root, store, threading.Lock(), paths=["b.py"])
    assert rep.reads == 3 and rep.confirmed_reads == 3  # a.LIMIT, LIMIT and make: three sites, two edges
    assert rep.confirmed == 0  # confirmed counts calls only, as the Index status message says
    assert reads() == {("py:a.py:LIMIT", "high"), ("py:a.py:make", "high")}


DYNAMIC = "from a import make\n\n\ndef go(x):\n    make()\n    x.start()\n"


def test_a_low_confidence_call_jedi_cannot_confirm_is_disputed(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": DYNAMIC})
    index_workspace(root, store)
    # x.start(): x is a parameter of no known type, so only the unique-name fallback binds it.
    assert (GO, ENGINE_START, "low") in _calls(store)
    rep = upgrade_calls(root, store, threading.Lock(), paths=["b.py"])
    assert (rep.confirmed, rep.disputed) == (1, 1)
    assert _calls(store) == {(GO, "py:a.py:make", "high")}  # a disputed edge is left out of edge reads
    disputed = store._read("SELECT src, dst FROM idx.v_edges WHERE state='disputed'")
    assert [tuple(r) for r in disputed] == [(GO, ENGINE_START)]
    # Re-indexing the file drops the dispute with the evidence; the next upgrade decides again.
    _write(root, {"b.py": DYNAMIC + "\n# edited\n"})
    index_workspace(root, store)
    assert (GO, ENGINE_START, "low") in _calls(store)


def test_a_call_jedi_could_not_place_is_not_disputed(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": DYNAMIC})
    index_workspace(root, store)
    sites = store.precise_sites("b.py")
    assert sites is not None
    content_hash, refs = sites
    start = next(r for r, _, _, name, _ in refs if name == "start")
    assert store.apply_precise("b.py", content_hash, [], checked=[]) == ([], 0)  # never asked about x.start()
    assert (GO, ENGINE_START, "low") in _calls(store)
    assert store.apply_precise("b.py", content_hash, [], checked=[start]) == ([], 1)
    assert store.apply_precise("b.py", content_hash, [], checked=[start]) == ([], 0)  # already disputed


TWICE = "from a import make\n\n\ndef go(x, y):\n    make()\n    x.start()\n    y.start()\n"


def test_an_edge_is_disputed_only_when_every_site_was_checked(tmp_path: Path, store: Store) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": TWICE})
    index_workspace(root, store)
    sites = store.precise_sites("b.py")
    assert sites is not None
    content_hash, refs = sites
    first, second = [r for r, _, _, name, _ in refs if name == "start"]
    # Two sites stand for one edge: the one the indexer could not place keeps it active.
    assert store.apply_precise("b.py", content_hash, [], checked=[first]) == ([], 0)
    assert (GO, ENGINE_START, "low") in _calls(store)
    assert store.apply_precise("b.py", content_hash, [], checked=[first, second]) == ([], 1)
    assert (GO, ENGINE_START, "low") not in _calls(store)


def test_reads_can_include_disputed_edges(tmp_path: Path, services: Services) -> None:
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": DYNAMIC})
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(root, ws.store)
    upgrade_calls(root, ws.store, threading.Lock(), paths=["b.py"])

    def callers(include: bool) -> list[tuple[str, bool]]:
        rows = services.get_symbol(wid, ENGINE_START, include)["callers"]
        return [(e["other_id"], e["disputed"]) for e in rows]

    assert callers(False) == [] and callers(True) == [(GO, True)]
    assert services.symbol_edges(wid, GO, "out", include_disputed=False)["items"][0]["disputed"] is False
    out = {
        (e["other_id"], e["disputed"]) for e in services.symbol_edges(wid, GO, "out", include_disputed=True)["items"]
    }
    assert out == {("py:a.py:make", False), (ENGINE_START, True)}
    # get_symbol counts them whether or not its lists hold them, so an empty list never reads as "none".
    for shown in (False, True):
        start = services.get_symbol(wid, ENGINE_START, include_disputed=shown)
        assert start["disputed"] == {"calls_in": 1, "calls_out": 0}
        assert [e["other_id"] for e in start["callers"] if e["kind"] == "calls"] == ([GO] if shown else [])
        assert services.get_symbol(wid, GO, include_disputed=shown)["disputed"] == {"calls_in": 0, "calls_out": 1}
    refs = services.find_references(wid, ENGINE_START, include_disputed=True)
    assert refs["total"] == 1 and refs["items"][0]["disputed"] is True
    assert services.find_references(wid, ENGINE_START)["total"] == 0
    tree = services.call_hierarchy(wid, ENGINE_START, "in", include_disputed=True)
    assert [(e["src"], e["disputed"]) for e in tree["edges"]] == [(GO, True)] and tree["disputed"] == 0
    short = services.call_hierarchy(wid, ENGINE_START, "in")
    assert short["edges"] == [] and short["disputed"] == 1
    # They are low confidence, so a higher floor leaves them out even when they are asked for.
    sure = services.call_hierarchy(wid, ENGINE_START, "in", min_confidence="medium", include_disputed=True)
    assert sure["edges"] == [] and sure["disputed"] == 1
    assert services.call_hierarchy(wid, GO, "out")["disputed"] == 1
    focus = services.focus_graph(wid, ENGINE_START, hops=1, include_disputed=True)
    assert [(e["src"], e["disputed"]) for e in focus["edges"] if e["kind"] == "calls"] == [(GO, True)]
    assert not [e for e in services.focus_graph(wid, ENGINE_START, hops=1)["edges"] if e["kind"] == "calls"]
    links = services.module_graph(wid, level="file", include_disputed=True)["edges"]
    calls = [(e["count"], e["disputed"]) for e in links if e["kind"] == "calls"]
    assert calls == [(2, 1)]  # go -> make and go -> Engine.start, the second disputed
    plain = services.module_graph(wid, level="file")["edges"]
    assert [(e["count"], e["disputed"]) for e in plain if e["kind"] == "calls"] == [(1, 0)]


async def test_include_disputed_travels_over_rest_and_both_mcp_backends(tmp_path: Path, services: Services) -> None:
    """The flag reaches the services through every REST route and both MCP backends, and rows come back marked."""
    import json

    import httpx
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": DYNAMIC})
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(root, ws.store)
    upgrade_calls(root, ws.store, threading.Lock(), paths=["b.py"])
    port, token = 47124, "t" * 40
    base = f"http://127.0.0.1:{port}"
    app = create_app(services, token, port)

    with TestClient(app, base_url=base) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        api = f"/api/v1/ws/{wid}"

        def get(route: str, on: bool, **q: str) -> dict[str, object]:
            r = c.get(api + route, params={**q, "include_disputed": "true" if on else "false"})
            assert r.status_code == 200, r.text
            return dict(r.json())

        for on in (False, True):
            sym = get("/symbol", on, id=ENGINE_START)
            assert [e["disputed"] for e in sym["callers"]] == ([True] if on else [])  # type: ignore[union-attr]
            refs = get("/references", on, id=ENGINE_START)
            assert [i["disputed"] for i in refs["items"]] == ([True] if on else [])  # type: ignore[union-attr]
            edges = get("/symbol/edges", on, id=GO, dir="out")
            assert sorted(e["disputed"] for e in edges["items"]) == ([False, True] if on else [False])  # type: ignore[union-attr]
            calls = get("/symbol/calls", on, id=ENGINE_START, dir="in")
            assert [e["disputed"] for e in calls["edges"]] == ([True] if on else [])  # type: ignore[union-attr]
            focus = get("/graph/focus", on, id=ENGINE_START, hops="1")
            assert [e["disputed"] for e in focus["edges"] if e["kind"] == "calls"] == ([True] if on else [])  # type: ignore[union-attr]
            mods = get("/graph/modules", on, level="file")
            assert [e["disputed"] for e in mods["edges"] if e["kind"] == "calls"] == [1 if on else 0]  # type: ignore[union-attr]

    async def tool(mcp: object, name: str, args: dict[str, object]) -> dict[str, object]:
        res = await mcp.call_tool(name, args)  # type: ignore[attr-defined]
        sc = getattr(res, "structuredContent", None)
        return dict(sc.get("result", sc)) if sc else dict(unpack(json.loads(res.content[0].text)))

    remote = RemoteBackend(base, token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=base, headers={"Authorization": f"Bearer {token}"}
    )
    for mcp in (build_mcp(LocalBackend(services)), build_mcp(remote)):
        for on in (False, True):
            q = {"workspace": wid, "symbol_id": ENGINE_START, "include_disputed": on}
            sym = await tool(mcp, "get_symbol", q)
            assert [e["disputed"] for e in sym["callers"]] == ([True] if on else [])  # type: ignore[union-attr]
            refs = await tool(mcp, "find_references", q)
            assert refs["total"] == (1 if on else 0)
            callers = await tool(mcp, "get_callers", q)
            assert [e["disputed"] for e in callers["edges"]] == ([True] if on else [])  # type: ignore[union-attr]
            out = await tool(mcp, "get_callees", {**q, "symbol_id": GO})
            assert sorted(e["disputed"] for e in out["edges"]) == ([False, True] if on else [False])  # type: ignore[union-attr]
            edges = await tool(mcp, "symbol_edges", {**q, "symbol_id": GO, "direction": "out"})
            assert len(edges["items"]) == (2 if on else 1)  # type: ignore[arg-type]
            focus = await tool(mcp, "focus_graph", {**q, "hops": 1})
            assert [e["disputed"] for e in focus["edges"] if e["kind"] == "calls"] == ([True] if on else [])  # type: ignore[union-attr]
            mods = await tool(mcp, "module_graph", {"workspace": wid, "level": "file", "include_disputed": on})
            assert [e["disputed"] for e in mods["edges"] if e["kind"] == "calls"] == [1 if on else 0]  # type: ignore[union-attr]
    await remote.client.aclose()


def test_an_upgrade_a_stopped_server_cut_off_runs_again_after_the_next_whole_pass(tmp_path: Path) -> None:
    """The index pass on reopening writes no file that did not change, so it queues no upgrade: the files
    the stopped job never reached would keep unchecked calls until they changed."""
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    first = Services(workers=2, precise=True)
    try:
        wid = str(first.open_workspace(root)["id"])
        ws = first.workspaces.get(wid)
        index_workspace(root, ws.store)
        ws.store.create_job("cut-off", "precise", {}, "system")
        ws.store.update_job("cut-off", state="running")
    finally:
        first.close()
    services = Services(workers=2, precise=True)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        assert ws.precise_job is not None  # nothing changed, yet the upgrade runs again
        services.jobs.wait(ws.precise_job, timeout=60)
        assert (GO, ENGINE_START, "high") in _calls(ws.store)
        # once it finished, a pass that writes nothing queues nothing
        ws.precise_job = None
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        assert ws.precise_job is None
    finally:
        services.close()


def test_a_workspace_indexed_by_the_command_line_is_upgraded_by_the_first_whole_pass(tmp_path: Path) -> None:
    """`codeithax index` runs no upgrade, and the server's first pass afterwards writes no file: without a
    precise job of its own the workspace would keep unchecked calls until each file changed (beta run)."""
    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    services = Services(workers=2, precise=True)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(root, ws.store)  # what `codeithax index` does
        assert ws.store.newest_job("precise") is None
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        assert ws.precise_job is not None  # the pass wrote nothing, yet the upgrade runs
        services.jobs.wait(ws.precise_job, timeout=60)
        assert (GO, ENGINE_START, "high") in _calls(ws.store)
        ws.precise_job = None  # once one has run, a pass that writes nothing queues nothing
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        assert ws.precise_job is None
    finally:
        services.close()


class _Unchecked:
    """A Jedi worker stand-in that checks nothing: every file skipped, or the workspace refused."""

    refuse = False

    def __init__(self, root: Path, trusted: bool = False) -> None:
        self.refused = False
        self.asked = 0

    def resolve(self, path: str, data: bytes, sites: object, roots: object = ()) -> None:
        self.asked += 1
        self.refused = self.refuse
        return None

    def close(self) -> None:
        pass


def test_a_refusal_fails_the_precise_job_and_skipped_files_are_not_counted_as_checked(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codeithax.index import upgrade

    root = _write(tmp_path / "p", {"a.py": ENGINE, "b.py": USER})
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    ws = services.workspaces.get(wid)
    if ws.precise_job is not None:  # the automatic upgrade after indexing, when the services run it
        services.jobs.wait(ws.precise_job, timeout=60)
    before = _calls(ws.store)
    monkeypatch.setattr(upgrade, "JediProcess", _Unchecked)
    rep = upgrade_calls(root, ws.store, ws.index_lock)
    assert rep.skipped == 2 and rep.files == 0 and not rep.refused  # both files have calls
    assert _calls(ws.store) == before  # a skipped file's edges keep their state

    done = services.start_precise(wid)["job_id"]  # the job's result carries the skipped count too
    services.jobs.wait(done, timeout=60)
    ran = services.job_status(wid, done)
    assert ran["state"] == "done", ran
    assert ran["result"]["skipped"] == 2 and ran["result"]["files"] == 0
    assert _calls(ws.store) == before

    monkeypatch.setattr(_Unchecked, "refuse", True)
    job = services.start_precise(wid)["job_id"]
    services.jobs.wait(job, timeout=60)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and failed["result"]["cause"] == "untrusted"
    assert "trust" in failed["result"]["error"]
    assert ws.precise_job is None and _calls(ws.store) == before
