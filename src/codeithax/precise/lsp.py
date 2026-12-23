"""On-demand language-server lookups for one symbol (ADR-72): pyright (or basedpyright) for Python,
typescript-language-server (tsserver) for JavaScript and TypeScript, clangd for C and C++.

A server is a long-lived process over stdio (JSON-RPC with ``Content-Length`` framing). Servers read
the project's configuration and can load its plugins, so the caller checks workspace trust first
(ADR-18). The process gets the filtered environment and its own process group; it is closed when idle,
over its memory cap, or when the workspace closes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from codeithax.precise.scip_index import UTF16, column
from codeithax.runner.limits import _kill_tree, _tree_rss, safe_env

# Server programs per language, first found wins; the project's node_modules/.bin is looked in first.
SERVERS: dict[str, list[list[str]]] = {
    "py": [["basedpyright-langserver", "--stdio"], ["pyright-langserver", "--stdio"]],
    "ts": [["typescript-language-server", "--stdio"]],
    "cpp": [["clangd", "--background-index=false", "--log=error"]],
}
SUFFIXES = {
    "py": (".py", ".pyi"),
    "ts": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"),
    "cpp": (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx"),
}
LANGUAGE_IDS = {".py": "python", ".pyi": "python", ".ts": "typescript", ".mts": "typescript",
                ".cts": "typescript", ".tsx": "typescriptreact", ".jsx": "javascriptreact", ".c": "c"}  # fmt: skip
START_S = 60.0  # initialize: a server reads the project first
REQUEST_S = 30.0
READY_S = 20.0  # the most a lookup waits for the server to check the opened file
MAX_RSS_MB = 4096


class LspMissing(LookupError):
    """No server program for a language."""


class LspError(RuntimeError):
    """The server failed, timed out or closed."""


def lang_of(path: str) -> str | None:
    return next((lang for lang, suffixes in SUFFIXES.items() if path.lower().endswith(suffixes)), None)


def find_server(root: Path, lang: str) -> list[str]:
    """The first server program of the language that is installed: the project's own (``node_modules`` or its
    ``.venv``), then on PATH."""
    scripts = "Scripts" if sys.platform == "win32" else "bin"
    own = os.pathsep.join((str(root / "node_modules" / ".bin"), str(root / ".venv" / scripts)))
    for path in (own, safe_env().get("PATH")):
        for argv in SERVERS[lang]:
            if (found := shutil.which(argv[0], path=path)) is not None:
                return [found, *argv[1:]]
    names = " or ".join(argv[0] for argv in SERVERS[lang])
    raise LspMissing(f"{names} was not found: install it or add it to the project")


def uri(path: Path) -> str:
    return path.resolve().as_uri()


def path_of(u: str) -> Path | None:
    parsed = urlparse(u)
    if parsed.scheme != "file":
        return None
    raw = unquote(parsed.path)
    if sys.platform == "win32" and raw.startswith("/") and raw[2:3] == ":":
        raw = raw[1:]
    return Path(raw)


def _key(path: Path) -> str:
    """One spelling of a file's path, however a server writes its URI (drive letter case, links)."""
    return os.path.normcase(str(path.resolve()))


def utf16(line: bytes, col: int) -> int:
    """The UTF-16 character position (LSP's default) of a byte column."""
    return len(line[:col].decode("utf-8", "replace").encode("utf-16-le")) // 2


class LspClient:
    """One language server process for one workspace root."""

    def __init__(self, argv: list[str], root: Path) -> None:
        self.argv = argv
        self.root = root
        self.used = time.monotonic()
        self._next = 0
        self._pending: dict[int, Future[Any]] = {}
        self._write = threading.Lock()  # the byte stream to the server only
        self._state = threading.Lock()  # ids, pending answers, checked files: never held while writing
        self._opened: dict[str, int] = {}
        self._deaf = False  # the reader stopped: no answer will come, so the pool starts another server
        self._checked: dict[str, threading.Event] = {}  # uri -> the server published its diagnostics
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        if sys.platform == "win32" and argv[0].lower().endswith((".cmd", ".bat")):
            argv = ["cmd.exe", "/d", "/c", *argv]
        self._proc = subprocess.Popen(
            argv, cwd=root, env=safe_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, **kwargs,
        )  # fmt: skip
        threading.Thread(target=self._read, name="lsp-reader", daemon=True).start()
        try:
            self.request("initialize", {
                "processId": None, "rootUri": uri(root), "workspaceFolders": [{"uri": uri(root), "name": root.name}],
                "capabilities": {"textDocument": {"definition": {"linkSupport": True}}}},
                START_S)  # fmt: skip
            self.notify("initialized", {})
        except BaseException:
            self.close()
            raise

    @property
    def alive(self) -> bool:
        """The process runs and its answers are still read (a reader that stopped leaves it deaf)."""
        return self._proc.poll() is None and not self._deaf

    def too_big(self) -> bool:
        return _tree_rss(self._proc.pid) > MAX_RSS_MB * 1024 * 1024

    def _send(self, message: dict[str, Any]) -> None:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode("utf-8")
        assert self._proc.stdin is not None
        with self._write:
            try:
                self._proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
                self._proc.stdin.flush()
            except OSError as e:
                raise LspError(f"the language server closed: {e}") from e

    def request(self, method: str, params: dict[str, Any], timeout: float = REQUEST_S) -> Any:
        with self._state:
            self._next += 1
            rid = self._next
            fut: Future[Any] = Future()
            self._pending[rid] = fut
        self._send({"id": rid, "method": method, "params": params})
        try:
            return fut.result(timeout)
        except FutureTimeout as e:
            raise LspError(f"the language server did not answer {method} within {timeout:.0f} s") from e
        finally:
            self._pending.pop(rid, None)

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"method": method, "params": params})

    def _reply(self, message: dict[str, Any]) -> None:
        try:
            self._send(message)
        except LspError:
            pass

    def _read(self) -> None:
        out = self._proc.stdout
        assert out is not None
        try:
            while True:
                length = None
                while (header := out.readline()) not in (b"\r\n", b"\n"):
                    if not header:
                        return
                    name, _, value = header.decode("ascii", "replace").partition(":")
                    if name.strip().lower() == "content-length":
                        length = int(value.strip())
                if length is None:
                    continue
                msg = json.loads(out.read(length))
                if not isinstance(msg, dict) or not isinstance(msg.get("params", {}), dict):
                    continue  # not a message this client reads
                if msg.get("method") == "textDocument/publishDiagnostics":
                    where = path_of(str(msg.get("params", {}).get("uri", "")))
                    if where is not None:
                        with self._state:
                            self._checked.setdefault(_key(where), threading.Event()).set()
                elif "method" in msg and "id" in msg:  # the server asks: answer what a plain client would
                    items = msg.get("params", {}).get("items", [])
                    result = [None] * len(items) if msg["method"] == "workspace/configuration" else None
                    # On its own thread: the reader never waits for the write lock, so a large write the
                    # server stops reading until its output is drained cannot lock the two together.
                    reply = {"id": msg["id"], "result": result}
                    threading.Thread(target=self._reply, args=(reply,), daemon=True).start()
                elif "id" in msg and (fut := self._pending.get(msg["id"])) is not None:
                    if "error" in msg:
                        fut.set_exception(LspError(str(msg["error"].get("message", "error"))))
                    else:
                        fut.set_result(msg.get("result"))
        except (OSError, ValueError, AttributeError, TypeError, LspError):
            pass
        finally:
            self._deaf = True
            with self._state:
                waiting = list(self._pending.values())
            for fut in waiting:
                if not fut.done():
                    fut.set_exception(LspError("the language server closed"))

    def open(self, path: Path, text: str, ready_s: float = READY_S) -> None:
        """Give the server the file's text as read for this lookup (once, or again when it changed), and
        wait until it has checked the file: its first diagnostics for it, or ``ready_s``. Servers answer
        before they have loaded the project, and then stop at an import instead of the definition."""
        key, version = uri(path), hash(text)
        if self._opened.get(key) == version:
            return
        if key in self._opened:
            self.notify("textDocument/didClose", {"textDocument": {"uri": key}})
        with self._state:
            ready = self._checked[_key(path)] = threading.Event()
        lang = LANGUAGE_IDS.get(path.suffix.lower(), "javascript" if lang_of(path.name) == "ts" else "cpp")
        self.notify(
            "textDocument/didOpen", {"textDocument": {"uri": key, "languageId": lang, "version": 1, "text": text}}
        )
        self._opened[key] = version
        ready.wait(ready_s)

    def shut(self, path: Path) -> None:
        """Let the server forget a file that was opened, so a run over a whole project does not hold them all."""
        key = uri(path)
        if self._opened.pop(key, None) is not None:
            self.notify("textDocument/didClose", {"textDocument": {"uri": key}})
            with self._state:
                self._checked.pop(_key(path), None)

    def definition(self, path: Path, line: int, character: int) -> list[tuple[Path, int, int]]:
        """Where the name at a 0-based position is defined: (file, 0-based line, UTF-16 character)."""
        self.used = time.monotonic()
        got = self.request("textDocument/definition", {
            "textDocument": {"uri": uri(path)}, "position": {"line": line, "character": character}})  # fmt: skip
        found = got if isinstance(got, list) else [got] if isinstance(got, dict) else []
        places = []
        for loc in found:
            where = loc.get("targetSelectionRange") or loc.get("range") or {}
            target = path_of(str(loc.get("targetUri") or loc.get("uri") or ""))
            start = where.get("start") or {}
            if target is not None and isinstance(start.get("line"), int):
                places.append((target, int(start["line"]), int(start.get("character", 0))))
        return places

    def close(self) -> None:
        if self.alive:
            try:
                self.request("shutdown", {}, 5.0)
                self.notify("exit", {})
                self._proc.wait(5)
            except (LspError, OSError, subprocess.TimeoutExpired):
                pass
        _kill_tree(self._proc)


@dataclass(frozen=True, slots=True)
class Site:
    ref_id: int
    line: int  # 1-based
    col: int  # byte column where the site starts (its object, for a method call)
    name: str
    read: bool = False


def _word(byte: int) -> bool:
    return chr(byte).isalnum() or byte in b"_$~" or byte >= 0x80


def _chain(between: bytes) -> bool:
    """Whether text between a call's start and its name is only the call's receiver: names, member
    operators (``?.`` too) and balanced brackets (``self.items[0].``, ``make().``), with no space or
    comma; or the ``new`` keyword before a constructor's name."""
    if between.startswith(b"new") and between[3:4].isspace():  # a constructor call: `new Foo()`, `new a.Foo()`
        between = between[3:].lstrip()
        if not between:
            return True
    if not between.endswith((b".", b"->", b"::")):
        return False
    depth = 0
    for byte in between:
        if byte in b"([":
            depth += 1
        elif byte in b")]":
            depth -= 1
            if depth < 0:
                return False
        elif not (_word(byte) or byte in b".-:>?"):  # `?.` too
            return False
    return depth == 0


def place(text: bytes, site: Site) -> int | None:
    """The byte column of the site's name on its line, as a whole word. A read starts at its own name.
    A method call starts at its receiver (``logger.log()``, ``x.x()``): its name is the first one after
    a receiver chain from where it starts. Otherwise the name must stand where the site starts."""
    name = site.name.encode("utf-8")
    words = []
    at = text.find(name, site.col)
    while at >= 0:
        before = text[at - 1] if at > 0 else 0x20
        after = text[at + len(name)] if at + len(name) < len(text) else 0x20
        if not _word(before) and not _word(after):
            words.append(at)
        at = text.find(name, at + 1)
    if not site.read:
        for at in words:
            if _chain(text[site.col : at]):
                return at
    return site.col if site.col in words else None


def answers(
    client: LspClient, root: Path, path: str, data: bytes, sites: list[Site],
    indexed: Callable[[str], bool], cancelled: Callable[[], bool] | None = None,
) -> tuple[list[tuple[int, str, int, str]], set[int]]:  # fmt: skip
    """The server's answers for sites of one file, as ``Store.apply_precise`` takes them, and the refs it
    looked at. A site is asked about at the first occurrence of its name on its line at or after where
    it starts. An answer in an indexed project file names the definition there; a definition outside
    the project (a package, the standard library) is looked at with no target; no answer, or one in a
    project file that is not indexed, was not looked at, so nothing is disputed for it."""
    lines = data.split(b"\n")
    file = root / path
    client.open(file, data.decode("utf-8", "replace"))
    found: list[tuple[int, str, int, str]] = []
    checked: set[int] = set()
    top = root.resolve()
    taken: set[tuple[int, int]] = set()  # two sites on one name: only the first is asked about
    starts: dict[tuple[int, int, str], int] = {}
    for site in sites:
        if not site.read:
            starts[(site.line, site.col, site.name)] = starts.get((site.line, site.col, site.name), 0) + 1
    for site in sites:
        if not site.read and starts[(site.line, site.col, site.name)] > 1:
            continue  # `a.get(k).get(j)`: two calls that start alike cannot be told apart
        if cancelled and cancelled():
            break
        text = lines[site.line - 1] if 0 < site.line <= len(lines) else b""
        at = place(text, site)
        if at is None or (site.line, at) in taken:
            continue
        taken.add((site.line, at))
        places = client.definition(file, site.line - 1, utf16(text, at))
        if not places:
            continue
        target, line, character = places[0]
        try:
            rel = target.resolve().relative_to(top).as_posix()
        except ValueError:
            if not (target.is_relative_to(root) or target.is_relative_to(top)):
                checked.add(site.ref_id)  # outside the workspace: no project target
            continue  # a project path that leads out through a link: not looked at
        if not indexed(rel):
            continue
        try:
            row = (root / rel).read_bytes().split(b"\n")[line]
        except (OSError, IndexError):
            continue
        start = column(row, character, UTF16)
        end = start
        while end < len(row) and _word(row[end]):
            end += 1
        name = row[start:end].decode("utf-8", "replace")
        if name:
            found.append((site.ref_id, rel, line + 1, name))
            checked.add(site.ref_id)
    return found, checked


IDLE_S = 600.0  # a server unused this long is closed


class LspPool:
    """The running servers, one per (workspace, language), each used by one lookup at a time."""

    def __init__(
        self, start: Callable[[list[str], Path], LspClient] = LspClient, keep: Callable[[str], bool] | None = None
    ) -> None:
        self._start = start
        self._keep = keep  # whether a workspace may still run its servers (trusted, open)
        self._lock = threading.Lock()
        self._clients: dict[tuple[str, str], tuple[LspClient, threading.Lock]] = {}
        self._reaper: threading.Thread | None = None
        self._done = threading.Event()

    @contextmanager
    def lease(self, wid: str, root: Path, lang: str) -> Iterator[LspClient]:
        """A live server for the workspace's language, held by the caller alone until the block ends. One
        is started when there is none, or when it died or grew past its memory cap."""
        key = (wid, lang)
        while True:
            with self._lock:
                held = self._clients.get(key)
            if held is None:
                client = self._start(find_server(root, lang), root)
                with self._lock:
                    held = self._clients.setdefault(key, (client, threading.Lock()))
                    if self._reaper is None:
                        self._reaper = threading.Thread(target=self._reap, name="lsp-reaper", daemon=True)
                        self._reaper.start()
                if held[0] is not client:  # another lookup started one first
                    client.close()
            with held[1]:
                if held[0].alive and not held[0].too_big():
                    held[0].used = time.monotonic()
                    yield held[0]
                    return
            self._drop(key, held)

    def _drop(self, key: tuple[str, str], held: tuple[LspClient, threading.Lock]) -> None:
        with self._lock:
            if self._clients.get(key) is held:
                del self._clients[key]
        with held[1]:
            held[0].close()

    def _reap(self) -> None:
        while not self._done.wait(min(30.0, IDLE_S / 4)):
            self.close_idle(time.monotonic() - IDLE_S)
            self.close_unwanted()

    def close_unwanted(self) -> None:
        """Close the servers of workspaces that may no longer run them (trust withdrawn from the CLI)."""
        if self._keep is None:
            return
        with self._lock:
            wids = {k[0] for k in self._clients}
        for wid in wids:
            if not self._keep(wid):
                self.close_workspace(wid)

    def close_idle(self, before: float) -> None:
        with self._lock:
            idle = [(k, h) for k, h in self._clients.items() if h[0].used < before and not h[1].locked()]
        for key, held in idle:
            self._drop(key, held)

    def close_workspace(self, wid: str) -> None:
        with self._lock:
            mine = [(k, h) for k, h in self._clients.items() if k[0] == wid]
        for key, held in mine:
            self._drop(key, held)

    def close_all(self) -> None:
        self._done.set()
        with self._lock:
            every = list(self._clients.items())
        for key, held in every:
            self._drop(key, held)
