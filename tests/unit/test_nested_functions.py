"""Functions defined inside functions, under any block, are symbols whose calls are kept, and a call to
one binds to it in the file rather than by name across the project (IDX-02, IDX-03)."""

from __future__ import annotations

from pathlib import Path

from codeithax.core.models import EdgeKind
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.services.core import Services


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
    assert ("outer.shadow", "key", None) in calls  # neither outer's key nor the module's
    assert ("other", "key", "key") in calls
    assert ("outer", "sibling", "outer.sibling") in calls


def test_a_class_body_is_no_enclosing_scope() -> None:
    """A bare call in a method is the module's (or a builtin), never a method of the same name."""
    src = (
        "def load():\n    return 0\n\n\n"
        "class Cache:\n    def load(self):\n        return load()\n\n    def other(self):\n        return load()\n\n\n"
        "def outer():\n"
        "    def load():\n        return 1\n"
        "    class K:\n        def load(self):\n            return load()\n"  # outer's load, not K.load
        "        def open(self):\n            return open('f')\n"  # the builtin: no local target
        "    return K\n"
    )
    defined, calls = facts(src)
    assert {"Cache.load", "outer.load", "outer.K.load"} <= defined
    assert ("Cache.load", "load", "load") in calls and ("Cache.other", "load", "load") in calls
    assert ("outer.K.load", "load", "outer.load") in calls
    assert ("outer.K.open", "open", None) in calls


def test_a_name_a_local_binding_hides_gets_no_edge_by_name(tmp_path: Path) -> None:
    """``key(3)`` calls the parameter: the name tier must not bind it to the one ``key`` in the project."""
    (tmp_path / "a.py").write_text("def key():\n    return 0\n")
    (tmp_path / "b.py").write_text("def shadow(key):\n    return key(3)\n\n\ndef plain():\n    return key()\n")
    s = Services(workers=1)
    try:
        wid = str(s.open_workspace(tmp_path)["id"])
        job = s.start_index(wid)["job_id"]
        s.jobs.wait(job, timeout=120)
        items = s.find_references(wid, "py:a.py:key", kinds="calls")["items"]
        callers = {i["user_id"] for i in items}
    finally:
        s.close()
    assert callers == {"py:b.py:plain"}


def test_an_optional_import_with_a_fallback_keeps_its_import_edge(tmp_path: Path) -> None:
    """``k`` is imported and assigned in the same function: the import tier binds the call, not hiding."""
    (tmp_path / "a.py").write_text("def key():\n    return 0\n")
    (tmp_path / "b.py").write_text(
        "def fb():\n    try:\n        from a import key as k\n"
        "    except ImportError:\n        k = None\n    return k()\n\n\n"
        "def key():\n    return 1\n\n\n"  # a same-file key: the import still decides
        "def fb2():\n    try:\n        from a import key\n"
        "    except ImportError:\n        key = None\n    return key()\n\n\n"
        "def outer():\n    try:\n        from a import key as k\n"
        "    except ImportError:\n        k = None\n\n    def inner():\n        return k()\n\n    return inner\n"
    )
    s = Services(workers=1)
    try:
        wid = str(s.open_workspace(tmp_path)["id"])
        job = s.start_index(wid)["job_id"]
        s.jobs.wait(job, timeout=120)
        items = s.find_references(wid, "py:a.py:key", kinds="calls")["items"]
    finally:
        s.close()
    assert {i["user_id"] for i in items} == {"py:b.py:fb", "py:b.py:fb2", "py:b.py:outer.inner"}
