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

from codeithax.core.models import UNREAD, EdgeKind, EntryFact, FileFacts, SymbolKind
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
    found = _walk(scope, frozenset({"assignment"}))
    return any(_text(n.child_by_field_name("left")) == name and _binder(n) == scope for n in found)


def _owner(at: Node, name: str) -> Node:
    """The function or file that an assignment to ``name`` at ``at`` binds it in, `global` and `nonlocal` followed."""
    scope = _binder(at)
    while scope.parent is not None:
        said = [
            n.type
            for n in _walk(scope, frozenset({"global_statement", "nonlocal_statement"}))
            if _binder(n) == scope and name in map(_text, n.named_children)
        ]
        if not said and (scope == _binder(at) or name in _parameters(scope) or _assigned(scope, name)):
            break  # else a `nonlocal` below looks further out
        scope = list(_scopes(scope))[-1] if "global_statement" in said else _binder(scope)
    return scope


def _py_prefixes(root: Node) -> dict[tuple[int, str], str]:
    """(function or file, router name) -> the path before its routes: `users = APIRouter(prefix="/users")` (FastAPI) and
    `users = Blueprint("users", __name__, url_prefix="/users")` (Flask). ``UNREAD`` for one that is there but
    worked out, or when two routers of one name differ."""
    out: dict[tuple[int, str], str] = {}
    for n in _walk(root, frozenset({"assignment"})):
        call = n.child_by_field_name("right")
        if call is None or call.type != "call":
            continue
        made = _text(call.child_by_field_name("function")).rsplit(".", 1)[-1]
        name = {"APIRouter": "prefix", "Blueprint": "url_prefix"}.get(made)
        if name is None:
            continue
        value = _keyword(call.child_by_field_name("arguments"), name)
        text = "" if value is None or value.type == "none" else _string(value)
        prefix = UNREAD if text is None else text.rstrip("/")
        name = _text(n.child_by_field_name("left"))
        router = (root if "." in name else _owner(n, name)).id, name  # `self.router` is seen from every method
        out[router] = prefix if out.get(router, prefix) == prefix else UNREAD
    return out


def _py_prefix(at: Node, name: str, prefixes: dict[tuple[int, str], str]) -> str:
    """The prefix of the router ``name`` as seen from ``at``. One that a function is given has none that is known."""
    for scope in _scopes(at):
        if (scope.id, name) in prefixes:
            return prefixes[scope.id, name]
        if name in _parameters(scope):
            break
    return ""


def _py_decorator(dec: Node, found: set[str], prefixes: dict[tuple[int, str], str]) -> tuple[str, str, str] | None:
    """(kind, framework, detail) for a route or CLI decorator, else None."""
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
    prefix = _py_prefix(dec, _text(expr.child_by_field_name("object")), prefixes)
    if attr in _PY_ROUTE and web and path is not None and (path.startswith("/") or (prefix and not path)):
        method = {"route": _py_methods(args), "api_route": _py_methods(args), "websocket": "WS"}.get(attr, attr.upper())
        path = prefix + path
        return "route", web[0], f"{method} {path}"
    cli = [f for f in ("click", "typer") if f in found]
    if attr in {"command", "group"} and cli:
        name = _string(first[0]) if first else None
        return "cli", cli[0], name or _string(_keyword(args, "name")) or ""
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


def python_entries(root: Node, facts: FileFacts) -> None:
    """Routes (FastAPI, Flask, Django ``path``), CLI commands (click, typer, argparse subcommands), the
    ``__main__`` guard and a package's ``__main__.py``."""
    found = _frameworks(facts)
    if "argparse" in found:
        _argparse_entries(root, facts)
    prefixes = _py_prefixes(root) if found & {"fastapi", "flask"} else {}
    at = {(d.start_line, d.start_col): d.key for d in facts.definitions if d.kind in _CALLABLE}
    for node in _walk(root, frozenset({"decorated_definition", "if_statement", "call"})):
        line = node.start_point[0] + 1
        if node.type == "decorated_definition":
            key = at.get((line, node.start_point[1]))
            for dec in (c for c in node.named_children if c.type == "decorator"):
                hit = _py_decorator(dec, found, prefixes) if key else None
                if hit:
                    facts.entries.append(EntryFact(*hit, line=line, target=key))
                    break
        elif node.type == "if_statement":
            top = node.parent is not None and node.parent.type == "module"
            if top and _is_main_guard(node.child_by_field_name("condition"), ("__name__", '"__main__"')):
                facts.entries.append(EntryFact("main", "", "__main__", line, target="<module>"))
        elif "django" in found:
            fn = node.child_by_field_name("function")
            if fn is not None and fn.type == "attribute":
                fn = fn.child_by_field_name("attribute")
            name = _text(fn)
            args = _positional(node.child_by_field_name("arguments"))
            route = _string(args[0]) if args else None
            if name in {"path", "re_path"} and route is not None and len(args) > 1:
                view = args[1]
                if _is_name(view):
                    row, col = view.start_point
                    facts.entries.append(EntryFact("route", "django", route, row + 1, ref_col=col))
    _package_main(root, facts)


# -- JavaScript and TypeScript ---------------------------------------------------------------------------


def js_entries(root: Node, facts: FileFacts) -> None:
    """Express routes whose handler is a named function (``app.get("/users", auth, listUsers)``) and the
    ``require.main === module`` guard. An inline handler has no symbol of its own, so it is left out."""
    express = "express" in _frameworks(facts)
    for node in _walk(root, frozenset({"call_expression", "if_statement"})):
        line = node.start_point[0] + 1
        if node.type == "if_statement":
            top = node.parent is not None and node.parent.type == "program"
            if top and _is_main_guard(node.child_by_field_name("condition"), ("require.main", "module")):
                facts.entries.append(EntryFact("main", "", "require.main", line, target="<module>"))
            continue
        fn = node.child_by_field_name("function")
        if not express or fn is None or fn.type != "member_expression":
            continue
        method = _text(fn.child_by_field_name("property"))
        args = _positional(node.child_by_field_name("arguments"))
        path = _string(args[0]) if args else None
        if method in ROUTE_METHODS | {"all"} and path is not None and path.startswith("/") and len(args) > 1:
            handler = args[-1]
            if handler.type in {"identifier", "member_expression"}:
                row, col = handler.start_point
                facts.entries.append(EntryFact("route", "express", f"{method.upper()} {path}", row + 1, ref_col=col))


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
