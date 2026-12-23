"""Entry points of execution flows (ADPT-02, ADR-51), found from the parse tree: facts only.

A flow starts where something outside the code calls in: a ``main``, a CLI command or an HTTP route. Each
detector reads a framework's documented way of declaring one, and only in a file that imports the
framework, so a ``@cache.get("/x")`` in a file without FastAPI or Flask is no route. Tests are entry points
too; the store takes them from the symbols it holds (``is_test``), so no adapter repeats them here.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from tree_sitter import Node

from codeithax.core.models import (
    UNREAD,
    EdgeKind,
    EntryFact,
    FileFacts,
    MountFact,
    Reference,
    Router,
    SymbolKind,
)
from codeithax.lang.common import _text

ROUTE_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})
_PY_ROUTE = ROUTE_METHODS | {"route", "api_route", "websocket"}
_JS_SERVERS = frozenset({"express", "fastify", "koa", "@koa", "@fastify", "hono", "koa-router", "msw", "nock"})
_JS_FUNCTIONS = frozenset({"arrow_function", "function_expression", "generator_function"})
_JS_NAMES = frozenset({"identifier", "member_expression"})
_JS_SERVER_NAMES = frozenset({"app", "router", "server"})  # what a server is called where only its use is seen
_HOLE = re.compile(r"\{[^{}/]*\}")  # openapi-fetch writes the parameter's name: `/users/{id}`
_CALLABLE = (SymbolKind.FUNCTION, SymbolKind.METHOD)


def _walk(root: Node, types: frozenset[str]) -> Iterator[Node]:
    stack = [root]  # a loop, not recursion: generated files nest deeper than Python's stack allows
    while stack:
        n = stack.pop()
        if n.type in types:
            yield n
        stack.extend(reversed(n.named_children))


def _frameworks(facts: FileFacts) -> set[str]:
    """Top-level packages the file imports (``from flask import Flask``: flask; ``require("express")``:
    express, also when the call binds no name)."""
    names = [i.module for i in facts.imports] + [r.name for r in facts.references if r.kind == EdgeKind.IMPORTS]
    return {n.split(".")[0].split("/")[0] for n in names if n and not n.startswith(".")}


def _string(node: Node | None) -> str | None:
    """The value of a plain string literal (no f-string or template substitutions), else None."""
    if node is None or node.type not in {"string", "template_string"}:
        return None
    if any(c.type in {"interpolation", "template_substitution"} for c in node.named_children):
        return None
    return "".join(_text(c) for c in node.named_children if c.type in {"string_content", "string_fragment"})


def _positional(args: Node | None) -> list[Node]:
    if args is None:
        return []
    return [a for a in args.named_children if a.type not in {"keyword_argument", "comment"}]


def _keyword(args: Node | None, name: str) -> Node | None:
    for a in args.named_children if args is not None else []:
        if a.type == "keyword_argument" and _text(a.child_by_field_name("name")) == name:
            return a.child_by_field_name("value")
    return None


def _is_main_guard(cond: Node | None, names: tuple[str, str]) -> bool:
    """``if __name__ == "__main__":`` (Python) or ``if (require.main === module)`` (Node), either order."""
    text = "".join(_text(cond).split()).strip("()").replace("'", '"')
    a, b = names
    return text in {f"{a}=={b}", f"{b}=={a}", f"{a}==={b}", f"{b}==={a}"}


# -- Python ----------------------------------------------------------------------------------------------


def _py_methods(args: Node | None) -> str:
    """``methods=["GET", "POST"]`` as ``GET|POST``; GET when not given (Flask's and FastAPI's default)."""
    value = _keyword(args, "methods")
    names = [s.upper() for c in (value.named_children if value is not None else []) if (s := _string(c))]
    return "|".join(names) or "GET"


def _assigned(scope: Node, name: str) -> bool:
    found = (n for n in _walk(scope, _BINDS) if _binder(n) == scope)
    return any(name == bound for n in found for bound, _ in _rebound(n))


def _said(scope: Node, name: str) -> list[str]:
    """The `global` and `nonlocal` statements of a function that hold ``name``, by their type."""
    found = _walk(scope, frozenset({"global_statement", "nonlocal_statement"}))
    return [n.type for n in found if _binder(n) == scope and name in map(_text, n.named_children)]


def _owner(at: Node, name: str) -> Node:
    """The function or file that an assignment to ``name`` at ``at`` binds it in, `global` and `nonlocal` followed."""
    scope = _binder(at)
    while scope.parent is not None:
        said = _said(scope, name)
        if not said and (scope == _binder(at) or name in _parameters(scope) or _assigned(scope, name)):
            break  # else a `nonlocal` below looks further out
        scope = list(_scopes(scope))[-1] if "global_statement" in said else _binder(scope)
    return scope


_PY_ROUTERS = {"APIRouter": "prefix", "Blueprint": "url_prefix", "FastAPI": "", "Flask": ""}  # -> its prefix argument


def _py_constants(root: Node) -> dict[str, str]:
    """The file's own constants that are plain text and set once: `PREFIX = "/api"`."""
    out: dict[str, str | None] = {}
    for n in _walk(root, _BINDS | {"augmented_assignment"}):
        top = n.type == "assignment" and n.parent is not None and n.parent.parent == root
        for name, value in _rebound(n):
            if name.isupper():
                out[name] = _string(value) if top and name not in out else None
    return {name: text for name, text in out.items() if text is not None}


def _py_path(value: Node | None, constants: dict[str, str]) -> str | None:
    """A prefix as an argument gives it: None for none, ``UNREAD`` for one that the code works out."""
    if value is None or value.type == "none":
        return None
    text = constants.get(_text(value)) if value.type == "identifier" else _string(value)
    return UNREAD if text is None else text.rstrip("/")


def _router_name(scope: Node, name: str) -> str:
    """A router's name in the facts: a function's own one also has the place of the function."""
    return name if scope.parent is None else f"{name}@{scope.start_byte}"


def _py_prefixes(root: Node, constants: dict[str, str]) -> dict[tuple[int, str], str]:
    """(function or file, router name) -> the path before its routes: `users = APIRouter(prefix="/users")` (FastAPI) and
    `users = Blueprint("users", __name__, url_prefix="/users")` (Flask); an app has none. ``UNREAD`` for one that is
    there but worked out, or when two routers of one name differ."""
    out: dict[tuple[int, str], str] = {}
    for n in _walk(root, frozenset({"assignment"})):
        call = n.child_by_field_name("right")
        if call is None or call.type != "call":
            continue
        made = _text(call.child_by_field_name("function")).rsplit(".", 1)[-1]
        if made not in _PY_ROUTERS:
            continue
        prefix = _py_path(_keyword(call.child_by_field_name("arguments"), _PY_ROUTERS[made]), constants) or ""
        name = _text(n.child_by_field_name("left"))
        router = (root if "." in name else _owner(n, name)).id, name  # `self.router` is seen from every method
        out[router] = prefix if out.get(router, prefix) == prefix else UNREAD
    return out


def _py_router(at: Node, name: str, prefixes: dict[tuple[int, str], str]) -> tuple[str | None, str]:
    """The router ``name`` as seen from ``at``, by its name in the facts, and its prefix: none for one that a function
    is given or that another file makes."""
    for scope in _scopes(at):
        if (scope.id, name) in prefixes:
            return _router_name(scope, name), prefixes[scope.id, name]
        if name in _parameters(scope) or (scope.parent and _assigned(scope, name) and not _said(scope, name)):
            break  # an import in the function may bind it to another one
    return None, ""


def _py_mount(call: Node, prefixes: dict[tuple[int, str], str], constants: dict[str, str]) -> MountFact | None:
    """`app.include_router(users.router, prefix="/users")` and `app.mount("/admin", admin)` (FastAPI) or
    `app.register_blueprint(users, url_prefix="/users")` (Flask), else None."""
    fn, args = call.child_by_field_name("function"), call.child_by_field_name("arguments")
    if fn is None or fn.type != "attribute":
        return None
    how, given = _text(fn.child_by_field_name("attribute")), _positional(args)
    if how == "mount":
        path, router = (*given, None, None)[:2]
        path, router = path or _keyword(args, "path"), router or _keyword(args, "app")
    elif how in {"include_router", "register_blueprint"}:
        flask = how == "register_blueprint"
        router = given[0] if given else _keyword(args, "blueprint" if flask else "router")
        path = _keyword(args, "url_prefix" if flask else "prefix")
    else:
        return None

    def known(node: Node | None) -> Router | None:
        if node is None or not _is_name(node):
            return None
        text = _text(node)
        here = _py_router(call, text, prefixes)[0]
        return here or (node.start_point[0] + 1, node.start_point[1], text.rsplit(".", 1)[-1])

    mounted = known(router)
    if mounted is None:
        return None
    on = known(fn.child_by_field_name("object"))
    return MountFact(mounted, on, _py_path(path, constants), how == "register_blueprint")


def _py_decorator(
    dec: Node, found: set[str], prefixes: dict[tuple[int, str], str], facts: FileFacts
) -> tuple[str, str, str, Router | None, str] | None:
    """(kind, framework, detail, router, what is written of the route) for a route or CLI decorator, else None."""
    expr = dec.named_children[0] if dec.named_children else None
    args = None
    if expr is not None and expr.type == "call":
        args, expr = expr.child_by_field_name("arguments"), expr.child_by_field_name("function")
    if expr is None or expr.type != "attribute":
        return None
    attr = _text(expr.child_by_field_name("attribute"))
    first = _positional(args)
    path = _string(first[0]) if first else None
    web = [f for f in ("fastapi", "flask") if f in found]
    made, prefix = _py_router(dec, _text(expr.child_by_field_name("object")), prefixes)
    router = made or _imported(dec, facts)
    if attr in _PY_ROUTE and web and path is not None and (path.startswith("/") or (router and not path)):
        method = {"route": _py_methods(args), "api_route": _py_methods(args), "websocket": "WS"}.get(attr, attr.upper())
        return "route", web[0], f"{method} {prefix + path or UNREAD}", router, f"{method} {path}"
    cli = [f for f in ("click", "typer") if f in found]
    if attr in {"command", "group"} and cli:
        name = _string(first[0]) if first else None
        return "cli", cli[0], name or _string(_keyword(args, "name")) or "", None, ""
    return None


_PY_QUIET = frozenset(
    {"import_statement", "import_from_statement", "future_import_statement", "function_definition",
     "class_definition", "decorated_definition", "pass_statement", "comment"}
)  # fmt: skip


def _package_main(root: Node, facts: FileFacts) -> None:
    """A package's ``__main__.py`` is what ``python -m package`` runs, guard or not (tutorial run: its
    ``raise SystemExit(main())`` started no flow). Its first statement that does something, other than
    imports, definitions and the docstring, is the entry point's line; a file with only those has none."""
    if facts.path.rsplit("/", 1)[-1] != "__main__.py" or any(e.kind == "main" for e in facts.entries):
        return
    code = [n for n in root.named_children if n.type != "comment"]  # a shebang or coding line comes first
    for i, node in enumerate(code):
        docstring = i == 0 and node.type == "expression_statement" and node.named_children[0].type == "string"
        if node.type not in _PY_QUIET and not docstring:
            facts.entries.append(EntryFact("main", "", "python -m", node.start_point[0] + 1, target="<module>"))
            return


# The names a subcommand's function goes by in `set_defaults`; argparse documents `func`. Another keyword is
# an ordinary default (`level=INFO`), so it names no command.
_HANDLER_KEYS = frozenset({"func", "fn", "function", "handler", "callback", "command", "cmd", "run", "main"})


def _method_call(node: Node | None, name: str) -> Node | None:
    """The object of a call of the method ``name`` (``p`` in ``p.name(...)``), else None."""
    fn = node.child_by_field_name("function") if node is not None and node.type == "call" else None
    if fn is None or fn.type != "attribute" or _text(fn.child_by_field_name("attribute")) != name:
        return None
    return fn.child_by_field_name("object")


def _subcommand(node: Node | None) -> str | None:
    """``index`` for ``sub.add_parser("index", ...)``, else None."""
    if node is None or _method_call(node, "add_parser") is None:
        return None
    first = _positional(node.child_by_field_name("arguments"))
    return _string(first[0]) if first else None


_COMPREHENSIONS = frozenset(
    {"list_comprehension", "set_comprehension", "dictionary_comprehension", "generator_expression"}
)


def _scopes(node: Node) -> Iterator[Node]:
    """The functions, lambdas and comprehensions around ``node``, innermost first, then the file."""
    up = node.parent
    while up is not None:
        if up.type in {"function_definition", "lambda"} | _COMPREHENSIONS or up.parent is None:
            yield up
        up = up.parent


def _binder(node: Node) -> Node:
    """The function or file whose name an assignment, an import or a definition at ``node`` binds."""
    return next(s for s in _scopes(node) if s.type == "function_definition" or s.parent is None)


def _parameters(scope: Node) -> set[str]:
    """The names a function, a lambda or a comprehension takes over from outside; none for a file."""
    out: set[str] = set()
    if scope.type in _COMPREHENSIONS:
        for clause in (c for c in scope.named_children if c.type == "for_in_clause"):
            left = clause.child_by_field_name("left")
            out |= {_text(n) for n in _walk(left, frozenset({"identifier"}))} if left is not None else set()
        return out
    params = scope.child_by_field_name("parameters")
    for p in params.named_children if params is not None else ():
        name = p.child_by_field_name("name") or (p if p.type == "identifier" else next(iter(p.named_children), None))
        out.add(_text(name))  # `/` and `*` alone name nothing
    return out


_BINDS = frozenset(
    {"assignment", "for_statement", "as_pattern", "named_expression", "function_definition", "class_definition",
     "import_statement", "import_from_statement"}
)  # fmt: skip


def _rebound(node: Node) -> list[tuple[str, Node | None]]:
    """The names a node binds, each with its value when that is one expression (``p = ...``, ``(p := ...)``)."""
    if node.type in {"function_definition", "class_definition"}:
        return [(_text(node.child_by_field_name("name")), None)]
    if node.type in {"import_statement", "import_from_statement"}:  # `import p.q` binds p, `import p as q` q
        names = node.children_by_field_name("name")
        return [(_text(n.child_by_field_name("alias") or n).split(".")[0], None) for n in names]
    if node.type == "as_pattern":  # `with ... as p`, `except E as p`
        target, value = node.child_by_field_name("alias"), None
    elif node.type == "named_expression":
        target, value = node.child_by_field_name("name"), node.child_by_field_name("value")
    else:
        target, value = node.child_by_field_name("left"), node.child_by_field_name("right")
    while value is not None and value.type in {"assignment", "named_expression", "parenthesized_expression"}:
        value = value.child_by_field_name("right") or value.named_children[-1]  # a = b = ..., a = (b := ...)
    if target is None:
        return []
    if target.type in {"identifier", "attribute"}:
        return [(_text(target), value if node.type != "for_statement" else None)]
    return [(name, None) for name in _names_in(target)]


def _names_in(target: Node) -> list[str]:
    """The names a target of several binds: `p` and `self.p`, not the `p` in `made[p]` or `p.prog`."""
    if target.type in {"identifier", "attribute"}:
        return [_text(target)]
    if target.type == "subscript":
        return []
    return [name for c in target.named_children for name in _names_in(c)]


def _argparse_entries(root: Node, facts: FileFacts) -> None:
    """``p = sub.add_parser("index")`` then ``p.set_defaults(fn=cmd_index)``: the function a subcommand runs
    (ADR-87). The parser is the last one assigned to the name above, in the same function or one around it, so
    a reused variable is read right and a parameter is no other function's parser."""
    parsers: dict[tuple[int, str], str | None] = {}

    def parser_of(at: Node, name: str) -> str | None:
        for scope in _scopes(at):
            if (scope.id, name) in parsers:
                return parsers[scope.id, name]
            if name in _parameters(scope):
                return None
        return None

    for node in _walk(root, _BINDS | {"call"}):
        if node.type != "call":
            for name, value in _rebound(node):
                parsers[_binder(node).id, name] = _subcommand(value)
            continue
        parser = _method_call(node, "set_defaults")
        command = _subcommand(parser) or parser_of(node, _text(parser)) if parser is not None else None
        args = node.child_by_field_name("arguments")
        if command is None or args is None:
            continue
        for a in args.named_children:
            value = a.child_by_field_name("value") if a.type == "keyword_argument" else None
            if value is None or _text(a.child_by_field_name("name")) not in _HANDLER_KEYS:
                continue
            if _is_name(value):
                row, col = value.start_point
                facts.entries.append(EntryFact("cli", "argparse", command, row + 1, ref_col=col))


def _is_name(node: Node | None) -> bool:
    """`index` or `views.index`. The handler is the reference at its start, so `app().run`, which starts with
    another call, names none."""
    while node is not None and node.type == "attribute":
        node = node.child_by_field_name("object")
    return node is not None and node.type == "identifier"


def _imported(dec: Node, facts: FileFacts) -> Router | None:
    """The router of a decorator that an import binds: `from app.auth import bp`, then `@bp.route("/login")`."""
    name, *rest = _text(dec.named_children[0]).split("(")[0].split(".")
    if len(rest) != 1 or any(name in _parameters(s) for s in _scopes(dec)):
        return None
    bound = {(i.module, i.name): i for i in facts.imports if i.alias == name}
    fact = bound.popitem()[1] if len(bound) == 1 else None  # two functions may each import another one
    return (fact.line, 0, fact.name) if fact is not None and fact.name else None


def _django_path(call: Node) -> tuple[str, Node] | None:
    """The route and what answers it in `path("users/", view)` and `re_path`."""
    fn = call.child_by_field_name("function")
    if fn is not None and fn.type == "attribute":
        fn = fn.child_by_field_name("attribute")
    args = _positional(call.child_by_field_name("arguments"))
    if _text(fn) not in {"path", "re_path"} or len(args) < 2:
        return None
    route = _string(args[0])
    if route is None and _django_included(args[1]) is None:
        return None  # `path(folder, name)` may be any function
    return UNREAD + "/" if route is None else route, args[1]


def _django_included(node: Node | None) -> Node | None:
    """What `include(...)` is given: `"users.urls"`, a module, a list, or one of them in a tuple with a name."""
    fn = node.child_by_field_name("function") if node is not None and node.type == "call" else None
    if node is None or _text(fn).rsplit(".", 1)[-1] != "include":
        return None
    given = next(iter(_positional(node.child_by_field_name("arguments"))), None)
    return next(iter(given.named_children), None) if given is not None and given.type == "tuple" else given


_SETS = frozenset({"assignment", "augmented_assignment"})


def _django_list(node: Node) -> str:
    """The router that an assignment of a list of routes makes or adds to."""
    name = _text(node.child_by_field_name("left"))
    return "<module>" if name == "urlpatterns" else name


def _django_sum(node: Node, facts: FileFacts) -> None:
    """`urlpatterns = [...] + extra`, `urlpatterns += extra`, `[*extra, ...]`: it serves the routes of `extra` too."""
    parts = [node.child_by_field_name("right")]
    while parts:
        part = parts.pop()
        if part is None or _binder(node).parent is not None:
            continue
        if part.type in {"binary_operator", "list", "list_splat", "parenthesized_expression"}:
            parts += part.named_children
        elif part.type in {"identifier", "attribute"} and _is_name(part):
            at = (part.start_point[0] + 1, part.start_point[1], _text(part).rsplit(".", 1)[-1])
            facts.mounts.append(MountFact(at, _django_list(node), ""))


def _django_route(call: Node, facts: FileFacts) -> None:
    """A route `path("users/", views.users)`, or the routes that `path("users/", include("users.urls"))` serves. A
    list of them in the file is a router by its name; `urlpatterns` are the module's."""
    found = _django_path(call)
    if found is None:
        return
    route, view = found
    router: Router | None = "<module>"
    up = call.parent
    while up is not None:
        outer = _django_path(up) if up.type == "call" else None
        if outer is not None and _django_included(outer[1]) is not None:
            route = outer[0] + route if UNREAD not in route else route  # path("a/", include([path("b/", view)]))
        elif up.type == "function_definition":
            router = None
        elif up.type in _SETS and router is not None:
            router = _django_list(up)
        up = up.parent
    row, col = view.start_point
    if _is_name(view):
        facts.entries.append(EntryFact("route", "django", route, row + 1, None, col, router, route))
        return
    given = _django_included(view)
    module = _string(given)
    if given is None or given.type == "list":
        return
    row, col = given.start_point
    if module:  # Django imports it by its name
        facts.references.append(Reference("<module>", module, EdgeKind.IMPORTS, row + 1, col))
    if module or _is_name(given):
        at = (row + 1, col, module or _text(given).rsplit(".", 1)[-1])
        facts.mounts.append(MountFact(at, router, route))


def python_entries(root: Node, facts: FileFacts) -> None:
    """Routes (FastAPI, Flask, Django ``path``), CLI commands (click, typer, argparse subcommands), the
    ``__main__`` guard and a package's ``__main__.py``."""
    found = _frameworks(facts)
    if "argparse" in found:
        _argparse_entries(root, facts)
    web = bool(found & {"fastapi", "flask"})
    mounting = web or any(r.name in {"include_router", "register_blueprint"} for r in facts.references)
    constants = _py_constants(root) if mounting else {}  # a file that only mounts may not import the framework
    prefixes = _py_prefixes(root, constants) if web else {}
    scopes = {s.id: s for s in (root, *_walk(root, frozenset({"function_definition"})))} if prefixes else {}
    facts.routers = {_router_name(scopes[scope], name): prefix for (scope, name), prefix in prefixes.items()}
    at = {(d.start_line, d.start_col): d.key for d in facts.definitions if d.kind in _CALLABLE}
    for node in _walk(root, frozenset({"decorated_definition", "if_statement", "call"}) | _SETS):
        line = node.start_point[0] + 1
        if node.type == "decorated_definition":
            key = at.get((line, node.start_point[1]))
            for dec in (c for c in node.named_children if c.type == "decorator"):
                hit = _py_decorator(dec, found, prefixes, facts) if key else None
                if hit:
                    kind, framework, detail, router, written = hit
                    facts.entries.append(EntryFact(kind, framework, detail, line, key, router=router, written=written))
                    break
        elif node.type == "if_statement":
            top = node.parent is not None and node.parent.type == "module"
            if top and _is_main_guard(node.child_by_field_name("condition"), ("__name__", '"__main__"')):
                facts.entries.append(EntryFact("main", "", "__main__", line, target="<module>"))
        elif node.type in _SETS:
            if "django" in found:
                _django_sum(node, facts)
        else:
            if "django" in found:
                _django_route(node, facts)
            if mounting and (mount := _py_mount(node, prefixes, constants)):
                facts.mounts.append(mount)
    _package_main(root, facts)


# -- JavaScript and TypeScript ---------------------------------------------------------------------------


def js_entries(root: Node, facts: FileFacts) -> None:
    """Express routes whose handler is a named function (``app.get("/users", auth, listUsers)``) and the
    ``require.main === module`` guard. An inline handler has no symbol of its own, so it is left out."""
    express = "express" in _frameworks(facts)
    for node in _walk(root, frozenset({"call_expression", "if_statement", "assignment_expression"})):
        line = node.start_point[0] + 1
        if node.type == "if_statement":
            top = node.parent is not None and node.parent.type == "program"
            if top and _is_main_guard(node.child_by_field_name("condition"), ("require.main", "module")):
                facts.entries.append(EntryFact("main", "", "require.main", line, target="<module>"))
            continue
        if node.type == "assignment_expression":
            value = node.child_by_field_name("right")
            exports = _text(node.child_by_field_name("left")) == "module.exports"
            if express and exports and value is not None and value.type == "identifier":
                facts.mounts.append(MountFact(_js_at(value), "<module>", None))
            continue
        fn = node.child_by_field_name("function")
        on = fn.child_by_field_name("object") if fn is not None and fn.type == "member_expression" else None
        method = _text(fn.child_by_field_name("property")) if fn is not None else ""
        if fn is None or on is None or not (express or method == "use"):  # one that only mounts may not import it
            continue
        args = _positional(node.child_by_field_name("arguments"))
        path = _string(args[0]) if args else None
        if method == "use" and args:
            plain, prefix = _js_prefix(args, facts, root)
            given = args if plain else args[1:]
            for a in (n for g in given for n in (g.named_children if g.type == "array" else [g])):
                required = _js_required(a, facts)
                if required or a.type in _JS_NAMES:
                    facts.mounts.append(MountFact(required or _js_at(a), _js_at(on), prefix))
            continue
        if method in ROUTE_METHODS | {"all"} and path is not None and path.startswith("/") and len(args) > 1:
            handler = args[-1]
            if handler.type in {"identifier", "member_expression"}:
                row, col = handler.start_point
                detail = f"{method.upper()} {path}"
                facts.entries.append(EntryFact("route", "express", detail, row + 1, None, col, _js_at(on), detail))


def _js_prefix(args: list[Node], facts: FileFacts, root: Node) -> tuple[bool, str | None]:
    """What `use(...)` is given first: whether that is a router or a middleware, else the path. A name before others
    may be either, `use(PREFIX, users)` or `use(auth, users)`: one that is no text and no function of the file is taken
    for a path that is not read, so its routes get no request rather than a wrong one."""
    first = args[0]
    path = _string(first)
    if first.type in _JS_NAMES and len(args) > 1:
        at = _js_at(first)
        targets = {r.local_target for r in facts.references if (r.line, r.col, r.name) == at}
        if any(d.key in targets and d.kind in _CALLABLE for d in facts.definitions):
            return True, None
        path = _js_constant(root, _text(first))
    elif first.type in _JS_NAMES | _JS_FUNCTIONS | {"call_expression"}:
        return True, None
    return False, UNREAD if path is None else path.rstrip("/")


def _js_constant(root: Node, name: str) -> str | None:
    """The text of the file's own `const name = "/api"`."""
    for n in root.named_children:
        n = n.child_by_field_name("declaration") or n  # `export const`
        if n.type == "lexical_declaration" and _text(n.child_by_field_name("kind")) == "const":
            for d in n.named_children:
                if _text(d.child_by_field_name("name")) == name:
                    return _string(d.child_by_field_name("value"))
    return None


def _js_at(node: Node) -> Router:
    """The reference that a name starts: `users`, or `routes.users`."""
    return node.start_point[0] + 1, node.start_point[1], _text(node).rsplit(".", 1)[-1]


def _js_required(node: Node, facts: FileFacts) -> Router | None:
    """The module of `require("./users")` written as an argument."""
    if node.type != "call_expression" or _text(node.child_by_field_name("function")) != "require":
        return None
    line, col = node.start_point[0] + 1, node.start_point[1]
    here = (r for r in facts.references if r.kind == EdgeKind.IMPORTS and (r.line, r.col) == (line, col))
    return next(((line, col, r.name) for r in here), None)


def js_serves(facts: FileFacts) -> bool:
    """Whether a file uses a server framework of Node, or a mock of a server: its `app.get("/x", list)` declares
    a route rather than asks for one."""
    return bool(_frameworks(facts) & _JS_SERVERS)


def js_request(call: Node) -> tuple[str, str] | None:
    """The request a call makes, as (method, path): `api.GET("/users/{id}")` (openapi-fetch), `axios.post("/users")`
    and `fetch(`${base}/users/${id}`, { method: "DELETE" })`. None unless the path is written there and starts at
    the root of a server that the code does not name: another host's paths are not the project's."""
    fn, args = call.child_by_field_name("function"), _positional(call.child_by_field_name("arguments"))
    if fn is None or not args:
        return None
    if fn.type == "member_expression":
        method = _text(fn.child_by_field_name("property"))
        if method not in ROUTE_METHODS and not (method.isupper() and method.lower() in ROUTE_METHODS):
            return None
        method = method.upper()
        # A handler makes it a route or a mock's answer: `mock.get("/x", () => list)`, `app.get("/x", users.list)`.
        on = _text(fn.child_by_field_name("object")).rpartition(".")[2]
        handlers = _JS_FUNCTIONS | _JS_NAMES if on in _JS_SERVER_NAMES else _JS_FUNCTIONS
        if any(a.type in handlers for a in args[1:]):
            return None
    elif fn.type == "identifier" and _text(fn) == "fetch":
        method = _js_method(args[1:])
    else:
        return None
    path = _js_path(args[0])
    return None if path is None else (method, path)


def _js_path(node: Node) -> str | None:
    """The path a call asks for, without its query, ``{}`` for what the code fills in. A server's address filled in
    before it (`${base}/users`, `base + "/users"`) is left out."""
    text = re.split(r"[?#]", _HOLE.sub("{}", _js_text(node)).removeprefix("{}"))[0]
    return text if text.startswith("/") and not text.startswith("//") else None


def _js_text(node: Node) -> str:
    """A string, a template or a sum of them as written, ``{}`` for each part that is worked out."""
    parts: list[str] = []  # last first; a loop, as a generated sum nests deeper than Python's stack allows
    while node.type == "binary_expression" and _text(node.child_by_field_name("operator")) == "+":
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if left is None or right is None:
            break
        parts.append(_js_part(right))
        node = left
    return "".join([_js_part(node), *reversed(parts)])


def _js_part(node: Node) -> str:
    if node.type not in {"string", "template_string"}:
        return "{}"
    return "".join(
        "{}" if c.type == "template_substitution" else _text(c) for c in node.named_children if c.type != "comment"
    )


def _js_method(rest: list[Node]) -> str:
    """The method in `fetch`'s options: GET without any, "" when the code does not say it there. The last key wins,
    as in JavaScript: `{ ...opts, method: "PUT" }` is a PUT."""
    if not rest:
        return "GET"
    if rest[0].type != "object":
        return ""
    method = "GET"
    for c in rest[0].named_children:
        if c.type == "pair" and _text(c.child_by_field_name("key")).strip("\"'") == "method":
            method = (_string(c.child_by_field_name("value")) or "").upper()
        elif c.type == "spread_element" or _text(c) == "method":
            method = ""
    return method


# -- C++ -------------------------------------------------------------------------------------------------


def cpp_entries(facts: FileFacts) -> None:
    """A ``main`` function at file scope (not inside a namespace or class)."""
    for d in facts.definitions:
        if d.name == "main" and d.kind == SymbolKind.FUNCTION and d.parent_qualname == "<module>":
            facts.entries.append(EntryFact("main", "", "main", d.start_line, target=d.key))
