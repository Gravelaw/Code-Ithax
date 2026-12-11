"""C++ `using` declarations and directives, and calls looked up in the files a file includes (ADR-41)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from codeithax.core.ids import overload_tag
from codeithax.core.models import EdgeKind
from codeithax.index.indexer import index_workspace
from codeithax.lang.cpp.adapter import CppAdapter
from codeithax.store.repo import Store


def tag(*types: str) -> str:
    return overload_tag(list(types))


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _calls(tmp_path: Path, files: dict[str, str], name: str = "data") -> set[tuple[str, str, str]]:
    _write(tmp_path / "p", files)
    store = Store(tmp_path / name)
    index_workspace(tmp_path / "p", store)
    try:
        return {(s.split(":", 2)[2], d.split(":", 1)[1], c) for s, d, k, c in store.edge_snapshot() if k == "calls"}
    finally:
        store.close()


def test_using_declarations_and_directives_in_one_file() -> None:
    facts = CppAdapter().extract(
        "m.cpp",
        b"namespace geo { int length(int v) { return v; } int area(int a, int b) { return a; } }\n"
        b"namespace util { int clamp(int v) { return v; } }\n"
        b"using namespace geo;\n"
        b"namespace app {\n"
        b"using util::clamp;\n"
        b"int run() { return length(1) + clamp(2); }\n"
        b"int go() { using geo::area; return area(1, 2); }\n"
        b"int stay() { return std::max(1, 2); }\n"
        b"}\n"
        b"int other() { using namespace std; return sort(1); }\n",
    )
    local = {(r.src_qualname.split("#")[0], r.name): r.local_target for r in facts.references}
    assert local[("app::run", "length")] == f"geo::length#{tag('int', ')')}"  # the directive at file level
    assert local[("app::run", "clamp")] == f"util::clamp#{tag('int', ')')}"  # declared in app
    assert local[("app::go", "area")] == f"geo::area#{tag('int', 'int', ')')}"  # declared in the function
    assert local[("other", "sort")] is None  # `using namespace std` brings in no project code
    sort = next(r for r in facts.references if r.name == "sort")
    # The file-level directive gives sort a name in geo too.
    assert sort.nargs == 1 and json.loads(sort.lookup or "") == [{"at": "", "c": ["sort", "geo::sort"]}]


def test_a_call_is_looked_up_in_the_files_its_file_includes(tmp_path: Path) -> None:
    calls = _calls(
        tmp_path,
        {
            "include/geo.hpp": (
                '#pragma once\n#include "base.hpp"\n'
                "namespace geo {\ndouble length(double v, int n = 2);\ndouble length(double x, double y, double z);\n"
                "class Vec { public: double norm() const; double dot(double k) const; };\n}\n"
            ),
            "include/base.hpp": "namespace geo { int seed(); }\n",  # included through geo.hpp
            "src/geo.cpp": (
                '#include "geo.hpp"\nnamespace geo {\n'
                "double length(double v, int n) { return v; }\n"
                "double length(double x, double y, double z) { return x; }\n"
                "double Vec::norm() const { return dot(2.0) + length(1.0); }\n"  # one argument: the defaults
                "double Vec::dot(double k) const { return k; }\n}\n"
            ),
            "src/seed.cpp": "namespace geo { int seed() { return 4; } }\n",
            "src/app.cpp": (
                '#include "geo.hpp"\nusing namespace geo;\n'
                "int main() { return length(1.0, 3) + seed() + geo::length(1, 2, 3); }\n"
            ),
            "src/lone.cpp": "int main2() { return length(1.0); }\n",  # includes nothing: the name fallback
        },
    )
    length2, length3 = tag("double", "int", ")"), tag("double", "double", "double", ")")
    assert calls >= {
        (f"geo::Vec::norm#{tag(')', 'const')}", f"src/geo.cpp:geo::Vec::dot#{tag('double', ')', 'const')}", "medium"),
        (f"geo::Vec::norm#{tag(')', 'const')}", f"src/geo.cpp:geo::length#{length2}", "medium"),
        (f"main#{tag(')')}", f"src/geo.cpp:geo::length#{length2}", "medium"),
        (f"main#{tag(')')}", f"src/geo.cpp:geo::length#{length3}", "medium"),
        (f"main#{tag(')')}", f"src/seed.cpp:geo::seed#{tag(')')}", "medium"),
    }
    assert not any(s.startswith("main2") for s, _, _ in calls)  # two lengths by name: ambiguous


def test_the_tier_stops_where_cpp_lookup_would(tmp_path: Path) -> None:
    calls = _calls(
        tmp_path,
        {
            "shapes.hpp": (
                "namespace s {\nint area(int r);\nint pick(int a);\nint pick(int a, int b = 0);\n"
                "struct Base { int area(int r) const; };\n"
                "struct Circle : Base { int size() const; };\n"
                "struct Plain { int size() const; };\n}\n"
            ),
            "shapes.cpp": (
                '#include "shapes.hpp"\nnamespace s {\n'
                "int area(int r) { return r; }\n"
                "int Circle::size() const { return area(1); }\n"  # Base::area may hide s::area
                "int Plain::size() const { return area(2); }\n"  # Plain has no base: s::area
                "int run() { return pick(1); }\n"  # both overloads take one argument: ambiguous
                "}\n"
            ),
        },
    )
    sizes = {(s.split("::")[1], c) for s, d, c in calls if s.startswith("s::") and "size" in s}
    assert ("Plain", "medium") in sizes and ("Circle", "medium") not in sizes
    assert not any(s.startswith("s::run") for s, _, _ in calls)


@pytest.mark.parametrize(
    "change", ["header_overload", "header_include", "new_definition", "drop_definition", "drop_elsewhere"]
)
def test_incremental_equals_full(tmp_path: Path, change: str) -> None:
    files = {
        "a.hpp": '#pragma once\n#include "b.hpp"\n#include "v.hpp"\nnamespace n { int f(int x); }\n',
        "b.hpp": "namespace n { int g(); }\n",
        "a.cpp": '#include "a.hpp"\nnamespace n { int f(int x) { return x; } }\n',
        "main.cpp": '#include "a.hpp"\nint main() { return n::f(1) + n::g() + n::h(V{}); }\n',
        # Two definitions no declaration pairs with: the call keeps h's declaration until c.cpp drops one.
        "v.hpp": "struct V {};\nnamespace n { int h(const V& v); }\n",
        "b.cpp": '#include "v.hpp"\nnamespace n { int h(V const& v) { return 1; } }\n',
        "c.cpp": "namespace n { int h(double d) { return 2; } }\n",
    }
    _write(tmp_path / "p", files)
    inc = Store(tmp_path / "inc")
    index_workspace(tmp_path / "p", inc)
    root = tmp_path / "p"
    if change == "header_overload":  # a second overload that fits one argument: ambiguous
        (root / "b.hpp").write_text("namespace n { int g(); int f(long y); }\n")
    elif change == "header_include":  # b.hpp no longer reached: g is left to the name fallback
        (root / "a.hpp").write_text('#pragma once\n#include "v.hpp"\nnamespace n { int f(int x); }\n')
    elif change == "new_definition":  # g gets a definition: the call moves from the declaration
        body = "namespace n { int f(int x) { return x; } int g() { return 1; } }\n"
        (root / "a.cpp").write_text('#include "a.hpp"\n' + body)
    elif change == "drop_elsewhere":  # a file main.cpp does not include drops a function of the name
        (root / "c.cpp").write_text("int other() { return 0; }\n")
    elif change == "drop_definition":  # f's definition goes: the call falls back to the declaration
        (root / "a.cpp").write_text('#include "a.hpp"\n')
    index_workspace(root, inc)
    full = Store(tmp_path / "full")
    index_workspace(root, full)
    try:
        assert inc.edge_snapshot() == full.edge_snapshot()
    finally:
        inc.close()
        full.close()


def test_only_calls_keep_a_lookup() -> None:
    facts = CppAdapter().extract("m.cpp", b"struct D : Base { void m() { obj.f(); g(1, 2); } };\n")
    kept = {r.name: (r.lookup is not None, r.nargs) for r in facts.references}
    assert kept == {"Base": (False, None), "f": (False, None), "g": (True, 2)}
    assert next(r for r in facts.references if r.kind == EdgeKind.CALLS and r.name == "g").lookup == (
        '[{"at":"D","c":["D::g"],"stop":true},{"at":"","c":["g"]}]'
    )


def test_a_using_in_an_included_file_or_a_type_with_the_name_binds_nothing(tmp_path: Path) -> None:
    calls = _calls(
        tmp_path,
        {
            "u.hpp": (
                "namespace util { int clamp(int v); }\nint clamp(int v);\n"
                "namespace app { using util::clamp; }\n"  # app's clamp is util's: we do not follow it
                "int area(int a);\nnamespace s { struct area { area(int a); }; }\n"
            ),
            "u.cpp": "int clamp(int v) { return v; }\nint area(int a) { return a; }\n",
            "a.cpp": (
                '#include "u.hpp"\nnamespace app { int run() { return clamp(1); } }\n'
                "namespace s { int make() { area(1); return 0; } }\n"  # the struct s::area, not ::area
                "int plain() { return clamp(2); }\n"  # no using on the way: ::clamp
            ),
        },
    )
    got = {(s.split("#")[0], d, c) for s, d, c in calls}
    assert ("plain", f"u.cpp:clamp#{tag('int', ')')}", "medium") in got
    assert not any(s in {"app::run", "s::make"} and c == "medium" for s, _, c in got)


def test_the_base_class_check_reads_an_index(tmp_path: Path) -> None:
    _calls(tmp_path, {"a.hpp": "struct A { int f(); };\n"})
    raw = sqlite3.connect(tmp_path / "data" / "index.db")
    try:
        plan = raw.execute("EXPLAIN QUERY PLAN SELECT 1 FROM refs b WHERE b.src=1 AND b.kind=4").fetchall()
    finally:
        raw.close()
    assert any("refs_src" in str(r) for r in plan), plan  # no scan of refs per class (Store.cpp_containers)


def test_the_lone_definition_must_take_as_many_arguments(tmp_path: Path) -> None:
    calls = _calls(
        tmp_path,
        {
            "lib.h": "void log(const char* msg);\n",
            "util.cpp": "void log(int a, int b) {}\n",  # not the declared log spelled another way
            "one.h": "void note(const char* msg);\n",
            "one.cpp": "void note(const std::string& msg) {}\n",  # the declared note spelled another way
            "main.cpp": '#include "lib.h"\n#include "one.h"\nint main() { log("hi"); note("x"); return 0; }\n',
        },
    )
    got = {d.split(":")[0]: c for s, d, c in calls if s.startswith("main")}
    assert got == {"lib.h": "medium", "one.cpp": "medium"}


def test_a_directive_names_the_namespace_inside_when_an_included_file_has_it(tmp_path: Path) -> None:
    calls = _calls(
        tmp_path,
        {
            "d.hpp": "namespace detail { int f(int a); }\nnamespace app { namespace detail { int f(int a); } }\n",
            "d.cpp": (
                '#include "d.hpp"\nint detail::f(int a) { return a; }\n'
                "namespace app { int detail::f(int a) { return a; } }\n"
            ),
            "main.cpp": '#include "d.hpp"\nnamespace app { using namespace detail; int run() { return f(1); } }\n',
        },
    )
    runs = {(d, c) for s, d, c in calls if s.startswith("app::run")}
    assert runs == {(f"d.cpp:app::detail::f#{tag('int', ')')}", "medium")}  # never ::detail::f


SETTLE = {
    "k.hpp": "namespace Y { int g(); }\n",
    "a.cpp": '#include "k.hpp"\nint X::f() { return 1; }\n',
    "o.cpp": "namespace geo { int other(); }\n",
    # Out-of-line X::h in two files: once X is a namespace, they are overloads c.cpp shows one of.
    "c.cpp": "int X::h() { return 1; }\nint use() { return X::h(); }\n",
    "d.cpp": "int X::h(int a) { return a; }\n",
    "main.cpp": "namespace geo {\nint len(int a) { return a; }\nint run() { return len(1); }\n}\n",
}
OVERLOAD = "namespace geo { int len(double d) { return 2; } }\n"
NAMESPACE = "namespace X { int f(); }\n"


def _kinds(store: Store) -> set[tuple[str, int]]:
    return {(r[0], r[1]) for r in store._read("SELECT si.s, s.kind FROM idx.symbols s JOIN idx.strs si ON si.id=s.sid")}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({}, {"o.cpp": OVERLOAD}),  # an overload main.cpp does not show appears: its call is a guess
        ({"o.cpp": OVERLOAD}, {"o.cpp": SETTLE["o.cpp"]}),  # and goes again
        ({}, {"k.hpp": NAMESPACE}),  # X turns out to be a namespace: the out-of-line X::f is a function
        ({"k.hpp": NAMESPACE}, {"k.hpp": SETTLE["k.hpp"]}),  # X is gone: a method again
        ({"k.hpp": NAMESPACE}, {"k.hpp": "struct X { int f(); };\n"}),  # X is a class: a method
        ({}, {"k.hpp": "namespace X {}\n"}),  # X::h are functions now, so c.cpp's call is a guess
    ],
)
def test_the_cpp_checks_of_one_changed_file_equal_a_full_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: dict[str, str], after: dict[str, str]
) -> None:
    root = tmp_path / "p"
    _write(root, SETTLE | before)
    inc = Store(tmp_path / "inc")
    index_workspace(root, inc)
    start = (inc.edge_snapshot(), _kinds(inc))
    seen: list[object] = []
    settle = Store._settle_cpp

    def spy(self: Store, c: sqlite3.Connection, changed: object = None) -> None:
        seen.append(changed)
        settle(self, c, changed)  # type: ignore[arg-type]

    monkeypatch.setattr(Store, "_settle_cpp", spy)
    _write(root, after)
    index_workspace(root, inc)
    assert seen == [set(after)]  # the bounded check ran, not the full one
    full = Store(tmp_path / "full")
    index_workspace(root, full)
    try:
        end = (inc.edge_snapshot(), _kinds(inc))
        assert end == (full.edge_snapshot(), _kinds(full))
        assert end != start  # the change does reach what the checks decide
    finally:
        inc.close()
        full.close()


def test_a_header_using_namespace_std_does_not_stop_the_lookup(tmp_path: Path) -> None:
    assert CppAdapter().extract("u.hpp", b"using namespace std;\nusing std::sort;\n").using_scopes == []
    calls = _calls(
        tmp_path,
        {
            "u.hpp": "#pragma once\nusing namespace std;\nnamespace m { int size(int a); }\n",
            "u.cpp": '#include "u.hpp"\nnamespace m { int size(int a) { return a; } }\n',
            "main.cpp": '#include "u.hpp"\nint run() { using namespace m; return size(1); }\n',
        },
    )
    assert ("run", f"u.cpp:m::size#{tag('int', ')')}", "medium") in {(s.split("#")[0], d, c) for s, d, c in calls}
