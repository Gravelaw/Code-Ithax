"""Jedi: precise targets for Python calls (IDX-07, resolver tier 2).

An adapter: it returns facts and never touches the store. Jedi runs in this process against our own
interpreter (``InterpreterEnvironment``), reads the project's files as text and never imports them or
starts the project's interpreter, so it runs no project code and needs no trust (ADR-18).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import jedi

from codeithax.core.logging import get_logger

log = get_logger("precise")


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

    def resolve(self, path: str, code: str, sites: list[CallSite]) -> list[Target]:
        """Targets for the calls in one file whose definitions are in the project; calls into the
        standard library, installed packages or nowhere are left out."""
        script = jedi.Script(code, path=str(self.root / path), project=self.project, environment=self.environment)
        lines = [line.encode() for line in code.split("\n")]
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
