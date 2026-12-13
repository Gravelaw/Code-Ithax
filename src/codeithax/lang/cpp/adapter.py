"""C++ adapter: structural extraction with tree-sitter (Build Plan, Phase 1; ADR-29).

Definitions: namespaces, classes, structs and unions, enums, type aliases, functions and methods
(constructors, destructors and operators included; a template is the declaration it wraps), and
namespace-scope variables and constants. Qualified names use ``::`` (``geo::Vec3::dot``). Every
function and method has an overload tag, a hash of its parameter types and qualifiers, so overloads get
IDs of their own, and a declaration in a header has the same qualified name and tag as its definition in
a source file.

A function declared and defined in one file is one symbol, the definition; an out-of-line definition
(``double Vec3::dot(...) const {}``) of a class in the same file is that class's method. A declaration
with no definition in the file is a symbol with no body fingerprint (``body_hash`` is None), which the
name fallback passes over when a definition with the same qualified name exists (ADR-29).

References: calls (``f()``, ``ns::f()``, ``obj.f()``, ``p->f()``, ``this->f()``), ``new``, base classes
and ``#include``. Calls are resolved in the file by C++ scope rules: the enclosing class and namespaces
from the inside out, with the names ``using`` declarations and directives bring in, and among overloads
the one whose parameter count fits the arguments. A call the file cannot bind keeps where it is looked up
for the C++ scope tier, which looks in the files the file includes (``index/cpp_scope.py``, ADR-41). Calls into
``std`` are never project code and are not recorded. An include is named as written (``geo/vec.hpp`` or
``<vector>``); the import tier binds it to a project file (``index/resolver.py``).

Plain C sources (``.c``) are read with the same grammar and stored as language ``cpp``, as ``.h`` headers
already are (ADR-74). A C name that is a C++ keyword (``new``, ``class``, ``this``) is a parse error there;
the rest of the file still gives its facts.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import tree_sitter_cpp
from tree_sitter import Language, Node, Parser, Query, QueryCursor

from codeithax.core.ids import overload_tag
from codeithax.core.models import Definition, EdgeKind, FileFacts, Reference, SymbolKind
from codeithax.lang.base import SubProject
from codeithax.lang.common import GENERATED_MARK, _body_hash, _count_errors, _count_lines, _first_error, _text
from codeithax.lang.entries import cpp_entries

_CPP = Language(tree_sitter_cpp.language())
_TEXT = Query(_CPP, "(comment) @comment (raw_string_literal) @string")
HEADER_EXTENSIONS = (".h", ".hh", ".hpp", ".hxx", ".h++", ".ipp", ".inl", ".tpp", ".tcc")
SOURCE_EXTENSIONS = (".cpp", ".cc", ".cxx", ".c++", ".c")  # C is read as C++ (ADR-74)
_CLASSES = {
    "class_specifier": SymbolKind.CLASS,
    "struct_specifier": SymbolKind.STRUCT,
    "union_specifier": SymbolKind.STRUCT,
}
_TRANSPARENT = frozenset({"preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif", "preproc_elifdef"})
_WRAPPERS = frozenset({"pointer_declarator", "reference_declarator", "attributed_declarator"})
_IGNORED = frozenset({"comment", "access_specifier", "friend_declaration", "static_assert_declaration"})
_COMPILE_DB = "compile_commands.json"


def is_test_path(path: str) -> bool:
    """A file of tests by the usual GoogleTest and Catch2 layouts: ``*_test.cpp``, ``*_unittest.cc``,
    ``test_*.cpp``, or any file under a ``test``, ``tests`` or ``unittests`` folder."""
    *folders, name = path.split("/")
    stem = name.split(".")[0]
    return (
        stem.startswith("test_")
        or stem.endswith(("_test", "_tests", "_unittest"))
        or any(f in {"test", "tests", "unittests"} for f in folders)
    )


def find_compile_commands(root: Path) -> Path | None:
    """The compilation database: ``compile_commands.json`` at the root or in a build folder one level
    down (``build``, ``build-*``, ``out``, ``cmake-build-*``), the places CMake and Bear write it."""
    if (root / _COMPILE_DB).is_file():
        return root / _COMPILE_DB
    try:
        folders = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return None
    for p in folders:
        if (p.name in {"build", "out"} or p.name.startswith(("build-", "cmake-build-"))) and (
            p / _COMPILE_DB
        ).is_file():
            return p / _COMPILE_DB
    return None


def _squeeze(text: str) -> str:
    """Whitespace collapsed, and dropped next to punctuation: ``const Vec3 &`` is ``const Vec3&``."""
    text = " ".join(text.split())
    return re.sub(r" (?=[^\w\s])|(?<=[^\w\s]) ", "", text)


def _name_parts(node: Node | None) -> list[str] | None:
    """The parts of a declarator's name: ``Vec3::dot`` is ``["Vec3", "dot"]``, a destructor ``~Vec3``,
    an operator ``operator+``; template arguments are dropped. None for anything else."""
    if node is None:
        return None
    t = node.type
    if t in {"identifier", "field_identifier", "type_identifier", "namespace_identifier"}:
        return [_text(node)]
    if t == "destructor_name":
        return ["~" + _text(node.named_children[0])] if node.named_children else None
    if t == "operator_name":
        return [_squeeze(_text(node))]
    if t == "parenthesized_declarator":  # int (max)(int, int): parentheses keep a macro away
        return _name_parts(node.named_children[0]) if node.named_children else None
    if t in {"template_function", "template_type", "template_method"}:
        return _name_parts(node.child_by_field_name("name"))
    if t == "qualified_identifier":
        scope, name = node.child_by_field_name("scope"), node.child_by_field_name("name")
        head = _name_parts(scope) if scope is not None else []  # `::f` names the global f
        tail = _name_parts(name)
        return head + tail if head is not None and tail is not None else None
    return None


def _join(*parts: str | None) -> str:
    return "::".join(p for p in parts if p)


@dataclass(slots=True)
class _Callable:
    key: str
    least: int  # arguments it may need: lower when a declaration we cannot see may give defaults
    most: int | None  # arguments it takes; None when variadic
    defined: bool  # False for a declaration: it stops the scope lookup but is not a local target
    needs: int  # arguments it needs by the defaults this file shows
    field: bool = False  # a data member: a call through it is not a call of a function


def _drop_top_cv(t: str) -> str:
    """A parameter type without its top-level ``const`` or ``volatile``, which is not part of the
    function's type: ``const int`` and ``int* const`` are ``int`` and ``int*``; ``const int*`` and
    ``const Vec3&`` keep theirs."""
    outer = t
    while (inner := re.sub(r"<[^<>]*>", "", outer)) != outer:  # template arguments do not count
        outer = inner
    if not re.search(r"[*&\[(]", outer):
        return " ".join(w for w in t.split(" ") if w not in {"const", "volatile"}) or t
    m = re.fullmatch(r"(.*[*])(?:const|volatile| )+", t)
    return m.group(1) if m and not re.search(r"[&\[(]", outer[outer.rfind("*") :]) else t


def _params(fdecl: Node) -> tuple[list[str], int, int | None]:
    """Parameter types, as written without names or defaults, then the cv and ref qualifiers; and how
    many arguments the function needs and takes."""
    types: list[str] = []
    least, variadic, ellipsis = 0, False, False
    params = fdecl.child_by_field_name("parameters")
    for p in params.children if params is not None else []:
        if p.type == "...":  # f(const char* fmt, ...): part of the signature, so of the tag
            variadic = ellipsis = True
            continue
        if not p.is_named or p.type == "comment":
            continue
        raw = p.text or b""
        cut = [(0, len(raw))]
        default = p.child_by_field_name("default_value")
        if default is not None:
            eq = raw.rfind(b"=", 0, default.start_byte - p.start_byte)
            cut = [(0, eq if eq >= 0 else default.start_byte - p.start_byte)]
        else:
            least += 1
        ident = p.child_by_field_name("declarator")
        while ident is not None and ident.type != "identifier":
            ident = ident.child_by_field_name("declarator") or next(
                (c for c in ident.named_children if c.type.endswith(("declarator", "identifier"))), None
            )
        if ident is not None:
            s, e = ident.start_byte - p.start_byte, ident.end_byte - p.start_byte
            cut = [(a, min(b, s)) for a, b in cut] + [(e, b) for a, b in cut if b > e]
        types.append(_drop_top_cv(_squeeze(b"".join(raw[a:b] for a, b in cut).decode("utf-8", "replace"))))
        if p.type == "variadic_parameter_declaration":
            variadic = True
            least -= 1
    if types == ["void"]:
        types, least = [], 0
    quals = [_text(c) for c in fdecl.children if c.type in {"type_qualifier", "ref_qualifier"}]
    most = None if variadic else len(types)
    return [*types, *(["..."] if ellipsis else []), ")", *quals], least, most


def _function_declarator(node: Node | None) -> Node | None:
    """The function declarator inside a declarator (``*f()``, ``&f()``), or None for a variable."""
    while node is not None:
        if node.type in {"function_declarator", "operator_cast"}:
            return node
        if node.type == "qualified_identifier":  # A::operator bool() const
            name = node.child_by_field_name("name")
            while name is not None and name.type == "qualified_identifier":
                name = name.child_by_field_name("name")
            return node if name is not None and name.type == "operator_cast" else None
        if node.type not in _WRAPPERS:
            return None
        node = node.child_by_field_name("declarator") or next(
            (c for c in node.named_children if "declarator" in c.type), None
        )
    return None


def _decl_name(node: Node | None) -> str:
    """A variable's or data member's name (``x``, ``*x``, ``x[4]``, ``x = 1``, a function pointer
    ``(*x)(int)``), or "" for anything else."""
    while node is not None and node.type not in {"identifier", "field_identifier"}:
        if node.type == "function_declarator" and not _is_pointer(node):
            return ""
        if node.type not in {*_WRAPPERS, "init_declarator", "array_declarator", "function_declarator"} | {
            "parenthesized_declarator"
        }:
            return ""
        node = node.child_by_field_name("declarator") or next(
            (c for c in node.named_children if c.type.endswith("identifier") or "declarator" in c.type), None
        )
    return _text(node)


def _is_pointer(fdecl: Node) -> bool:
    """Whether a function declarator declares a function pointer variable (``void (*cb)(int)``)."""
    node = fdecl.child_by_field_name("declarator")
    if node is None or node.type != "parenthesized_declarator":
        return False
    pointer = False  # `int (max)(int, int)` only guards a name from macros: a function, not a pointer
    while node is not None and node.type in {*_WRAPPERS, "parenthesized_declarator"}:
        pointer = pointer or node.type in {"pointer_declarator", "reference_declarator"}
        node = next((c for c in node.named_children if c.type.endswith("identifier") or "declarator" in c.type), None)
    return pointer and node is not None and node.type in {"identifier", "field_identifier"}


def _locals(item: Node) -> frozenset[str]:
    """Names a function binds anywhere in it: parameters (its lambdas' too), local variables and
    range-for variables. A call to one of them (a lambda, a callable parameter) is not a call of a
    function with that name outside. Conservative, as in the JavaScript adapter: a name bound anywhere
    in the function hides the outer one in all of it."""
    found: set[str] = set()
    stack = [item]
    while stack:
        n = stack.pop()
        t = n.type
        if t in {"parameter_declaration", "optional_parameter_declaration", "variadic_parameter_declaration"}:
            found.add(_decl_name(n.child_by_field_name("declarator")))
        elif t in {"declaration", "for_range_loop", "condition_clause"}:
            for i, d in enumerate(n.children):
                if n.field_name_for_child(i) == "declarator":
                    found.add(_decl_name(d))
        elif t == "structured_binding_declarator":
            found.update(_text(c) for c in n.named_children if c.type == "identifier")
        stack.extend(n.named_children)
    return frozenset(found - {""})


def _doc(outer: Node) -> str | None:
    """The ``///``, ``//!`` or ``/** */`` comments just above a definition, without their markers."""
    lines: list[str] = []
    prev = outer.prev_named_sibling
    row = outer.start_point[0]
    while prev is not None and prev.type == "comment" and prev.end_point[0] >= row - 1:
        text = _text(prev)
        if not text.startswith(("///", "//!", "/**")):
            break
        lines.insert(0, text)
        row, prev = prev.start_point[0], prev.prev_named_sibling
    if not lines:
        return None
    body = "\n".join(lines).removeprefix("/**").removesuffix("*/")
    return "\n".join(ln.strip().lstrip("/!*").strip() for ln in body.splitlines()).strip() or None


class _Extractor:
    def __init__(self, path: str, src: bytes) -> None:
        self.path, self.src = path, src
        self.facts = FileFacts(path=path, lang="cpp")
        self._collect = False  # the first pass only learns which classes and definitions the file has
        self._seen: Counter[str] = Counter()
        self._bodies: set[str] = set()  # keys of functions defined with a body
        self._declared: dict[str, int] = {}  # keys of functions declared in the file: fewest arguments they take
        self._based: set[str] = set()  # classes with a base class: lookup cannot see all their members
        self._classes: set[str] = set()
        self._namespaces: set[str] = set()
        self._opened: set[str] = set()  # namespaces already defined (a namespace may be reopened)
        self._names: dict[str, list[_Callable]] = {}
        # `using` in a namespace (by its name, "" for the file) or a function (by its key): for each,
        # whether it is a directive (`using namespace a;`) and the name as written.
        self._usings: dict[str, list[tuple[bool, str]]] = {}
        # Each call or base, with the scope its name is looked up from and its argument count.
        self._pending: list[tuple[Reference, str, int]] = []

    def run(self, root: Node) -> FileFacts:
        self._collect = True
        self._block(root, None, None)
        self._collect, self._seen, self._opened = False, Counter(), set()
        self.facts.definitions.append(
            Definition("<module>", Path(self.path).name, SymbolKind.MODULE, 1, root.end_point[0] + 1)
        )
        self._block(root, None, None)
        self._resolve_locals()
        self.facts.parse_errors = _count_errors(root)
        self.facts.parse_error = _first_error(root)
        counts = _count_lines(root, self.src, _TEXT)
        self.facts.loc_code, self.facts.loc_comment, self.facts.loc_blank = counts
        self.facts.is_test_file = is_test_path(self.path)
        name = self.path.rsplit("/", 1)[-1]
        self.facts.is_generated = (
            name.endswith((".pb.h", ".pb.cc"))
            or name.startswith("moc_")
            or any(
                c.start_byte < 1024 and GENERATED_MARK.search(c.text or b"")
                for c in QueryCursor(_TEXT).captures(root).get("comment", [])
            )
        )
        cpp_entries(self.facts)
        return self.facts

    # -- definitions ---------------------------------------------------------------
    def _define(
        self,
        node: Node,
        outer: Node,
        qual: str,
        kind: SymbolKind,
        parent: str | None,
        signature: str,
        overload: str | None = None,
        arity: tuple[int, int | None, int] = (0, None, 0),
        body: bool = True,
        name: str = "",
    ) -> str:
        tag = f"#{overload}" if overload else ""
        base, name = qual, name or qual.rsplit("::", 1)[-1]
        if self._collect and not body:
            least = self._declared.get(qual + tag)
            self._declared[qual + tag] = arity[0] if least is None else min(least, arity[0])
            return qual + tag  # the first pass counts only definitions, as the second does once it skips these
        self._seen[qual + tag] += 1
        if self._seen[qual + tag] > 1:
            qual = f"{qual}~{self._seen[qual + tag]}"  # ADR-16
        key = qual + tag
        if self._collect:
            if body:
                self._bodies.add(key)
            return key
        # A declaration hides outer names like a definition, but a call is bound only to a definition; one
        # that finds a declaration is left to the name fallback (ADR-29).
        self._names.setdefault(base, []).append(_Callable(key, arity[0], arity[1], body, arity[2]))
        self.facts.definitions.append(
            Definition(
                qualname=qual,
                name=name,
                kind=kind,
                start_line=outer.start_point[0] + 1,
                end_line=outer.end_point[0] + 1,
                start_col=outer.start_point[1],
                end_col=outer.end_point[1],
                parent_qualname=parent or "<module>",
                signature=" ".join(signature.split())[:200],
                docstring=_doc(outer),
                body_hash=_body_hash(node) if body else None,
                overload=overload,
                arity=(arity[2], arity[1]) if overload else None,
            )
        )
        return key

    def _items(self, node: Node) -> list[Node]:
        """The declarations in a block, through ``#if`` and ``#ifdef`` sections (not their conditions)."""
        out: list[Node] = []
        for i, child in enumerate(node.children):
            if not child.is_named or node.field_name_for_child(i) == "condition":
                continue
            out.extend(self._items(child) if child.type in _TRANSPARENT else [child])
        return out

    def _block(self, node: Node, scope: str | None, cls: str | None) -> None:
        """The declarations of a file, namespace, ``extern "C"`` block or class body."""
        for item in self._items(node):
            self._item(item, item, scope, cls)

    def _item(self, item: Node, outer: Node, scope: str | None, cls: str | None) -> None:
        t = item.type
        if t == "template_declaration":
            inner = [c for c in item.named_children if c.type != "template_parameter_list"]
            if inner:
                self._item(inner[-1], outer, scope, cls)
        elif t == "preproc_include":
            self._include(item)
        elif t == "namespace_definition":
            self._namespace(item, outer, scope)
        elif t == "linkage_specification":
            body = item.child_by_field_name("body")
            if body is not None and body.type == "declaration_list":
                self._block(body, scope, cls)
            elif body is not None:
                self._item(body, outer, scope, cls)
        elif t == "function_definition":
            self._function(item, outer, scope, cls)
        elif t in {"declaration", "field_declaration"}:
            self._declaration(item, outer, scope, cls)
        elif t in _CLASSES or t == "enum_specifier":
            self._type(item, outer, scope)
        elif t == "type_definition":
            kind = item.child_by_field_name("type")
            tag_name = ""  # typedef struct S {...} S; names the struct once
            if kind is not None and (kind.type in _CLASSES or kind.type == "enum_specifier"):
                self._type(kind, kind, scope)
                tag_name = (_name_parts(kind.child_by_field_name("name")) or [""])[-1]
            for i, d in enumerate(item.children):
                while d.type in _WRAPPERS or d.type == "array_declarator":  # typedef struct Q {...} Q, *QP;
                    d = d.child_by_field_name("declarator") or d.named_children[-1]
                named = item.field_name_for_child(i) == "declarator" and d.type == "type_identifier"
                if named and _text(d) != tag_name:
                    self._define(item, outer, _join(scope, _text(d)), SymbolKind.TYPE_ALIAS, scope, _text(item))
        elif t == "using_declaration":
            # in a class it names a base's members; a `using` of the standard library names no project code
            if cls is None and not self._collect and self._using(item, scope or ""):
                self.facts.using_scopes.append(scope or "")
        elif t == "alias_declaration":
            name = _text(item.child_by_field_name("name"))
            if name:
                self._define(item, outer, _join(scope, name), SymbolKind.TYPE_ALIAS, scope, _text(item))
        elif t not in _IGNORED and not t.startswith("preproc_") and not self._collect:
            self._calls(item, scope or "<module>", scope or "")

    def _namespace(self, item: Node, outer: Node, scope: str | None) -> None:
        name = item.child_by_field_name("name")
        parts = [_text(c) for c in name.named_children] if name is not None and name.named_children else [_text(name)]
        ns = scope
        for part in [p for p in parts if p] if name is not None else []:  # anonymous: its names stay outside
            inner = _join(ns, part)
            self._namespaces.add(inner)
            if inner not in self._opened:
                self._opened.add(inner)
                self._define(item, outer, inner, SymbolKind.NAMESPACE, ns, f"namespace {_text(name)}")
            ns = inner
        body = item.child_by_field_name("body")
        if body is not None:
            self._block(body, ns, None)

    def _type(self, node: Node, outer: Node, scope: str | None) -> None:
        """A class, struct, union or enum with a body; a forward declaration is not a symbol."""
        parts, body = _name_parts(node.child_by_field_name("name")), node.child_by_field_name("body")
        if not parts or body is None:
            return
        qual = _join(scope, *parts)
        container = _join(scope, *parts[:-1])
        parent = container if container in self._classes or container in self._namespaces else scope
        if node.type == "enum_specifier":
            self._define(node, outer, qual, SymbolKind.ENUM, parent, _text(node).split("{")[0])
            return
        key = self._define(node, outer, qual, _CLASSES[node.type], parent, _text(node).split("{")[0])
        self._classes.update({qual, key})  # a second class with one name (#if branches) is S~2
        if any(c.type == "base_class_clause" for c in node.named_children):
            self._based.update({qual, key})
        for clause in node.named_children if not self._collect else []:
            if clause.type != "base_class_clause":
                continue
            for base in clause.named_children:
                bparts = _name_parts(base)
                if bparts and bparts[0] != "std":  # the standard library is never project code
                    ref = Reference(key, bparts[-1], EdgeKind.INHERITS, base.start_point[0] + 1, base.start_point[1])
                    ref.qualifier = _join(*bparts[:-1]) or None
                    self.facts.references.append(ref)
                    self._pending.append((ref, container, 0))
        self._block(body, key, key)

    def _function(self, item: Node, outer: Node, scope: str | None, cls: str | None) -> None:
        fdecl = _function_declarator(item.child_by_field_name("declarator"))
        key = self._callable(item, outer, fdecl, scope, cls, body=True) if fdecl is not None else None
        if key is None:
            if not self._collect:
                self._calls(item, scope or "<module>", scope or "")
            return
        if self._collect:
            return
        qual = key.split("#")[0]
        container = qual.rsplit("::", 1)[0] if "::" in qual else ""
        local = _locals(item)
        stack = [item]
        while stack:  # `using` inside the function counts for all of it, like its local names
            n = stack.pop()
            if n.type == "using_declaration":
                self._using(n, key)
            elif n.type not in {"class_specifier", "struct_specifier", "union_specifier"}:
                stack.extend(n.named_children)
        for i, part in enumerate(item.children):
            if part.is_named and item.field_name_for_child(i) not in {"type", "declarator"}:
                self._calls(part, key, container, local)

    def _callable(
        self, item: Node, outer: Node, fdecl: Node, scope: str | None, cls: str | None, body: bool
    ) -> str | None:
        """Define a function or method; returns its key, or None when it has no name we can use."""
        prefix: list[str] = []
        while fdecl.type == "qualified_identifier":  # A::operator bool() const
            prefix += _name_parts(fdecl.child_by_field_name("scope")) or []
            fdecl = fdecl.child_by_field_name("name") or fdecl
        if fdecl.type == "operator_cast":  # operator int() const
            cast = _squeeze(f"operator {_text(fdecl.child_by_field_name('type'))}")
            parts: list[str] | None = [*prefix, cast]
            fdecl = fdecl.child_by_field_name("declarator") or fdecl
        else:
            parts = _name_parts(fdecl.child_by_field_name("declarator"))
        if not parts:
            return None
        types, least, most = _params(fdecl)
        tag = overload_tag(types)
        qual = _join(scope, *parts)
        if len(parts) > 1:  # an out-of-line definition: Vec3::dot, geo::length
            container = _join(scope, *parts[:-1])
            known = container in self._classes or container in self._namespaces
            parent = container if known else scope
            # A container the file does not define is taken for a class; the store settles it (ADR-29).
            kind = SymbolKind.FUNCTION if container in self._namespaces else SymbolKind.METHOD
        else:
            parent, kind = scope, SymbolKind.METHOD if cls else SymbolKind.FUNCTION
        if not body and (f"{qual}#{tag}" in self._bodies or self._seen[f"{qual}#{tag}"]):
            return None  # declared again, or defined, in this file: one symbol
        start = item.child_by_field_name("body")
        sig = _text(item)[: start.start_byte - item.start_byte] if start is not None else _text(item).rstrip(";")
        needs = least
        if not body and not self._collect and f"{qual}#{tag}" in self._declared:
            least = needs = min(least, self._declared[f"{qual}#{tag}"])  # a later redeclaration may add defaults
        if body and not cls:
            # Default arguments may be on a declaration: one in this file, or one we cannot see (a header).
            declared = self._declared.get(f"{qual}#{tag}")
            needs = least if declared is None else min(least, declared)
            least = 0 if declared is None else needs
        return self._define(item, outer, qual, kind, parent, sig, tag, (least, most, needs), body, parts[-1])

    def _declaration(self, item: Node, outer: Node, scope: str | None, cls: str | None) -> None:
        kind = item.child_by_field_name("type")
        if kind is not None and (kind.type in _CLASSES or kind.type == "enum_specifier"):
            self._type(kind, kind if item.child_by_field_name("declarator") else outer, scope)
        words = {_text(c) for c in item.children if c.type in {"type_qualifier", "storage_class_specifier"}}
        for i, d in enumerate(item.children):
            if item.field_name_for_child(i) != "declarator":
                continue
            fdecl = _function_declarator(d)
            default = item.child_by_field_name("default_value")
            if fdecl is not None and not _is_pointer(fdecl):
                inline = cls is not None and default is not None and default.type == "initializer_list"
                if not inline:
                    self._callable(item, outer, fdecl, scope, cls, body=False)
                    continue
                # `void e() {};` in a class is read as a member with an initializer: it is a definition.
                key = self._callable(item, outer, fdecl, scope, cls, body=True)
                if key is not None and default is not None and not self._collect:
                    qual = key.split("#")[0]
                    self._calls(default, key, qual.rsplit("::", 1)[0] if "::" in qual else "", _locals(item))
                return
            value = d.child_by_field_name("value") if d.type == "init_declarator" else None
            name = _decl_name(d)
            target = d.child_by_field_name("declarator") if d.type == "init_declarator" else None
            parts = _name_parts(target) if target is not None and target.type == "qualified_identifier" else None
            const = bool(words & {"const", "constexpr"})
            kind_ = SymbolKind.CONSTANT if const else SymbolKind.VARIABLE
            if cls is None and parts and len(parts) > 1:  # int C::s = 3; a static member defined out of line
                container = _join(scope, *parts[:-1])
                parent = container if container in self._classes or container in self._namespaces else scope
                self._define(item, outer, _join(scope, *parts), kind_, parent, _text(item).rstrip(";"), name=parts[-1])
            elif cls is None and name and ("extern" not in words or value is not None):
                self._define(item, outer, _join(scope, name), kind_, scope, _text(item).rstrip(";"))
            elif cls is not None and name and not self._collect:
                # A data member hides functions of the same name outside the class (a callback field).
                self._names.setdefault(_join(cls, name), []).append(_Callable("", 0, None, False, 0, field=True))
            if value is not None and not self._collect:
                self._calls(value, scope or "<module>", scope or "")
        default = item.child_by_field_name("default_value")
        if default is not None and not self._collect:  # a member's default initializer
            self._calls(default, cls or scope or "<module>", scope or "")

    def _using(self, item: Node, key: str) -> bool:
        """Keep a using declaration or directive of the scope ``key``; False when it names nothing in the
        project (the standard library)."""
        target = next((c for c in item.named_children if c.type in {"identifier", "qualified_identifier"}), None)
        parts = _name_parts(target)
        if not parts or parts[0] == "std":  # names from the standard library are never project code
            return False
        directive = any(c.type == "namespace" for c in item.children)
        self._usings.setdefault(key, []).append((directive, "::".join(parts)))
        return True

    # -- references ----------------------------------------------------------------
    def _include(self, item: Node) -> None:
        path = item.child_by_field_name("path")
        if path is None or self._collect:
            return
        spec = _text(path) if path.type == "system_lib_string" else _text(path).strip('"')
        if spec:
            self.facts.references.append(Reference("<module>", spec, EdgeKind.IMPORTS, item.start_point[0] + 1))

    def _call(
        self, owner: str, scope: str | None, at: Node, parts: list[str], args: Node | None, qualifier: str | None = None
    ) -> None:
        """Record a call; ``scope`` is where its name is looked up in this file, None to leave it to the
        other tiers (``obj.f()``: the type of ``obj`` is not known here)."""
        if scope is not None:
            qualifier = _join(*parts[:-1]) or None
        if qualifier is not None and (qualifier == "std" or qualifier.startswith("std::")):
            return  # the standard library is never project code
        arg_text = " ".join(_text(args).split())[:200] if args is not None else None
        ref = Reference(owner, parts[-1], EdgeKind.CALLS, at.start_point[0] + 1, at.start_point[1], arg_text)
        ref.qualifier = qualifier
        self.facts.references.append(ref)
        if scope is not None:
            nargs = sum(1 for a in args.named_children if a.type != "comment") if args is not None else 0
            ref.nargs = nargs
            self._pending.append((ref, scope, nargs))

    def _calls(self, node: Node, owner: str, scope: str, local: frozenset[str] = frozenset()) -> None:
        """Calls and ``new`` in a statement or expression; a lambda's calls belong to its owner. A call of
        a name in ``local`` (a lambda or callable the function binds itself) is not recorded."""
        stack = [node]
        while stack:
            n = stack.pop()
            kids = list(n.named_children)
            if n.type in {"call_expression", "new_expression"}:
                fn = n.child_by_field_name("function") or n.child_by_field_name("type")
                args = n.child_by_field_name("arguments")
                kids = [args] if args is not None else []
                if fn is not None and fn.type == "field_expression":
                    obj, fparts = fn.child_by_field_name("argument"), _name_parts(fn.child_by_field_name("field"))
                    if obj is not None and obj.type == "this":
                        if fparts:
                            self._call(owner, scope, n, fparts, args)  # this->f() is looked up like f()
                    elif obj is not None:
                        if fparts:
                            self._call(owner, None, n, fparts, args, _text(obj) if obj.type == "identifier" else None)
                        kids.append(obj)
                elif (parts := _name_parts(fn)) is not None:
                    top = (
                        fn is not None and fn.type == "qualified_identifier" and fn.child_by_field_name("scope") is None
                    )
                    if top or len(parts) > 1 or parts[0] not in local:
                        self._call(owner, "" if top else scope, n, parts, args)  # ::f() names the global f
                elif fn is not None and n.type == "call_expression":
                    kids.append(fn)  # make()(), (*fp)()
            stack.extend(reversed(kids))

    def _relative(self, here: str, target: str) -> list[str]:
        """The namespaces a ``using`` at ``here`` may name: the one inside ``here`` when the file has it,
        else both readings, for the tier to tell apart by what the included files show."""
        inner = _join(here, target)
        if not here or not target or target.startswith("::"):
            return [target]
        return [inner] if inner in self._namespaces else [inner, target]

    def _scopes(self, owner: str, scope: str, name: str) -> list[tuple[str | None, list[str]]]:
        """Where a name is looked up, from the inside out, each scope with the qualified names the name
        may have there: declared in it, brought in by a ``using`` declaration in it, or brought in by a
        ``using`` directive whose names appear in it (the nearest namespace that encloses both the
        directive and the namespace it names, as in C++). A function's own ``using`` declarations come
        first, as a block scope (None)."""
        parts = scope.split("::") if scope else []
        levels = [_join(*parts[:i]) for i in range(len(parts), -1, -1)]
        extra: dict[str | None, list[str]] = {}
        for key, here in [(owner, scope), *((lv, lv) for lv in levels if lv != owner)]:
            for directive, target in self._usings.get(key, []):
                if directive:
                    for ns in self._relative(here, target):
                        hp, tp = (here.split("::") if here else []), ns.split("::")
                        k = 0
                        while k < min(len(hp), len(tp)) and hp[k] == tp[k]:
                            k += 1
                        extra.setdefault(_join(*hp[:k]), []).append(_join(ns, name))
                elif "::" not in name and target.rsplit("::", 1)[-1] == name:
                    head = target.rsplit("::", 1)[0] if "::" in target else ""
                    at = None if key == owner and owner not in levels else here
                    for ns in self._relative(here, head) if head else [""]:
                        extra.setdefault(at, []).append(_join(ns, name))
        out: list[tuple[str | None, list[str]]] = [(None, extra[None])] if extra.get(None) else []
        for lv in levels:
            out.append((lv, list(dict.fromkeys([_join(lv, name), *extra.get(lv, [])]))))
        return out

    def _resolve_locals(self) -> None:
        """Bind calls and bases to a definition in this file, looking from the innermost scope out; the
        first scope that has the name decides, as in C++. The lookup stops at a class whose members it
        cannot all see, and later tiers decide instead: a call keeps the scopes it is looked up in
        (``Reference.lookup``) for the C++ scope tier, which looks in the files the file includes."""
        through: set[int] = set()
        for ref, scope, nargs in self._pending:
            groups = self._scopes(ref.src_qualname, scope, _join(ref.qualifier, ref.name))
            lookup: list[dict[str, object]] = []
            for here, cands in groups:
                known = here is None or not here or here in self._classes or here in self._namespaces
                group: dict[str, object] = {"c": cands} if here is None else {"at": here, "c": cands}
                if not known:
                    group["cls"] = here  # a container the file does not define: the tier checks it
                elif here in self._based:
                    group["stop"] = True  # a class with a base: its members may hide the rest
                lookup.append(group)
            for here, cands in groups:
                found = [c for q in cands for c in self._names.get(q, [])]
                if found and all(c.field for c in found):
                    through.add(id(ref))  # a call through a data member, not of a function
                    break
                known = here is None or not here or here in self._classes or here in self._namespaces
                if found:
                    # A class defined in another file may have overloads this file does not show.
                    fits = [c for c in found if c.least <= nargs and (c.most is None or nargs <= c.most)]
                    one = fits[0] if len(fits) == 1 else None
                    ok = known and one is not None and one.defined and one.needs <= nargs
                    ref.local_target = one.key if ok and one is not None else None
                    break
                if here and (here in self._based or not known):
                    break  # members we cannot see (a base class, or a class defined in another file) may hide it
            if ref.local_target is None and id(ref) not in through and ref.kind == EdgeKind.CALLS:
                ref.lookup = json.dumps(lookup, separators=(",", ":"))
        if through:
            self.facts.references = [r for r in self.facts.references if id(r) not in through]


class CppAdapter:
    lang_id: str = "cpp"
    file_globs: tuple[str, ...] = tuple(f"*{ext}" for ext in (*SOURCE_EXTENSIONS, *HEADER_EXTENSIONS))

    def __init__(self) -> None:
        self._parser = Parser(_CPP)

    def detect_projects(self, root: Path) -> list[SubProject]:
        if (root / "CMakeLists.txt").exists():
            return [SubProject(root=root, name=root.name, kind="cmake")]
        if find_compile_commands(root) is not None:
            return [SubProject(root=root, name=root.name, kind="compile_commands")]
        return []

    def extract(self, path: str, src: bytes) -> FileFacts:
        return _Extractor(path, src).run(self._parser.parse(src).root_node)
