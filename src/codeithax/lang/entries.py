"""Entry points of execution flows (ADPT-02, ADR-51), found from the parse tree: facts only.

A flow starts where something outside the code calls in: a ``main``, a CLI command or an HTTP route. Each
detector reads a framework's documented way of declaring one, and only in a file that imports the
framework, so a ``@cache.get("/x")`` in a file without FastAPI or Flask is no route. Tests are entry points
too; the store takes them from the symbols it holds (``is_test``), so no adapter repeats them here.
"""

from __future__ import annotations

from collections.abc import Iterator

from tree_sitter import Node

from codeithax.core.models import EdgeKind, EntryFact, FileFacts, SymbolKind
from codeithax.lang.common import _text

ROUTE_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "options"})
_PY_ROUTE = ROUTE_METHODS | {"route", "api_route", "websocket"}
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


def _py_decorator(dec: Node, found: set[str]) -> tuple[str, str, str] | None:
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
    if attr in _PY_ROUTE and web and path is not None and path.startswith("/"):
        method = {"route": _py_methods(args), "api_route": _py_methods(args), "websocket": "WS"}.get(attr, attr.upper())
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


def _scopes(node: Node) -> Iterator[Node]:
    """The functions around ``node``, innermost first, then the file."""
    up = node.parent
    while up is not None:
        if up.type == "function_definition" or up.parent is None:
            yield up
        up = up.parent


def _parameters(function: Node) -> set[str]:
    """The names of a function's parameters; none for a file."""
    params = function.child_by_field_name("parameters")
    out: set[str] = set()
    for p in params.named_children if params is not None else ():
        name = p.child_by_field_name("name") or (p if p.type == "identifier" else next(iter(p.named_children), None))
        out.add(_text(name))  # `/` and `*` alone name nothing
    return out


def _rebound(node: Node) -> list[tuple[str, Node | None]]:
    """The names a node binds, each with its value when that is one expression (``p = ...``, ``(p := ...)``)."""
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
    return [(_text(n), None) for n in _walk(target, frozenset({"identifier"}))]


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

    for node in _walk(root, frozenset({"assignment", "call", "for_statement", "as_pattern", "named_expression"})):
        if node.type != "call":
            for name, value in _rebound(node):
                parsers[next(_scopes(node)).id, name] = _subcommand(value)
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
            if value.type in {"identifier", "attribute"}:
                row, col = value.start_point
                facts.entries.append(EntryFact("cli", "argparse", command, row + 1, ref_col=col))


def python_entries(root: Node, facts: FileFacts) -> None:
    """Routes (FastAPI, Flask, Django ``path``), CLI commands (click, typer, argparse subcommands), the
    ``__main__`` guard and a package's ``__main__.py``."""
    found = _frameworks(facts)
    if "argparse" in found:
        _argparse_entries(root, facts)
    at = {(d.start_line, d.start_col): d.key for d in facts.definitions if d.kind in _CALLABLE}
    for node in _walk(root, frozenset({"decorated_definition", "if_statement", "call"})):
        line = node.start_point[0] + 1
        if node.type == "decorated_definition":
            key = at.get((line, node.start_point[1]))
            for dec in (c for c in node.named_children if c.type == "decorator"):
                hit = _py_decorator(dec, found) if key else None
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
                if view.type in {"identifier", "attribute"}:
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


# -- C++ -------------------------------------------------------------------------------------------------


def cpp_entries(facts: FileFacts) -> None:
    """A ``main`` function at file scope (not inside a namespace or class)."""
    for d in facts.definitions:
        if d.name == "main" and d.kind == SymbolKind.FUNCTION and d.parent_qualname == "<module>":
            facts.entries.append(EntryFact("main", "", "main", d.start_line, target=d.key))
