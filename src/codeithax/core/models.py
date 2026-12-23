"""Shared data types: code enums stored as small integers, and the facts adapters return."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class SymbolKind(IntEnum):
    MODULE = 1
    CLASS = 2
    STRUCT = 3
    FUNCTION = 4
    METHOD = 5
    VARIABLE = 6
    CONSTANT = 7
    IMPORT = 8
    TEST = 9
    BLOCK = 10
    CELL = 11
    ATTRIBUTE = 12
    INTERFACE = 13  # TypeScript
    ENUM = 14
    TYPE_ALIAS = 15
    NAMESPACE = 16  # TypeScript namespaces, C++ namespaces


class EdgeKind(IntEnum):
    CONTAINS = 1
    IMPORTS = 2
    CALLS = 3
    REFERENCES = 4
    READS = 5
    WRITES = 6
    INHERITS = 7
    OVERRIDES = 8
    TESTS = 9
    COVERS = 10


class Confidence(IntEnum):
    """Ordered: a higher value always wins."""

    LOW = 1
    MEDIUM = 2
    HIGH = 3


class Resolver(IntEnum):
    """Evidence sources, ordered by tier (System Architecture, "Symbol resolution tiers")."""

    NAMING = 0
    TREESITTER = 1
    JEDI = 2
    SCIP = 3
    LSP = 4
    COVERAGE = 5
    RUNTIME = 6
    ROUTE = 7  # a request's path matched to a route (ADR-90): beside the tiers, not above them


UNREAD = "…"  # in an entry point's route, before the path: a prefix that the code works out


CODE_TABLES: dict[str, type[IntEnum]] = {
    "symbol_kind": SymbolKind,
    "edge_kind": EdgeKind,
    "confidence": Confidence,
    "resolver": Resolver,
}


@dataclass(slots=True)
class Definition:
    """One symbol defined in a file."""

    qualname: str
    name: str
    kind: SymbolKind
    start_line: int
    end_line: int
    start_col: int = 0
    end_col: int = 0
    parent_qualname: str | None = None
    signature: str | None = None
    docstring: str | None = None
    body_hash: bytes | None = None
    is_test: bool = False
    getter: bool = False  # Python: a property, which runs where it is read (ADR-87)
    setter: bool = False  # Python: what sets or deletes a property, which no read runs
    overload: str | None = None  # C++: a hash of the parameter types (core.ids.overload_tag)
    # C++ functions: the arguments it needs by the defaults this declaration shows, and the most it
    # takes (None when variadic). None for anything else.
    arity: tuple[int, int | None] | None = None

    @property
    def key(self) -> str:
        """How the file's other facts name this definition (``parent_qualname``, ``src_qualname``,
        ``local_target``): its qualified name, plus ``#<overload tag>`` when it has one, because C++
        overloads share a qualified name."""
        return f"{self.qualname}#{self.overload}" if self.overload else self.qualname


@dataclass(slots=True)
class Reference:
    """A name used inside a definition that still has to be resolved to a symbol."""

    src_qualname: str  # the referring definition's key (Definition.key)
    name: str
    kind: EdgeKind
    line: int
    col: int = 0
    args: str | None = None
    local_target: str | None = None  # key of a definition in the same file, when local resolution found one
    qualifier: str | None = None  # dotted name before the attribute, e.g. "geometry" in geometry.square()
    # C++ calls the file could not bind: the scopes to look the name up in, as JSON, for the C++ scope
    # tier (index/cpp_scope.py), and the argument count.
    lookup: str | None = None
    nargs: int | None = None
    # A name the referring function or one around it binds itself (a parameter, an assignment): nothing
    # outside is its target, so no tier but the precise one binds it (stored as refs.how 'hidden').
    hidden: bool = False
    # Python: an argument of a call (`call(services.list_tests)`), kept though a local name leads to it, so
    # the precise tier can say which function was handed on.
    passed: bool = False
    # What a method is called on, by an imported name (`logger` in `logger.info()`): a read when the name turns
    # out to be a variable of the project, and nothing when it is a module or a class, as the call shows its use.
    receiver: bool = False
    # The HTTP request a call makes, as (method, path): `api.GET("/users/{id}")`. "" for a method the code does
    # not say, `{}` for a part of the path it fills in.
    request: tuple[str, str] | None = None


@dataclass(slots=True)
class ImportFact:
    """One name an import statement binds in a file.

    ``import a.b`` binds ``a`` to module ``a``; ``import a.b as c`` binds ``c`` to module ``a.b``;
    ``from a.b import f as g`` binds ``g`` to name ``f`` in module ``a.b``. Relative imports are made
    absolute by the adapter, so ``module`` is always a full dotted name.
    """

    alias: str
    module: str
    name: str | None = None
    line: int = 0


# What holds routes: its name in the file that makes it ("<module>" for the file itself: Django's urlpatterns, a
# CommonJS module), or the reference (line, column, name) that leads to it.
Router = str | tuple[int, int, str]


@dataclass(slots=True)
class EntryFact:
    """Where execution can start (ADPT-02, ADR-51): a ``main`` guard or function, a CLI command or an HTTP
    route. The entry is a definition of this file (``target``, its ``Definition.key``), or the symbol that the
    reference starting at (``line``, ``ref_col``) is bound to, as for a Django URL or an Express handler."""

    kind: str  # main|cli|route
    framework: str  # e.g. fastapi, flask, django, click, typer, express; "" for a main
    detail: str  # e.g. "GET /users/{id}", a command name, "__main__"
    line: int
    target: str | None = None
    ref_col: int | None = None
    router: Router | None = None  # a route: what it is declared on, when that is known
    written: str = ""  # a route: its detail without the prefix of its router


@dataclass(slots=True)
class MountFact:
    """A router whose routes another one serves below a prefix (ADR-92): `app.include_router(users, prefix="/users")`,
    `path("users/", include("users.urls"))` or `app.use("/users", users)`."""

    router: Router
    on: Router | None  # None: not known, or the site itself
    prefix: str | None  # None: not given
    replaces: bool = False  # Flask: the prefix stands for the blueprint's own one


@dataclass(slots=True)
class FileFacts:
    """Everything an adapter extracts from one file. Holds no database code."""

    path: str
    lang: str
    definitions: list[Definition] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    imports: list[ImportFact] = field(default_factory=list)
    using_scopes: list[str] = field(default_factory=list)  # C++: namespaces ("" the file) with a `using`
    entries: list[EntryFact] = field(default_factory=list)  # entry points of execution flows (ADR-51)
    routers: dict[str, str] = field(default_factory=dict)  # a router this file makes -> its own prefix
    mounts: list[MountFact] = field(default_factory=list)  # routers served below a prefix (ADR-92)
    parse_errors: int = 0
    parse_error: str | None = None  # the first syntax error, e.g. "syntax error near line 3, column 5"
    loc_code: int = 0
    loc_comment: int = 0
    loc_blank: int = 0
    is_test_file: bool = False  # a file of tests, reported apart from application code (STATS-06)
    is_generated: bool = False  # written by a tool; left out of stats by default (STATS-06)
