"""Python language adapter: structural extraction with tree-sitter.

Phase 0 scope: definitions (modules, classes, functions, methods, module constants and variables),
call references with local resolution (same-module names and ``self.method``), and line counts.
Phase 1 adds the import table, decorators, inner blocks, test markers and Jedi upgrades.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from codeithax.core.models import Definition, EdgeKind, FileFacts, Reference, SymbolKind
from codeithax.lang.base import SubProject

_LANGUAGE = Language(tree_sitter_python.language())


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text is not None else ""


def _body_hash(node: Node) -> bytes:
    """Fingerprint that ignores whitespace and comments, for notes and history."""
    parts: list[bytes] = []

    def walk(n: Node) -> None:
        if n.type == "comment":
            return
        if n.child_count == 0:
            parts.append(n.text or b"")
        for ch in n.children:
            walk(ch)

    walk(node)
    return hashlib.sha1(b" ".join(parts), usedforsecurity=False).digest()


def _count_lines(src: bytes) -> tuple[int, int, int]:
    code = comment = blank = 0
    for raw in src.splitlines():
        line = raw.strip()
        if not line:
            blank += 1
        elif line.startswith(b"#"):
            comment += 1
        else:
            code += 1
    return code, comment, blank


def _count_errors(node: Node) -> int:
    total = 1 if (node.type == "ERROR" or node.is_missing) else 0
    if node.has_error:
        for ch in node.children:
            total += _count_errors(ch)
    return total


class _Extractor:
    def __init__(self, path: str, src: bytes) -> None:
        self.path = path
        self.src = src
        self.facts = FileFacts(path=path, lang="py")
        self._seen: Counter[str] = Counter()
        self._anon: Counter[str] = Counter()
        self._module_names: dict[str, str] = {}  # top-level name -> qualname
        self._class_members: dict[str, dict[str, str]] = {}

    def _unique(self, qualname: str) -> str:
        """Second and later definitions with the same qualname get ~N (ADR-16)."""
        self._seen[qualname] += 1
        n = self._seen[qualname]
        return qualname if n == 1 else f"{qualname}~{n}"

    def run(self, root: Node) -> FileFacts:
        module_q = "<module>"
        self.facts.definitions.append(
            Definition(
                qualname=module_q,
                name=Path(self.path).stem,
                kind=SymbolKind.MODULE,
                start_line=1,
                end_line=root.end_point[0] + 1,
            )
        )
        self._scan_block(root, parent_q=None, class_q=None, owner_q=module_q)
        self._resolve_locals()
        self.facts.parse_errors = _count_errors(root)
        self.facts.loc_code, self.facts.loc_comment, self.facts.loc_blank = _count_lines(self.src)
        return self.facts

    # -- definitions ---------------------------------------------------------------
    def _scan_block(self, node: Node, parent_q: str | None, class_q: str | None, owner_q: str) -> None:
        for child in node.named_children:
            target = child
            if child.type == "decorated_definition":
                target = child.child_by_field_name("definition") or child
            if target.type == "function_definition":
                self._function(target, child, parent_q, class_q)
            elif target.type == "class_definition":
                self._class(target, child, parent_q)
            elif child.type == "expression_statement" and parent_q is None:
                self._assignment(child)
                self._calls(child, owner_q, class_q)
            elif child.type in {
                "if_statement",
                "try_statement",
                "with_statement",
                "for_statement",
                "while_statement",
            }:
                # Definitions inside conditionals still belong to the enclosing scope.
                for sub in child.named_children:
                    if sub.type in {"block", "else_clause", "elif_clause", "except_clause", "finally_clause"}:
                        self._scan_block(
                            sub if sub.type == "block" else (sub.child_by_field_name("body") or sub),
                            parent_q,
                            class_q,
                            owner_q,
                        )
                self._calls_shallow(child, owner_q, class_q)
            else:
                self._calls(child, owner_q, class_q)

    def _function(self, node: Node, outer: Node, parent_q: str | None, class_q: str | None) -> None:
        name = _text(node.child_by_field_name("name"))
        if not name:
            return
        qual = self._unique(f"{parent_q}.{name}" if parent_q else name)
        params = _text(node.child_by_field_name("parameters"))
        ret = node.child_by_field_name("return_type")
        sig = f"{name}{params}" + (f" -> {_text(ret)}" if ret is not None else "")
        body = node.child_by_field_name("body")
        doc = None
        if body is not None and body.named_child_count:
            first = body.named_children[0]
            if (
                first.type == "expression_statement"
                and first.named_child_count
                and first.named_children[0].type == "string"
            ):
                doc = _text(first.named_children[0]).strip("\"' \n")
        kind = SymbolKind.METHOD if class_q else SymbolKind.FUNCTION
        is_test = name.startswith("test") and (class_q is None or (class_q.split(".")[-1].startswith("Test")))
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
                signature=sig,
                docstring=doc,
                body_hash=_body_hash(node),
                is_test=is_test,
            )
        )
        if parent_q is None:
            self._module_names.setdefault(name, qual)
        if class_q is not None:
            self._class_members.setdefault(class_q, {}).setdefault(name, qual)
        if body is not None:
            self._scan_function_body(body, qual, class_q)

    def _scan_function_body(self, body: Node, owner_q: str, class_q: str | None) -> None:
        for child in body.named_children:
            target = child
            if child.type == "decorated_definition":
                target = child.child_by_field_name("definition") or child
            if target.type == "function_definition":
                self._function(target, child, owner_q, None)
            elif target.type == "class_definition":
                self._class(target, child, owner_q)
            else:
                self._calls(child, owner_q, class_q)

    def _class(self, node: Node, outer: Node, parent_q: str | None) -> None:
        name = _text(node.child_by_field_name("name"))
        if not name:
            return
        qual = self._unique(f"{parent_q}.{name}" if parent_q else name)
        bases = node.child_by_field_name("superclasses")
        self.facts.definitions.append(
            Definition(
                qualname=qual,
                name=name,
                kind=SymbolKind.CLASS,
                start_line=outer.start_point[0] + 1,
                end_line=outer.end_point[0] + 1,
                parent_qualname=parent_q or "<module>",
                signature=f"class {name}{_text(bases)}",
                body_hash=_body_hash(node),
                is_test=name.startswith("Test"),
            )
        )
        if parent_q is None:
            self._module_names.setdefault(name, qual)
        if bases is not None:
            for b in bases.named_children:
                if b.type in {"identifier", "attribute"}:
                    self.facts.references.append(
                        Reference(
                            qual,
                            _text(b).split(".")[-1],
                            EdgeKind.INHERITS,
                            b.start_point[0] + 1,
                            b.start_point[1],
                        )
                    )
        body = node.child_by_field_name("body")
        if body is not None:
            self._scan_block(body, parent_q=qual, class_q=qual, owner_q=qual)

    def _assignment(self, stmt: Node) -> None:
        for expr in stmt.named_children:
            if expr.type != "assignment":
                continue
            left = expr.child_by_field_name("left")
            if left is None or left.type != "identifier":
                continue
            name = _text(left)
            kind = SymbolKind.CONSTANT if name.isupper() else SymbolKind.VARIABLE
            qual = self._unique(name)
            self.facts.definitions.append(
                Definition(
                    qualname=qual,
                    name=name,
                    kind=kind,
                    start_line=stmt.start_point[0] + 1,
                    end_line=stmt.end_point[0] + 1,
                    parent_qualname="<module>",
                    signature=_text(stmt)[:200],
                )
            )
            self._module_names.setdefault(name, qual)

    # -- references ----------------------------------------------------------------
    def _calls_shallow(self, node: Node, owner_q: str, class_q: str | None) -> None:
        for sub in node.named_children:
            if sub.type not in {"block", "else_clause", "elif_clause", "except_clause", "finally_clause"}:
                self._calls(sub, owner_q, class_q)

    def _calls(self, node: Node, owner_q: str, class_q: str | None) -> None:
        stack = [node]
        while stack:
            n = stack.pop()
            if n.type in {"function_definition", "class_definition"}:
                continue
            if n.type == "lambda":
                self._anon[owner_q] += 1
                continue
            if n.type == "call":
                fn = n.child_by_field_name("function")
                args = n.child_by_field_name("arguments")
                arg_text = " ".join(_text(args).split())[:200] if args is not None else None
                if fn is not None and fn.type == "identifier":
                    self.facts.references.append(
                        Reference(
                            owner_q,
                            _text(fn),
                            EdgeKind.CALLS,
                            n.start_point[0] + 1,
                            n.start_point[1],
                            arg_text,
                        )
                    )
                elif fn is not None and fn.type == "attribute":
                    obj = fn.child_by_field_name("object")
                    attr = _text(fn.child_by_field_name("attribute"))
                    ref = Reference(owner_q, attr, EdgeKind.CALLS, n.start_point[0] + 1, n.start_point[1], arg_text)
                    if obj is not None and _text(obj) in {"self", "cls"} and class_q is not None:
                        ref.local_target = f"__member__:{class_q}:{attr}"
                    self.facts.references.append(ref)
            stack.extend(reversed(n.named_children))

    def _resolve_locals(self) -> None:
        for r in self.facts.references:
            if r.local_target and r.local_target.startswith("__member__:"):
                _, cls, attr = r.local_target.split(":", 2)
                r.local_target = self._class_members.get(cls, {}).get(attr)
            elif r.local_target is None:
                r.local_target = self._module_names.get(r.name)
            if r.local_target == r.src_qualname and r.kind == EdgeKind.CALLS:
                pass  # recursion is a real edge; keep it


class PythonAdapter:
    lang_id: str = "py"
    file_globs: tuple[str, ...] = ("*.py", "*.pyi")

    def __init__(self) -> None:
        self._parser = Parser(_LANGUAGE)

    def detect_projects(self, root: Path) -> list[SubProject]:
        markers = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")
        if any((root / m).exists() for m in markers):
            return [SubProject(root=root, name=root.name, kind="python")]
        return []

    def extract(self, path: str, src: bytes) -> FileFacts:
        tree = self._parser.parse(src)
        return _Extractor(path, src).run(tree.root_node)
