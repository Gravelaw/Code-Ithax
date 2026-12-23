"""Which files the index leaves out: built-in folders, dot folders, a block run's scratch tests,
`.gitignore` files at any depth, the root `.codeithaxignore` and the workspace's skip setting (ADR-71)."""

from __future__ import annotations

import re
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


_GLOB = re.compile(r"\\(.)|(/?)\*\*(/|$)|\*+|\?|\[([!^]?)(\]?[^\]]*)\]|(.)", re.S)


def _rule(line: str) -> tuple[bool, bool, re.Pattern[str]] | None:
    """One `.gitignore` line: whether it keeps instead of ignoring, whether it is for folders only, and what
    it matches, from the file's own folder. None for a line git takes for nothing (blank, `#`, a lone `!`)."""
    text = re.sub(r"(?<!\\) +$", "", line.rstrip("\r\n"))
    if not text or text.startswith("#"):
        return None
    keep, text = text.startswith("!"), text.removeprefix("!")
    body = text.removesuffix("/")
    if not body or re.search(r"(?<!\\)(\\\\)*\\$", body):  # nothing, or an escape of nothing
        return None

    def part(m: re.Match[str]) -> str:
        escaped, before, after, negated, chars, plain = m.groups()
        if escaped is not None or plain is not None:
            return re.escape(escaped or plain)
        if after is not None and (before or m.start() == 0):
            return before + ("(?:.*/)?" if after else ".+")  # `a/**/b`, `**/b`, and what is inside `a/**`
        if chars is not None:
            return f"[{'^/' if negated else ''}{chars.replace('[', chr(92) + '[')}]"
        # Else one star, or two that are not a whole part (`a**/b`).
        return "[^/]" if m[0] == "?" else f"{before or ''}[^/]*{after or ''}"

    try:
        found = re.compile(("" if "/" in body else "(?:.*/)?") + _GLOB.sub(part, body.removeprefix("/")), re.S)
    except re.error:
        return None
    return keep, text.endswith("/"), found


def gitignored(top: Path, rel: str) -> bool:
    """Whether the `.gitignore` files of the repository at ``top`` leave the file ``rel`` out. As git reads
    them: the last line that matches a folder or file itself wins, a deeper file's before a shallower one's,
    and nothing under an ignored folder comes back (pathspec, which the index uses, also lets a line for a
    folder speak for what is in it). They alone decide, as they do for everyone with a copy: a person's own
    exclude files are not read."""
    parts = rel.split("/")
    files: list[list[tuple[bool, bool, re.Pattern[str]]]] = []  # from the top folder down to the one looked in
    for i in range(1, len(parts) + 1):
        try:
            text = top.joinpath(*parts[: i - 1], ".gitignore").read_text("utf-8", "replace")
        except OSError:
            text = ""
        files.append([rule for line in text.split("\n") if (rule := _rule(line)) is not None])
        keeps = (
            keep
            for depth in range(i - 1, -1, -1)
            for keep, folder, found in reversed(files[depth])
            if not (folder and i == len(parts)) and found.fullmatch("/".join(parts[depth:i]))
        )
        if not next(keeps, True):
            return True
    return False
