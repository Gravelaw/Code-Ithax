"""Workspaces and the owner lock (ADR-15). One server process owns a workspace's databases;
it holds ``owner.lock`` in the data folder for as long as it runs."""

from __future__ import annotations

import os
import shlex
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import IO

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import workspace_data_dir, workspace_key
from codeithax.core.trust import is_trusted
from codeithax.store.repo import Store


class OwnerLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: IO[str] | None = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115 - held for the process lifetime
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


def trust_command(root: PurePath, windows: bool = sys.platform == "win32") -> str:
    """The command that trusts ``root``, safe to paste whatever the folder name holds. POSIX: the folder
    quoted as ``shlex.quote`` does. Windows: the folder in double quotes, which keep ``&``, ``;`` and
    spaces literal in cmd.exe and PowerShell (a trailing backslash doubled, so it does not escape the closing
    quote); a name with ``%``, ``$``, a backtick or ``"``, which the shells still expand inside quotes, gets
    ``codeithax trust .``, to run in the folder (``require_trust`` says so)."""
    if not windows:
        return f"codeithax trust {shlex.quote(str(root))}"
    if any(c in str(root) for c in '%$`"'):
        return "codeithax trust ."
    folder = str(root)
    if folder.endswith("\\"):
        folder += "\\"  # C:\ -> "C:\\": a lone backslash before the quote would escape it
    return f'codeithax trust "{folder}"'


@dataclass
class Workspace:
    id: str
    root: Path
    data_dir: Path
    store: Store
    lock: OwnerLock
    # Held by every index pass, a job or the watcher's, so two never write the same files at once.
    index_lock: threading.Lock = field(default_factory=threading.Lock)
    # Held while a note changes together with its shared file, and by every sync of .codeithax/notes, so
    # a sync never reads a file its note is part way through changing (ADR-46). Taken after index_lock.
    notes_lock: threading.RLock = field(default_factory=threading.RLock)
    # The job id of a full pass the watcher asked for that has not started its walk. The job clears it
    # once it holds index_lock, so a change after that asks for another pass, and one before it is not
    # queued twice. A job that ended without running (dropped at shutdown) no longer counts.
    full_pass_job: str | None = None
    full_pass_lock: threading.Lock = field(default_factory=threading.Lock)
    # Files waiting for the precise (Jedi) upgrade, all of them when precise_all, and the job that
    # drains them; requests while it runs add to what it takes next (IDX-07).
    precise_paths: set[str] = field(default_factory=set)
    precise_all: bool = False
    precise_job: str | None = None
    precise_lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False  # set under index_lock when the workspace is forgotten (DELETE /ws/{ws}, ADR-71)

    @property
    def trusted(self) -> bool:
        return is_trusted(self.root)

    def require_trust(self, action: str, does: str = "runs project code") -> None:
        if not self.trusted:
            # Only the CLI grants trust (ADR-18): the message names the command for this folder.
            command = trust_command(self.root)
            where = f"in {self.root}, run: " if command.endswith(" .") else "with: "
            raise CodeIthaxError(
                "untrusted_workspace",
                f"{action} {does}; trust this workspace first {where}{command}",
                {"action": action, "command": command, "folder": str(self.root)},
            )


@dataclass
class WorkspaceRegistry:
    _by_id: dict[str, Workspace] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _closing: set[str] = field(default_factory=set)  # detached and not yet done: not opened again meanwhile

    def open(self, root: Path) -> Workspace:
        root = root.resolve()
        if not root.is_dir():
            raise CodeIthaxError("not_found", f"no folder at {root}")
        wid = workspace_key(root)
        with self._lock:
            if wid in self._closing:
                raise CodeIthaxError("conflict", "this workspace is being closed; open it again in a moment")
            if wid in self._by_id:
                return self._by_id[wid]
            data = workspace_data_dir(root)
            lock = OwnerLock(data / "owner.lock")
            if not lock.acquire():
                raise CodeIthaxError(
                    "conflict", "another Code-Ithax server owns this workspace", {"data_dir": str(data)}
                )
            store = Store(data)
            # We hold the owner lock, so a job still queued or running was left by a server that stopped.
            store.fail_interrupted_jobs()
            ws = Workspace(wid, root, data, store, lock)
            self._by_id[wid] = ws
            return ws

    def get(self, wid: str) -> Workspace:
        ws = self._by_id.get(wid)
        if ws is None:
            raise CodeIthaxError("not_found", f"no open workspace {wid!r}")
        return ws

    def detach(self, wid: str) -> Workspace:
        """Take a workspace out of the registry, so no new request finds it; the caller closes it."""
        with self._lock:
            ws = self._by_id.pop(wid, None)
            if ws is not None:
                self._closing.add(wid)
        if ws is None:
            raise CodeIthaxError("not_found", f"no open workspace {wid!r}")
        return ws

    def closed(self, wid: str) -> None:
        """A workspace ``detach`` took out is closed and its files deleted: it may be opened again."""
        with self._lock:
            self._closing.discard(wid)

    def attach(self, ws: Workspace) -> None:
        """Put back a workspace that ``detach`` took out and that is still open."""
        with self._lock:
            self._closing.discard(ws.id)
            self._by_id.setdefault(ws.id, ws)

    def all(self) -> list[Workspace]:
        return list(self._by_id.values())

    def close_all(self) -> None:
        with self._lock:
            for ws in self._by_id.values():
                ws.store.close()
                ws.lock.release()
            self._by_id.clear()
