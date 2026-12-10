"""Jedi: precise targets for Python calls (IDX-07, resolver tier 2).

An adapter: it returns facts and never touches the store. Jedi runs in this process against our own
interpreter (``InterpreterEnvironment``) and reads Python files as text; it never starts the project's
interpreter. It does import compiled extension modules (.so, .pyd) it finds on its path, to inspect
them, and the workspace is on that path: a project with extensions in its own tree would run native
code. The caller checks ``compiled_extensions`` and asks for trust first in that case (ADR-18).
"""

from __future__ import annotations

import importlib.machinery
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import jedi

from codeithax.core.logging import get_logger

log = get_logger("precise")

# Jedi keeps process-wide caches and is not documented as thread-safe; jobs for two workspaces share it.
_JEDI = threading.Lock()
_SKIP = {"node_modules", "__pycache__", "site-packages", "dist-packages", "build", "dist"}


def compiled_extensions(root: Path) -> list[str]:
    """Compiled extension modules Jedi could import from the workspace: files with an extension-module
    suffix in folders an import can reach (every folder name an identifier, so not .venv or .git)."""
    suffixes = (*importlib.machinery.EXTENSION_SUFFIXES, ".pyd", ".so")
    found: list[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.isidentifier() and d not in _SKIP]
        found += [str(Path(folder, f).relative_to(root).as_posix()) for f in files if f.endswith(suffixes)]
    return sorted(found)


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
