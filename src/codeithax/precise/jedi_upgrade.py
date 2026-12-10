"""Jedi: precise targets for Python calls (IDX-07, resolver tier 2).

An adapter: it returns facts and never touches the store. Jedi runs in this process against our own
interpreter (``InterpreterEnvironment``) and reads Python files as text; it never starts the project's
interpreter. It imports compiled extension modules (.so, .pyd) only from our interpreter's own path
(``load_unsafe_extensions=False``), never from the workspace, which is added to the path Jedi searches
for source only. That holds while no entry of our own path lies inside the workspace (or contains it);
``safe_for`` checks that, and the caller asks for trust otherwise (ADR-18).
"""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import jedi

from codeithax.core.logging import get_logger

log = get_logger("precise")

# Jedi keeps process-wide caches and is not documented as thread-safe; jobs for two workspaces share it.
_JEDI = threading.Lock()


def safe_for(root: Path) -> bool:
    """Whether Jedi can analyse ``root`` without importing anything from it: no entry of this
    interpreter's own path (where Jedi loads compiled modules from) lies inside the workspace, and the
    workspace lies inside none of them."""
    ws = root.resolve()
    for entry in sys.path:
        if not entry:
            continue  # Jedi drops the empty entry (the current folder) itself
        p = Path(entry).resolve()
        if p.is_relative_to(ws) or ws.is_relative_to(p):
            return False
    return True


@dataclass(frozen=True, slots=True)
class CallSite:
    """A call to resolve: ``col`` is the byte column where the call starts (its object, for a method)."""

    ref_id: int
    line: int
    col: int
    name: str


@dataclass(frozen=True, slots=True)
class Target:
    """Where Jedi says a call goes: a definition in a project file (workspace-relative path)."""

    ref_id: int
    path: str
    line: int
    name: str


class JediResolver:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        # The workspace root is the only extra import path; smart_sys_path would add guesses.
        self.project = jedi.Project(
            self.root, load_unsafe_extensions=False, smart_sys_path=False, added_sys_path=[str(self.root)]
        )
        self.environment = jedi.InterpreterEnvironment()

    def resolve(self, path: str, data: bytes, sites: list[CallSite]) -> list[Target]:
        """Targets for the calls in one file whose definitions are in the project; calls into the
        standard library, installed packages or nowhere are left out."""
        with _JEDI:
            return self._resolve(path, data, sites)

    def _resolve(self, path: str, data: bytes, sites: list[CallSite]) -> list[Target]:
        code = data.decode("utf-8", "replace")
        try:
            script = jedi.Script(code, path=str(self.root / path), project=self.project, environment=self.environment)
        except Exception:
            log.warning("jedi could not read %s", path, exc_info=True)
            return []
        lines = data.split(b"\n")  # the file's own bytes, so tree-sitter's byte columns line up
        out: list[Target] = []
        for site in sites:
            if not 1 <= site.line <= len(lines):
                continue
            text = lines[site.line - 1]
            # The called name itself: the first `name(` at or after the start of the call.
            m = re.compile(rb"\b" + re.escape(site.name.encode()) + rb"\s*\(").search(text, site.col)
            if m is None:
                continue
            column = len(text[: m.start()].decode("utf-8", "replace"))
            try:
                names = script.goto(site.line, column, follow_imports=True)
            except Exception:  # Jedi gives up on some code; the static edge stays as it is
                log.debug("jedi could not resolve %s:%d", path, site.line, exc_info=True)
                continue
            for n in names:
                rel = self._relative(n.module_path)
                if rel is not None and n.line is not None and n.type in {"function", "class"}:
                    out.append(Target(site.ref_id, rel, n.line, n.name))
                    break
        return out

    def _relative(self, module_path: Path | None) -> str | None:
        if module_path is None:
            return None
        try:
            return Path(module_path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return None
