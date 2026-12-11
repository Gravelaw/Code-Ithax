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
from codeithax.core.models import Confidence, EdgeKind
from codeithax.errors import node, python
from codeithax.services.core import Services
from codeithax.services.errors import _failure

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


CHAIN_LONG = """\
__________________________________ test_chain __________________________________

    def test_chain():
        try:
>           load()

tests/test_more.py:7:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

    def load():
>       raise KeyError("name")
E       KeyError: 'name'

tests/test_more.py:2: KeyError

The above exception was the direct cause of the following exception:

    def test_chain():
        try:
            load()
        except KeyError as e:
>           raise ValueError("bad") from e
E           ValueError: bad

tests/test_more.py:9: ValueError
_________________________________ test_second __________________________________

    def test_second():
>       assert 1 == 2
E       assert 1 == 2

tests/test_more.py:13: AssertionError
"""
CHAIN_LONG = re.sub(r"(\.py:\d+:)$", r"\1 ", CHAIN_LONG, flags=re.M)

CHAIN_SHORT = """\
__________________________________ test_chain __________________________________
tests/test_more.py:7: in test_chain
    load()
tests/test_more.py:2: in load
    raise KeyError("name")
E   KeyError: 'name'

The above exception was the direct cause of the following exception:
tests/test_more.py:9: in test_chain
    raise ValueError("bad") from e
E   ValueError: bad
_________________________________ test_second __________________________________
tests/test_more.py:13: in test_second
    assert 1 == 2
E   assert 1 == 2
"""


@pytest.mark.parametrize("report", [CHAIN_LONG, CHAIN_SHORT])
def test_pytest_report_gives_its_first_failure_as_the_last_exception_of_its_chain(report: str) -> None:
    """Several failures are never joined into one path, and a chain ends in the exception raised last
    (as pytest 8 prints them, --tb=long and --tb=short)."""
    got = python.parse(report)
    assert got is not None
    assert (got.type, got.message, got.causes) == ("ValueError", "bad", ["KeyError: 'name'"])
    assert [(f.file, f.line, f.name) for f in got.frames] == [("tests/test_more.py", 9, "test_chain")]


def test_long_whitespace_runs_parse_in_linear_time() -> None:
    import time

    started = time.perf_counter()
    text = 'Traceback (most recent call last):\n  File "a.py", line 1, in f' + " " * 200_000 + "x\nE: m\n"
    python.parse(text)
    python.parse("a.py:1: in f" + " " * 200_000 + "x\nE   E: m\n")
    many = python.parse(
        'Traceback (most recent call last):\n  File "a.py", line 1, in f\nValueError: x\n' + "a\n" * 400_000
    )
    assert many is not None and many.message.count("\n") == 400_000
    assert time.perf_counter() - started < 2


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

    # A call the index cannot see (by name, through globals()) has no edge until a trace shows it: then it
    # is a runtime edge (TRACE-08).
    run = make_id("py", "pkg/calc.py", "run")
    calls = services.workspaces.get(wid).store.edges_of
    assert not [e for _, e in calls([run], "out", [EdgeKind.CALLS], Confidence.LOW) if e.other_id == weigh]
    dyn = services.trace_error(wid, _real_trace(calc, "run('weigh')"))
    steps = [(f["symbol_id"], f["edge_from_caller"]) for f in dyn["frames"] if f["state"] == "mapped"]
    assert steps[:2] == [(run, None), (weigh, True)]
    [edge] = [e for _, e in calls([run], "out", [EdgeKind.CALLS], Confidence.LOW) if e.other_id == weigh]
    assert (edge.resolver, edge.confidence) == ("runtime", "high")


def test_frames_from_another_checkout_map_by_path_tail_and_unknown_files_stay_unmapped(
    tmp_path: Path, services: Services
) -> None:
    root, _ = _project(tmp_path)
    (root / "manage.py").write_text("def g():\n    pass\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = (
        "Traceback (most recent call last):\n"
        '  File "/home/ci/build/proj/pkg/calc.py", line 13, in main\n'
        '  File "C:\\\\work\\\\proj\\\\pkg\\\\calc.py", line 4, in weigh\n'
        '  File "/home/ci/build/proj/pkg/gone.py", line 1, in lost\n'
        '  File "/venv/lib/python3.12/site-packages/lib/x.py", line 1, in f\n'
        '  File "/usr/local/bin/manage.py", line 1, in g\n'
        '  File "/usr/lib64/python3.12/json/decoder.py", line 1, in h\n'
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
        ("unmapped", None),  # never mapped to the root's manage.py by its file name alone
        ("library", None),  # lib64 standard library (Fedora, RHEL)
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


def test_library_check_reads_only_the_part_inside_the_root(tmp_path: Path, services: Services) -> None:
    """A project under a folder that looks like Python's own (python3_course/lib) is still mapped, a
    virtual environment inside the root is still a library."""
    root = tmp_path / "python3_course" / "lib" / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text(CALC)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = (
        "Traceback (most recent call last):\n"
        f'  File "{root}/pkg/calc.py", line 12, in main\n'
        f'  File "{root}/.venv/lib/python3.12/site-packages/x/y.py", line 1, in f\n'
        '  File "/srv/python3_course/lib/other.py", line 1, in g\n'
        "ZeroDivisionError: division by zero\n"
    )
    err = services.trace_error(wid, text)
    assert [f["state"] for f in err["frames"]] == ["mapped", "library", "unmapped"]


def test_a_very_deep_trace_keeps_both_ends_with_a_gap_between(tmp_path: Path, services: Services) -> None:
    root, _ = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    frames = '  File "pkg/calc.py", line 3, in scale\n' * 1_200
    text = 'Traceback (most recent call last):\n  File "pkg/calc.py", line 12, in main\n' + frames
    err = services.trace_error(wid, text + "RecursionError: maximum recursion depth exceeded\n")
    got = err["frames"]
    assert len(got) == 1_001 and got[0]["name"] == "main"
    gap = got[500]
    assert (gap["file"], gap["state"]) == ("<201 frames left out>", "library")
    assert got[501]["edge_from_caller"] is None  # no step is read across the cut
    assert got[499]["edge_from_caller"] is True and got[502]["edge_from_caller"] is True


NODE_APP = """\
class Widget {
  constructor(o) {
    this.v = load(o);
  }
}

function load(o) {
  return o.x.y;
}

async function run() {
  await null;
  return new Widget({});
}

run().catch((e) => console.log(e.stack));
"""

# As Node 22 prints an uncaught error, and as err.stack reads (with the async frame).
NODE_UNCAUGHT = """\
/tmp/nd/src/boom.js:1
function f() { throw new RangeError("too big"); }
               ^

RangeError: too big
    at f (/tmp/nd/src/boom.js:1:22)
    at Object.<anonymous> (/tmp/nd/src/boom.js:2:1)
    at Module._compile (node:internal/modules/cjs/loader:1781:14)
    at Function.executeUserEntryPoint [as runMain] (node:internal/modules/run_main:171:5)
    at node:internal/main/run_main_module:36:49

Node.js v22.23.5
"""
NODE_STACK = """\
TypeError: Cannot read properties of undefined (reading 'y')
    at load (/srv/build/proj/src/app.js:8:14)
    at new Widget (/srv/build/proj/src/app.js:3:14)
    at async run (file:///srv/build/proj/src/app.js:13:10)
"""


def test_node_stacks_parse_outermost_first() -> None:
    got = node.parse(NODE_UNCAUGHT)
    assert got is not None
    assert (got.type, got.message) == ("RangeError", "too big")
    assert [(f.file, f.line, f.name) for f in got.frames] == [
        ("node:internal/main/run_main_module", 36, ""),
        ("node:internal/modules/run_main", 171, "executeUserEntryPoint"),
        ("node:internal/modules/cjs/loader", 1781, "_compile"),
        ("/tmp/nd/src/boom.js", 2, "<anonymous>"),
        ("/tmp/nd/src/boom.js", 1, "f"),
    ]
    coded = node.parse("AssertionError [ERR_ASSERTION]: 1 == 2\n    at t (C:\\w\\x.test.js:3:9)\n")
    assert coded is not None and (coded.type, coded.message) == ("AssertionError", "1 == 2")
    assert coded.frames[0].file == "C:\\w\\x.test.js"
    assert node.parse("just words\n") is None


def test_node_frames_map_to_javascript_symbols(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.js").write_text(NODE_APP)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    calls = services.workspaces.get(wid).store.edges_of
    run, load = make_id("js", "src/app.js", "run"), make_id("js", "src/app.js", "load")

    # A frame at the constructor's lines that names something else is a trace of another version: no call.
    stale = services.trace_error(wid, NODE_STACK.replace("new Widget", "bar").replace("TypeError", "RangeError"))
    ctor = next(f["symbol_id"] for f in stale["frames"] if f["name"] == "bar")  # the innermost symbol there

    def runtime() -> set[tuple[str, str]]:
        out = calls([run, ctor], "out", [EdgeKind.CALLS], Confidence.LOW)
        return {(a, e.other_id) for a, e in out if e.resolver == "runtime"}

    assert runtime() == set()
    err = services.trace_error(wid, NODE_STACK)
    assert (err["lang"], err["error_type"]) == ("javascript", "TypeError")
    # `new Widget` names the class whose constructor ran: run -> constructor -> load are proved (TRACE-08).
    assert runtime() == {(run, ctor), (ctor, load)}
    got = [(f["path"], f["name"], f["symbol_id"]) for f in err["frames"]]
    assert [g[:2] for g in got] == [("src/app.js", "run"), ("src/app.js", "Widget"), ("src/app.js", "load")]
    # `new Widget` ran the constructor, the innermost symbol at line 3, not the class.
    symbols = {f["name"]: services.get_symbol(wid, f["symbol_id"])["name"] for f in err["frames"]}
    assert symbols == {"run": "run", "Widget": "constructor", "load": "load"}


def test_eval_frames_are_left_out_and_paths_may_hold_parentheses() -> None:
    got = node.parse(
        "Error: x\n"
        "    at eval (eval at g (/p/a.js:5:3), <anonymous>:1:1)\n"
        "    at g (/p/a.js:5:3)\n"
        "    at h (C:\\Program Files (x86)\\app\\b.js:2:1)\n"
    )
    assert got is not None
    assert [(f.file, f.line, f.name) for f in got.frames] == [
        ("C:\\Program Files (x86)\\app\\b.js", 2, "h"),
        ("/p/a.js", 5, "g"),
    ]


def test_a_python_frame_named_for_an_outer_function_moves_to_it(tmp_path: Path, services: Services) -> None:
    """The constructor rule is for `new Class` frames only: a Python frame `in outer` whose old line
    now falls in a nested function still lands on outer."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "m.py").write_text("def outer():\n    x = 1\n\n    def inner():\n        return 2\n\n    return inner()\n")
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = 'Traceback (most recent call last):\n  File "m.py", line 5, in outer\nValueError: v\n'
    assert services.trace_error(wid, text)["frames"][0]["symbol_id"] == make_id("py", "m.py", "outer")


# Node 22: an assert failure (a message with blank lines, properties after the last frame) and an
# error with a [cause].
NODE_ASSERT = """\
node:assert:150
  throw new AssertionError(obj);
  ^

AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:

1 !== 2

    at main (/tmp/nd/src/as.js:3:10)
    at Object.<anonymous> (/tmp/nd/src/as.js:5:1)
    at node:internal/main/run_main_module:36:49 {
  generatedMessage: true,
  code: 'ERR_ASSERTION',
  operator: 'strictEqual'
}

Node.js v22.23.5
"""
NODE_CAUSE = """\
/tmp/nd/src/cause.js:2
  try { JSON.parse("x"); } catch (e) { throw new Error("bad config", { cause: e }); }
                                       ^

Error: bad config
    at main (/tmp/nd/src/cause.js:2:46)
    at Object.<anonymous> (/tmp/nd/src/cause.js:4:1)
    ... 6 lines matching cause stack trace ...
    at async run (/tmp/nd/src/cause.js:9:3) {
  [cause]: SyntaxError: Unexpected token 'x', "x" is not valid JSON
      at JSON.parse (<anonymous>)
      at main (/tmp/nd/src/cause.js:2:14)
}
"""


def test_node_uncaught_forms_keep_message_and_every_frame() -> None:
    got = node.parse(NODE_ASSERT)
    assert got is not None
    assert (got.type, got.message) == ("AssertionError", "Expected values to be strictly equal:\n\n1 !== 2")
    assert [f.name for f in got.frames] == ["", "<anonymous>", "main"]
    caused = node.parse(NODE_CAUSE)
    assert caused is not None
    assert (caused.type, caused.message) == ("Error", "bad config")
    assert [f.name for f in caused.frames] == ["run", "<anonymous>", "main"]  # the frame ending " {" kept
    assert caused.causes == ["SyntaxError: Unexpected token 'x', \"x\" is not valid JSON"]
    spaced = node.parse("Error: e\n    at C:\\Program Files\\app\\x.js:3:1\n    at f (C:\\app\\y.js:1:1)\n")
    assert spaced is not None and [f.file for f in spaced.frames] == ["C:\\app\\y.js", "C:\\Program Files\\app\\x.js"]


def test_old_node_internal_frames_are_library_frames(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.js").write_text(NODE_APP)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = (
        "TypeError: t\n    at load (src/app.js:8:14)\n    at Module._compile (internal/modules/cjs/loader.js:999:30)\n"
    )
    assert [f["state"] for f in services.trace_error(wid, text)["frames"]] == ["library", "mapped"]


def test_node_head_is_found_in_the_block_above_the_frames() -> None:
    """An earlier error-like log line, past a blank line, is not the head; file URLs become paths."""
    got = node.parse(
        "ValidationError: earlier log\n\nOops: failed\n    at f (file:///C:/p/a%20b.js:1:1)\n    at g (file:///srv/x.js:2:2)\n"
    )
    assert got is not None
    assert (got.type, got.message) == ("Oops", "failed")
    assert [f.file for f in got.frames] == ["/srv/x.js", "C:/p/a b.js"]


def test_node_own_modules_are_library_frames_when_traced(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.js").write_text(NODE_APP)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = (
        "TypeError: t\n    at load (src/app.js:8:14)\n"
        "    at Module._compile (node:internal/modules/cjs/loader:1781:14)\n"
        "    at node:internal/main/run_main_module:36:49\n"
    )
    assert [f["state"] for f in services.trace_error(wid, text)["frames"]] == ["library", "library", "mapped"]


def test_node_async_bare_frames_and_uncaught_heads() -> None:
    got = node.parse(
        "Uncaught TypeError: x is not a function\n    at f (/p/a.js:1:1)\n    at async file:///srv/p/main.mjs:3:1\n"
    )
    assert got is not None
    assert (got.type, got.message) == ("TypeError", "x is not a function")
    assert [(f.file, f.line, f.name) for f in got.frames] == [("/srv/p/main.mjs", 3, ""), ("/p/a.js", 1, "f")]


def test_bare_file_names_map_in_python_traces_when_one_indexed_file_has_the_name(
    tmp_path: Path, services: Services
) -> None:
    root, _ = _project(tmp_path)
    wid = str(services.open_workspace(root)["id"])
    _index(services, wid)
    text = 'Traceback (most recent call last):\n  File "calc.py", line 13, in main\nZeroDivisionError: x\n'
    assert [(f["state"], f["path"]) for f in services.trace_error(wid, text)["frames"]] == [("mapped", "pkg/calc.py")]
    (root / "other").mkdir()
    (root / "other" / "calc.py").write_text(CALC)
    _index(services, wid)
    shared = services.trace_error(wid, text.replace("ZeroDivisionError", "ValueError"))
    assert [(f["state"], f["path"]) for f in shared["frames"]] == [("unmapped", None)]


def test_a_failing_tests_stack_reads_as_a_trace() -> None:
    stack = "    at total (/p/calc.js:6:10)\n    at Context.<anonymous> (/p/calc.test.js:4:5)"

    def read(message: str) -> tuple[str, str, list[str]]:
        _, found = _failure(message, stack)
        assert found is not None and found[0] == "javascript"
        return found[1].type, found[1].message, [f.name for f in found[1].frames]

    assert read("AssertionError: expected 2 to be 3") == (
        "AssertionError",
        "expected 2 to be 3",
        ["<anonymous>", "total"],
    )
    assert read("expected 2 to be 3")[:2] == ("Error", "expected 2 to be 3")  # Mocha's message names no type
    # Jest's matcher message spans lines; its "Expected: 3" is no type, and the message is kept whole
    jest = "expect(received).toBe(expected) // Object.is equality\n\nExpected: 3\nReceived: 2"
    assert read(jest)[:2] == ("Error", jest)
    typed = "AssertionError [ERR_ASSERTION]: values differ:\n\nReceived: 2"
    assert read(typed)[:2] == ("AssertionError [ERR_ASSERTION]", "values differ:\n\nReceived: 2")
    # Mocha's result keeps err.stack whole, whose head names the type its err.message leaves out
    _, mocha = _failure("x is not a function", "TypeError: x is not a function\n" + stack)
    assert mocha is not None and (mocha[1].type, mocha[1].message) == ("TypeError", "x is not a function")
    report = "/p/test_a.py:5: in test_a\n    f()\nE   ValueError: x\n"
    text, found = _failure("ValueError: x", report)  # a pytest report is a trace as it is
    assert text == report and found is not None and found[1].type == "ValueError"
    assert _failure("boom", "gtest.cc:12: Failure\nExpected equality") == (
        "gtest.cc:12: Failure\nExpected equality",
        None,
    )
