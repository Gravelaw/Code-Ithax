"""Where the history walker reads git from (ADR-38): pygit2, or the `git` program for a repository
pygit2 cannot open (libgit2 1.9 reads no SHA-256 repository). Both give the same facts: HEAD's
first-parent line, each commit's metadata, the files it changed against a parent with renames
detected, and blob contents. Reading git runs nothing of the project: the `git` program gets the
server's filtered environment, no system or global configuration, settings that would make it run a
program named in the repository's own configuration (signature checks, pagers, fsmonitor) turned off,
no lazy fetch of a partial clone's missing objects (a missing blob is not read) and no replace refs,
and only listing and object commands, which run no hooks, filters, text conversions or external diffs.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Protocol

import pygit2

from codeithax.lang.notebook import NOTEBOOK_MAX_BYTES
from codeithax.runner.editor import resolve
from codeithax.runner.limits import safe_env

MAX_BLOB = 2_000_000  # a larger file is not parsed (as the index skips large files)


def blob_limit(path: str) -> int:
    """The largest version of a file read: a notebook's outputs make it large, but only its code is parsed
    (ADR-61, as the index reads it)."""
    return NOTEBOOK_MAX_BYTES if path.endswith(".ipynb") else MAX_BLOB


LAZY_FETCH_OFF = (2, 45)  # the first git that honours GIT_NO_LAZY_FETCH
GIT_FATAL = 128  # the exit code of a git program that gives up (its `die`)
GIT_TIMEOUT_S = 600.0  # one `git` listing (rev-list, log, diff-tree)


class HistoryError(Exception):
    """The workspace's history cannot be read (no repository, or none this machine can read)."""


class NoRepositoryError(HistoryError):
    """The folder is not in a git repository: nothing is broken, there is only no history."""


@dataclass(frozen=True, slots=True)
class CommitInfo:
    rev: str
    parent: str | None  # the first parent
    time: str  # ISO 8601, UTC, from the committer's time
    author: str
    message: str  # the first line
    boundary: bool = False  # a shallow clone's oldest commit: its parent is not here, so it is not read


@dataclass(frozen=True, slots=True)
class FileChange:
    old_path: str | None  # None: added
    old_blob: str | None
    new_path: str | None  # None: deleted
    new_blob: str | None


class GitSource(Protocol):
    workdir: Path

    def head(self) -> str | None:
        """HEAD's commit id; None for a repository with no commit yet."""
        ...

    def line(self) -> list[CommitInfo]:
        """HEAD's first-parent line, newest first; empty for a repository with no commit."""
        ...

    def changes(self, commit: CommitInfo) -> list[FileChange]:
        """The files ``commit`` changed against its first parent (against nothing for a root commit),
        with renames paired."""
        ...

    def blob(self, oid: str, limit: int = MAX_BLOB) -> bytes | None:
        """A blob's bytes; None when it is over ``limit`` bytes, binary or missing."""
        ...

    def has(self, oid: str) -> bool:
        """Whether an object is here: a partial clone lacks some, and none is fetched."""
        ...

    def tree(self, rev: str) -> dict[str, str] | None:
        """Every file of a commit's tree, path -> blob id, and each submodule as its folder (``path/``) ->
        ""; symbolic links are left out (their blob is the link's target path, not a file's text). None when
        ``rev`` names no commit. ``rev`` is checked with ``check_rev`` first. Raises ``HistoryError`` when a
        folder of it is not here (a partial clone)."""
        ...

    def close(self) -> None: ...


_REV = re.compile(r"HEAD(?:[~^][0-9]{0,6})*|[0-9a-f]{4,64}")


_LINK = 0o120000  # git's mode for a symbolic link


def check_rev(rev: str) -> str:
    """A revision this reads: ``HEAD`` with ``~N``/``^N`` steps, or a commit id (abbreviated or whole).
    Anything else is refused, so a revision is never read as a git option or a path."""
    if not _REV.fullmatch(rev):
        raise HistoryError(f"not a revision this reads: {rev!r} (HEAD, HEAD~N or a commit id)")
    return rev


def _is(rev: str, commit: str) -> bool:
    """Whether the commit ``rev`` resolved to is the one it names: a hex ``rev`` that git read as a branch
    or tag of that name (which it prefers) names another commit, and is refused."""
    return rev.startswith("HEAD") or commit.startswith(rev)


def blob_id(data: bytes, like: str) -> str:
    """The id git gives ``data`` as a blob, in the object format of ``like`` (an id of the same
    repository: 40 hex digits for SHA-1, 64 for SHA-256)."""
    algo = "sha256" if len(like) == 64 else "sha1"
    return hashlib.new(algo, b"blob %d\0" % len(data) + data).hexdigest()


def open_source(root: Path) -> GitSource:
    """pygit2 when it can open the repository around ``root``, else the `git` program when that can."""
    try:
        path = pygit2.discover_repository(str(root))
        if path is None:
            raise NoRepositoryError(f"{root} is not inside a git repository")
        return _Pygit2(pygit2.Repository(path), root)
    except pygit2.GitError as e:  # libgit2 1.9 cannot open a SHA-256 repository, for one
        if shutil.which("git") is None:
            raise HistoryError(f"git history cannot be read: {e}; and no git program is on PATH") from e
        return _GitProgram(root, str(e))


def _first_line(message: str) -> str:
    return message.strip().split("\n", 1)[0]


def _iso(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _shallow_list(gitdir: Path) -> set[str]:
    """The commits a shallow clone was cut at (its `shallow` file, in the common folder of a worktree)."""
    common = gitdir / "commondir"
    if common.is_file():
        gitdir = (gitdir / common.read_text().strip()).resolve()
    return _lines(gitdir / "shallow")


def _lines(path: Path) -> set[str]:
    try:
        return {line.strip() for line in path.read_text().splitlines() if line.strip()}
    except OSError:
        return set()


def _binary(data: bytes) -> bool:
    return b"\0" in data[:8000]  # git's own test


class _Pygit2:
    def __init__(self, repo: pygit2.Repository, root: Path) -> None:
        self.repo = repo
        self.workdir = Path(repo.workdir or root).resolve()

    def head(self) -> str | None:
        return None if self.repo.head_is_unborn else str(self.repo.head.target)

    def line(self) -> list[CommitInfo]:
        if self.repo.head_is_unborn:
            return []
        walker = self.repo.walk(self.repo.head.target, pygit2.enums.SortMode.TOPOLOGICAL)
        walker.simplify_first_parent()
        shallow = _shallow_list(Path(self.repo.path)) if self.repo.is_shallow else set()
        return [
            CommitInfo(
                str(c.id),
                str(c.parent_ids[0]) if c.parent_ids else None,
                _iso(c.commit_time),
                c.author.name,
                _first_line(c.message),
                str(c.id) in shallow,
            )
            for c in walker
        ]

    def changes(self, commit: CommitInfo) -> list[FileChange]:
        new = self.repo.get(commit.rev)
        assert isinstance(new, pygit2.Commit)
        if commit.parent is not None:
            old = self.repo.get(commit.parent)
            assert isinstance(old, pygit2.Commit)
            diff = old.tree.diff_to_tree(new.tree)
        else:
            diff = new.tree.diff_to_tree(swap=True)
        diff.find_similar()  # file renames, so a moved file's symbols pair up
        out = []
        for d in diff.deltas:
            # a symbolic link is no file: a side that is one counts as absent (ADR-56 addendum)
            added = d.status == pygit2.enums.DeltaStatus.ADDED or d.old_file.mode == _LINK
            deleted = d.status == pygit2.enums.DeltaStatus.DELETED or d.new_file.mode == _LINK
            if added and deleted:
                continue
            out.append(
                FileChange(
                    None if added else d.old_file.path,
                    None if added else str(d.old_file.id),
                    None if deleted else d.new_file.path,
                    None if deleted else str(d.new_file.id),
                )
            )
        return out

    def blob(self, oid: str, limit: int = MAX_BLOB) -> bytes | None:
        blob = self.repo.get(oid)
        if not isinstance(blob, pygit2.Blob) or blob.size > limit or blob.is_binary:
            return None
        return bytes(blob.data)

    def has(self, oid: str) -> bool:
        return self.repo.get(oid) is not None

    def tree(self, rev: str) -> dict[str, str] | None:
        try:
            commit = self.repo.revparse_single(check_rev(rev)).peel(pygit2.Commit)
        except (KeyError, ValueError, pygit2.GitError, pygit2.InvalidSpecError):
            return None
        if not _is(rev, str(commit.id)):
            return None
        out: dict[str, str] = {}
        try:
            todo: list[tuple[str, pygit2.Tree]] = [("", commit.tree)]
        except (KeyError, pygit2.GitError) as e:
            raise HistoryError(f"the tree of {rev} is not here") from e
        while todo:
            base, tree = todo.pop()
            for entry in tree:
                if entry.type_str == "tree":
                    sub = self.repo.get(entry.id)
                    if not isinstance(sub, pygit2.Tree):
                        raise HistoryError(f"the folder {base}{entry.name} of {rev} is not here")
                    todo.append((f"{base}{entry.name}/", sub))
                elif entry.type_str == "blob" and entry.filemode != _LINK:
                    out[f"{base}{entry.name}"] = str(entry.id)
                elif entry.type_str == "commit":  # a submodule: its folder, marked by an empty id
                    out[f"{base}{entry.name}/"] = ""
        return out

    def close(self) -> None:
        self.repo.free()


class _GitProgram:
    """The `git` program, plumbing only. Every call reads; none writes to the repository."""

    def __init__(self, root: Path, why: str) -> None:
        self.root = root
        try:
            # An absolute path from PATH's absolute entries: a bare "git" would be looked up in the
            # workspace (Windows searches the working folder first; a relative PATH entry does too).
            # git.exe on Windows, never a git.cmd or git.bat shim: cmd.exe would read `|` and `^` in our
            # arguments as commands.
            self.git = resolve("git.exe" if sys.platform == "win32" else "git", safe_env().get("PATH"))
        except OSError as e:
            raise HistoryError(f"git history cannot be read: {why}; and git is not on PATH ({e})") from e
        top = self._run(["rev-parse", "--show-toplevel"], check=False)
        if top is None:
            raise HistoryError(f"git history cannot be read: {why}; and git cannot read it either")
        self.workdir = Path(top.decode().strip()).resolve()
        # Not --local: that reads .git/config alone, while git also honours files it includes and
        # config.worktree, where a repository can hide a promisor remote (security review, 2026-12).
        partial = self._run(
            ["config", "--get-regexp", r"^(extensions\.partialclone|remote\..*\.promisor)$"], check=False
        )
        promisor = any(not line.lower().endswith(b" false") for line in (partial or b"").splitlines() if line)
        if promisor and _git_version(self._run(["version"])) < LAZY_FETCH_OFF:
            # An older git would fetch a partial clone's missing objects over the network while reading.
            raise HistoryError(
                "git history of a partial clone needs git 2.45 or later, which does not fetch while reading"
            )
        self._batch: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def _env(self) -> dict[str, str]:
        # No system or global configuration (only the repository's own), no prompts, no optional locks.
        return safe_env(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_NO_LAZY_FETCH": "1",
                # No transport at all: this list overrides every protocol.*.allow setting, remote
                # helpers (git-remote-<name>) included, whatever the repository's config says.
                "GIT_ALLOW_PROTOCOL": "none",
                "GIT_NO_REPLACE_OBJECTS": "1",
                "GIT_PAGER": "cat",
                "LC_ALL": "C",
            }
        )

    def _cmd(self, args: list[str]) -> list[str]:
        off = [
            "core.fsmonitor=false",
            "core.quotepath=false",
            "log.showSignature=false",
            "gpg.program=false",
            "gpg.ssh.program=false",
            "gpg.x509.program=false",
            # A second layer under GIT_ALLOW_PROTOCOL=none (the complete one, remote helpers included): the
            # built-in transports are off here too, so a repository's per-protocol setting, which would
            # override protocol.allow, cannot turn one back on.
            "protocol.allow=never",
            *(f"protocol.{p}.allow=never" for p in ("file", "git", "ssh", "http", "https", "ftp", "ftps", "ext")),
            "core.sshCommand=false",
        ]
        return [self.git, "--no-pager", *(a for o in off for a in ("-c", o)), *args]

    def _run(self, args: list[str], check: bool = True) -> bytes | None:
        try:
            res = subprocess.run(
                self._cmd(args),
                cwd=self.root,
                env=self._env(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=GIT_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            if check:
                raise HistoryError(f"git {args[0]} failed: {e}") from e
            return None
        if res.returncode != 0:
            if check:
                raise HistoryError(f"git {args[0]} failed: {res.stderr.decode('utf-8', 'replace').strip()[-500:]}")
            return None
        return res.stdout

    def head(self) -> str | None:
        out = self._run(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], check=False)
        return out.decode().strip() or None if out else None

    def line(self) -> list[CommitInfo]:
        if self._run(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], check=False) is None:
            return []  # no commit yet
        raw = self._run(
            [
                "log",
                "--no-show-signature",
                "--first-parent",
                "--topo-order",
                "--no-color",
                "--encoding=UTF-8",  # whatever i18n.logOutputEncoding says
                "-z",
                "--format=%H%x1f%P%x1f%ct%x1f%an%x1f%B",
                "HEAD",
            ]
        )
        shallow: set[str] = set()
        if (self._run(["rev-parse", "--is-shallow-repository"]) or b"").strip() == b"true":
            where = (self._run(["rev-parse", "--git-path", "shallow"]) or b"").decode().strip()
            shallow = _lines(Path(self.root, where))
        out = []
        for rec in (raw or b"").split(b"\0"):
            if not rec.strip():
                continue
            rev, parents, ctime, author, subject = rec.decode("utf-8", "replace").split("\x1f", 4)
            first = parents.split()[0] if parents.split() else None
            out.append(
                CommitInfo(rev.strip(), first, _iso(int(ctime)), author, _first_line(subject), rev.strip() in shallow)
            )
        return out

    def changes(self, commit: CommitInfo) -> list[FileChange]:
        base = ["diff-tree", "-r", "-M", "-z", "--no-commit-id", "--no-ext-diff", "--no-textconv", "--raw"]
        args = [*base, commit.parent, commit.rev] if commit.parent else [*base, "--root", commit.rev]
        fields = (self._run(args) or b"").split(b"\0")
        out: list[FileChange] = []
        i = 0
        while i < len(fields) and fields[i].startswith(b":"):
            meta = fields[i][1:].decode().split()
            old_blob, new_blob, status = meta[2], meta[3], meta[4]
            gone, made = meta[0] == "120000", meta[1] == "120000"  # a symbolic link counts as absent
            if status[0] in "RC":
                old, new = fields[i + 1].decode("utf-8", "replace"), fields[i + 2].decode("utf-8", "replace")
                i += 3
            else:
                old = new = fields[i + 1].decode("utf-8", "replace")
                i += 2
            if (status[0] in "AC" or gone) and (status[0] == "D" or made):
                continue
            if status[0] == "A" or (gone and status[0] != "D"):
                out.append(FileChange(None, None, new, new_blob))
            elif status[0] == "D" or made:
                out.append(FileChange(old, old_blob, None, None))
            elif status[0] == "C":
                out.append(FileChange(None, None, new, new_blob))  # a copy adds a file; its source stays
            else:
                out.append(FileChange(old, old_blob, new, new_blob))
        return out

    def tree(self, rev: str) -> dict[str, str] | None:
        commit = self._run(["rev-parse", "--verify", "--quiet", f"{check_rev(rev)}^{{commit}}"], check=False)
        if not commit or not commit.strip() or not _is(rev, commit.decode().strip()):
            return None
        out: dict[str, str] = {}
        for rec in (self._run(["ls-tree", "-r", "-z", "--full-tree", commit.decode().strip()]) or b"").split(b"\0"):
            meta, tab, path = rec.partition(b"\t")
            parts = meta.split()
            if tab and len(parts) == 3 and parts[1] == b"blob" and parts[0] != b"120000":
                out[path.decode("utf-8", "replace")] = parts[2].decode()
            elif tab and len(parts) == 3 and parts[1] == b"commit":  # a submodule: its folder, marked by ""
                out[path.decode("utf-8", "replace") + "/"] = ""
        return out

    def blob(self, oid: str, limit: int = MAX_BLOB) -> bytes | None:
        data = self._read_blob(oid)
        return None if data is None or len(data) > limit or _binary(data) else data

    def has(self, oid: str) -> bool:
        return self._read_blob(oid) is not None

    def _read_blob(self, oid: str) -> bytes | None:
        with self._lock:
            for _ in range(2):  # git may have ended since the last read: once more, with a new one
                proc = self._batch_program()
                assert proc.stdin is not None and proc.stdout is not None
                try:
                    proc.stdin.write(oid.encode() + b"\n")
                    proc.stdin.flush()
                except OSError:  # a broken pipe (EINVAL on Windows)
                    self.close()
                    continue
                line = proc.stdout.readline()
                if not line:
                    self.close()
                    if proc.returncode == GIT_FATAL:  # an object it may not fetch (a partial clone)
                        return None
                    continue
                header = line.split()
                if len(header) != 3 or header[1] != b"blob":
                    return None  # "<oid> missing"
                return _read(proc.stdout, int(header[2]) + 1)[:-1]  # the content and its newline
            raise HistoryError("git cat-file ended without an answer, twice")

    def _batch_program(self) -> subprocess.Popen[bytes]:
        """The running ``git cat-file --batch``, started when there is none. Hold the lock."""
        if self._batch is None or self._batch.poll() is not None:
            try:
                self._batch = subprocess.Popen(
                    self._cmd(["cat-file", "--batch"]),
                    cwd=self.root,
                    env=self._env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as e:
                raise HistoryError(f"git cat-file could not start: {e}") from e
        return self._batch

    def close(self) -> None:
        if self._batch is not None:
            if self._batch.stdin is not None:
                with contextlib.suppress(OSError):  # git has ended, with a request still unsent
                    self._batch.stdin.close()
            try:
                self._batch.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._batch.kill()
            self._batch = None


def _git_version(out: bytes | None) -> tuple[int, int]:
    m = re.search(rb"(\d+)\.(\d+)", out or b"")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _read(stream: IO[bytes], n: int) -> bytes:
    parts = []
    while n > 0:
        chunk = stream.read(n)
        if not chunk:
            break
        parts.append(chunk)
        n -= len(chunk)
    return b"".join(parts)
