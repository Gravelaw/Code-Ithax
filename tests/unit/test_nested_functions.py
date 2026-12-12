"""Functions defined inside functions, under any block, are symbols whose calls are kept, and a call to
one binds to it in the file rather than by name across the project (IDX-02, IDX-03)."""

from __future__ import annotations

from codeithax.core.models import EdgeKind
from codeithax.lang.python.adapter import PythonAdapter


def facts(src: str) -> tuple[set[str], set[tuple[str, str, str | None]]]:
    """The qualnames defined, and (owner, called name, local target) of every call."""
    f = PythonAdapter().extract("m.py", src.encode())
    calls = {(r.src_qualname, r.name, r.local_target) for r in f.references if r.kind == EdgeKind.CALLS}
    return {d.qualname for d in f.definitions}, calls


def test_a_function_defined_under_an_if_loop_try_or_with_keeps_its_calls() -> None:
    src = (
        "def helper():\n    return 1\n\n\n"
        "def outer(flag, items, cm):\n"
        "    if flag:\n        def a():\n            return helper()\n"
        "    else:\n        def b():\n            return helper()\n"
        "    for _ in items:\n        def c():\n            return helper()\n"
        "    try:\n        pass\n    except ValueError:\n        def d():\n            return helper()\n"
        "    with cm:\n        def e():\n            return helper()\n"
        "    return a, b, c, d, e\n"
    )
    defined, calls = facts(src)
    assert {"outer.a", "outer.b", "outer.c", "outer.d", "outer.e"} <= defined
    assert {(f"outer.{n}", "helper", "helper") for n in "abcde"} <= calls


def test_a_call_binds_to_the_function_its_own_or_an_enclosing_function_defines() -> None:
    src = (
        "def key():\n    return 0\n\n\n"
        "def outer(flag):\n"
        "    if flag:\n        def key(x):\n            return x\n"
        "    def sibling():\n        return key(1)\n"  # sees outer's key, not the module's
        "    class K:\n        def m(self):\n            return key(2)\n"  # through a class body
        "    def shadow(key):\n        return key(3)\n"  # a parameter hides outer's key
        "    return key(flag) + sibling()\n\n\n"
        "def other():\n    return key()\n"  # the module's key
    )
    _, calls = facts(src)
    assert ("outer", "key", "outer.key") in calls
    assert ("outer.sibling", "key", "outer.key") in calls
    assert ("outer.K.m", "key", "outer.key") in calls
    assert not any(c[0] == "outer.shadow" and c[2] == "outer.key" for c in calls)
    assert ("other", "key", "key") in calls
    assert ("outer", "sibling", "outer.sibling") in calls
