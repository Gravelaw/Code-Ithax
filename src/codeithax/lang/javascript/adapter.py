"""JavaScript and TypeScript adapters: structural extraction with tree-sitter (Build Plan, Phase 1).

Definitions: functions, classes, methods, module constants and variables, and in TypeScript interfaces,
type aliases, enums and namespaces. References: calls and ``new``, ``extends`` and ``implements``,
imports (ES modules, ``export ... from`` and CommonJS ``require``), and reads of and writes to names
that resolve: a top-level name of the file, or a name an import binds. A relative import names a file by its
workspace path (``./geometry.js`` from ``src/index.ts`` is the module ``/src/geometry``), so the import
tier binds it the way it binds a Python module; any other specifier is a package, which stays external.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from pathlib import Path

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser, Query, QueryCursor

from codeithax.core.models import Definition, EdgeKind, FileFacts, ImportFact, Reference, SymbolKind
from codeithax.lang.base import SubProject
from codeithax.lang.common import _body_hash, _count_errors, _count_lines, _first_error, _text, generated_comments
from codeithax.lang.entries import js_entries, js_request, js_serves

_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_TEXT = {lang: Query(lang, "(comment) @comment (template_string) @string") for lang in (_JS, _TS, _TSX)}
# A file a bundler or design tool wrote, under its usual name: built, not written by hand.
_BUNDLES = frozenset({"bundle.js", "bundle.mjs", "bundle.cjs"})
_EXTENSIONS = (".d.ts", ".d.mts", ".d.cts", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_MEMBER = re.compile(r"#?[\w$][\w$-]*")  # a member name safe in a symbol ID: no '.', '~', ':', '/' or space

_FUNCTIONS = frozenset({"function_declaration", "generator_function_declaration"})
_FUNCTION_VALUES = frozenset({"arrow_function", "function_expression", "function", "generator_function"})
# Nodes that bind their own `this` inside a body that is walked for calls.
_OWN_THIS = frozenset(
    {
        *("function_expression", "function", "generator_function", "function_declaration"),
        *("generator_function_declaration", "method_definition", "class", "class_declaration"),
    }
)
_CLASSES = frozenset({"class_declaration", "abstract_class_declaration"})
_TYPES = {
    "interface_declaration": SymbolKind.INTERFACE,
    "type_alias_declaration": SymbolKind.TYPE_ALIAS,
    "enum_declaration": SymbolKind.ENUM,
}
# Not walked for calls: types say nothing about calls, and imports are read by _import.
_NOT_WALKED = frozenset({*_TYPES, "type_annotation", "type_arguments", "import_statement", "jsx_closing_element"})
# Nodes that bind names: only these fields of theirs are walked as uses, and their binding patterns
# (a parameter list, a declared name) only for the default values in them (_defaults).
_WALK_ONLY = {
    **dict.fromkeys(_OWN_THIS - {"class", "class_declaration"}, ("body",)),
    "arrow_function": ("body",),
    "variable_declarator": ("value",),
    "catch_clause": ("body",),
}
_PATTERNS = {
    **dict.fromkeys(_OWN_THIS - {"class", "class_declaration"}, ("parameters",)),
    "arrow_function": ("parameters",),
    "variable_declarator": ("name",),
    "catch_clause": ("parameter",),
}
_BINDS = frozenset({"enum_declaration", "internal_module"})  # TypeScript declarations that bind a value
_JSX_TAGS = frozenset({"jsx_opening_element", "jsx_self_closing_element"})


def _defaults(node: Node | None, out: list[Node]) -> list[Node]:
    """The expressions a binding pattern evaluates: default values (``a = make()``) and computed keys."""
    if node is None:
        return out
    t = node.type
    if t in {"assignment_pattern", "object_assignment_pattern"}:
        _defaults(node.child_by_field_name("left"), out)
        right = node.child_by_field_name("right")
        if right is not None:
            out.append(right)
    elif t in {"required_parameter", "optional_parameter"}:
        _defaults(node.child_by_field_name("pattern"), out)
        value = node.child_by_field_name("value")
        if value is not None:
            out.append(value)
    elif t == "pair_pattern":
        key = node.child_by_field_name("key")
        if key is not None and key.type == "computed_property_name":
            out.append(key)
        _defaults(node.child_by_field_name("value"), out)
    elif t in {"object_pattern", "array_pattern", "rest_pattern", "formal_parameters"}:
        for c in node.named_children:
            _defaults(c, out)
    return out


_UPDATES = frozenset({"assignment_expression", "augmented_assignment_expression", "update_expression"})


def _pattern_names(node: Node | None, out: set[str]) -> None:
    """The names a binding pattern binds: ``x``, ``{a, b: c = 1}``, ``[d, ...e]`` or a parameter."""
    if node is None:
        return
    t = node.type
    if t in {"identifier", "shorthand_property_identifier_pattern"}:
        out.add(_text(node))
    elif t in {"assignment_pattern", "object_assignment_pattern"}:
        _pattern_names(node.child_by_field_name("left") or node.named_children[0], out)
    elif t in {"required_parameter", "optional_parameter"}:
        _pattern_names(node.child_by_field_name("pattern"), out)
    elif t == "pair_pattern":
        _pattern_names(node.child_by_field_name("value"), out)
    elif t in {"object_pattern", "array_pattern", "rest_pattern", "formal_parameters"}:
        for c in node.named_children:
            _pattern_names(c, out)


def _bound(node: Node) -> set[str]:
    """Every name bound anywhere in ``node``: parameters, declarations, function and class names and
    ``catch`` parameters, nested blocks and callbacks included. A use of one of them anywhere in the
    owner is taken as local, which can miss an edge but never makes a wrong one."""
    names: set[str] = set()
    stack = [node]
    while stack:
        n = stack.pop()
        t = n.type
        if t == "variable_declarator":
            _pattern_names(n.child_by_field_name("name"), names)
        elif t == "catch_clause":
            _pattern_names(n.child_by_field_name("parameter"), names)
        elif t == "for_in_statement" and n.child_by_field_name("kind") is not None:
            _pattern_names(n.child_by_field_name("left"), names)
        elif t == "formal_parameters" or (t == "arrow_function" and n.child_by_field_name("parameter")):
            _pattern_names(n if t == "formal_parameters" else n.child_by_field_name("parameter"), names)
        if (t in _OWN_THIS or t in _CLASSES or t in _BINDS) and n is not node:  # a function may use its name
            name = n.child_by_field_name("name")
            if name is not None and name.type in {"identifier", "type_identifier"}:
                names.add(_text(name))
            elif name is not None and t == "internal_module":  # namespace A.B binds A
                names.add(_text(name).split(".")[0])
        elif t == "import_require_clause" and n.named_children:  # import x = require("y")
            names.add(_text(n.named_children[0]))
        stack.extend(n.named_children)
    return names


def module_name(path: str) -> str:
    """The module a file is: its workspace path without the extension, with a leading slash so it never
    equals a package name. An ``index`` file is its folder: ``src/ui/index.ts`` is ``/src/ui``."""
    for ext in _EXTENSIONS:
        if path.endswith(ext):
            path = path[: -len(ext)]
            break
    if path == "index" or path.endswith("/index"):
        path = path[:-5].rstrip("/")
    return "/" + path


def specifier_module(importer: str, spec: str) -> str:
    """The module an import specifier names, seen from the importing file: a relative one is a workspace
    path, anything else a package name."""
    if spec not in {".", ".."} and not spec.startswith(("./", "../")):
        return spec
    target = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
    return module_name("" if target == "." else target)


def is_test_path(path: str) -> bool:
    """A file of tests by the usual Jest, Vitest and Mocha layouts: ``*.test.*``, ``*.spec.*``, or any
    file under a ``__tests__``, ``test`` or ``tests`` folder."""
    *folders, name = path.split("/")
    parts = name.split(".")
    return any(p in {"test", "spec"} for p in parts[1:-1]) or any(f in {"__tests__", "test", "tests"} for f in folders)


def _string(node: Node | None) -> str | None:
    """The text of a string literal, or None for anything else."""
    if node is None or node.type != "string":
        return None
    return "".join(_text(c) for c in node.named_children if c.type == "string_fragment")


def _member_name(key: Node | None) -> str:
    """A class member's name as written (``area``, ``#secret``, ``"a-b"`` without quotes, ``0``), or ""
    for a computed one (``[Symbol.iterator]``) or one with a character that means something in an ID
    (``.`` reads as nesting, ``~`` as a duplicate's suffix, ``:`` as a separator)."""
    if key is None:
        return ""
    name = (_string(key) if key.type == "string" else _text(key)) or ""
    if key.type not in {"property_identifier", "private_property_identifier", "number", "string"}:
        return ""
    return name if _MEMBER.fullmatch(name) else ""


def _jsdoc(comment: str) -> str:
    """The text of a ``/** ... */`` comment, without the markers and the ``*`` that starts each line."""
    lines = comment.removeprefix("/**").removesuffix("*/").splitlines()
    return "\n".join(_LEAD_STAR.sub("", line.strip()).strip() for line in lines).strip()


# The ``*`` (or ``**`` before a space) that starts a JSDoc line, but not the first of ``**bold**`` on a
# line written without one.
_LEAD_STAR = re.compile(r"^\*\*(?=\s|$)|^\*(?!\*)")


def _dotted(node: Node | None) -> str | None:
    """``a``, ``a.b.c`` (also TypeScript ``ns.Type``) or ``this``; None for anything computed."""
    if node is None:
        return None
    if node.type in {"identifier", "type_identifier", "property_identifier", "this"}:
        return _text(node)
    if node.type == "member_expression":
        obj = _dotted(node.child_by_field_name("object"))
        prop = node.child_by_field_name("property")
        return f"{obj}.{_text(prop)}" if obj is not None and prop is not None else None
    if node.type == "nested_type_identifier":
        return _text(node)
    if node.type == "generic_type":
        return _dotted(node.child_by_field_name("name") or node.named_children[0])
    return None


class _Extractor:
    def __init__(self, path: str, src: bytes, lang_id: str, lang: Language) -> None:
        self.path, self.src, self.lang = path, src, lang
        self.module = module_name(path)
        self.facts = FileFacts(path=path, lang=lang_id)
        self._seen: Counter[str] = Counter()
        self._module_names: dict[str, str] = {}
        self._receivers: set[int] = set()  # ids of the reads of what a method is called on
        self._class_members: dict[str, dict[str, str]] = {}
        self._namespaces: dict[str, str] = {}  # requested namespace qualname -> the one defined
        self._local_aliases: set[str] = set()  # names this file's imports bind
        self._locals: dict[str, frozenset[str]] = {}  # function or class qualname -> names local to it
        self._functions: set[str] = set()

    def run(self, root: Node) -> FileFacts:
        self.facts.definitions.append(
            Definition("<module>", Path(self.path).name.split(".")[0], SymbolKind.MODULE, 1, root.end_point[0] + 1)
        )
        self._block(root, None, None, "<module>")
        self._resolve_locals()
        self.facts.parse_errors = _count_errors(root)
        self.facts.parse_error = _first_error(root)
        counts = _count_lines(root, self.src, _TEXT[self.lang])
        self.facts.loc_code, self.facts.loc_comment, self.facts.loc_blank = counts
        self.facts.is_test_file = is_test_path(self.path)
        minified = len(self.src) > 4096 and len(self.src) > 500 * (self.src.count(b"\n") + 1)  # a built bundle
        self.facts.is_generated = (
            minified
            or self.path.endswith((".min.js", ".min.mjs", ".min.cjs"))
            or self.path.rsplit("/", 1)[-1] in _BUNDLES
            or self.path.endswith((".bundle.js", ".bundle.mjs", ".bundle.cjs"))
            or generated_comments(QueryCursor(_TEXT[self.lang]).captures(root).get("comment", []))
        )
        js_entries(root, self.facts)
        return self.facts

    # -- definitions ---------------------------------------------------------------
    def _define(
        self, node: Node, outer: Node, name: str, kind: SymbolKind, parent_q: str | None, signature: str | None
    ) -> str:
        qual = f"{parent_q}.{name}" if parent_q else name
        self._seen[qual] += 1
        if self._seen[qual] > 1:
            qual = f"{qual}~{self._seen[qual]}"  # ADR-16
        prev = outer.prev_named_sibling
        doc = _text(prev) if prev is not None and prev.type == "comment" and _text(prev).startswith("/**") else None
        self.facts.definitions.append(
            Definition(
                qualname=qual,
                name=name,
                kind=kind,
                start_line=outer.start_point[0] + 1,
                end_line=outer.end_point[0] + 1,
                start_col=outer.start_point[1],
                end_col=outer.end_point[1],
                parent_qualname=parent_q or "<module>",
                signature=signature,
                docstring=_jsdoc(doc) if doc else None,
                body_hash=_body_hash(node),
                is_test=False,
            )
        )
        if parent_q is None:
            self._module_names.setdefault(name, qual)
        return qual

    def _block(self, node: Node, parent_q: str | None, class_q: str | None, owner_q: str) -> None:
        """The statements of a module, namespace or function body."""
        statements = [
            (c.child_by_field_name("declaration") or c) if c.type == "export_statement" else c
            for c in node.named_children
        ]
        implemented = {_text(c.child_by_field_name("name")) for c in statements if c.type in _FUNCTIONS}
        for child in node.named_children:
            stmt = child
            if child.type == "export_statement":
                stmt = child.child_by_field_name("declaration") or child
                self._export(child, parent_q, owner_q)
                if stmt is child:
                    continue
            if stmt.type == "ambient_declaration" and stmt.named_children:  # `declare class D {}` (.d.ts)
                stmt = stmt.named_children[0]
            if stmt.type == "expression_statement" and stmt.named_child_count == 1:
                stmt = stmt.named_children[0] if stmt.named_children[0].type == "internal_module" else stmt
            t = stmt.type
            name = _text(stmt.child_by_field_name("name"))
            if t == "import_statement":
                self._import(stmt)
            elif t in _FUNCTIONS and name:  # a `function` has its own `this`, unlike an arrow function
                self._function(stmt, child, name, parent_q, None, SymbolKind.FUNCTION)
            elif t == "function_signature" and name and name not in implemented:
                self._define(stmt, child, name, SymbolKind.FUNCTION, parent_q, _text(stmt)[:200])
            elif t in _CLASSES and name:
                self._class(stmt, child, name, parent_q)
            elif t in _TYPES and name:
                qual = self._define(stmt, child, name, _TYPES[t], parent_q, _text(stmt)[:200].split("{")[0].strip())
                for clause in stmt.named_children:
                    if clause.type == "extends_type_clause":
                        for base in clause.named_children:
                            self._ref(base, EdgeKind.INHERITS, qual)
            elif t == "internal_module" and name:
                ns = parent_q
                for part in name.split("."):  # `namespace A.B {}` is B inside A; a namespace may be reopened
                    inner = f"{ns}.{part}" if ns else part
                    if inner not in self._namespaces:  # after a class or function `A`, it is defined as `A~2`
                        self._namespaces[inner] = self._define(
                            stmt, child, part, SymbolKind.NAMESPACE, ns, f"namespace {name}"
                        )
                    ns = self._namespaces[inner]
                body = stmt.child_by_field_name("body")
                if body is not None and ns is not None:
                    # A name declared in the namespace hides a top-level one in it (its functions inherit it).
                    self._locals[ns] = self._locals.get(ns, frozenset()) | self._locals.get(parent_q or "", frozenset())
                    self._locals[ns] |= _bound(body)
                    self._block(body, ns, None, ns)
            elif t in {"lexical_declaration", "variable_declaration"}:
                for decl in stmt.named_children:
                    if decl.type == "variable_declarator":
                        self._declarator(decl, child, stmt, parent_q, class_q, owner_q)
            else:
                self._calls(stmt, owner_q, class_q)

    def _declarator(
        self, decl: Node, outer: Node, stmt: Node, parent_q: str | None, class_q: str | None, owner_q: str
    ) -> None:
        target, value = decl.child_by_field_name("name"), decl.child_by_field_name("value")
        name = _text(target) if target is not None and target.type == "identifier" else ""
        if value is not None and self._require(target, value):
            return
        if name and value is not None and value.type in _FUNCTION_VALUES:
            this_q = class_q if value.type == "arrow_function" else None  # only an arrow keeps the outer `this`
            self._function(value, outer, name, parent_q, this_q, SymbolKind.FUNCTION)
            return
        if name and value is not None and value.type == "class":
            self._class(value, outer, name, parent_q)
            return
        if name and owner_q == (parent_q or "<module>") and (parent_q is None or parent_q in self._namespaces.values()):
            const = stmt.type == "lexical_declaration" and _text(stmt).startswith("const")
            kind = SymbolKind.CONSTANT if const and name.isupper() else SymbolKind.VARIABLE
            self._define(decl, outer, name, kind, parent_q, _text(decl)[:200])
        if value is not None:
            self._calls(value, owner_q, class_q)
        for default in _defaults(target, []):  # const { a = make() } = p
            self._calls(default, owner_q, class_q)

    def _function(
        self, fn: Node, outer: Node, name: str, parent_q: str | None, class_q: str | None, kind: SymbolKind
    ) -> str:
        params = fn.child_by_field_name("parameters") or fn.child_by_field_name("parameter")
        ret = fn.child_by_field_name("return_type")
        qual = self._define(fn, outer, name, kind, parent_q, f"{name}{_text(params)}{_text(ret)}"[:200])
        # A nested function sees the names of the functions around it.
        self._locals[qual] = self._locals.get(parent_q or "", frozenset()) | _bound(fn)
        self._functions.add(qual)
        for default in _defaults(params, []):
            self._calls(default, qual, class_q)
        body = fn.child_by_field_name("body")
        if body is not None and body.type == "statement_block":
            self._block(body, qual, class_q, qual)
        elif body is not None:
            self._calls(body, qual, class_q)  # an arrow function's expression body
        return qual

    def _class(self, node: Node, outer: Node, name: str, parent_q: str | None) -> None:
        qual = self._define(node, outer, name, SymbolKind.CLASS, parent_q, f"class {name}")
        self._locals[qual] = self._locals.get(parent_q or "", frozenset())
        members = self._class_members.setdefault(qual, {})
        for part in node.named_children:
            if part.type != "class_heritage":
                continue
            for clause in part.named_children:  # JavaScript: the base itself; TypeScript: the clauses
                bases = clause.named_children if clause.type in {"extends_clause", "implements_clause"} else [clause]
                for base in bases:
                    if base.type != "type_arguments":
                        self._ref(base, EdgeKind.INHERITS, qual)
        body = node.child_by_field_name("body")
        parts = body.named_children if body is not None else []
        # An overload signature followed by its implementation is not a second symbol (as in _block).
        implemented = {_member_name(m.child_by_field_name("name")) for m in parts if m.type == "method_definition"}
        for m in parts:
            key = m.child_by_field_name("name") or m.child_by_field_name("property")
            value = m.child_by_field_name("value")
            mname = _member_name(key)
            if m.type == "method_definition" and mname:
                members.setdefault(mname, self._function(m, m, mname, qual, qual, SymbolKind.METHOD))
            elif m.type in {"abstract_method_signature", "method_signature"} and mname and mname not in implemented:
                members.setdefault(mname, self._define(m, m, mname, SymbolKind.METHOD, qual, _text(m)[:200]))
            elif value is not None and value.type in _FUNCTION_VALUES and mname:
                members.setdefault(mname, self._function(value, m, mname, qual, qual, SymbolKind.METHOD))
            elif value is not None:
                self._calls(value, qual, qual)
            elif m.type in {"class_static_block", "method_definition"}:  # a computed name: not a symbol
                self._calls(m, qual, qual)

    # -- imports and exports ---------------------------------------------------------
    def _imports(self, alias: str, module: str, name: str | None, line: int, local: bool = True) -> None:
        """An import binding, and its IMPORTS reference. ``local`` is False for a re-export
        (``export { e } from "./z"``), which binds no name in this file."""
        self.facts.imports.append(ImportFact(alias, module, name, line))
        if local:
            self._local_aliases.add(alias)
        if name is None:
            self.facts.references.append(Reference("<module>", module, EdgeKind.IMPORTS, line))
        else:
            self.facts.references.append(Reference("<module>", name, EdgeKind.IMPORTS, line, 0, None, None, module))

    def _import(self, stmt: Node) -> None:
        spec = _string(stmt.child_by_field_name("source"))
        if spec is None:
            return
        module, line = specifier_module(self.path, spec), stmt.start_point[0] + 1
        clause = next((c for c in stmt.named_children if c.type == "import_clause"), None)
        if clause is None:  # import "./polyfill": run for its effects
            self.facts.references.append(Reference("<module>", module, EdgeKind.IMPORTS, line))
            return
        for part in clause.named_children:
            if part.type == "identifier":
                self._imports(_text(part), module, "default", line)
            elif part.type == "namespace_import" and part.named_children:
                self._imports(_text(part.named_children[0]), module, None, line)
            elif part.type == "named_imports":
                for spec_node in part.named_children:
                    name = _text(spec_node.child_by_field_name("name"))
                    alias = _text(spec_node.child_by_field_name("alias")) or name
                    if name:
                        self._imports(alias, module, name, line)

    def _export(self, stmt: Node, parent_q: str | None, owner_q: str) -> None:
        """Bindings an export statement adds: re-exports (``export { a as b } from "./x"``), and the
        file's default export as a binding of its own module, so ``import D from`` can follow it."""
        line = stmt.start_point[0] + 1
        spec = _string(stmt.child_by_field_name("source"))
        source = specifier_module(self.path, spec) if spec is not None else None
        decl, value = stmt.child_by_field_name("declaration"), stmt.child_by_field_name("value")
        default = any(c.type == "default" for c in stmt.children)
        for clause in stmt.named_children:
            if clause.type == "export_clause":
                for s in clause.named_children:
                    name = _text(s.child_by_field_name("name"))
                    alias = _text(s.child_by_field_name("alias")) or name
                    if source is not None:
                        self._imports(alias, source, name, line, local=False)
                    elif alias != name:  # export { area as default }
                        self.facts.imports.append(ImportFact(alias, self.module, name, line))
        if source is not None and not any(c.type == "export_clause" for c in stmt.named_children):
            self.facts.references.append(Reference("<module>", source, EdgeKind.IMPORTS, line))  # export *
        if not default or parent_q is not None:
            return
        if decl is not None and _text(decl.child_by_field_name("name")):
            self.facts.imports.append(ImportFact("default", self.module, _text(decl.child_by_field_name("name")), line))
        elif value is not None and value.type == "identifier":
            self.facts.imports.append(ImportFact("default", self.module, _text(value), line))
        elif value is not None and value.type in _FUNCTION_VALUES:
            self._function(value, stmt, "default", None, None, SymbolKind.FUNCTION)
        elif value is not None and value.type == "class":
            self._class(value, stmt, "default", None)
        elif value is not None:
            self._calls(value, owner_q, None)

    def _require(self, target: Node | None, value: Node) -> bool:
        """``const x = require("./x")`` and ``const { a, b: c } = require("./x")``."""
        fn, args = value.child_by_field_name("function"), value.child_by_field_name("arguments")
        if value.type != "call_expression" or _text(fn) != "require" or args is None or not args.named_children:
            return False
        spec = _string(args.named_children[0])
        if spec is None or target is None:
            return False
        module, line = specifier_module(self.path, spec), value.start_point[0] + 1
        if target.type == "identifier":
            self._imports(_text(target), module, None, line)
        elif target.type != "object_pattern":  # const [a] = require("x"): the module, with no binding
            self.facts.references.append(Reference("<module>", module, EdgeKind.IMPORTS, line))
        for p in target.named_children if target.type == "object_pattern" else []:
            if p.type == "shorthand_property_identifier_pattern":
                self._imports(_text(p), module, _text(p), line)
            elif p.type == "pair_pattern":
                key, alias = p.child_by_field_name("key"), p.child_by_field_name("value")
                if alias is not None and alias.type == "identifier":
                    self._imports(_text(alias), module, _text(key), line)
        return True

    # -- references ----------------------------------------------------------------
    def _ref(
        self,
        node: Node,
        kind: EdgeKind,
        owner_q: str,
        args: str | None = None,
        at: Node | None = None,
        dotted: str | None = None,
    ) -> None:
        dotted = dotted or _dotted(node)
        if dotted is None or dotted == "this":
            return
        qualifier, _, name = dotted.rpartition(".")
        line, col = (at or node).start_point[0] + 1, (at or node).start_point[1]
        self.facts.references.append(Reference(owner_q, name, kind, line, col, args, None, qualifier or None))

    def _calls(self, node: Node, owner_q: str, class_q: str | None) -> None:
        """Calls, ``new``, reads and writes in an expression or statement, nested functions included: a
        callback is not a symbol, so its references belong to the owner. Reads and writes are kept only
        when they can resolve (``_resolve_locals``); a name bound in the owner hides a top-level one."""
        refs = self.facts.references
        hidden = self._locals.get(owner_q, frozenset())
        if owner_q not in self._functions:  # module code or a class field: _bound(fn) has not seen it
            hidden = hidden | _bound(node)

        def use(target: Node, kind: EdgeKind) -> bool:
            """A name or a dotted name, read or written; False when it is computed. Through an import
            the whole dotted name is kept, so ``ns.count`` can resolve in the module ``ns`` names;
            otherwise it is the object that is used, and changing ``state.n`` reads ``state``."""
            dotted = _dotted(target)
            if dotted is None:
                return False
            root, _, rest = dotted.partition(".")
            if root in hidden or root == "this":
                return True
            if rest and root not in self._local_aliases:
                kind, dotted = EdgeKind.READS, root
            self._ref(target, kind, owner_q, None, target, dotted)
            return True

        def write(target: Node, this_q: str | None) -> None:
            """An assignment target: a name, a dotted name, or a pattern of them."""
            t = target.type
            if t in {"object_pattern", "array_pattern", "rest_pattern"}:
                for c in target.named_children:
                    write(c, this_q)
            elif t in {"assignment_pattern", "object_assignment_pattern"}:
                left, right = target.child_by_field_name("left"), target.child_by_field_name("right")
                if left is not None:
                    write(left, this_q)
                if right is not None:
                    stack.append((right, this_q))  # a default value is read
            elif t == "pair_pattern":
                value = target.child_by_field_name("value")
                if value is not None:
                    write(value, this_q)
            elif t == "shorthand_property_identifier_pattern":
                if _text(target) not in hidden:
                    self._ref(target, EdgeKind.WRITES, owner_q, None, None, _text(target))
            elif not use(target, EdgeKind.WRITES):
                stack.append((target, this_q))  # list[i] = v reads list and i

        stack: list[tuple[Node, str | None]] = [(node, class_q)]
        while stack:
            n, this_q = stack.pop()
            if n.type in _OWN_THIS and (n is not node or n.type != "method_definition"):
                # A `function`, method or class has its own `this`; an arrow keeps the outer one. The one
                # exception is a method _class walks from its own node (a computed name): its `this` is
                # the class.
                this_q = None
            if n.type in _NOT_WALKED:
                continue
            kids = list(n.named_children)
            if n.type in _WALK_ONLY:
                kids = [c for c in (n.child_by_field_name(f) for f in _WALK_ONLY[n.type]) if c is not None]
                for f in _PATTERNS[n.type]:
                    kids.extend(_defaults(n.child_by_field_name(f), []))
                name = n.child_by_field_name("name")
                if name is not None and name.type == "computed_property_name":  # class K { [make()]() {} }
                    kids.append(name)
            elif n.type in {"class", "class_declaration"}:
                kids = [c for c in kids if c != n.child_by_field_name("name")]
            elif n.type in {"identifier", "shorthand_property_identifier"}:
                intrinsic = n.parent is not None and n.parent.type in _JSX_TAGS and _text(n)[:1].islower()
                if _text(n) not in hidden and not intrinsic:  # <div> is an element, not a name
                    self._ref(n, EdgeKind.READS, owner_q, None, None, _text(n))
                continue
            elif n.type == "member_expression":
                if use(n, EdgeKind.READS):
                    continue
                kids = [c for c in kids if c != n.child_by_field_name("property")]
            elif n.type in _UPDATES:
                target = n.child_by_field_name("left") or n.child_by_field_name("argument")
                if target is not None:
                    kids = [c for c in kids if c != target]
                    write(target, this_q)
            elif n.type == "for_in_statement":
                left = n.child_by_field_name("left")
                kids = [c for c in kids if c != left]
                if left is not None and n.child_by_field_name("kind") is None:
                    write(left, this_q)  # for (x of xs) assigns to an existing x
            if n.type in {"call_expression", "new_expression"}:
                fn = n.child_by_field_name("function") or n.child_by_field_name("constructor")
                args = n.child_by_field_name("arguments")
                arg_text = " ".join(_text(args).split())[:200] if args is not None else None
                spec = _string(args.named_children[0]) if args is not None and args.named_children else None
                line, col = n.start_point[0] + 1, n.start_point[1]
                asked = js_request(n) if n.type == "call_expression" else None
                obj = fn.child_by_field_name("object") if fn is not None and fn.type == "member_expression" else None
                if fn is not None and fn.type == "identifier" and _text(fn) == "require":
                    if spec is not None:  # require(name) with a computed name: neither a call nor an import
                        refs.append(Reference(owner_q, specifier_module(self.path, spec), EdgeKind.IMPORTS, line, col))
                elif fn is not None and fn.type == "identifier":
                    refs.append(Reference(owner_q, _text(fn), EdgeKind.CALLS, line, col, arg_text))
                    refs[-1].request = asked if _text(fn) not in hidden else None
                elif obj is not None and fn is not None:
                    attr = _text(fn.child_by_field_name("property"))
                    call = Reference(owner_q, attr, EdgeKind.CALLS, line, col, arg_text)
                    if obj.type == "this" and this_q is not None:
                        call.local_target = f"__member__:{this_q}:{attr}"
                    elif obj.type != "super":
                        call.qualifier = _dotted(obj)
                    call.request = asked
                    refs.append(call)
                    if _dotted(obj) is None:
                        stack.append((obj, this_q))  # a computed object: `make().run()` calls make too
                    elif use(obj, EdgeKind.READS):
                        self._receivers.add(id(refs[-1]))  # kept for a constant: `PATTERN.test(...)`
                elif fn is not None:
                    stack.append((fn, this_q))
                kids = [args] if args is not None else []
            stack.extend((k, this_q) for k in reversed(kids))

    def _resolve_locals(self) -> None:
        aliases = self._local_aliases
        named = {i.alias for i in self.facts.imports if i.name}  # not `import * as ns`

        values = {d.qualname for d in self.facts.definitions if d.kind in (SymbolKind.VARIABLE, SymbolKind.CONSTANT)}

        def constant(r: Reference) -> bool:
            """Whether what a method is called on is a module's constant or variable: one of this file, or an
            imported name in capitals (another may be a module or a class, whose use the call shows: the import
            tier tells)."""
            if r.qualifier is None and r.name in self._module_names and r.name not in aliases:
                return self._module_names[r.name] in values
            return r.name.isupper()

        def resolvable(r: Reference) -> bool:
            if r.kind not in (EdgeKind.READS, EdgeKind.WRITES):
                return True
            if id(r) in self._receivers and not constant(r):
                r.receiver = r.qualifier is None and r.name in named
                return r.receiver
            if r.qualifier:
                return r.qualifier.split(".")[0] in aliases
            return r.name in self._module_names or r.name in aliases

        self.facts.references = [r for r in self.facts.references if resolvable(r)]
        serves = js_serves(self.facts)
        for r in self.facts.references:
            own = r.name == "fetch" and r.qualifier is None and ("fetch" in self._module_names or "fetch" in aliases)
            if serves or own:  # a `fetch` of this file, or an imported one, may do anything
                r.request = None
            if r.local_target and r.local_target.startswith("__member__:"):
                _, cls, attr = r.local_target.split(":", 2)
                r.local_target = self._class_members.get(cls, {}).get(attr)
            elif (
                r.local_target is None and r.qualifier is None and r.kind != EdgeKind.IMPORTS and r.name not in aliases
            ):
                r.local_target = self._module_names.get(r.name)


class JavaScriptAdapter:
    lang_id: str = "js"
    file_globs: tuple[str, ...] = ("*.js", "*.jsx", "*.mjs", "*.cjs")
    _language = _JS

    def __init__(self) -> None:
        self._parser = Parser(self._language)

    def detect_projects(self, root: Path) -> list[SubProject]:
        return [SubProject(root=root, name=root.name, kind="node")] if (root / "package.json").exists() else []

    def extract(self, path: str, src: bytes) -> FileFacts:
        return _Extractor(path, src, self.lang_id, self._language).run(self._parser.parse(src).root_node)


class TypeScriptAdapter(JavaScriptAdapter):
    lang_id: str = "ts"
    file_globs: tuple[str, ...] = ("*.ts", "*.tsx", "*.mts", "*.cts")
    _language = _TS

    def detect_projects(self, root: Path) -> list[SubProject]:  # package.json is the JavaScript adapter's
        return [SubProject(root=root, name=root.name, kind="typescript")] if (root / "tsconfig.json").exists() else []

    def __init__(self) -> None:
        super().__init__()
        self._tsx = Parser(_TSX)

    def extract(self, path: str, src: bytes) -> FileFacts:
        if path.endswith(".tsx"):
            return _Extractor(path, src, self.lang_id, _TSX).run(self._tsx.parse(src).root_node)
        return super().extract(path, src)
