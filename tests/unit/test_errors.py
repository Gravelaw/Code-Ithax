"""Traced errors: Python traceback and pytest report parsing, frames mapped to symbols, library and
unmapped frames, repeats grouped, secrets redacted (TRACE-02, -03, -10, -11; ADR-50)."""

from __future__ import annotations

import re
import traceback
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.ids import make_id
from codeithax.core.logging import redact
from codeithax.errors import python
from codeithax.services.core import Services

PLAIN = """\
Traceback (most recent call last):
  File "/srv/app/pkg/a.py", line 4, in load
    data = json.loads(text)
KeyError: 'name'

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "/srv/app/main.py", line 10, in <module>
    main()
  File "/srv/app/pkg/a.py", line 7, in main
    load()
  File "/usr/lib/python3.12/json/__init__.py", line 346, in loads
    return _default_decoder.decode(s)
ValueError: bad value
  on two lines
"""

PYTEST_LONG = """\
__________________________________ test_total __________________________________

    def test_total():
>       assert weigh([1, 2], 3) == 10
               ^^^^^^^^^^^^^^^^

tests/test_calc.py:5:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

items = [1, 2], weight = 3

    def weigh(items, weight):
        def inner():
            pass
>       return helper(weight)
               ^^^^^^^^^^^^^^

pkg/calc.py:2:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

w = 3

    def helper(w):
>       raise ZeroDivisionError("weight")
E       ZeroDivisionError: weight

pkg/calc.py:6: ZeroDivisionError
=========================== short test summary info ============================
"""
PYTEST_LONG = re.sub(r"(\.py:\d+:)$", r"\1 ", PYTEST_LONG, flags=re.M)  # pytest ends these lines with a space

PYTEST_SHORT = """\
__________________________________ test_total __________________________________
tests/test_calc.py:5: in test_total
    assert weigh([1, 2], 3) == 10
           ^^^^^^^^^^^^^^^^
pkg/calc.py:2: in weigh
    return helper(weight)
           ^^^^^^^^^^^^^^
pkg/calc.py:6: in helper
    raise ZeroDivisionError("weight")
E   ZeroDivisionError: weight
=========================== short test summary info ============================
"""


def test_plain_traceback_keeps_the_last_of_a_chain_and_its_causes() -> None:
    got = python.parse(PLAIN)
    assert got is not None
    assert (got.type, got.message) == ("ValueError", "bad value\n  on two lines")
    assert [(f.file, f.line, f.name) for f in got.frames] == [
        ("/srv/app/main.py", 10, "<module>"),
        ("/srv/app/pkg/a.py", 7, "main"),
        ("/usr/lib/python3.12/json/__init__.py", 346, "loads"),
    ]
    assert got.causes == ["KeyError: 'name'"]


@pytest.mark.parametrize("report", [PYTEST_LONG, PYTEST_SHORT])
def test_pytest_reports_give_frames_type_and_message(report: str) -> None:
    """Both as pytest 8 prints them: --tb=long (the default) and --tb=short."""
    got = python.parse(report)
    assert got is not None
    assert (got.type, got.message) == ("ZeroDivisionError", "weight")
    assert [(f.file, f.line, f.name) for f in got.frames] == [
        ("tests/test_calc.py", 5, "test_total"),
        ("pkg/calc.py", 2, "weigh"),
        ("pkg/calc.py", 6, "helper"),
    ]


def test_pytest_assertion_without_a_type_is_an_assertion_error() -> None:
    got = python.parse("tests/t.py:3: in test_x\n    assert f() == 2\nE   assert 1 == 2\nE    +  where 1 = f()\n")
    assert got is not None
    assert (got.type, got.message) == ("AssertionError", "assert 1 == 2\n+  where 1 = f()")


def test_text_without_a_traceback_is_none() -> None:
    assert python.parse("all good\nnothing failed\n") is None
    assert python.parse("Traceback (most recent call last):\n") is None


def test_redact_covers_the_secrets_error_text_carries() -> None:
    text = (
        "Authorization: Bearer abcdefgh1234\npassword='hunter22'\nhttps://bob:s3cret@db.example/x\n"
        "ghs_" + "a" * 24 + "\n-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\n"
        "xoxb-1234567890-abc\neyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2Q\n"
    )
    out = redact(text)
    for secret in ("abcdefgh1234", "hunter22", "s3cret", "a" * 24, "MIIabc", "xoxb-", "SflKxwRJSMeKKF2Q"):
        assert secret not in out
    assert "https://[redacted]@db.example/x" in out


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


CALC = """\
def weigh(items, weight):
    def scale(x):
        return x / weight
    return sum(scale(i) for i in items)


def run(name):
    return globals()[name]([1], 0)


def main():
    return weigh([1], 0)
"""


def _project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text(CALC)
    return root, root / "pkg" / "calc.py"


def _index(services: Services, wid: str) -> None:
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    assert services.job_status(wid, job)["state"] == "done"


def _real_trace(path: Path, call: str) -> str:
    """A traceback as Python prints it, from running the file's code under its real path."""
    scope: dict[str, object] = {}
    exec(compile(path.read_text(), str(path), "exec"), scope)
    try:
        exec(compile(call, "<string>", "exec"), scope)
    except ZeroDivisionError as e:
        return "".join(traceback.format_exception(e))
    raise AssertionError("no error")


def test_frames_map_to_innermost_symbols_with_call_steps(tmp_path: Path, services: Services) -> None:
    root, calc = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    err = services.trace_error(wid, _real_trace(calc, "main()"))
    assert (err["error_type"], err["message"], err["count"], err["repeated"]) == (
        "ZeroDivisionError", "division by zero", 1, False,
    )  # fmt: skip
    frames = [(f["state"], f["path"], f["symbol_id"], f["edge_from_caller"]) for f in err["frames"]]
    weigh = make_id("py", "pkg/calc.py", "weigh")
    # This test file ran the code (unmapped: not in the project), through exec's "<string>" (library).
    assert [f[0] for f in frames[:2]] == ["unmapped", "library"]
    assert frames[2:] == [
        ("mapped", "pkg/calc.py", make_id("py", "pkg/calc.py", "main"), None),
        ("mapped", "pkg/calc.py", weigh, True),
        ("mapped", "pkg/calc.py", weigh, True),  # the generator expression is not a symbol of its own
        ("mapped", "pkg/calc.py", make_id("py", "pkg/calc.py", "weigh.scale"), True),
    ]

    # A call the index cannot see (by name, through globals()) is a step with no edge.
    dyn = services.trace_error(wid, _real_trace(calc, "run('weigh')"))
    steps = [(f["symbol_id"], f["edge_from_caller"]) for f in dyn["frames"] if f["state"] == "mapped"]
    assert steps[:2] == [(make_id("py", "pkg/calc.py", "run"), None), (weigh, False)]


def test_frames_from_another_checkout_map_by_path_tail_and_unknown_files_stay_unmapped(
    tmp_path: Path, services: Services
) -> None:
    root, _ = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = (
        "Traceback (most recent call last):\n"
        '  File "/home/ci/build/proj/pkg/calc.py", line 13, in main\n'
        '  File "C:\\\\work\\\\proj\\\\pkg\\\\calc.py", line 4, in weigh\n'
        '  File "/home/ci/build/proj/pkg/gone.py", line 1, in lost\n'
        '  File "/venv/lib/python3.12/site-packages/lib/x.py", line 1, in f\n'
        "ZeroDivisionError: division by zero\n"
    )
    err = services.trace_error(wid, text)
    # Line 13 is past the end of main here (an older copy of the file): the function name finds it.
    assert err["frames"][0]["symbol_id"] == make_id("py", "pkg/calc.py", "main")
    assert [(f["state"], f["path"]) for f in err["frames"]] == [
        ("mapped", "pkg/calc.py"),
        ("mapped", "pkg/calc.py"),
        ("unmapped", None),
        ("library", None),
    ]


def test_repeats_group_by_path_and_secrets_never_stored(tmp_path: Path, services: Services) -> None:
    root, calc = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    start = services.bus.seq
    first = services.trace_error(wid, _real_trace(calc, "main()") + "token=abcdef123456\n")
    # The same path with another message and other line numbers is a repeat.
    text = _real_trace(calc, "main()").replace("division by zero", "api_key=sk-" + "x" * 20)
    second = services.trace_error(wid, text.replace(", line 12,", ", line 11,"), "test")
    assert (second["id"], second["repeated"], second["count"], second["source"]) == (first["id"], True, 2, "test")
    assert second["first_seen"] == first["first_seen"]
    assert "sk-" + "x" * 20 not in second["message"] and "sk-" + "x" * 20 not in second["raw_trace"]
    assert services.get_error(wid, first["id"])["frames"][2]["line"] == 11

    other = services.trace_error(wid, _real_trace(calc, "run('weigh')"))
    since = services.bus.since(start) or []
    events = [(e.data["error"], e.data["repeated"]) for e in since if e.type == "error.traced"]
    assert events == [(first["id"], False), (first["id"], True), (other["id"], False)]
    assert other["id"] != first["id"]
    listed = services.list_errors(wid)
    assert listed["total"] == 2 and [e["id"] for e in listed["items"]] == [other["id"], first["id"]]
    assert "frames" not in listed["items"][0] and "raw_trace" not in listed["items"][0]

    services.delete_error(wid, first["id"])
    assert services.list_errors(wid)["total"] == 1
    for call in (
        lambda: services.get_error(wid, first["id"]),
        lambda: services.delete_error(wid, first["id"]),
        lambda: services.trace_error(wid, "no trace here"),
        lambda: services.trace_error(wid, _real_trace(calc, "main()"), "web"),
        lambda: services.trace_error(wid, "x" * 1_000_001),
        lambda: services.list_errors(wid, limit=0),
    ):
        with pytest.raises(CodeIthaxError) as e:
            call()
        assert e.value.code in ("not_found", "bad_request")
