"""JavaScript and TypeScript extraction and import resolution (Build Plan Phase 1, IDX-02, IDX-03)."""

from __future__ import annotations

from pathlib import Path

import pytest

from codeithax.core.models import EdgeKind, FileFacts, SymbolKind
from codeithax.index.indexer import index_workspace
from codeithax.lang.javascript.adapter import (
    JavaScriptAdapter,
    TypeScriptAdapter,
    is_test_path,
    module_name,
    specifier_module,
)
from codeithax.store.repo import Store


def ts(src: str, path: str = "src/m.ts") -> FileFacts:
    return TypeScriptAdapter().extract(path, src.encode())


def js(src: str, path: str = "src/m.js") -> FileFacts:
    return JavaScriptAdapter().extract(path, src.encode())


def kinds(facts: FileFacts) -> dict[str, str]:
    return {d.qualname: d.kind.name.lower() for d in facts.definitions}


def test_module_names_and_specifiers() -> None:
    assert module_name("src/geometry.ts") == "/src/geometry"
    assert module_name("src/types.d.ts") == "/src/types"
    assert module_name("src/ui/index.tsx") == "/src/ui"
    assert module_name("index.js") == "/"
    assert specifier_module("src/app.ts", "./geometry.js") == "/src/geometry"
    assert specifier_module("src/app/main.ts", "../ui") == "/src/ui"
    assert specifier_module("src/app.ts", "react") == "react"  # a package, never a workspace path
    assert specifier_module("src/app.ts", "@scope/pkg/sub") == "@scope/pkg/sub"


def test_test_paths() -> None:
    assert is_test_path("src/cart.test.ts") and is_test_path("src/cart.spec.jsx")
    assert is_test_path("src/__tests__/cart.ts") and is_test_path("test/cart.js")
    assert not is_test_path("src/testing.ts") and not is_test_path("src/spec.ts")


def test_typescript_definitions() -> None:
    src = (
        "export interface Shape extends Base { area(): number; }\n"
        "export type Id = string;\n"
        "export enum Color { Red }\n"
        "export const LIMIT = 3, ratio = 0.5;\n"
        "export function over(a: string): void;\n"
        "export function over(a: any) {}\n"
        "export function declared(x: number): number;\n"
        "export const make = (x: number) => new Box(x);\n"
        "namespace NS { export function inner() {} }\n"
        "export abstract class Box {\n"
        "  static create = () => new Box(1);\n"
        "  size = 3;\n"
        "  constructor(n: number) {}\n"
        "  abstract draw(): void;\n"
        "}\n"
        "function outer() { function nested() {} const arrow = () => 1; const local = 2; }\n"
    )
    assert kinds(ts(src)) == {
        "<module>": "module",
        "Shape": "interface",
        "Id": "type_alias",
        "Color": "enum",
        "LIMIT": "constant",
        "ratio": "variable",
        "over": "function",  # the overload signature is not a second symbol
        "declared": "function",  # a signature with no body is the only definition
        "make": "function",
        "NS": "namespace",
        "NS.inner": "function",
        "Box": "class",
        "Box.create": "method",
        "Box.constructor": "method",
        "Box.draw": "method",
        "outer": "function",
        "outer.nested": "function",
        "outer.arrow": "function",
    }
    inherits = [(r.src_qualname, r.name) for r in ts(src).references if r.kind == EdgeKind.INHERITS]
    assert inherits == [("Shape", "Base")]


def test_class_overloads_and_declarations() -> None:
    src = (
        "class C {\n  f(a: string): void;\n  f(a: any) {}\n  g() { this.f(1); }\n}\n"
        "declare class D { m(): void; }\n"
        "declare function h(x: number): void;\n"
        "export declare const K: number;\n"
    )
    facts = ts(src, path="src/m.d.ts")
    assert kinds(facts) == {
        "<module>": "module",
        "C": "class",
        "C.f": "method",  # the overload signature is not a second symbol
        "C.g": "method",
        "D": "class",
        "D.m": "method",  # a signature with no implementation is the definition
        "h": "function",
        "K": "constant",  # an upper-case const
    }
    method = next(d for d in facts.definitions if d.qualname == "C.f")
    assert method.start_line == 3  # the implementation, not the signature
    assert [r.local_target for r in facts.references if r.name == "f"] == ["C.f"]


def test_member_names_make_valid_ids() -> None:
    from codeithax.core.ids import SymbolId, make_id

    src = (
        "class C {\n"
        "  #secret() { helper(); }\n"
        "  'a-b'() {}\n"
        "  'x.y'() {}\n"
        "  0() {}\n"
        "  [Symbol.iterator]() { helper(); }\n"
        "}\n"
        "function helper() {}\n"
    )
    facts = js(src)
    assert [d.qualname for d in facts.definitions if d.parent_qualname == "C"] == ["C.#secret", "C.a-b", "C.0"]
    # The computed member is no symbol; its call belongs to the class.
    assert ("C", "helper") in {(r.src_qualname, r.name) for r in facts.references if r.kind == EdgeKind.CALLS}
    for d in facts.definitions:  # every ID, built as the store builds it, parses back to its parts
        assert SymbolId.parse(make_id("js", "src/m.js", d.qualname)).qualname == d.qualname


def test_default_exports_and_docs() -> None:
    facts = ts("/** Makes boxes. */\nexport default function () {}\n")
    assert [(d.qualname, d.docstring) for d in facts.definitions][1:] == [("default", "Makes boxes.")]
    named = ts("export default class Box {}\n")
    assert [(i.alias, i.module, i.name) for i in named.imports] == [("default", "/src/m", "Box")]
    late = ts("function area() {}\nexport { area as default };\n")
    assert [(i.alias, i.module, i.name) for i in late.imports] == [("default", "/src/m", "area")]


def test_imports_and_reexports() -> None:
    facts = ts(
        'import D, { a as b, c } from "./x.js";\n'
        'import * as ns from "../y";\n'
        'import "./polyfill";\n'
        'export { e, f as g } from "./z";\n'
        'export * from "./all";\n',
        path="src/app/m.ts",
    )
    assert [(i.alias, i.module, i.name) for i in facts.imports] == [
        ("D", "/src/app/x", "default"),
        ("b", "/src/app/x", "a"),
        ("c", "/src/app/x", "c"),
        ("ns", "/src/y", None),
        ("e", "/src/app/z", "e"),
        ("g", "/src/app/z", "f"),
    ]
    imports = [(r.name, r.qualifier) for r in facts.references if r.kind == EdgeKind.IMPORTS]
    assert ("/src/app/polyfill", None) in imports and ("/src/app/all", None) in imports
    assert ("default", "/src/app/x") in imports and ("/src/y", None) in imports


def test_require() -> None:
    facts = js('const fs = require("fs");\nconst { a, b: c } = require("./lib");\nrequire("./side");\n')
    assert [(i.alias, i.module, i.name) for i in facts.imports] == [
        ("fs", "fs", None),
        ("a", "/src/lib", "a"),
        ("c", "/src/lib", "b"),
    ]
    assert ("/src/side", EdgeKind.IMPORTS) in {(r.name, r.kind) for r in facts.references}
    assert not [r for r in facts.references if r.kind == EdgeKind.CALLS]  # require is not a call edge


def test_calls() -> None:
    src = (
        'import * as geo from "./geo";\n'
        "class A extends B.C {\n"
        "  m() { this.n(); super.m(); geo.area(1).toFixed(); make().run(); }\n"
        "  n() {}\n"
        "}\n"
        "function make() { return [1].map((x) => helper(x)); }\n"
        "function helper(x) { return new A(); }\n"
    )
    facts = js(src)
    calls = {
        (r.src_qualname, r.name, r.qualifier, r.local_target) for r in facts.references if r.kind == EdgeKind.CALLS
    }
    assert calls == {
        ("A.m", "n", None, "A.n"),  # this.n(): the class's own method
        ("A.m", "m", None, None),  # super.m(): left to the name fallback
        ("A.m", "area", "geo", None),
        ("A.m", "toFixed", None, None),
        ("A.m", "make", None, "make"),
        ("A.m", "run", None, None),
        ("make", "map", None, None),
        ("make", "helper", None, "helper"),  # a callback's calls belong to the enclosing function
        ("helper", "A", None, "A"),  # new A()
    }
    inherits = [(r.name, r.qualifier) for r in facts.references if r.kind == EdgeKind.INHERITS]
    assert inherits == [("C", "B")]


def test_line_counts_tsx_and_errors() -> None:
    src = (
        "// a comment\n"
        "/* block\n"
        "   comment */\n"
        "\n"
        "const t = `line\n"
        "\n"
        "`; // trailing\n"
        "export const App = () => <div>{t}</div>;\n"
    )
    facts = TypeScriptAdapter().extract("src/App.tsx", src.encode())
    assert (facts.loc_code, facts.loc_comment, facts.loc_blank) == (4, 3, 1)
    assert facts.parse_errors == 0 and "App" in kinds(facts)
    assert ts("/* x */ const a = 1;\n").loc_code == 1  # code after a one-line comment
    assert ts("// Code generated by protoc. DO NOT EDIT.\nexport const A = 1;\n").is_generated
    assert not ts("// Generated by hand.\n").is_generated
    assert js(
        "/*\n * Copyright (c) 2026 Foo.\n *\n * This file was generated by gen.js\n */\nvar a = 1;\n"
    ).is_generated
    assert not js(
        "/* Before you edit, check whether\n   this file is generated by gen.js */\nvar a = 1;\n"
    ).is_generated
    assert js("var a=1;", path="vendor/lib.min.js").is_generated
    assert js("var a=1;" * 1000, path="assets/index-C8zI61lK.js").is_generated  # one long line: minified
    assert not js("var a = 1;\n" * 1000).is_generated
    assert js("function h() {}\n", path="design/components/bundle.js").is_generated  # a tool's output
    assert js("function h() {}\n", path="dist/app.bundle.mjs").is_generated
    assert not js("function h() {}\n", path="src/bundle-size.js").is_generated
    broken = ts("export function (\n")
    assert broken.parse_errors > 0 and broken.parse_error is not None


def _index(tmp_path: Path, files: dict[str, str]) -> Store:
    for rel, text in files.items():
        (tmp_path / "p" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "p" / rel).write_text(text)
    store = Store(tmp_path / "data")
    index_workspace(tmp_path / "p", store)
    return store


@pytest.fixture
def edges(tmp_path: Path) -> set[tuple[str, str, str, str]]:
    store = _index(
        tmp_path,
        {
            "src/geometry.ts": "export function square() {}\nexport function area() {}\n",
            "src/user.test.ts": "export function check() {}\n",
            "src/shapes/index.ts": 'export { square as sq } from "../geometry";\nexport default function make() {}\n',
            "lodash.js": "export function chunk() {}\n",
            "src/app.ts": (
                'import { chunk } from "lodash";\n'  # a package, though a root file is named lodash.js
                'import { square } from "geometry";\n'  # a package: not src/geometry.ts
                'import { test } from "./user";\n'  # no ./user, and never the module ./user.test
                'import make, { sq } from "./shapes";\n'  # a folder's index, a re-export, a default
                "export function run() { chunk(); square(); test(); sq(); make(); }\n"
            ),
        },
    )
    try:
        return {e for e in store.edge_snapshot() if e[0] == "ts:src/app.ts:run"}
    finally:
        store.close()


def test_resolution_through_imports(edges: set[tuple[str, str, str, str]]) -> None:
    assert edges == {
        ("ts:src/app.ts:run", "ts:src/geometry.ts:square", "calls", "medium"),  # sq, re-exported by ./shapes
        ("ts:src/app.ts:run", "ts:src/shapes/index.ts:make", "calls", "medium"),
    }  # chunk and square are packages and test is missing: none of them falls back to a name match


def test_a_module_name_two_files_share(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "src/foo.ts": "export function x() {}\n",
            "src/foo.js": "export function x() {}\n",  # built output next to the source
            "src/foo.d.ts": "export declare function x(): void;\n",
            "src/bar.ts": "export function y() {}\n",
            "src/bar/index.ts": "export function z() {}\n",  # also the module /src/bar
            "src/app.ts": (
                'import { x } from "./foo";\nimport { z } from "./bar";\nexport function run() { x(); z(); }\n'
            ),
        },
    )
    try:
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s == "ts:src/app.ts:run" and k == "calls"}
    finally:
        store.close()
    # The TypeScript source wins over the built and declaration files. Two sources for /src/bar cannot be
    # told apart, so z is left to the name fallback (one symbol z) rather than called a package.
    assert got == {("ts:src/foo.ts:x", "medium"), ("ts:src/bar/index.ts:z", "low")}


def test_module_declarations_rank_below_their_sources(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "src/t.d.mts": "export declare function x(): void;\n",
            "src/t.mjs": "export function x() {}\n",
            "src/t.mts": "export function x() {}\n",
            "src/u.d.cts": "export declare function y(): void;\n",
            "src/u.cjs": "export function y() {}\n",
            "src/app.mts": 'import { x } from "./t";\nimport { y } from "./u";\nexport function run() { x(); y(); }\n',
        },
    )
    try:
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s == "ts:src/app.mts:run" and k == "calls"}
    finally:
        store.close()
    # .mts before .mjs before .d.mts; with no TypeScript source the JavaScript file beats .d.cts.
    assert got == {("ts:src/t.mts:x", "medium"), ("js:src/u.cjs:y", "medium")}


def test_services_list_the_languages() -> None:
    from codeithax.services.core import Services

    services = Services(workers=1)
    try:
        assert {"js", "ts", "py"} <= set(services.langs)
        assert "interface" in services.SYMBOL_KINDS
    finally:
        services.close()


def test_symbol_kinds_are_stable() -> None:
    assert (SymbolKind.INTERFACE, SymbolKind.ENUM, SymbolKind.TYPE_ALIAS, SymbolKind.NAMESPACE) == (13, 14, 15, 16)


def test_follow_ups_in_extraction() -> None:
    from codeithax.core.ids import SymbolId, make_id

    facts = ts(
        "/**\n * Makes boxes.\n * Two lines.\n */\nexport function make() {}\n"
        "namespace A.B { export function f() {} }\n"
        "namespace A { export function g() {} }\n"  # A reopened: one namespace A
        "class C {\n  'x~2'() {}\n  'a:b'() {}\n  'two words'() {}\n  ok() {}\n"
        "  m() { const arrow = () => this.ok(); function plain() { this.ok(); }\n"
        "    [1].map(function () { this.ok(); }); [2].map(() => this.ok()); }\n}\n"
        "function e() {}\n"
        'export { e } from "./z";\n'  # a re-export binds no local e
        "e();\n"
    )
    names = [d.qualname for d in facts.definitions]
    assert {"A", "A.B", "A.B.f", "A.g"} <= set(names) and names.count("A") == 1
    assert [n for n in names if n.startswith("C.")] == ["C.ok", "C.m", "C.m.arrow", "C.m.plain"]
    doc = next(d.docstring for d in facts.definitions if d.qualname == "make")
    assert doc == "Makes boxes.\nTwo lines."
    oks = {(r.src_qualname, r.local_target) for r in facts.references if r.name == "ok"}
    # A `function` has its own `this`, declared or as a callback; an arrow keeps the method's.
    assert oks == {("C.m.arrow", "C.ok"), ("C.m.plain", None), ("C.m", None), ("C.m", "C.ok")}
    assert ("<module>", "e") in {(r.src_qualname, r.local_target) for r in facts.references if r.name == "e"}
    for d in facts.definitions:
        assert SymbolId.parse(make_id("ts", "src/m.ts", d.qualname)).qualname == d.qualname
    assert module_name("src/types.d.mts") == "/src/types"


def test_this_inside_nested_functions_methods_and_classes() -> None:
    facts = ts(
        "class C {\n  ok() {}\n"
        "  m() {\n"
        "    [1].map(() => { function g() { this.ok(); } });\n"  # a declaration inside an arrow
        "    const o = { k() { this.ok(); } };\n"  # an object-literal method
        "    const K = class { z() { this.ok(); } };\n"  # a class expression
        "    this.ok();\n"  # the method's own `this`
        "  }\n"
        "  [Symbol.iterator]() { this.ok(); }\n"  # a computed name: walked from the method node itself
        "  [k] = function () { this.ok(); };\n"  # a computed-name field holding a function: its own this
        "}\n"
    )
    oks = [(r.src_qualname, r.local_target) for r in facts.references if r.name == "ok"]
    assert [t for _q, t in oks].count("C.ok") == 2  # the two methods' own this.ok(), nothing nested
    assert ("C.m", "C.ok") in oks


def test_a_namespace_reopened_after_a_class_of_its_name_stays_one() -> None:
    facts = ts("class A {}\nnamespace A { export function f() {} }\nnamespace A { export function g() {} }\n")
    names = [d.qualname for d in facts.definitions if d.qualname != "<module>"]
    assert names == ["A", "A~2", "A~2.f", "A~2.g"]


def test_require_edge_cases() -> None:
    facts = js('const [first] = require("./list");\nconst name = "x";\nrequire(name);\n')
    assert ("/src/list", EdgeKind.IMPORTS) in {(r.name, r.kind) for r in facts.references}
    assert not [r for r in facts.references if r.kind == EdgeKind.CALLS]  # require(name) is not a call


def test_the_name_fallback_stays_in_one_language(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "tools/helpers.py": "def format_name():\n    pass\n",
            "web/app.ts": "export function run() { format_name(); render(); }\n",
            "web/view.js": "export function render() {}\n",
        },
    )
    try:
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s == "ts:web/app.ts:run" and k == "calls"}
    finally:
        store.close()
    # render is JavaScript, which TypeScript can call; format_name is Python, which it cannot.
    assert got == {("js:web/view.js:render", "low")}


def test_a_generated_file_is_not_bound_by_name(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "web/view.js": "export function render() {}\n",
            "design/bundle.js": "function h() { render(); }\n",  # a tool's bundle: its own render
            "web/app.js": "export function run() { render(); }\n",
        },
    )
    try:
        got = {(s, d) for s, d, k, c in store.edge_snapshot() if k == "calls"}
    finally:
        store.close()
    assert got == {("js:web/app.js:run", "js:web/view.js:render")}


def test_a_namespace_import_of_a_shared_module_name_is_not_a_package(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "src/bar.ts": "export function y() {}\n",
            "src/bar/index.ts": "export function z() {}\n",
            "src/app.ts": 'import * as b from "./bar";\nimport "./bar";\nexport function run() { b.z(); }\n',
        },
    )
    try:
        hows = [row[0] for row in store._own("SELECT how FROM idx.refs WHERE kind=?", (int(EdgeKind.IMPORTS),))]
        got = {(d, c) for s, d, k, c in store.edge_snapshot() if s == "ts:src/app.ts:run"}
    finally:
        store.close()
    assert "external" not in hows  # project code that cannot be told apart is not a package
    assert got == {("ts:src/bar/index.ts:z", "low")}


@pytest.mark.parametrize(
    "change", ["edit", "delete_module", "add_same_module_js", "rename_importer", "add_tsconfig_paths", "add_export"]
)
def test_incremental_equals_full(tmp_path: Path, change: str) -> None:
    """Indexing again after a change gives the same edges as indexing the changed tree from scratch."""
    import shutil

    root = tmp_path / "ts_small"
    shutil.copytree(Path(__file__).parents[1] / "fixtures" / "ts_small", root)
    inc = Store(tmp_path / "inc")
    index_workspace(root, inc)
    src = root / "src"
    if change == "edit":  # square goes away; its callers fall back or stay unresolved
        geo = src / "geometry.ts"
        geo.write_text(geo.read_text().replace("function square(", "function squared("))
    elif change == "delete_module":
        (src / "geometry.ts").unlink()
    elif change == "add_same_module_js":  # a JavaScript file with the same module name ranks below it
        (src / "geometry.js").write_text("export function square(x) { return x; }\nexport const extra = 1;\n")
    elif change == "rename_importer":
        (src / "index.ts").rename(src / "main.ts")
    elif change == "add_tsconfig_paths":
        paths = '{"compilerOptions": {"baseUrl": ".", "paths": {"@geo": ["src/geometry"]}}}'
        (root / "tsconfig.json").write_text(paths)
        (src / "alias.ts").write_text('import { square } from "@geo";\nexport const four = square(2);\n')
    elif change == "add_export":  # util.js now re-exports, and index.ts reads through it
        (src / "util.js").write_text('export { square as sq2 } from "./geometry";\n')
        (src / "use.ts").write_text('import { sq2 } from "./util";\nexport const nine = sq2(3);\n')
    index_workspace(root, inc)
    full = Store(tmp_path / "full")
    index_workspace(root, full)
    try:
        assert inc.edge_snapshot() == full.edge_snapshot()
    finally:
        inc.close()
        full.close()


def test_jsdoc_keeps_markdown_bold() -> None:
    facts = ts("/**\n * Adds.\n * **Fast** path.\n**Bold** without a star.\n */\nexport function add() {}\n")
    assert facts.definitions[-1].docstring == "Adds.\n**Fast** path.\n**Bold** without a star."
    assert ts("/** **One** line. */\nfunction f() {}\n").definitions[-1].docstring == "**One** line."
    assert ts("/**\n ** Double stars.\n ** **Bold**.\n **/\nfunction g() {}\n").definitions[-1].docstring == (
        "Double stars.\n**Bold**."
    )


def _uses(facts: FileFacts) -> set[tuple[str, str, str, str | None, str | None]]:
    return {
        (r.kind.name, r.src_qualname, r.name, r.qualifier, r.local_target)
        for r in facts.references
        if r.kind in (EdgeKind.READS, EdgeKind.WRITES)
    }


def test_reads_and_writes() -> None:
    src = (
        'import * as ns from "./b";\n'
        'import { helper, Config } from "./c";\n'
        "let count = 0;\n"
        "const LIMIT = 10;\n"
        "const state = { n: 0 };\n"
        "function bump(step) {\n"
        "  count += step;\n"  # 7
        "  count++;\n"
        "  state.n = count;\n"  # changing state.n reads state
        "  ns.total = 1;\n"  # 10: through an import the dotted name is kept
        "  const local = ns.value + Config.size + window.innerWidth;\n"  # window: no binding, dropped
        "  [count] = [local];\n"  # 12
        "  return [1].map((c) => c + LIMIT + helper);\n"
        "}\n"
        "function shadow(LIMIT) { return LIMIT; }\n"  # a parameter hides the top-level name
        "function rec() { return rec.cache; }\n"  # a function may read its own name
        "function outer() { let count = 1; function inner() { return count; } }\n"  # a closure hides it too
        "class K { f = count; m() { const x = { count }; for (count of []) {} return this.count; } }\n"
        "count = 3;\n"  # 19: module code writes a top-level name
        "try { } catch (state) { state.n = 1; }\n"  # the catch parameter, not the top-level state
    )
    assert _uses(js(src)) == {
        ("WRITES", "bump", "count", None, "count"),
        ("READS", "bump", "state", None, "state"),
        ("READS", "bump", "count", None, "count"),
        ("WRITES", "bump", "total", "ns", None),
        ("READS", "bump", "value", "ns", None),
        ("READS", "bump", "size", "Config", None),
        ("READS", "bump", "LIMIT", None, "LIMIT"),
        ("READS", "bump", "helper", None, None),  # an import: the import tier binds it
        ("READS", "rec", "rec", None, "rec"),
        ("READS", "K", "count", None, "count"),  # a field initializer belongs to the class
        ("READS", "K.m", "count", None, "count"),  # { count } reads count
        ("WRITES", "K.m", "count", None, "count"),  # for (count of ...) assigns it
        ("WRITES", "<module>", "count", None, "count"),
    }
    lines = sorted(r.line for r in js(src).references if r.kind == EdgeKind.WRITES and r.name == "count")
    assert lines == [7, 8, 12, 18, 19]


def test_a_constant_that_a_method_is_called_on_is_read() -> None:
    src = (
        'import { WORDS, helper } from "./o";\n'
        'import * as conf from "./c";\n'
        "const P = /a/;\n"
        "const fn = () => 1;\n"
        "class K { static make() {} }\n"
        "function f(x, Q) {\n"
        "  P.test(x); WORDS.get(1); conf.TABLE.get(1);\n"
        "  helper.go(); conf.load(); fn.call(); K.make();\n"  # a function, a class or perhaps a module: calls only
        "  JSON.parse(x); Q.go(); x.P.y();\n"  # not of a module here
        "}\n"
        "function g(P) { P.test(1); }\n"  # a parameter hides the top-level name
        "P.test(2);\n"
    )
    facts = js(src)
    # An imported name may be a variable: kept with a mark for the import tier. A namespace (`conf`) is not.
    assert {(r.src_qualname, r.name) for r in facts.references if r.receiver} == {("f", "helper")}
    facts.references = [r for r in facts.references if not r.receiver]
    assert _uses(facts) == {
        ("READS", "f", "P", None, "P"),
        ("READS", "f", "WORDS", None, None),
        ("READS", "f", "TABLE", "conf", None),
        ("READS", "<module>", "P", None, "P"),
    }


def test_reads_and_writes_in_typescript_and_jsx() -> None:
    src = (
        'import { Button } from "./ui";\n'
        "enum Color { Red }\n"
        "let theme: Color = Color.Red;\n"
        "export function App(props: { n: number }) {\n"
        "  theme = Color.Red as Color;\n"  # types are not reads
        "  const { a = theme, b: [c] } = props;\n"
        "  return <Button color={theme}>{props.n + a + c}</Button>;\n"  # the closing tag is not a second read
    )
    facts = TypeScriptAdapter().extract("src/App.tsx", src.encode())
    assert _uses(facts) == {
        ("READS", "<module>", "Color", None, "Color"),
        ("WRITES", "App", "theme", None, "theme"),
        ("READS", "App", "Color", None, "Color"),
        ("READS", "App", "Button", None, None),
        ("READS", "App", "theme", None, "theme"),
    }
    assert sum(r.name == "Button" and r.kind == EdgeKind.READS for r in facts.references) == 1


def test_reads_resolve_through_imports(tmp_path: Path) -> None:
    store = _index(
        tmp_path,
        {
            "src/config.ts": "export const LIMIT = 3;\nexport let hits = 0;\n",
            "src/app.ts": (
                'import * as cfg from "./config";\n'
                'import { LIMIT } from "./config";\n'
                'import { VERSION } from "lodash";\n'  # a package: no edge, and no name fallback
                "export const VERSION2 = 1;\n"
                "export function run() { cfg.hits = cfg.LIMIT + LIMIT + VERSION; }\n"
            ),
        },
    )
    try:
        got = {e for e in store.edge_snapshot() if e[0] == "ts:src/app.ts:run"}
    finally:
        store.close()
    assert got == {
        ("ts:src/app.ts:run", "ts:src/config.ts:LIMIT", "reads", "medium"),
        ("ts:src/app.ts:run", "ts:src/config.ts:hits", "writes", "medium"),
    }


@pytest.mark.parametrize(
    ("src", "owner"),
    [
        ("[1].map(function (a = make()) {})", "g"),  # a callback's default value
        ("[1].map((a = make()) => a)", "g"),
        ("[1].map((x) => { const { a = make() } = x; })", "g"),  # a destructuring default
        ("class K { [make()]() {} }", "g.K"),  # a computed method name
    ],
)
def test_binding_patterns_still_walk_their_default_values(src: str, owner: str) -> None:
    facts = js(f"function make() {{}}\nfunction g() {{ {src}; }}\n")
    calls = {(r.src_qualname, r.local_target) for r in facts.references if r.kind == EdgeKind.CALLS}
    assert (owner, "make") in calls


def test_defaults_and_computed_names_at_the_top_level() -> None:
    facts = js(
        "function make() {}\nfunction h(a = make(), { b = LIM } = {}) {}\nclass K { [make()]() {} }\nconst LIM = 1;\n"
    )
    got = {(r.kind.name, r.src_qualname, r.name) for r in facts.references if r.kind != EdgeKind.IMPORTS}
    assert got == {("CALLS", "h", "make"), ("READS", "h", "LIM"), ("CALLS", "K", "make")}


@pytest.mark.parametrize(
    "src",
    [
        "const x = 1;\nnamespace N { const x = 2; export function f() { return x; } }\n",  # a namespace's own x
        "let x = 1;\nfunction f() { enum x { R } return x.R; }\n",  # an enum declared in the function
        "let x = 1;\nfunction f() { import x = require('z'); return x; }\n",  # an import alias in it
        "const x = 1;\nfunction f() { namespace x {} return x; }\n",
    ],
)
def test_typescript_declarations_inside_hide_a_top_level_name(src: str) -> None:
    assert not [r for r in ts(src).references if r.kind == EdgeKind.READS]


def test_a_lowercase_jsx_tag_is_an_element_not_a_name() -> None:
    src = "const div = 1;\nconst Div = 2;\nfunction f() { return <div><Div /></div>; }\n"
    facts = TypeScriptAdapter().extract("src/m.tsx", src.encode())
    assert _uses(facts) == {("READS", "f", "Div", None, "Div")}


def test_destructuring_defaults_in_a_body_are_walked() -> None:
    facts = js(
        "const T = 1;\nfunction make() {}\nfunction f(p) { const { a = T, b = make() } = p; }\nconst [c = T] = [];\n"
    )
    got = {(r.kind.name, r.src_qualname, r.name) for r in facts.references if r.kind != EdgeKind.IMPORTS}
    assert got == {("READS", "f", "T"), ("CALLS", "f", "make"), ("READS", "<module>", "T")}
