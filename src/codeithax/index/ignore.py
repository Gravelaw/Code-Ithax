"""Which files the index leaves out: built-in folders, dot folders, a block run's scratch tests,
`.gitignore` files at any depth, the root `.codeithaxignore` and the workspace's skip setting (ADR-71)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pathspec

from codeithax.core.ws_settings import load_skip

ALWAYS_SKIP = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".codeithax",
        ".idea",
        ".vscode",
    }
)
IGNORE_FILES = (".gitignore", ".codeithaxignore")
# In the name of the scratch test a block run writes beside its file for a moment (ADR-64,
# runner.blocks.SCRATCH_MARK): never indexed, so a watcher never sees it come and go.
BLOCK_SCRATCH = ".codeithax-block-"


class IgnoreRules:
    """Git's rules for ignore files: a `.gitignore` applies to its own folder and below, with paths
    relative to that folder; a deeper file overrides a shallower one, and within a file the last
    matching line wins. A file inside an ignored folder stays ignored. `.codeithaxignore` is read at the
    root only. Ignore files are read once per folder; make a new instance after one changes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._specs: dict[str, pathspec.PathSpec[Any] | None] = {}

    def _spec(self, folder: str) -> pathspec.PathSpec[Any] | None:
        """The rules in one folder ("" for the root, else "a/b/")."""
        if folder not in self._specs:
            lines: list[str] = []
            for name in IGNORE_FILES if folder == "" else IGNORE_FILES[:1]:
                f = self.root / folder / name
                try:
                    lines += f.read_text("utf-8", "replace").splitlines()
                except OSError:
                    continue
            if folder == "":
                lines += load_skip(self.root)  # the user's skip setting (ADR-71), after the files: it wins
            self._specs[folder] = pathspec.GitIgnoreSpec.from_lines(lines) if lines else None
        return self._specs[folder]

    def match(self, rel: str, is_dir: bool) -> bool:
        """Whether rules in rel's own and enclosing folders ignore it. Does not look at whether an
        enclosing folder is itself ignored: a walk that skips ignored folders never asks."""
        parts = rel.split("/")
        name = parts[-1]
        if is_dir and (name in ALWAYS_SKIP or name.startswith(".")):
            return True
        if not is_dir and BLOCK_SCRATCH in name:
            return True
        result = False
        for depth in range(len(parts)):
            spec = self._spec("".join(p + "/" for p in parts[:depth]))
            if spec is None:
                continue
            hit = spec.check_file("/".join(parts[depth:]) + ("/" if is_dir else "")).include
            if hit is not None:
                result = hit
        return result

    def ignored(self, rel: str, is_dir: bool = False) -> bool:
        """Whether a path is left out, its enclosing folders included (for watcher events)."""
        parts = rel.split("/")
        for i in range(1, len(parts)):
            if self.match("/".join(parts[:i]), is_dir=True):
                return True
        return self.match(rel, is_dir)


def gitignored(top: Path, rel: str) -> bool:
    """Whether the `.gitignore` files of the repository at ``top`` leave the file ``rel`` out. As git reads
    them: a deeper file overrides a shallower one, and nothing under an ignored folder comes back. They
    alone decide, as they do for everyone with a copy: a person's own exclude files are not read."""
    parts = rel.split("/")
    specs: list[pathspec.PathSpec[Any]] = []  # of the folders from the top down to the one looked in
    for i in range(1, len(parts) + 1):
        try:
            lines = top.joinpath(*parts[: i - 1], ".gitignore").read_text("utf-8", "replace").splitlines()
        except OSError:
            lines = []
        specs.append(pathspec.GitIgnoreSpec.from_lines(lines))
        name = "" if i == len(parts) else "/"
        hits = [spec.check_file("/".join(parts[depth:i]) + name).include for depth, spec in enumerate(specs)]
        if next((hit for hit in reversed(hits) if hit is not None), False):
            return True
    return False
