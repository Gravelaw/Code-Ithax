"""Where a C++ ``#include`` may go inside the workspace (IDX-03, ADR-29).

The include folders come from the compilation database, ``compile_commands.json`` (found as
``lang.cpp.adapter.find_compile_commands`` finds it): every ``-I``, ``-isystem``, ``-idirafter`` and
``-iquote`` folder of every entry that lies inside the workspace. ``-iquote`` folders serve quoted
includes only. The folders of all entries are pooled: an include is looked for in each, and only a header
found in exactly one of them is bound.

Like the JavaScript configs, the folders are read once per full index pass and kept in index.db, and a
change to the database makes the watcher run a full pass (``is_compile_db``).
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.core.logging import get_logger
from codeithax.lang.cpp.adapter import find_compile_commands

log = get_logger("index")

_COMPILE_DB = "compile_commands.json"
_BOTH = ("-I", "-isystem", "-idirafter", "--include-directory=", "--include-directory")
_SEPARATE_ONLY = ("--include-directory",)  # long flags whose value is the next argument, never glued on
_QUOTE = ("-iquote",)


def is_compile_db(rel: str) -> bool:
    """Whether a workspace-relative path is where the compilation database is looked for: the root or a
    build folder one level down. Such a file counts even when ignored, as build folders usually are."""
    folder, _, name = rel.rpartition("/")
    if name != _COMPILE_DB:
        return False
    return not folder or (
        "/" not in folder and (folder in {"build", "out"} or folder.startswith(("build-", "cmake-build-")))
    )


@dataclass
class CppConfig:
    quote: list[str] = field(default_factory=list)  # -iquote folders, workspace-relative
    angle: list[str] = field(default_factory=list)  # -I, -isystem and -idirafter folders
    database: bool = False  # a compilation database names at least one folder in the workspace

    def to_json(self) -> str:
        return json.dumps({"quote": self.quote, "angle": self.angle, "database": self.database}, sort_keys=True)

    @classmethod
    def from_json(cls, text: str | None) -> CppConfig:
        if not text:
            return cls()
        data = json.loads(text)
        return cls(list(data["quote"]), list(data["angle"]), bool(data["database"]))


_DRIVE = re.compile(r"(?<![A-Za-z])[A-Za-z]:\\")


def _args(entry: dict[str, Any]) -> list[str]:
    args = entry.get("arguments")
    if isinstance(args, list):
        return [a for a in args if isinstance(a, str)]
    command = entry.get("command")
    if isinstance(command, str):
        # A Windows database names a drive (`-IC:\ws\include`), and POSIX splitting would drop its
        # backslashes; elsewhere a backslash is a POSIX escape (`-I/my\ dir`, `-DV=\"1\"`).
        windows = _DRIVE.search(command) is not None
        try:
            words = shlex.split(command, posix=not windows)
        except ValueError:
            return []
        return [w.replace('"', "") for w in words] if windows else words
    return []


def _inside(root: Path, base: str, folder: str) -> str | None:
    """A folder named in the database as a workspace-relative path, or None when it is outside."""
    full = os.path.normpath(os.path.join(base, folder))
    for top in dict.fromkeys((str(root), os.path.realpath(root))):
        try:
            rel = os.path.relpath(full, top)
        except ValueError:  # another drive on Windows: outside the workspace
            continue
        if rel == ".":
            return ""
        if not rel.startswith("..") and not os.path.isabs(rel):
            return posixpath.normpath(rel.replace(os.sep, "/"))
    return None


def read_cpp_config(root: Path) -> CppConfig:
    """The include folders the compilation database gives, in the order first seen."""
    cfg = CppConfig()
    path = find_compile_commands(root)
    if path is None:
        return cfg
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.info("cannot read %s: %s", path, e)
        return cfg
    quote: dict[str, None] = {}
    angle: dict[str, None] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        base = entry.get("directory") if isinstance(entry.get("directory"), str) else str(path.parent)
        args = _args(entry)
        for i, arg in enumerate(args):
            for flag in (*_QUOTE, *_BOTH):
                if arg == flag and i + 1 < len(args):
                    value = args[i + 1]
                elif arg.startswith(flag) and len(arg) > len(flag) and flag not in _SEPARATE_ONLY:
                    value = arg[len(flag) :]
                else:
                    continue
                rel = _inside(root, str(base), value)
                if rel is not None:
                    (quote if flag in _QUOTE else angle)[rel] = None
                break
    cfg.quote, cfg.angle = list(quote), list(angle)
    cfg.database = bool(quote or angle)
    return cfg
