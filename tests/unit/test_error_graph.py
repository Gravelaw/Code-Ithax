"""The path of a traced error on the graph (TRACE-04, ADR-53)."""

from __future__ import annotations

import threading
import traceback
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.index.indexer import index_workspace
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


def report(items):
    return checkout(items)


def audit(items):
    return checkout(items)
"""

TESTS = """\
from app.calc import price, total


def test_total():
    assert total([1]) == 1


def test_price():
    assert price(2) == 2
"""

P = "py:app/calc.py:"
PRICE, TOTAL, CHECKOUT, RATE = P + "price", P + "total", P + "checkout", P + "RATE"
REPORT, AUDIT = P + "report", P + "audit"
T_TOTAL, T_PRICE = "py:tests/test_calc.py:test_total", "py:tests/test_calc.py:test_price"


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
        Row(f"pytest:tests/test_calc.py::{n}", f"py:tests/test_calc.py:{n}", f"tests/test_calc.py::{n}",
            "tests/test_calc.py", 4, {}, "runnable")
        for n in ("test_total", "test_price")
    ]  # fmt: skip
    ws.store.replace_tests("pytest", "", rows)
    ws.store.relink_tests()
    yield services, wid, root / "app" / "calc.py"
    services.close()


def test_the_path_runs_from_the_entry_to_the_raise_with_callers_data_and_tests(
    proj: tuple[Services, str, Path],
) -> None:
    services, wid, calc = proj
    err = services.trace_error(wid, _trace(calc))
    g = services.error_graph(wid, err["id"])
    # checkout -> total (and its generator expression, same symbol) -> price, which raised the error
    assert g["path"] == [CHECKOUT, TOTAL, PRICE]
    nodes = {n["id"]: n for n in g["nodes"]}
    assert [(nodes[s]["role"], nodes[s]["step"]) for s in g["path"]] == [("path", 0), ("path", 1), ("path", 2)]
    assert nodes[PRICE]["line"] == 10  # the raising line
    assert nodes[CHECKOUT]["line"] == 18  # the call it made
    steps = [(e["src"], e["dst"], e["indexed"], e["kind"]) for e in g["edges"] if e["on_path"]]
    assert steps == [(CHECKOUT, TOTAL, True, "calls"), (TOTAL, PRICE, True, "calls")]
    # the trace proved both static calls: they are high now (TRACE-08)
    assert [e["confidence"] for e in g["edges"] if e["on_path"]] == ["high", "high"]
    # around the path: the callers of checkout, RATE that price reads, the tests linked to total and price
    assert {s for s, n in nodes.items() if n["role"] == "caller"} == {REPORT, AUDIT}
    assert {s for s, n in nodes.items() if n["role"] == "data"} == {RATE}
    assert {s for s, n in nodes.items() if n["role"] == "test"} == {T_TOTAL, T_PRICE}
    assert all(n["step"] is None and n["line"] is None for n in nodes.values() if n["role"] != "path")
    off = {(e["src"], e["dst"], e["kind"]) for e in g["edges"] if not e["on_path"]}
    assert {(REPORT, CHECKOUT, "calls"), (AUDIT, CHECKOUT, "calls"), (PRICE, RATE, "reads")} <= off
    # a test that also calls a path symbol is drawn as a test, and no edge between path symbols is off the path
    assert not any(e["src"] in g["path"] and e["dst"] in g["path"] for e in g["edges"] if not e["on_path"])
    assert not g["truncated"]


def _frames(calc: Path, *frames: tuple[str, int, str], error: str = "ZeroDivisionError") -> str:
    """A Python traceback through ``frames`` (file, line, function), ending in ``error`` (a different type
    is a different error, not a repeat)."""
    body = "".join(f'  File "{f}", line {n}, in {name}\n    pass\n' for f, n, name in frames)
    return f"Traceback (most recent call last):\n{body}{error}: division by zero\n"


def _step(services: Services, wid: str, eid: str) -> tuple[object, ...]:
    [step] = [e for e in services.error_graph(wid, eid)["edges"] if e["on_path"]]
    return step["src"], step["dst"], step["indexed"], step["resolver"], step["confidence"]


def test_a_call_the_trace_shows_becomes_runtime_evidence_that_outlives_the_error(
    proj: tuple[Services, str, Path],
) -> None:
    services, wid, calc = proj
    here = str(calc)
    # A trace of another version of the file proves nothing: line 99 is past the file (price is found by
    # name only), and a frame naming a function that is gone lies in another function's lines now.
    stale = services.trace_error(wid, _frames(calc, (here, 18, "checkout"), (here, 99, "price"), error="E1"))["id"]
    assert _step(services, wid, stale) == (CHECKOUT, PRICE, False, "trace", None)
    moved = services.trace_error(wid, _frames(calc, (here, 18, "gone"), (here, 10, "price"), error="E2"))["id"]
    assert _step(services, wid, moved) == (CHECKOUT, PRICE, False, "trace", None)
    assert services.get_error(wid, moved)["frames"][1]["edge_from_caller"] is False
    # checkout never calls price in the source: only this trace shows the call (TRACE-08)
    eid = services.trace_error(wid, _frames(calc, (here, 18, "checkout"), (here, 10, "price")))["id"]
    assert _step(services, wid, eid) == (CHECKOUT, PRICE, True, "runtime", "high")
    assert services.get_error(wid, eid)["frames"][1]["edge_from_caller"] is True
    # Deleting the error keeps the evidence: the call happened, and a test run or another error may
    # hold the same row.
    services.delete_error(wid, eid)
    assert _step(services, wid, stale) == (CHECKOUT, PRICE, True, "runtime", "high")


def test_a_lambda_called_back_is_no_call_to_the_function_around_it(tmp_path: Path) -> None:
    root = tmp_path / "cb"
    root.mkdir()
    src = (
        "def boom():\n    return 1 / 0\n\n\n"
        "def apply(fn):\n    return fn()\n\n\n"
        "def g():\n    return apply(lambda: boom())\n"
    )
    (root / "cb.py").write_text(src)
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        scope: dict[str, object] = {}
        exec(compile(src, str(root / "cb.py"), "exec"), scope)
        try:
            scope["g"]()  # type: ignore[operator]
        except ZeroDivisionError as e:
            trace = "".join(traceback.format_exception(e))
        services.trace_error(wid, trace)
        g, apply, boom = "py:cb.py:g", "py:cb.py:apply", "py:cb.py:boom"
        runtime = {
            (sid, e.other_id)
            for sid, e in ws.store.edges_of([g, apply], "out", [EdgeKind.CALLS], Confidence.LOW)
            if e.resolver == "runtime"
        }
        # g -> apply is proved; apply -> <lambda> is not a call to g, and <lambda> (in g) -> boom is g's
        assert runtime == {(g, apply), (g, boom)}
    finally:
        services.close()


def test_traced_calls_wait_for_an_index_pass_and_module_frames_count_only_in_module_code(
    proj: tuple[Services, str, Path],
) -> None:
    services, wid, calc = proj
    here = str(calc)
    ws = services.workspaces.get(wid)
    # a "<module>" frame whose line now lies in a function is a trace of another version: no call
    stale = services.trace_error(wid, _frames(calc, (here, 18, "<module>"), (here, 10, "price"), error="E3"))
    assert _step(services, wid, stale["id"]) == (CHECKOUT, PRICE, False, "trace", None)
    # the calls are checked and the edges synced under the index lock, never beside an index pass
    done: list[str] = []
    with ws.index_lock:
        t = threading.Thread(
            target=lambda: done.append(
                services.trace_error(wid, _frames(calc, (here, 18, "checkout"), (here, 10, "price")))["id"]
            )
        )
        t.start()
        t.join(0.5)
        assert t.is_alive() and not done
    t.join(10)
    assert _step(services, wid, done[0]) == (CHECKOUT, PRICE, True, "runtime", "high")


def test_left_out_frames_break_the_path_instead_of_joining_it(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    lib = "/usr/lib/python3.12/functools.py"
    trace = _frames(calc, (str(calc), 18, "checkout"), (lib, 5, "wrapper"), (str(calc), 10, "price"))
    eid = services.trace_error(wid, trace)["id"]
    g = services.error_graph(wid, eid)
    assert g["path"] == [CHECKOUT, PRICE] and g["gaps"] == [1]
    assert not any(e["on_path"] for e in g["edges"])  # the trace shows checkout calling into a library
    # nor is the library call stored as runtime evidence
    ws = services.workspaces.get(wid)
    out = ws.store.edges_of([CHECKOUT], "out", [EdgeKind.CALLS], Confidence.LOW, True)
    assert not [e for _, e in out if e.other_id == PRICE]
    # one symbol on both sides of a library frame is two steps, not one
    twice = _frames(calc, (str(calc), 14, "total"), (lib, 5, "wrapper"), (str(calc), 14, "<genexpr>"))
    g2 = services.error_graph(wid, services.trace_error(wid, twice)["id"])
    assert g2["path"] == [TOTAL, TOTAL] and g2["gaps"] == [1]
    # a path symbol that has left the index since the trace leaves a gap where it was
    whole = services.trace_error(wid, _trace(calc))["id"]
    calc.write_text(CALC.replace("def total(items):\n    return sum(price(i) for i in items)\n", "pass\n"))
    index_workspace(ws.root, ws.store)
    g3 = services.error_graph(wid, whole)
    assert g3["path"] == [CHECKOUT, PRICE] and g3["gaps"] == [1]
    assert not any(e["on_path"] for e in g3["edges"])


def test_around_limits_the_neighbours_and_sets_truncated(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    eid = services.trace_error(wid, _trace(calc))["id"]
    bare = services.error_graph(wid, eid, around=0)
    assert {n["role"] for n in bare["nodes"]} == {"path"} and not bare["truncated"]
    assert all(e["on_path"] for e in bare["edges"])
    one = services.error_graph(wid, eid, around=1)
    assert one["truncated"]  # checkout has two callers, report and audit
    assert {n["id"] for n in one["nodes"] if n["role"] == "caller"} == {AUDIT}  # by confidence, then ID
    assert services.error_graph(wid, eid, min_confidence="high")["path"] == [CHECKOUT, TOTAL, PRICE]


def test_unknown_errors_and_bad_arguments_are_refused(proj: tuple[Services, str, Path]) -> None:
    services, wid, calc = proj
    eid = services.trace_error(wid, _trace(calc))["id"]
    with pytest.raises(CodeIthaxError) as e:
        services.error_graph(wid, "nope")
    assert e.value.code == "not_found"
    for kw in ({"around": -1}, {"around": 21}, {"min_confidence": "sure"}):
        with pytest.raises(CodeIthaxError) as e:
            services.error_graph(wid, eid, **kw)  # type: ignore[arg-type]
        assert e.value.code == "bad_request"


def test_module_level_calls_count_and_a_call_kept_already_syncs_no_edges(
    proj: tuple[Services, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, calc = proj
    here = str(calc)
    ws = services.workspaces.get(wid)
    [mod] = [s for s in ws.store.symbols_around("app/calc.py", 1) if s.kind == "module"]
    # a "<module>" frame at a module-level assignment (RATE = 1, a variable's line) is module code
    services.trace_error(wid, _frames(calc, (here, 1, "<module>"), (here, 10, "price"), error="E4"))
    out = ws.store.edges_of([mod.id], "out", [EdgeKind.CALLS], Confidence.LOW, True)
    assert [(e.other_id, e.resolver, e.confidence) for _, e in out if e.other_id == PRICE] == [
        (PRICE, "runtime", "high")
    ]
    # the same calls again, against the same content: nothing new, so no edge sync
    synced: list[int] = []
    monkeypatch.setattr(ws.store, "relink_tests", lambda: synced.append(1))
    again = services.trace_error(wid, _frames(calc, (here, 1, "<module>"), (here, 10, "price"), error="E4"))
    assert again["repeated"] and again["count"] == 2 and synced == []
    services.trace_error(wid, _frames(calc, (here, 18, "checkout"), (here, 14, "total"), error="E5"))
    assert synced == [1]  # a call not kept before syncs the edges once
