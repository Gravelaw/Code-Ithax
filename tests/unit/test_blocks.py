"""Inner blocks and their block paths (NOTE-01, ADR-49)."""

from __future__ import annotations

from codeithax.lang.blocks import blocks


def _paths(
    lang: str, path: str, src: str, start: int, end: int, inner: tuple[tuple[int, int, int], ...] = ()
) -> list[tuple[str, int, int]]:
    return [(b.path, b.start_line, b.end_line) for b in blocks(lang, path, src.encode(), start, end, 0, inner)]


def test_python_blocks_count_per_kind_and_parent_and_skip_nested_functions() -> None:
    src = (
        "@dec\n"  # 1
        "def f(x):\n"
        "    if x:\n"  # 3
        "        for i in x:\n"
        "            if i: pass\n"  # 5
        "        if 1:\n"
        "            pass\n"  # 7
        "    else:\n"
        "        while 0: pass\n"  # 9
        "    def g():\n"
        "        if 2: pass\n"  # 11
        "    with o: pass\n"
        "    try:\n"  # 13
        "        pass\n"
        "    except E:\n"  # 15
        "        pass\n"
    )
    assert _paths("py", "a.py", src, 1, 16, inner=((10, 4, 11),)) == [
        ("if[1]", 3, 9),
        ("if[1]/for[1]", 4, 5),
        ("if[1]/for[1]/if[1]", 5, 5),
        ("if[1]/if[1]", 6, 7),
        ("if[1]/while[1]", 9, 9),
        ("with[1]", 12, 12),
        ("try[1]", 13, 16),
    ]
    assert _paths("py", "a.py", src, 10, 11) == [("if[1]", 11, 11)]  # g's own blocks
    assert _paths("py", "a.py", src, 2, 5) == []  # no symbol has those lines


def test_js_ts_and_cpp_blocks() -> None:
    js = "function f(a){\n if(a){ for (const x of a){} }\n const g = () => { if (1) {} };\n switch(a){}\n}\n"
    assert _paths("js", "a.js", js, 1, 5, inner=((3, 1, 3),)) == [  # g is a symbol of its own
        ("if[1]", 2, 2),
        ("if[1]/for[1]", 2, 2),
        ("switch[1]", 4, 4),
    ]
    callback = "function f(xs){\n xs.forEach(x => { if (x) {} });\n describe('d', function () { for (;;) {} });\n}\n"
    assert _paths("js", "a.js", callback, 1, 4) == [("if[1]", 2, 2), ("for[1]", 3, 3)]  # anonymous: f's own
    cpp_lambda = "void f(){\n auto g = [](){ if (1) {} };\n}\n"
    assert _paths("cpp", "a.cpp", cpp_lambda, 1, 3) == [("if[1]", 2, 2)]
    ts = "class C {\n  m(a: number): void {\n    do { a-- } while (a)\n    for (const k in o) {}\n  }\n}\n"
    assert _paths("ts", "a.ts", ts, 2, 5) == [("do[1]", 3, 3), ("for[1]", 4, 4)]
    tsx = "function V(p: P) {\n  if (p.x) { return <b/> }\n  return <i/>\n}\n"
    assert _paths("ts", "a.tsx", tsx, 1, 4) == [("if[1]", 2, 2)]
    cpp = "int f(int a){\n if(a){ for(;;){} }\n for (auto x : v) {}\n try {} catch (...) {}\n return 0;\n}\n"
    assert _paths("cpp", "a.cpp", cpp, 1, 6) == [
        ("if[1]", 2, 2),
        ("if[1]/for[1]", 2, 2),
        ("for[1]", 3, 3),
        ("try[1]", 4, 4),
    ]


def test_of_two_symbols_on_one_line_the_one_asked_for() -> None:
    js = "function a(){ for(;;){} } function b(){ if (x) {} }\n"
    assert _blocks_at("js", js, 0) == [("for[1]", 1, 1)]
    assert _blocks_at("js", js, js.index("function b")) == [("if[1]", 1, 1)]
    cpp = "struct S {\n  int a() { if (x) {} return 1; } int b() { while (y) {} return 2; }\n};\n"
    assert _blocks_at("cpp", cpp, cpp.splitlines()[1].index("int b"), line=2) == [("while[1]", 2, 2)]


def _blocks_at(lang: str, src: str, col: int, line: int = 1) -> list[tuple[str, int, int]]:
    return [(b.path, b.start_line, b.end_line) for b in blocks(lang, f"a.{lang}", src.encode(), line, line, col)]


def test_an_anonymous_callback_after_a_nested_symbol_on_its_line_is_the_outer_symbols() -> None:
    js = "function f(xs){\n const g = () => 1; xs.forEach(x => { if (x) {} })\n}\n"
    assert _paths("js", "a.js", js, 1, 3, inner=((2, 1, 2),)) == [("if[1]", 2, 2)]


def test_block_text_has_the_same_line_ends_on_every_platform() -> None:
    lf = "def f(x):\n    if x:\n        pass\n"
    crlf = lf.replace("\n", "\r\n")
    texts = [blocks("py", "a.py", s.encode(), 1, 3)[0].text for s in (lf, crlf)]
    assert texts == ["if x:\n        pass"] * 2
