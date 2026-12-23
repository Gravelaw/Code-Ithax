"""The parameters a block takes, for a form with a field for each (RUN-01).

Python's come from the file as it is now, parsed; the other languages' from the signature the index holds.
A list that cannot be read for sure is None, and the form then asks for the whole array.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from typing import Any

from codeithax.index.indexer import content_hash
from codeithax.runner.cpp_blocks import named as cpp_named
from codeithax.services.blocks import _decorator_name, _overload_key, says_static, target
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow

Param = dict[str, Any]
_CLOSES = {")": "(", "]": "[", "}": "{", ">": "<"}


def describe(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    """``params``: what the block is called with; ``init``: what makes the instance a method is called on
    (empty for a function, and for a method called on its class). Each is None when it cannot be read."""
    sym, method = target(ws, symbol_id)
    if sym.lang == "py":
        params, init = _python(ws, sym)
    elif sym.lang == "cpp":
        params, init = _cpp_params(ws, sym), _cpp_init(ws, sym)
    else:
        params, init = _from_signature(sym), _js_init(ws, sym)
    return {"params": params, "init": init if method else []}


def _param(name: str, kind: str = "positional", type_: str | None = None, default: str | None = None) -> Param:
    """``kind``: positional, positional_only, keyword, rest (``*args``, ``...rest``) or keywords (``**kwargs``)."""
    required = default is None and kind not in {"rest", "keywords"}
    return {"name": name, "kind": kind, "type": type_, "default": default, "required": required}


# -- Python ------------------------------------------------------------------------


def _python(ws: Workspace, sym: SymbolRow) -> tuple[list[Param] | None, list[Param] | None]:
    try:
        source = (ws.root / sym.path).read_bytes()
        tree = ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return None, None
    found = _find(tree, sym, ws.store.file_hash(sym.path) == content_hash(source))
    if found is None:
        return None, None
    fn, owner = found
    decorators = {_decorator_name(d) for d in fn.decorator_list}
    bound = owner is not None and "staticmethod" not in decorators
    params = _arguments(fn.args, bound)
    if decorators - {"staticmethod", "classmethod", "property", "cached_property", "override", "abstractmethod"}:
        params = None  # another decorator may change what it is called with
    if owner is None or decorators & {"staticmethod", "classmethod"}:
        return params, []
    return params, _python_init(owner)


_Def = tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.ClassDef | None]


def _find(tree: ast.Module, sym: SymbolRow, as_indexed: bool) -> _Def | None:
    """The ``def`` of the symbol's qualified name and the class it is in. Its lines choose between several of
    that name, in a file that is still as it was indexed."""
    name = re.sub(r"~\d+(?=\.|$)", "", sym.qualname)
    named = [(fn, owner) for path, fn, owner in _defs(tree) if path == name]
    if len(named) > 1:
        named = [d for d in named if as_indexed and sym.start_line <= d[0].lineno <= sym.end_line]
    return named[0] if len(named) == 1 else None


def _defs(
    node: ast.AST, owner: ast.ClassDef | None = None, path: str = ""
) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, ast.ClassDef | None]]:
    """Every function outside other functions, with its qualified name and its class."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield path + child.name, child, owner
        elif isinstance(child, ast.ClassDef):
            yield from _defs(child, child, f"{path}{child.name}.")
        else:
            yield from _defs(child, owner, path)


def _python_init(owner: ast.ClassDef) -> list[Param] | None:
    makers = [n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name in {"__init__", "__new__"}]
    if owner.decorator_list or owner.keywords:
        return None  # a dataclass, say: its parameters are not written as a def
    if len(makers) == 1 and not makers[0].decorator_list:
        return _arguments(makers[0].args, True)
    plain = all(isinstance(b, ast.Name) and b.id == "object" for b in owner.bases)
    return [] if not makers and plain else None  # otherwise a base class's


def _arguments(a: ast.arguments, bound: bool) -> list[Param] | None:
    def text(node: ast.expr | None) -> str | None:
        return None if node is None else ast.unparse(node)

    positional = [(p, "positional_only") for p in a.posonlyargs] + [(p, "positional") for p in a.args]
    defaults = [None] * (len(positional) - len(a.defaults)) + [text(d) for d in a.defaults]
    out = [_param(p.arg, kind, text(p.annotation), d) for (p, kind), d in zip(positional, defaults, strict=True)]
    if bound:
        if not out:
            return None  # self comes in through *args
        out = out[1:]
    if a.vararg:
        out.append(_param(a.vararg.arg, "rest", text(a.vararg.annotation)))
    out += [
        _param(p.arg, "keyword", text(p.annotation), text(d)) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True)
    ]
    if a.kwarg:
        out.append(_param(a.kwarg.arg, "keywords", text(a.kwarg.annotation)))
    return out


# -- JavaScript, TypeScript and C++: from the signature ----------------------------


def _from_signature(sym: SymbolRow, name: str = "") -> list[Param] | None:
    parts = _split(sym.signature or "", name or sym.name)
    if parts is None:
        return None
    out = [_cpp_param(p, n) if sym.lang == "cpp" else _js_param(p, sym.lang) for n, p in enumerate(parts, 1)]
    return [p for p in out if p["name"] != "this"]  # TypeScript's `this` is a type, not an argument


def _split(signature: str, name: str) -> list[str] | None:
    """The parameters as written, or None when the brackets do not add up."""
    m = re.search(rf"(?<![\w$]){re.escape(name)}\s*(?:<[^()]*>\s*)?\(", signature)
    if m is None:
        return None
    parts, start = [], m.end()
    for i, c, depth in _walk(signature, m.end()):
        if depth == 0 and c in ",)":
            parts.append(signature[start:i].strip())
            start = i + 1
            if c == ")":
                return [p for p in parts if p] if parts != ["void"] else []
    return None


def _walk(text: str, start: int = 0) -> Iterator[tuple[int, str, int]]:
    """Each character outside strings with how deep in brackets it is; stops at a bracket that closes one
    opened before ``start``, and early at brackets that do not pair or at a comment: an indexed C++ signature
    is one line, so where a ``//`` comment ended is not known."""
    opened: list[str] = []
    quote = ""
    i = start
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif text.startswith(("//", "/*"), i):
            return
        elif c in "([{<":
            yield i, c, len(opened)
            opened.append(c)
        elif c in _CLOSES and not (c == ">" and text[i - 1] in "=-"):  # `=>` and `->` close nothing
            if not opened:
                yield i, c, 0
                return
            if opened.pop() != _CLOSES[c]:
                return  # a `<` that is a comparison, say
        else:
            yield i, c, len(opened)
        i += 1


def _cut(text: str, mark: str) -> tuple[str, str | None]:
    """The text before and after the first ``mark`` outside brackets and strings."""
    for i, c, depth in _walk(text):
        if depth == 0 and c == mark and text[i : i + 2] != "=>":
            return text[:i].strip(), text[i + 1 :].strip()
    return text.strip(), None


def _js_param(text: str, lang: str) -> Param:
    rest = text.startswith("...")
    head, default = _cut(text.removeprefix("..."), "=")
    name, type_ = _cut(head, ":")
    name = re.sub(r"^(?:(?:public|private|protected|readonly|override)\s+)+", "", name)  # a constructor's field
    optional = name.endswith("?")
    out = _param(name.rstrip("? "), "rest" if rest else "positional", type_, default)
    return {**out, "required": False} if optional or lang == "js" else out  # JavaScript lets any be left out


def _cpp_param(text: str, n: int) -> Param:
    head, default = _cut(text, "=")
    if head == "...":
        return _param("...", "rest")
    words = re.match(r"^(.*?)([A-Za-z_]\w*)$", head, re.DOTALL)
    if words and cpp_named(words.group(1).strip(), words.group(2)):
        return _param(words.group(2), "positional", words.group(1).strip(), default)
    return _param(f"argument {n}", "positional", head, default)


def _js_init(ws: Workspace, sym: SymbolRow) -> list[Param] | None:
    owner = ws.store.get_symbol(sym.parent_id) if sym.parent_id else None
    if owner is None:
        return None
    modifiers = r"(?:(?:override|readonly|async|get|accessor)\s+)*\*?\s*"
    if re.search(rf"\bstatic\s+{modifiers}{re.escape(sym.name)}(?![\w$])", _text(ws, sym)):
        return []
    makers = [s for s in ws.store.children(owner.id) if s.name == "constructor"]
    if len(makers) == 1:
        return _from_signature(makers[0])
    # With no constructor of its own, a class that extends another is made with that one's arguments.
    head = _class_head(_text(ws, owner), owner.name)
    return [] if not makers and head is not None and not re.search(r"\bextends\b", head) else None


def _text(ws: Workspace, sym: SymbolRow) -> str:
    """The symbol's text in its file."""
    try:
        lines = (ws.root / sym.path).read_bytes().splitlines()[sym.start_line - 1 : sym.end_line]
    except OSError:
        return ""
    lines[:1] = [line[sym.start_col :] for line in lines[:1]]  # a byte column
    return b"\n".join(lines).decode("utf-8", "replace")


def _class_head(text: str, name: str) -> str | None:
    """What a class says between its name and its body, without what is in brackets (type parameters, say);
    None when it cannot be found."""
    found = re.search(rf"\bclass\s+{re.escape(name)}(?![\w$])", text)
    if found is None:
        return None
    head = ""
    for _, c, depth in _walk(text, found.end()):
        if depth == 0 and c == "{":
            return head
        head += c if depth == 0 else ""
    return None


def _written(ws: Workspace, sym: SymbolRow) -> list[SymbolRow]:
    """The block wherever it is declared or defined with these parameters, itself included: a header's
    declaration has the ``static`` and the defaults that its definition does not repeat."""
    qualname = sym.qualname.split("#")[0]
    mine = _overload_key(sym.signature or "", sym.name, sym.id)
    return [
        s
        for s in ws.store.symbols_named(sym.name, "cpp")
        if s.qualname.split("#")[0] == qualname and _overload_key(s.signature or "", sym.name, s.id) == mine
    ]


def _cpp_params(ws: Workspace, sym: SymbolRow) -> list[Param] | None:
    params = _from_signature(sym)
    if params is None:
        return None
    for other in _written(ws, sym):
        for p, q in zip(params, _from_signature(other) or [], strict=False):
            if p["default"] is None and q["default"] is not None:
                p.update(default=q["default"], required=False)
    return params


def _cpp_init(ws: Workspace, sym: SymbolRow) -> list[Param] | None:
    """The class's one constructor's; None with several, or none written."""
    parts = sym.qualname.split("#")[0].split("::")
    if len(parts) < 2:
        return None
    if any(says_static(s.signature or "", sym.name) for s in _written(ws, sym)):
        return []
    maker = "::".join([*parts[:-1], parts[-2]])
    found = [s for s in ws.store.symbols_named(parts[-2], "cpp") if s.qualname.split("#")[0] == maker]
    lists = [_from_signature(s) for s in found if s.kind == "method"]
    types = {str([p["type"] for p in ps]) if ps is not None else None for ps in lists}
    if len(types) != 1 or None in types:
        return None
    # A declaration has the defaults, which its definition does not repeat.
    return max((ps for ps in lists if ps is not None), key=lambda ps: sum(not p["required"] for p in ps))
