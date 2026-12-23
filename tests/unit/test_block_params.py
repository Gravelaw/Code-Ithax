"""The parameters the Run tab asks for, one field each (RUN-01)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.services.core import Services


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def _open(services: Services, root: Path, files: dict[str, str]) -> str:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    index_workspace(ws.root, ws.store)
    return wid


def _short(params: list[dict[str, Any]] | None) -> list[tuple[Any, ...]] | None:
    """(name, kind, type, default), with a ``*`` on the name of a required one."""
    if params is None:
        return None
    return [(p["name"] + "*" * p["required"], p["kind"], p["type"], p["default"]) for p in params]


PY = """\
from dataclasses import dataclass
import functools

def plain(a, b: int, c="x, y", *, d: str | None = None, e, **more): ...
def only(a, /, b=1, *rest: int): ...
@functools.cache
def fine(a): ...

class Shape:
    def __init__(self, w: float, h=2.0): ...
    def scale(self, by: int): ...
    @staticmethod
    def unit(size): ...
    @classmethod
    def square(cls, side): ...
    @property
    def area(self): ...

class Bare:
    def go(self): ...
    def odd(*args): ...

class Child(Shape):
    def go(self): ...

class Wrapped:
    @functools.wraps(only)
    def __init__(self, a): ...
    def go(self): ...

@dataclass
class Point:
    x: int
    def norm(self): ...
"""


def test_python_parameters_come_from_the_file_as_it_is_now(services: Services, tmp_path: Path) -> None:
    wid = _open(services, tmp_path / "p", {"m.py": PY})

    def of(name: str) -> tuple[Any, Any]:
        out = services.block_params(wid, f"py:m.py:{name}")
        return _short(out["params"]), _short(out["init"])

    assert of("plain") == (
        [
            ("a*", "positional", None, None),
            ("b*", "positional", "int", None),
            ("c", "positional", None, "'x, y'"),
            ("d", "keyword", "str | None", "None"),
            ("e*", "keyword", None, None),
            ("more", "keywords", None, None),
        ],
        [],
    )
    assert of("only")[0] == [
        ("a*", "positional_only", None, None),
        ("b", "positional", None, "1"),
        ("rest", "rest", "int", None),
    ]
    assert of("fine") == (None, [])  # a decorator may take other arguments than the def it wraps
    made = [("w*", "positional", "float", None), ("h", "positional", None, "2.0")]
    assert of("Shape.scale") == ([("by*", "positional", "int", None)], made)
    assert of("Shape.unit") == ([("size*", "positional", None, None)], [])
    assert of("Shape.square") == ([("side*", "positional", None, None)], [])
    assert of("Shape.area") == ([], made)
    assert of("Bare.go") == ([], [])
    assert of("Bare.odd") == (None, [])  # self is in *args
    assert of("Child.go") == ([], None)  # made with its base's parameters
    assert of("Wrapped.go") == ([], None)
    assert of("Point.norm") == ([], None)  # made with the ones @dataclass writes

    (tmp_path / "p" / "m.py").write_text(PY.replace("by: int", "by: int, to: str"))
    assert of("Shape.scale")[0] == [("by*", "positional", "int", None), ("to*", "positional", "str", None)]
    (tmp_path / "p" / "m.py").write_text("def broken(")
    assert of("Shape.scale") == (None, None)
    with pytest.raises(CodeIthaxError, match="only a Python"):
        services.block_params(wid, "py:m.py:Shape")


TS = """\
export function f(
  a: string,
  { b, c }: { b: number; c: string } = { b: 1, c: "," },
  cb?: (x: number) => void,
  ...rest: number[]
) {}
export function g(this: Window, a = ")") {}
export function none() {}
export function less(a = 1 < 2, b = 3) {}
export const h = (n: Map<string, number>, k = 2): number => k;
export class A {
  constructor(private readonly host: string, port = 80) {}
  get(id: number) {}
  static make(id: number) {}
}
export class B { go() {} }
export class C extends A { go() {} }
"""


def test_typescript_parameters_come_from_the_signature(services: Services, tmp_path: Path) -> None:
    wid = _open(services, tmp_path / "t", {"m.ts": TS})

    def of(name: str) -> tuple[Any, Any]:
        out = services.block_params(wid, f"ts:m.ts:{name}")
        return _short(out["params"]), _short(out["init"])

    assert of("f") == (
        [
            ("a*", "positional", "string", None),
            ("{ b, c }", "positional", "{ b: number; c: string }", '{ b: 1, c: "," }'),
            ("cb", "positional", "(x: number) => void", None),
            ("rest", "rest", "number[]", None),
        ],
        [],
    )
    assert of("g")[0] == [("a", "positional", None, '")"')]  # `this` is not an argument
    assert of("none")[0] == []
    assert of("less")[0] is None  # a `<` that opens nothing: not read, rather than read wrong
    assert of("h")[0] == [("n*", "positional", "Map<string, number>", None), ("k", "positional", None, "2")]
    get = [("id*", "positional", "number", None)]
    assert of("A.get") == (get, [("host*", "positional", "string", None), ("port", "positional", None, "80")])
    assert of("A.make") == (get, [])
    assert of("B.go") == ([], [])
    assert of("C.go") == ([], None)


CPP = """\
#include <map>
#include <string>
#include "box.h"
namespace geo {
int add(int a, const std::string& name = "a,b", std::map<int, int> m = {}) { return a; }
int bare(int, unsigned long) { return 0; }
int nothing(void) { return 0; }
Box::Box(double w, double h) {}
double Box::area(int n, int scale) const { return n; }
int Box::count(int n) { return n; }
int Box::count(int n, int m) { return n; }
struct Two { Two(int a) {} Two(char* b, int c) {} int go() { return 1; } };
struct Zero { int go() { return 1; } static int count(int n) { return n; } };
}
"""
BOX = """\
namespace geo {
struct Box {
  Box(double w, double h = 1);
  double area(int n, int scale = 2) const;
  static int count(int n);
  int count(int n, int m);
};
}
"""


def test_cpp_parameters_come_from_the_signature(services: Services, tmp_path: Path) -> None:
    wid = _open(services, tmp_path / "c", {"m.cpp": CPP, "box.h": BOX})
    store = services.workspaces.get(wid).store
    ids = {s.qualname.split("#")[0]: s.id for s in reversed(store.symbols_in_file("m.cpp"))}

    def of(name: str) -> tuple[Any, Any]:
        out = services.block_params(wid, ids[f"geo::{name}"])
        return _short(out["params"]), _short(out["init"])

    assert of("add")[0] == [
        ("a*", "positional", "int", None),
        ("name", "positional", "const std::string&", '"a,b"'),
        ("m", "positional", "std::map<int, int>", "{}"),
    ]
    assert of("bare")[0] == [
        ("argument 1*", "positional", "int", None),
        ("argument 2*", "positional", "unsigned long", None),
    ]
    assert of("nothing")[0] == []
    n = [("n*", "positional", "int", None)]
    # The declaration's defaults and its `static` count, though the definition does not repeat them.
    box = [("w*", "positional", "double", None), ("h", "positional", "double", "1")]
    assert of("Box::area") == ([*n, ("scale", "positional", "int", "2")], box)
    assert of("Box::count") == (n, [])
    [other] = [s for s in store.symbols_in_file("m.cpp") if "int m)" in (s.signature or "")]
    assert _short(services.block_params(wid, other.id)["init"]) == box  # the overload that is not static
    assert of("Zero::count") == (n, [])
    assert of("Two::go") == ([], None)  # more than one constructor
    assert of("Zero::go") == ([], None)
