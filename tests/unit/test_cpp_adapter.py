"""C++ adapter (IDX-02, IDX-03): definitions, overload tags, local resolution, includes, the name fallback."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from codeithax.core.ids import overload_tag
from codeithax.core.models import Definition, EdgeKind, FileFacts, SymbolKind
from codeithax.index.indexer import index_workspace
from codeithax.lang.cpp.adapter import CppAdapter, find_compile_commands, is_test_path
from codeithax.store.repo import Store

FIXTURE = Path(__file__).parents[1] / "fixtures" / "cpp_small"


def cpp(src: str, path: str = "src/m.cpp") -> FileFacts:
    return CppAdapter().extract(path, src.encode())


def defs(facts: FileFacts) -> dict[str, Definition]:
    return {d.key: d for d in facts.definitions}


def tag(*types: str) -> str:
    return overload_tag(list(types))


def test_definitions_and_overload_tags() -> None:
    facts = cpp(
        "namespace geo {\n"
        "namespace detail { int helper(int x = 2); }\n"
        "/// A vector.\n/// In space.\n"
        "template <typename T>\nclass Vec3 : public Base<T>, private ns::Other {\n"
        " public:\n  Vec3(double x);\n  ~Vec3();\n  double dot(const Vec3& o) const;\n"
        "  double dot(const Vec3& o, int n) const;\n"
        "  Vec3 operator+(const Vec3&) const;\n  operator bool() const;\n"
        "  using value_type = T;\n  static int count;\n};\n"
        "double Vec3::dot(const Vec3 &o) const { return 0; }\n"
        "struct P { int a; };\nunion U { int a; float b; };\nenum class Color { Red };\ntypedef int Int;\n"
        "const int MAX = 3;\nint counter = 0;\nextern int elsewhere;\n"
        "}\n"
        "namespace a::b { void f(void); void v(int, ...); }\n"
        'extern "C" { void c_fn(); }\n'
        "namespace geo { int again(); }\n"
        "#ifdef FAST\nint fast();\n#else\nint slow();\n#endif\n"
    )
    got = {k: d.kind for k, d in defs(facts).items()}
    assert got == {
        "<module>": SymbolKind.MODULE,
        "geo": SymbolKind.NAMESPACE,  # reopened at the end: one symbol
        "geo::detail": SymbolKind.NAMESPACE,
        f"geo::detail::helper#{tag('int', ')')}": SymbolKind.FUNCTION,  # the default value is not a type
        "geo::Vec3": SymbolKind.CLASS,
        f"geo::Vec3::Vec3#{tag('double', ')')}": SymbolKind.METHOD,
        f"geo::Vec3::~Vec3#{tag(')')}": SymbolKind.METHOD,
        f"geo::Vec3::dot#{tag('const Vec3&', ')', 'const')}": SymbolKind.METHOD,
        f"geo::Vec3::dot#{tag('const Vec3&', 'int', ')', 'const')}": SymbolKind.METHOD,
        f"geo::Vec3::operator+#{tag('const Vec3&', ')', 'const')}": SymbolKind.METHOD,
        f"geo::Vec3::operator bool#{tag(')', 'const')}": SymbolKind.METHOD,
        "geo::Vec3::value_type": SymbolKind.TYPE_ALIAS,
        "geo::P": SymbolKind.STRUCT,
        "geo::U": SymbolKind.STRUCT,
        "geo::Color": SymbolKind.ENUM,
        "geo::Int": SymbolKind.TYPE_ALIAS,
        "geo::MAX": SymbolKind.CONSTANT,
        "geo::counter": SymbolKind.VARIABLE,  # `extern int elsewhere;` only declares
        "a": SymbolKind.NAMESPACE,
        "a::b": SymbolKind.NAMESPACE,
        f"a::b::f#{tag(')')}": SymbolKind.FUNCTION,  # (void) is ()
        f"a::b::v#{tag('int', '...', ')')}": SymbolKind.FUNCTION,
        f"c_fn#{tag(')')}": SymbolKind.FUNCTION,
        f"geo::again#{tag(')')}": SymbolKind.FUNCTION,
        f"fast#{tag(')')}": SymbolKind.FUNCTION,  # both #ifdef branches, not their conditions
        f"slow#{tag(')')}": SymbolKind.FUNCTION,
    }
    d = defs(facts)
    dot = d[f"geo::Vec3::dot#{tag('const Vec3&', ')', 'const')}"]
    # Declared in the class and defined below it: one symbol, the definition, a member of the class.
    assert dot.body_hash is not None and dot.parent_qualname == "geo::Vec3" and dot.start_line == 17
    assert d[f"geo::Vec3::~Vec3#{tag(')')}"].body_hash is None  # a declaration only
    vec = d["geo::Vec3"]
    assert vec.docstring == "A vector.\nIn space." and vec.start_line == 5  # the template line starts it
    assert vec.signature == "class Vec3 : public Base<T>, private ns::Other"
    bases = {(r.qualifier, r.name) for r in facts.references if r.kind == EdgeKind.INHERITS}
    assert bases == {(None, "Base"), ("ns", "Other")}


def test_out_of_line_definitions() -> None:
    facts = cpp(
        "namespace geo { struct V { void f(); }; void g(); }\n"
        "void geo::V::f() {}\n"  # a class of this file
        "void geo::g() {}\n"  # a namespace of this file
        "int Other::h(int a) { return a; }\n"  # a class declared elsewhere: a method of the file
        "Other::Other() {}\nOther::~Other() {}\n"
    )
    d = defs(facts)
    assert (d[f"geo::V::f#{tag(')')}"].parent_qualname, d[f"geo::V::f#{tag(')')}"].kind) == (
        "geo::V",
        SymbolKind.METHOD,
    )
    assert (d[f"geo::g#{tag(')')}"].parent_qualname, d[f"geo::g#{tag(')')}"].kind) == ("geo", SymbolKind.FUNCTION)
    assert d[f"Other::h#{tag('int', ')')}"].parent_qualname == "<module>"
    assert {k for k in d if k.startswith("Other::")} == {
        f"Other::h#{tag('int', ')')}",
        f"Other::Other#{tag(')')}",
        f"Other::~Other#{tag(')')}",
    }
    assert sum(1 for k in d if k.startswith("geo::V::f")) == 1  # the declaration in the class is not a second


def test_the_tag_ignores_names_spacing_and_defaults() -> None:
    a = cpp("double dot(const Vec3 &o, int n = 1) const;", "geo.hpp").definitions[1]
    b = cpp("double dot(const Vec3& other, int) const {}", "geo.cpp").definitions[1]
    c = cpp("double dot(const Vec3& other, long) const {}", "geo.cpp").definitions[1]
    assert a.overload == b.overload != c.overload
    variadic = cpp("template <class... A> void w(A... args);").definitions[1]
    assert variadic.overload == tag("A...", ")")
    both = cpp("namespace lg { void log(const char* msg); void log(const char* fmt, ...); }", "lg.hpp")
    assert sorted(k for k in defs(both) if "log" in k) == sorted(
        [f"lg::log#{tag('const char*', ')')}", f"lg::log#{tag('const char*', '...', ')')}"]
    )  # a C-style variadic is an overload of its own


def test_duplicates_get_a_suffix() -> None:
    d = defs(cpp("#if A\nint f() { return 1; }\n#else\nint f() { return 2; }\n#endif\n"))
    assert set(d) == {"<module>", f"f#{tag(')')}", f"f~2#{tag(')')}"}
    assert d[f"f~2#{tag(')')}"].name == "f"


def test_calls_are_resolved_in_scope() -> None:
    facts = cpp(
        "namespace geo {\n"
        "int helper(int a);\nint helper(int a, int b);\n"  # declared here: no default arguments elsewhere
        "int helper(int a) { return a; }\n"
        "int helper(int a, int b) { return a + b; }\n"
        "struct Vec {\n"
        "  int len() const { return helper(1) + size() + this->size() + geo::helper(1, 2); }\n"
        "  int size() const { return 0; }\n"
        "};\n"
        "int use(Vec v, Vec* p) { std::sort(v); v.len(); p->size(); new Vec(); missing(); return helper(); }\n"
        "}\n"
        "int top() { return geo::helper(1); }\n"
    )
    h1, h2 = f"geo::helper#{tag('int', ')')}", f"geo::helper#{tag('int', 'int', ')')}"
    size = f"geo::Vec::size#{tag(')', 'const')}"
    calls = [(r.src_qualname.split("#")[0], r.qualifier, r.name, r.local_target) for r in facts.references]
    assert calls == [
        ("geo::Vec::len", None, "helper", h1),  # the overload that takes one argument
        ("geo::Vec::len", None, "size", size),  # a member, defined after the call
        ("geo::Vec::len", None, "size", size),  # this->size()
        ("geo::Vec::len", "geo", "helper", h2),
        ("geo::use", "v", "len", None),  # the type of v is not known here: the name fallback decides
        ("geo::use", "p", "size", None),
        ("geo::use", None, "Vec", "geo::Vec"),  # new Vec(): the class
        ("geo::use", None, "missing", None),
        ("geo::use", None, "helper", None),  # no overload takes no arguments
        ("top", "geo", "helper", h1),
    ]  # std::sort is never project code
    assert facts.references[0].args == "(1)"


def test_a_declaration_hides_outer_names_and_arity_counts() -> None:
    facts = cpp(
        "static int helper() { return 0; }\n"
        "struct A { int helper(); int g() { return helper(); } };\n"  # A::helper, defined elsewhere
        "namespace a { void f(int); void g() { f(1); } }\n"
        "void f(int);\nvoid f(int) {}\n"
        "void h() { f(); f(1, 2); f(1); }\n"
    )
    got = [(r.src_qualname.split("#")[0], r.name, r.local_target) for r in facts.references]
    assert got == [
        ("A::g", "helper", None),  # never the global helper: left to the name fallback
        ("a::g", "f", None),
        ("h", "f", None),  # no f takes no arguments
        ("h", "f", None),
        ("h", "f", f"f#{tag('int', ')')}"),
    ]


def test_default_arguments_and_unseen_members() -> None:
    facts = cpp(
        "struct L {\n  void log(int level, int flags = 0);\n"
        "  void log(const char* a, const char* b) { log(1); }\n};\n"  # log(int, int), through the default
        "void L::log(int level, int flags) {}\n"
        "void log(const char* msg) { log(1); }\n"  # this one, or log(int) declared in a header with a default
        "void log(int level, int flags) {}\n"
        "int pick(int a) { return a; }\nint pick(int a, int b) { return pick(a); }\n"  # defaults may be in a header
        "struct B { void reset(); };\nvoid reset() {}\n"
        "struct D : B { void run() { reset(); } };\n"  # B::reset, not ::reset
        "double scale(double k) { return k; }\n"
        "double Vec3::norm() const { return scale(2.0); }\n"  # Vec3 is defined elsewhere: it may have scale
        "struct Name { operator geo::Text() const { return {}; } };\n"
    )
    got = [(r.src_qualname.split("#")[0], r.name, r.local_target) for r in facts.references]
    assert got == [
        ("L::log", "log", f"L::log#{tag('int', 'int', ')')}"),
        ("log", "log", None),
        ("pick", "pick", None),
        ("D", "B", "B"),
        ("D::run", "reset", None),
        ("Vec3::norm", "scale", None),
    ]
    assert defs(facts)[f"Name::operator geo::Text#{tag(')', 'const')}"].name == "operator geo::Text"


def test_overloads_this_file_does_not_show(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "include/vec.hpp": (
                "namespace geo {\nclass Vec3 {\n public:\n  double dot(const Vec3& o) const;\n"
                "  double dot(double k) const { return k; }\n  double norm() const;\n};\n"
                "double length(const Vec3& v);\ndouble length(double x, double y);\n}\n"
            ),
            "src/v.cpp": (
                '#include "vec.hpp"\nnamespace geo {\n'
                "double Vec3::dot(const Vec3& o) const { return 0; }\n"
                "double Vec3::norm() const { return dot(1.0); }\n"  # the header's dot(double)
                "double length(double x, double y) { return length(Vec3{}); }\n"  # w.cpp's, not itself
                "}\n"
            ),
            "src/w.cpp": '#include "vec.hpp"\nnamespace geo { double length(const Vec3& v) { return 1; } }\n',
        },
    )
    try:
        got = {(s, d, c) for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:src/v.cpp") and k == "calls"}
    finally:
        store.close()
    # v.cpp alone cannot tell either call apart. The header it includes tells the length calls apart by
    # their argument count (ADR-41): w.cpp's length, not itself. Both dot overloads take one argument.
    assert {(s, d) for s, d, c in got if c == "medium"} == {
        ("cpp:src/v.cpp:geo::length#1f16", "cpp:src/w.cpp:geo::length#8b1d")
    }
    assert ("cpp:src/v.cpp:geo::length#1f16", "cpp:src/v.cpp:geo::length#1f16", "medium") not in got


def test_review_follow_ups_in_extraction() -> None:
    facts = cpp(
        "struct E : public std::exception, Base {};\n"
        "struct A { explicit operator bool() const; };\n"
        "A::operator bool() const { return check(); }\n"
        "void f();\nvoid f();\n"
        "typedef struct S { int a; } S;\n"
        "#if X\nstruct T { void m() {} };\n#else\nstruct T { void m() {} };\n#endif\n"
    )
    d = defs(facts)
    cast = d[f"A::operator bool#{tag(')', 'const')}"]
    assert cast.body_hash is not None and cast.parent_qualname == "A"  # out of line, one symbol
    assert [(r.src_qualname.split("#")[0], r.name) for r in facts.references if r.kind == EdgeKind.CALLS] == [
        ("A::operator bool", "check")
    ]
    assert [r.name for r in facts.references if r.kind == EdgeKind.INHERITS] == ["Base"]  # not std::exception
    assert sum(1 for k in d if k.startswith("f")) == 1  # declared twice: one symbol
    assert d["S"].kind == SymbolKind.STRUCT and "S~2" not in d
    assert d[f"T~2::m#{tag(')')}"].parent_qualname == "T~2"


def test_a_globally_qualified_call_names_the_global_function() -> None:
    facts = cpp("int f() { return 0; }\nnamespace ns { int f() { return 1; } int g() { return ::f() + f(); } }\n")
    assert [r.local_target for r in facts.references] == [f"f#{tag(')')}", f"ns::f#{tag(')')}"]


def test_lambdas_and_initializers_belong_to_their_owner() -> None:
    facts = cpp(
        "int f(int);\n"
        "int g() { auto h = [](int a) { return f(a); }; return h(1); }\n"
        "struct S { S() : v(make()) {} int v = init(); };\n"
        "int x = compute();\n"
    )
    calls = {(r.src_qualname.split("#")[0], r.name) for r in facts.references}
    # h(1) calls the local lambda, not a function named h
    assert calls == {("g", "f"), ("S::S", "make"), ("S", "init"), ("<module>", "compute")}


def test_includes_lines_and_flags() -> None:
    facts = cpp(
        '#include "geo/vec.hpp"\n#include <vector>\n\n// a comment\n'
        'const char* s = R"(\n\n)";\n/* generated by hand */\n',
        "tests/vec_test.cpp",
    )
    assert [(r.kind, r.name) for r in facts.references] == [
        (EdgeKind.IMPORTS, "geo/vec.hpp"),
        (EdgeKind.IMPORTS, "<vector>"),
    ]
    assert (facts.loc_code, facts.loc_comment, facts.loc_blank) == (5, 2, 1)  # blank lines in a raw string are code
    assert facts.is_test_file and not facts.is_generated
    assert cpp("// Generated by the protocol buffer compiler.  DO NOT EDIT!\n").is_generated
    f2c = "/*\n * NOTE: This is generated code. Look in numpy/linalg/lapack_lite for\n *       information.\n */\n"
    assert cpp(f2c + "int x;", "lapack_lite/f2c_blas.c").is_generated
    assert cpp("// This file was generated from ops.yaml\nint x;").is_generated
    assert not cpp("/* This file was generated by hand */\nint x;").is_generated
    assert not cpp("// this is generated at run time\nint x;").is_generated
    assert not cpp("/* Check whether this file is generated before editing */\nint x;").is_generated
    assert cpp("/**\n * This file is generated by tools/gen.py\n */\nint x;").is_generated
    # A sentence that wraps onto a line starting with the words is not the mark.
    assert not cpp("/* Before you edit, check whether\n   this file is generated by tools/x.py */\nint x;").is_generated
    assert not cpp("// Before you edit, check whether\n// this file is generated by tools/x.py\nint x;").is_generated
    assert cpp("// Copyright 2026.\n// This file is generated by tools/x.py\nint x;").is_generated
    # On a later line of a licence block, and under header lines that end without punctuation.
    licence = "/*\n * Copyright (c) 2026 Foo.\n *\n * This file was generated by gen.py\n */\nint x;"
    assert cpp(licence).is_generated
    assert cpp("// Copyright 2026 Foo Inc\n// This file is generated by tools/x.py\nint x;").is_generated
    assert cpp("// SPDX-License-Identifier: MIT\n// This file is generated by tools/x.py\nint x;").is_generated
    # A title or file-name line above: "This" starts a sentence of its own.
    assert cpp("// mylib/tables.h\n// This file was generated by gen.py\nint x;").is_generated
    assert cpp("/* Lookup tables for the CRC routines\n * This file was generated by gen.py */\nint x;").is_generated
    assert cpp("int x;", "src/msg.pb.cc").is_generated
    broken = cpp("int f( {\n")
    assert broken.parse_errors > 0 and broken.parse_error is not None


def test_test_paths() -> None:
    assert all(map(is_test_path, ["a/vec_test.cc", "test_vec.cpp", "tests/x.cpp", "vec_unittest.cc"]))
    assert not any(map(is_test_path, ["src/latest.cpp", "src/contest.hpp"]))


def test_compile_commands_detection(tmp_path: Path) -> None:
    ad = CppAdapter()
    assert find_compile_commands(tmp_path) is None and ad.detect_projects(tmp_path) == []
    (tmp_path / "cmake-build-debug").mkdir()
    (tmp_path / "cmake-build-debug" / "compile_commands.json").write_text("[]")
    assert find_compile_commands(tmp_path) == tmp_path / "cmake-build-debug" / "compile_commands.json"
    assert [p.kind for p in ad.detect_projects(tmp_path)] == ["compile_commands"]
    (tmp_path / "compile_commands.json").write_text("[]")
    assert find_compile_commands(tmp_path) == tmp_path / "compile_commands.json"
    (tmp_path / "CMakeLists.txt").write_text("project(x)")
    assert [p.kind for p in ad.detect_projects(tmp_path)] == ["cmake"]


def _index(tmp_path: Path, files: dict[str, str]) -> Store:
    for rel, text in files.items():
        (tmp_path / "p" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "p" / rel).write_text(text)
    store = Store(tmp_path / "data")
    index_workspace(tmp_path / "p", store)
    return store


def test_include_resolution(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "src/app/util.h": "int u();\n",
            "src/util.h": "int v();\n",
            "lib/a/config.h": "int a();\n",
            "lib/b/config.h": "int b();\n",
            "include/geo/vec.hpp": "int w();\n",
            "src/app/main.cpp": (
                '#include "util.h"\n'  # next to main.cpp, though src/util.h also ends with util.h
                '#include "../util.h"\n'
                "#include <geo/vec.hpp>\n"  # by suffix, as -Iinclude finds it
                '#include "config.h"\n'  # two files: ambiguous, not a library
                "#include <vector>\n"  # a system header
            ),
        },
    )
    try:
        got = {(s, d) for s, d, k, _ in store.edge_snapshot() if k == "imports"}
        hows = store._own(
            "SELECT n.s, r.how FROM idx.refs r JOIN idx.strs n ON n.id=r.name_sid WHERE r.kind=?",
            (int(EdgeKind.IMPORTS),),
        )
        how = {str(name): h for name, h in hows}
    finally:
        store.close()
    m = "cpp:src/app/main.cpp:<module>"
    assert got == {
        (m, "cpp:src/app/util.h:<module>"),
        (m, "cpp:src/util.h:<module>"),
        (m, "cpp:include/geo/vec.hpp:<module>"),
    }
    assert how["config.h"] is None and how["<vector>"] == "external"


def test_the_name_fallback_prefers_a_definition(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "a.hpp": "int f(int);\nint g(int);\nint g(double);\nstruct S { virtual int area() const = 0; };\n",
            "a.cpp": "int f(int x) { return x; }\nint g(int) { return 1; }\nint g(double) { return 2; }\n",
            "b.hpp": "int k();\nstruct stat { int a; };\nint stat(const char* p);\n",  # declared only
            "main.cpp": 'int main(S& s) { f(1); g(1); k(); s.area(); stat("x"); return 0; }\n',
        },
    )
    try:
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:main.cpp:main") and k == "calls"}
    finally:
        store.close()
    assert got == {
        (f"cpp:a.cpp:f#{tag('int', ')')}", "low"),  # not the declaration in a.hpp
        (f"cpp:b.hpp:k#{tag(')')}", "low"),  # no definition anywhere: the declaration
        (f"cpp:a.hpp:S::area#{tag(')', 'const')}", "low"),
    }  # g has two overloads: ambiguous; stat is a struct and a declared function: ambiguous


@pytest.mark.parametrize("change", ["edit", "delete_source", "add_overload", "move_header", "overload_elsewhere"])
def test_incremental_equals_full(tmp_path: Path, change: str) -> None:
    root = tmp_path / "cpp_small"
    shutil.copytree(FIXTURE, root)
    inc = Store(tmp_path / "inc")
    index_workspace(root, inc)
    vec = root / "src" / "vec.cpp"
    if change == "edit":
        vec.write_text(vec.read_text().replace("return v.norm();", "return v.dot(v);"))
    elif change == "delete_source":
        vec.unlink()
    elif change == "add_overload":
        (root / "src" / "more.cpp").write_text("namespace geo { class Vec3 { double norm(int) const {} }; }\n")
    elif change == "move_header":
        (root / "include" / "shapes.hpp").rename(root / "src" / "shapes.hpp")
    elif change == "overload_elsewhere":  # an overload in a new file changes the confidence of local picks
        (root / "src" / "more.cpp").write_text("namespace geo { double length(int) { return 1; } }\n")
    index_workspace(root, inc)
    full = Store(tmp_path / "full")
    index_workspace(root, full)
    try:
        assert inc.edge_snapshot() == full.edge_snapshot()
    finally:
        inc.close()
        full.close()


def test_services_take_cpp() -> None:
    from codeithax.services.core import Services

    services = Services(workers=1)
    try:
        assert "cpp" in services.langs and services.LANG_ALIASES["c++"] == "cpp"
    finally:
        services.close()


# ---------------------------------------------------------------- review follow-ups of #55 (ADR-29 addendum)


def test_locals_and_data_members_hide_outer_functions() -> None:
    facts = cpp(
        "int sq(int x) { return x; }\nvoid cb(int) {}\nint fn(int) { return 0; }\n"
        "int use(int (*fn)(int)) {\n"
        "  auto sq = [](int a) { return a; };\n"
        "  for (auto& op : ops) op(1);\n"
        "  return sq(2) + fn(3) + ::sq(4);\n"  # the lambda and the parameter; ::sq is the function
        "}\n"
        "struct S {\n  void (*cb)(int);\n  int fn;\n"
        "  void run() { cb(1); this->cb(2); }\n"  # calls through the data member, not ::cb
        "};\n"
    )
    got = [(r.src_qualname.split("#")[0], r.qualifier, r.name, r.local_target) for r in facts.references]
    assert got == [("use", None, "sq", f"sq#{tag('int', ')')}")]
    assert "S::cb" not in defs(facts)  # a data member is not a symbol


def test_a_name_in_parentheses_is_a_function_not_a_pointer() -> None:
    facts = cpp(
        "int (max)(int a, int b);\nint (*pick)(int);\n"
        "struct L { static int (lowest)(); int use() { return lowest(); } };\nint L::lowest() { return 0; }\n"
    )
    d = defs(facts)
    assert d[f"max#{tag('int', 'int', ')')}"].kind == SymbolKind.FUNCTION and "max" not in d
    assert d["pick"].kind == SymbolKind.VARIABLE  # a function pointer
    assert [r.local_target for r in facts.references] == [f"L::lowest#{tag(')')}"]


def test_a_method_defined_with_a_stray_semicolon() -> None:
    facts = cpp("struct S {\n  void e() { go(); };\n  void f() { e(); }\n};\nvoid go() {}\n")
    e = defs(facts)[f"S::e#{tag(')')}"]
    assert e.body_hash is not None and e.kind == SymbolKind.METHOD
    got = [(r.src_qualname.split("#")[0], r.name, r.local_target) for r in facts.references]
    assert got == [("S::e", "go", f"go#{tag(')')}"), ("S::f", "e", f"S::e#{tag(')')}")]


def test_top_level_cv_is_not_part_of_the_tag() -> None:
    facts = cpp(
        "void f(int);\nvoid f(const int x) {}\n"  # one function
        "void g(int* const p) {}\nvoid h(const int* p) {}\nvoid k(const Vec3& v) {}\n"
        "void m(const std::map<int, int*> v) {}\nvoid n(volatile unsigned const int a) {}\n"
    )
    d = defs(facts)
    assert [k for k in d if k.startswith("f#")] == [f"f#{tag('int', ')')}"]
    assert f"g#{tag('int*', ')')}" in d
    assert f"h#{tag('const int*', ')')}" in d  # const on what it points to: part of the type
    assert f"k#{tag('const Vec3&', ')')}" in d
    assert f"m#{tag('std::map<int,int*>', ')')}" in d
    assert f"n#{tag('unsigned int', ')')}" in d


def test_out_of_line_definitions_of_a_container_the_file_does_not_define(tmp_path: Path) -> None:
    files = {
        "include/geo.hpp": "namespace geo { double length(double x); }\nstruct Vec3 { double norm() const; };\n",
        "include/counter.hpp": "class Counter { int n; public: Counter(); void reset(); void add(int k); };\n",
        "src/geo.cpp": "double geo::length(double x) { return x; }\ndouble Vec3::norm() const { return 0; }\n",
        "src/counter.cpp": (
            '#include "counter.hpp"\nCounter::Counter() : n(0) {}\nvoid Counter::reset() { n = 0; }\n'
            "void Counter::add(int k) { n += k; }\nvoid Pool::drain() {}\n"  # Pool is defined nowhere
        ),
    }
    store = _index(tmp_path, files)
    try:
        kinds = dict(
            store._own(
                """SELECT q.s, s.kind FROM idx.symbols s JOIN idx.strs q ON q.id=s.qualname_sid
                   JOIN idx.files f ON f.id=s.file_id JOIN idx.strs p ON p.id=f.path_sid WHERE p.s LIKE 'src/%'"""
            )
        )
        assert SymbolKind(kinds["geo::length"]) == SymbolKind.FUNCTION  # geo is a namespace in the index
        for name in ("Vec3::norm", "Counter::Counter", "Counter::reset", "Counter::add", "Pool::drain"):
            assert SymbolKind(kinds[name]) == SymbolKind.METHOD, name
        # The adapter alone takes geo for a class; once the header goes, the index cannot tell either.
        assert cpp(files["src/geo.cpp"]).definitions[1].kind == SymbolKind.METHOD
        (tmp_path / "p" / "include" / "geo.hpp").unlink()
        index_workspace(tmp_path / "p", store, paths=["include/geo.hpp"])
        row = store._own(
            "SELECT s.kind FROM idx.symbols s JOIN idx.strs q ON q.id=s.qualname_sid WHERE q.s=?", ("geo::length",)
        )
        assert SymbolKind(row[0][0]) == SymbolKind.METHOD
    finally:
        store.close()


def test_a_later_redeclaration_adds_defaults() -> None:
    facts = cpp(
        "void f(int a, int b);\nvoid f(double d) {}\nvoid f(int a, int b = 0);\n"
        "void g() { f(1); }\n"  # f(int, int = 0) fits too: not f(double)
    )
    assert [r.local_target for r in facts.references] == [None]


def test_typedef_pointers_and_static_members() -> None:
    facts = cpp(
        "typedef struct Q { int a; } Q, *QP;\nstruct C { static int s; };\nint C::s = 3;\nconst int N::k = 1;\n"
    )
    d = defs(facts)
    assert d["QP"].kind == SymbolKind.TYPE_ALIAS and "Q~2" not in d
    assert (d["C::s"].kind, d["C::s"].parent_qualname, d["C::s"].name) == (SymbolKind.VARIABLE, "C", "s")
    assert (d["N::k"].kind, d["N::k"].parent_qualname) == (SymbolKind.CONSTANT, "<module>")


def test_deeply_nested_files_are_indexed() -> None:
    deep = "int x = " + "(" * 3000 + "1" + ")" * 3000 + ";\n"
    facts = cpp(deep + "#ifdef A\n" * 600 + "int y;\n" + "#endif\n" * 600 + "int broken( {\n")
    assert facts.parse_errors > 0 and facts.parse_error is not None
    assert "x" in defs(facts)


def test_the_name_fallback_compares_overload_tags(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "a.hpp": "int f(int);\nint f(double);\nint parse(const std::string& s);\n",  # f(double): declared only
            "a.cpp": "int f(int x) { return x; }\nusing namespace std;\nint parse(const string& s) { return 0; }\n",
            "main.cpp": 'int main() { parse("x"); return f(2.0); }\n',
        },
    )
    try:
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:main.cpp:main") and k == "calls"}
    finally:
        store.close()
    # f(int) and the declaration of f(double): ambiguous, not the one definition. parse is spelled two ways:
    # the definition's tag has no declaration, so it is taken for the header's parse.
    assert got == {(f"cpp:a.cpp:parse#{tag('const string&', ')')}", "low")}


def test_an_overload_in_another_file_makes_a_local_pick_low(tmp_path: Path) -> None:
    files = {
        "a.hpp": "void f();\nvoid f(int);\n",
        "a.cpp": '#include "a.hpp"\nvoid f() {}\nvoid f(int) {}\nvoid g() { f(1); }\n',
    }
    store = _index(tmp_path, files)
    try:
        conf = {c for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:a.cpp:g") and k == "calls"}
        assert conf == {"medium"}  # every overload of f is in a.cpp
        (tmp_path / "p" / "b.cpp").write_text("void f(double) {}\n")
        index_workspace(tmp_path / "p", store)
        conf = {c for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:a.cpp:g") and k == "calls"}
        assert conf == {"low"}  # f(double) in b.cpp may be the one
        (tmp_path / "p" / "b.cpp").unlink()
        index_workspace(tmp_path / "p", store, paths=["b.cpp"])
        conf = {c for s, d, k, c in store.edge_snapshot() if s.startswith("cpp:a.cpp:g") and k == "calls"}
        assert conf == {"medium"}
    finally:
        store.close()


def test_a_header_declaration_spelled_another_way_is_no_other_overload(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "a.hpp": "int parse(const std::string& s);\n",
            "a.cpp": (
                '#include "a.hpp"\nusing namespace std;\nint parse(const string& s) { return 0; }\n'
                'int run() { return parse("x"); }\n'
            ),
            "b.hpp": "int other(int);\nint other(double);\n",  # other(double) is another overload
            "b.cpp": "int other(int x) { return x; }\nint go() { return other(1); }\n",
        },
    )
    try:
        conf = {(s.split(":")[2], c) for s, d, k, c in store.edge_snapshot() if k == "calls"}
    finally:
        store.close()
    assert ("run#e706", "medium") in conf and ("go#e706", "low") in conf


def test_a_declared_library_overload_that_fits_is_the_target(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "lib.h": "void log(const char* msg);\nvoid log(const char* msg, int level);\n",  # defined elsewhere
            "util.cpp": "void log(int level) {}\n",
            "main.cpp": '#include "lib.h"\nint main() { log("hi"); return 0; }\n',
        },
    )
    try:
        got = {d for s, d, k, _ in store.edge_snapshot() if s.startswith("cpp:main.cpp:main") and k == "calls"}
    finally:
        store.close()
    # Two declarations without a definition: not one function spelled two ways, so never util.cpp's
    # log(int). The header main.cpp includes declares the overload that fits one argument (ADR-41).
    assert got == {"cpp:lib.h:log#794c"}


def test_declared_library_overloads_make_a_local_pick_low(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "lib.h": "void log(const char* msg);\nvoid log(const char* msg, int level);\n",  # defined elsewhere
            "util.cpp": "void log(int level) {}\nvoid run() { log(1); }\n",
            "one.h": "void note(const char* msg);\n",  # one declaration, one definition: one function
            "one.cpp": 'void note(const std::string& msg) {}\nvoid go() { note("x"); }\n',
        },
    )
    try:
        conf = {(s.split(":")[2], c) for s, d, k, c in store.edge_snapshot() if k == "calls"}
    finally:
        store.close()
    assert ("run#e706", "low") in conf  # either declared log may be the one
    assert ("go#e706", "medium") in conf


def test_a_self_include_is_no_edge(tmp_path: Path) -> None:
    store = _index(tmp_path, {"src/once.h": '#pragma once\n#include "once.h"\nint a();\n'})
    try:
        assert not [e for e in store.edge_snapshot() if e[2] == "imports"]
    finally:
        store.close()


def test_angle_includes_go_through_the_compilation_database(tmp_path: Path) -> None:
    files = {
        "src/util/time.h": "int t();\n",
        "include/geo/vec.hpp": "int w();\n",
        "third/geo/vec.hpp": "int w2();\n",
        "src/a/config.h": "int a();\n",
        "src/b/config.h": "int b();\n",
        "src/main.cpp": (
            "#include <time.h>\n"  # a system header, not src/util/time.h
            "#include <geo/vec.hpp>\n"
            '#include "config.h"\n'  # two files end with it: the include folder decides
        ),
    }
    store = _index(tmp_path, files)
    try:
        got = {d for s, d, k, _ in store.edge_snapshot() if k == "imports"}
        assert got == set()  # without a database: <time.h> is a system header, the others ambiguous
    finally:
        store.close()
    db = [
        {
            "directory": str(tmp_path / "p" / "build"),
            "file": "../src/main.cpp",
            "arguments": [
                "c++",
                "-I../include",
                "-isystem",
                "/usr/include",
                "-iquote",
                "../src/a",
                "-I../src/b",  # config.h is here too: the -iquote folder comes first
                "-c",
                "../src/main.cpp",
            ],
        }
    ]
    (tmp_path / "p" / "build").mkdir()
    (tmp_path / "p" / "build" / "compile_commands.json").write_text(__import__("json").dumps(db))
    store = Store(tmp_path / "data")
    try:
        index_workspace(tmp_path / "p", store)
        got = {d for s, d, k, _ in store.edge_snapshot() if k == "imports"}
        assert got == {"cpp:include/geo/vec.hpp:<module>", "cpp:src/a/config.h:<module>"}
    finally:
        store.close()


def test_compile_database_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.index.cpp_config import CppConfig, is_compile_db, read_cpp_config

    assert read_cpp_config(tmp_path) == CppConfig()
    command = "g++ -Iinclude -I /elsewhere -idirafter gen -iquote src --include-directory third -c a.cpp"
    db = [
        {"directory": str(tmp_path), "file": "a.cpp", "command": command},
        {"directory": str(tmp_path / "sub"), "arguments": ["clang++", "--include-directory=../include"]},
        "junk",
    ]
    (tmp_path / "compile_commands.json").write_text(__import__("json").dumps(db))
    cfg = read_cpp_config(tmp_path)
    assert (cfg.quote, cfg.angle, cfg.database) == (["src"], ["include", "gen", "third"], True)
    assert CppConfig.from_json(cfg.to_json()) == cfg
    # A Windows database keeps its backslashes; a folder on another drive is outside, not an error.
    from codeithax.index.cpp_config import _args

    command = 'cl.exe /c -I"C:\\sdk\\inc" -I include\\win "a b.cpp"'
    assert _args({"command": command}) == ["cl.exe", "/c", "-IC:\\sdk\\inc", "-I", "include\\win", "a b.cpp"]
    posix = 'g++ -DV=\\"1\\" -I/my\\ dir/inc -I"/a b/inc" -c a.cpp'
    assert _args({"command": posix}) == ["g++", '-DV="1"', "-I/my dir/inc", "-I/a b/inc", "-c", "a.cpp"]

    def other_drive(path: str, start: str) -> str:
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr("codeithax.index.cpp_config.os.path.relpath", other_drive)
    assert read_cpp_config(tmp_path) == CppConfig()  # every folder is elsewhere
    assert is_compile_db("compile_commands.json") and is_compile_db("cmake-build-debug/compile_commands.json")
    assert not is_compile_db("vendor/x/compile_commands.json") and not is_compile_db("build/compile_commands.jsonx")


def test_a_changed_compilation_database_forces_a_full_pass(tmp_path: Path) -> None:
    import watchfiles

    from codeithax.index.watcher import Watcher

    root = tmp_path / "p"
    (root / "build").mkdir(parents=True)
    (root / ".gitignore").write_text("build/\n")
    w = Watcher(root, lambda _paths: None)
    db = root / "build" / "compile_commands.json"
    assert w._wanted(watchfiles.Change.modified, str(db))  # though build/ is ignored
    assert w._batch({(watchfiles.Change.modified, str(db))}) is None


def test_c_files_are_indexed_as_cpp(tmp_path: Path) -> None:
    """Plain C sources (ADR-74): functions, structs, calls across files through a header, and main."""
    store = _index(
        tmp_path,
        {
            "src/vec.h": "struct vec { double x, y; };\ndouble vec_dot(const struct vec *a, const struct vec *b);\n",
            "src/vec.c": (
                '#include "vec.h"\n\n'
                "static double sq(double v) { return v * v; }\n\n"
                "double vec_dot(const struct vec *a, const struct vec *b) { return sq(a->x) + a->y * b->y; }\n"
            ),
            "src/main.c": (
                '#include "vec.h"\n\n'
                "int main(void) {\n    struct vec a = {1, 2};\n    return (int)vec_dot(&a, &a);\n}\n"
            ),
            # a C++ keyword used as a C name: a parse error there, but the file is still indexed
            "src/old.c": "int new_count(int new) { return new + 1; }\n\nint other(void) { return 2; }\n",
        },
    )
    try:
        langs = dict(
            store._own("SELECT p.s, f.lang FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid")  # type: ignore[arg-type]
        )
        ids = {str(r[0]) for r in store._own("SELECT s.s FROM idx.symbols sy JOIN idx.strs s ON s.id=sy.sid")}
        edges = {(s, d, k) for s, d, k, _ in store.edge_snapshot()}
        entries = [
            tuple(r) for r in store._own("SELECT s.s, ep.kind FROM idx.entry_points ep JOIN idx.strs s ON s.id=ep.sid")
        ]
    finally:
        store.close()
    assert langs["src/vec.c"] == langs["src/main.c"] == langs["src/old.c"] == "cpp"
    assert "cpp:src/vec.h:vec" in ids
    dot = next(i for i in ids if i.startswith("cpp:src/vec.c:vec_dot"))
    sq = next(i for i in ids if i.startswith("cpp:src/vec.c:sq"))
    main = next(i for i in ids if i.startswith("cpp:src/main.c:main"))
    assert (dot, sq, "calls") in edges
    assert ("cpp:src/main.c:<module>", "cpp:src/vec.h:<module>", "imports") in edges
    assert any(
        s == main and k == "calls" and d.startswith("cpp:src/vec.") and d.split(":")[2].startswith("vec_dot")
        for s, d, k in edges
    )
    assert any(e[0] == main for e in entries), entries
    assert any(i.startswith("cpp:src/old.c:other") for i in ids)


def test_an_index_made_before_c_files_picks_them_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An index built before ``.c`` was read (no ``*.c`` glob) gains the C files on its next pass, as new
    files, so adding the extension needs no schema bump (ADR-74)."""
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.c").write_text("int one(void) { return 1; }\n")
    (root / "src" / "b.cpp").write_text("int two() { return 2; }\n")
    store = Store(tmp_path / "data")
    try:
        globs = CppAdapter.file_globs
        monkeypatch.setattr(CppAdapter, "file_globs", tuple(g for g in globs if g != "*.c"))
        index_workspace(root, store)
        paths = {str(r[0]) for r in store._own("SELECT p.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid")}
        assert paths == {"src/b.cpp"}
        monkeypatch.setattr(CppAdapter, "file_globs", globs)
        index_workspace(root, store)
        paths = {str(r[0]) for r in store._own("SELECT p.s FROM idx.files f JOIN idx.strs p ON p.id=f.path_sid")}
        assert paths == {"src/a.c", "src/b.cpp"}
    finally:
        store.close()


def test_a_c_function_cannot_run_as_a_block() -> None:
    """C is indexed as C++ (ADR-74) but the block runner builds C++ only, and says so for a .c file."""
    from types import SimpleNamespace

    from codeithax.core.errors import CodeIthaxError
    from codeithax.services.blocks import target

    sym = SimpleNamespace(kind="function", lang="cpp", path="src/vec.c", name="vec_dot", qualname="vec_dot#a1")
    ws = SimpleNamespace(store=SimpleNamespace(get_symbol=lambda _id: sym), root=Path("."))
    with pytest.raises(CodeIthaxError, match=r"\.c file \(C\) cannot run as a block"):
        target(ws, "cpp:src/vec.c:vec_dot#a1")  # type: ignore[arg-type]
