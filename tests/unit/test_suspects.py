"""Suspects of a traced error (TRACE-05, ADR-52)."""

from __future__ import annotations

import math
import threading
import traceback
from collections.abc import Iterator
from pathlib import Path

import pygit2
import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.services import history
from codeithax.services.core import Services
from codeithax.store.repo import TestRow as Row

CALC = """\
RATE = 1


def set_rate(r):
    global RATE
    RATE = r


def price(n):
    return n / RATE


def total(items):
    return sum(price(i) for i in items)


def checkout(items):
    return total(items)
"""

TESTS = """\
from app.calc import price, set_rate, total


def test_total():
    set_rate(0)
    assert total([1]) == 1


def test_price():
    assert price(2) == 2


def test_other():
    assert True
"""

T_TOTAL = "pytest:tests/test_calc.py::test_total"
T_PRICE = "pytest:tests/test_calc.py::test_price"
T_OTHER = "pytest:tests/test_calc.py::test_other"
PRICE, TOTAL, SET_RATE = "py:app/calc.py:price", "py:app/calc.py:total", "py:app/calc.py:set_rate"
CHECKOUT = "py:app/calc.py:checkout"


def _trace(calc: Path) -> str:
    """The ZeroDivisionError Python prints for checkout([1]) once RATE is 0, from the file's real path."""
    scope: dict[str, object] = {}
    exec(compile(calc.read_text(), str(calc), "exec"), scope)
    scope["set_rate"](0)  # type: ignore[operator]
    try:
        scope["checkout"]([1])  # type: ignore[operator]
    except ZeroDivisionError as e:
        return "".join(traceback.format_exception(e))
    raise AssertionError("no error")


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[tuple[Services, str, Path]]:
    root = tmp_path / "p"
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "calc.py").write_text(CALC)
    (root / "tests" / "test_calc.py").write_text(TESTS)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    rows = [
        Row(
            t,
            f"py:tests/test_calc.py:{t.rsplit('::', 1)[1]}",
            t.split(":", 1)[1],
            "tests/test_calc.py",
            4,
            {},
            "runnable",
        )
        for t in (T_TOTAL, T_PRICE, T_OTHER)
    ]
    ws.store.replace_tests("pytest", "", rows)
    ws.store.replace_coverage(T_TOTAL, "r1", [(TOTAL, [14], 1.0), (PRICE, [10], 1.0), (SET_RATE, [6], 1.0)])
    ws.store.replace_coverage(T_PRICE, "r1", [(PRICE, [10], 1.0)])
    ws.store.replace_coverage(T_OTHER, "r1", [(SET_RATE, [6], 1.0)])
    ws.store.record_test_result("r1", T_TOTAL, "failed", 1, "ZeroDivisionError", None, "2026-12-11T10:00:00+00:00")
    ws.store.record_test_result("r1", T_PRICE, "passed", 1, None, None, "2026-12-11T10:00:00+00:00")
    ws.store.record_test_result("r1", T_OTHER, "passed", 1, None, None, "2026-12-11T10:00:00+00:00")
    ws.store.relink_tests()
    yield services, wid, root / "app" / "calc.py"
    services.close()


def _reasons(item: dict) -> dict[str, float]:
    return {r["signal"]: r["value"] for r in item["reasons"]}


def test_suspects_rank_path_symbols_and_writers_with_their_reasons(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    err = services.trace_error(wid, _trace(calc))
    by_id = {s["symbol_id"]: s for s in err["suspects"]}
    assert set(by_id) == {PRICE, TOTAL, SET_RATE, CHECKOUT}
    # price raised the error and one failing (test_total) and one passing test (test_price) ran it.
    assert _reasons(by_id[PRICE]) == {"coverage": round(1 / math.sqrt(2), 4), "distance": 1.0}
    # total called price: one call away, run only by the failing test.
    assert _reasons(by_id[TOTAL]) == {"coverage": 1.0, "distance": 0.5}
    # set_rate is not on the path, but it writes RATE, which price reads at the raising line.
    assert _reasons(by_id[SET_RATE])["writes"] == 1.0
    assert not by_id[SET_RATE]["on_path"]
    assert "RATE, read at app/calc.py:10" in next(
        r["detail"] for r in by_id[SET_RATE]["reasons"] if r["signal"] == "writes"
    )
    assert [r["tests"] for r in by_id[TOTAL]["reasons"] if r["signal"] == "coverage"] == [[T_TOTAL]]
    # checkout is two calls from the raise, and no test is linked to it or ran it.
    assert _reasons(by_id[CHECKOUT]) == {"distance": round(1 / 3, 4), "untested": 1.0}
    assert [s["symbol_id"] for s in err["suspects"]] == [PRICE, TOTAL, SET_RATE, CHECKOUT]
    for s in err["suspects"]:
        assert s["score"] == round(sum(r["weight"] * r["value"] for r in s["reasons"]), 4)
    again = services.error_suspects(wid, err["id"])
    assert again["items"] == err["suspects"] and again["failing_tests"] == 1


def test_changed_signals_and_no_failing_tests(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    ws = services.workspaces.get(wid)
    text = _trace(calc)
    # A commit changed price after its passing test last ran: price counts as changed, total does not.
    rev = "a" * 40
    ws.store.record_history(
        [(rev, None, 1, "2026-12-11T11:00:00+00:00", "dev", "rate")],
        [(PRICE, rev, "modified", None, None, 1, 1)],
        "2026-12-11T11:05:00+00:00",
    )
    err = services.trace_error(wid, text)
    by_id = {s["symbol_id"]: s for s in err["suspects"]}
    assert [r["detail"] for r in by_id[PRICE]["reasons"] if r["signal"] == "changed"] == [
        f"changed in {rev[:12]} after its tests last passed"
    ]
    assert "changed" not in _reasons(by_id[TOTAL])  # test_total never passed: no pass to be newer than
    # An edit to the file since the coverage was measured makes every covered symbol in it changed.
    calc.write_text(CALC + "\n# edited\n")
    index_workspace(ws.root, ws.store)
    edited = services.error_suspects(wid, err["id"])
    assert all("changed" in _reasons(s) for s in edited["items"] if s["symbol_id"] in (PRICE, TOTAL, SET_RATE))
    assert "changed" not in _reasons(next(s for s in edited["items"] if s["symbol_id"] == CHECKOUT))
    # When no test's last result failed, coverage gives no signal.
    ws.store.record_test_result("r2", T_TOTAL, "passed", 1, None, None, "2026-12-11T12:00:00+00:00")
    calm = services.error_suspects(wid, err["id"])
    assert calm["failing_tests"] == 0
    assert all("coverage" not in _reasons(s) for s in calm["items"])


def test_other_reads_go_on_while_git_is_read(proj: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    services, wid, calc = proj
    lock = services.workspaces.get(wid).store._rlock
    free: list[bool] = []

    def other_thread() -> None:
        if got := lock.acquire(blocking=False):
            lock.release()
        free.append(got)

    def uncommitted(*_a: object, **_k: object) -> dict[str, object]:
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
        return {"head": None, "items": []}

    monkeypatch.setattr(history, "uncommitted", uncommitted)
    err = services.trace_error(wid, _trace(calc))
    services.error_suspects(wid, err["id"])
    assert free == [True, True]


def test_an_edit_that_is_not_committed_makes_a_suspect_changed(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    err = services.trace_error(wid, _trace(calc))

    def changed() -> dict[str, str]:
        items = services.error_suspects(wid, err["id"])["items"]
        return {i["symbol_id"]: r["detail"] for i in items for r in i["reasons"] if r["signal"] == "changed"}

    repo = pygit2.init_repository(str(calc.parents[1]))
    assert changed() == {}  # no commit yet: nothing is newer than another
    # Committed with another price and without checkout; the files are as before.
    calc.write_text(CALC.replace("n / RATE", "n").partition("def checkout")[0])
    repo.index.add_all()
    who = pygit2.Signature("Dev", "dev@example.invalid", 1_700_000_000, 0)
    repo.create_commit("HEAD", who, who, "first", repo.index.write_tree(), [])
    calc.write_text(CALC)
    (calc.parent / "other.py").write_text("def price(n): ...\n")
    assert changed() == {PRICE: "changed since the last commit", CHECKOUT: "not in this file at the last commit"}
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    assert {i["path"] for i in history.uncommitted(ws)["items"]} == {"app/calc.py", "app/other.py"}
    assert {i["path"] for i in history.uncommitted(ws, only={"app/other.py"})["items"]} == {"app/other.py"}
    # Module code is no function's: the module is the suspect that changed.
    script = calc.parent / "script.py"
    script.write_text("X = 1\nprint(X)\n")
    repo.index.add_all()
    repo.create_commit("HEAD", who, who, "second", repo.index.write_tree(), [repo.head.target])
    script.write_text("X = 0\nprint(1 / X)\n")
    index_workspace(ws.root, ws.store)
    trace = f'Traceback (most recent call last):\n  File "{script}", line 2, in <module>\n    print(1 / X)\n'
    err = services.trace_error(wid, trace + "ZeroDivisionError: division by zero\n")
    differs = {"py:app/script.py:<module>": "code outside its functions and classes differs from the last commit"}
    assert changed() == differs
    # The words hold for a script the last commit does not have, too.
    repo.index.remove("app/script.py")
    repo.create_commit("HEAD", who, who, "third", repo.index.write_tree(), [repo.head.target])
    assert changed() == differs


def test_suspects_of_an_unknown_error_and_bad_limits(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    with pytest.raises(CodeIthaxError, match="no error"):
        services.error_suspects(wid, "nope")
    err = services.trace_error(wid, _trace(calc))
    with pytest.raises(CodeIthaxError, match="limit"):
        services.error_suspects(wid, err["id"], limit=0)
    assert len(services.error_suspects(wid, err["id"], limit=1)["items"]) == 1


def test_a_test_on_the_path_is_never_untested(proj: tuple[Services, str, Path]) -> None:
    """A failing test's own frame is a suspect, but "no test is linked to it" does not apply to a test."""
    services, wid, calc = proj
    test_file = calc.parent.parent / "tests" / "test_calc.py"
    text = (
        "Traceback (most recent call last):\n"
        f'  File "{test_file}", line 6, in test_total\n    assert total([1]) == 1\n'
        f'  File "{calc}", line 14, in total\n    return sum(price(i) for i in items)\n'
        f'  File "{calc}", line 10, in price\n    return n / RATE\n'
        "ZeroDivisionError: division by zero\n"
    )
    err = services.trace_error(wid, text)
    by_id = {s["symbol_id"]: s for s in err["suspects"]}
    test_total = "py:tests/test_calc.py:test_total"
    assert by_id[test_total]["on_path"]
    assert _reasons(by_id[test_total]) == {"distance": round(1 / 3, 4)}
