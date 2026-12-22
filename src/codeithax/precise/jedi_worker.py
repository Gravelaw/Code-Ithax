"""Jedi in a process of its own (IDX-07, ADR-81).

Jedi is pure Python and holds the interpreter lock while it infers; run in the server, a whole-project
check made every request of every workspace wait behind it (on NumPy, a test list took 9 to 14 s instead
of 0.7 s). ``JediProcess`` answers the same ``resolve`` as ``JediResolver`` by asking a worker: this
module run as ``python -P -m codeithax.precise.jedi_worker`` with our own interpreter, the environment
the Jedi helper gets (``helper_env``: no tokens, keys or PYTHONPATH), the server's ``-E``/``-s`` flags,
and a working folder outside the workspace. The worker imports ``jedi_upgrade``, so every guard of
ADR-18 runs there unchanged (compiled modules load only through ``_guarded_load``, whose site
fingerprint is taken when the worker starts). It reads one JSON request per line on stdin and writes
one answer per line on the stdout it was started with; anything else that prints goes to stderr.
When no worker can start, the server checks in its own process, as before; a worker that stops mid-check
is started again (at most twice) and the file in flight is skipped, so it never runs in the server.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Any

from codeithax.core.logging import get_logger
from codeithax.precise.jedi_upgrade import Answers, CallSite, JediResolver, Target, helper_env, safe_for

log = get_logger("precise")


def command() -> list[str]:
    """How the worker is started: our interpreter, without the current folder on its path (-P), and
    ignoring PYTHON* variables or the user site when the server does."""
    flags = ["-P"]
    if sys.flags.ignore_environment:
        flags.append("-E")
    if sys.flags.no_user_site:
        flags.append("-s")
    return [sys.executable, *flags, "-m", "codeithax.precise.jedi_worker"]


MAX_RESTARTS = 2  # a worker that stops mid-check is started again this often; the file in flight is skipped


class JediProcess:
    """``JediResolver.resolve`` for one workspace, answered by a worker process. Close it when done.

    ``trusted`` says whether the workspace is trusted: an untrusted one is checked only while the worker's
    own import path neither holds nor lies inside it (``safe_for``, as the server checks its own).
    ``resolve`` answers None for a file it did not check: one that stopped the worker, any file after the
    last restart, and every file once the worker refused the workspace (``refused``)."""

    def __init__(self, root: Path, trusted: bool = False) -> None:
        self.root = root.resolve()
        self.trusted = trusted
        self._proc: subprocess.Popen[str] | None = None
        self._local: JediResolver | None = None  # used when no worker could start at all
        self._started = False  # a worker process started: a later stop is a crash, not a failure to start
        self._restarts = 0
        self._refused = False
        self._lock = threading.Lock()

    @property
    def refused(self) -> bool:
        """The worker refused this untrusted workspace: trusting it is the way to check its calls."""
        return self._refused

    def resolve(self, path: str, data: bytes, sites: list[CallSite], roots: Sequence[str] = ()) -> Answers | None:
        with self._lock:
            if self._local is not None:
                return self._local.resolve(path, data, sites, roots)
            if self._refused or self._restarts > MAX_RESTARTS:
                return None
            answer = self._ask(path, data, sites, roots)
            if answer is not None:
                return None if self._refused else answer
            self._stop()
            if self._started:
                # The file in flight may be what stopped it: never re-run it here, where it would hit the server.
                self._restarts += 1
                if self._restarts > MAX_RESTARTS:
                    log.warning("jedi: the worker stopped on %s; the rest of this check is skipped", path)
                else:
                    log.warning("jedi: the worker stopped on %s; that file is skipped and a new worker started", path)
                return None
            log.warning("jedi: the worker process could not start; checking in the server process")
            self._local = JediResolver(self.root)
            return self._local.resolve(path, data, sites, roots)

    def _ask(self, path: str, data: bytes, sites: list[CallSite], roots: Sequence[str]) -> Answers | None:
        request = {
            "root": str(self.root),
            "trusted": self.trusted,
            "path": path,
            "data": base64.b64encode(data).decode("ascii"),
            "sites": [[s.ref_id, s.line, s.col, s.name, s.read] for s in sites],
            "roots": list(roots),
        }
        if self._proc is None:
            try:
                self._proc = subprocess.Popen(
                    command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    env=helper_env(),
                    cwd=tempfile.gettempdir(),
                    text=True,
                    encoding="utf-8",
                )
            except OSError:
                return None
            self._started = True
        try:
            stdin, stdout = self._proc.stdin, self._proc.stdout
            assert stdin is not None and stdout is not None
            stdin.write(json.dumps(request) + "\n")
            stdin.flush()
            line = stdout.readline()
            answer = json.loads(line) if line else None
        except (OSError, ValueError):
            return None
        if not isinstance(answer, dict) or "targets" not in answer:
            return None
        for level, message in answer.get("logs", []):  # the worker's log lines, into the server's log
            log.log(int(level), "jedi worker: %s", message)
        if answer.get("refused"):
            self._refused = True
            log.warning("jedi: not checked: %s", answer["refused"])
        found = [Target(*t) for t in answer["targets"]]
        return Answers(found, set(answer["checked"]), set(answer["elsewhere"]))

    def _stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                pipe.close()
        try:
            proc.wait(timeout=5)  # stdin closed: the worker's loop ends
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def close(self) -> None:
        with self._lock:
            self._stop()


class _Kept(logging.Handler):
    """Keeps the worker's log records, sent back with the next answer (the server's log redacts them)."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[list[Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append([record.levelno, record.getMessage()])


def serve(requests: IO[str], answers: IO[str], kept: _Kept | None = None) -> None:
    """The worker's loop: one request per line, one answer per line, until the input ends. Each answer
    carries the records ``kept`` collected since the last one (none without it)."""
    resolvers: dict[str, JediResolver] = {}
    for line in requests:
        req: dict[str, Any] = json.loads(line)
        root = str(req["root"])
        out: dict[str, Any] = {"targets": [], "checked": [], "elsewhere": []}
        if not req.get("trusted") and not safe_for(Path(root)):
            # This worker's import path overlaps the workspace (an editable install made while the server ran):
            # Jedi could load compiled modules from it, which needs trust (ADR-18).
            out["refused"] = "the worker's import path overlaps the workspace; trust it to check its calls"
        else:
            resolver = resolvers.get(root) or resolvers.setdefault(root, JediResolver(Path(root)))
            sites = [CallSite(int(r), int(n), int(c), str(name), bool(read)) for r, n, c, name, read in req["sites"]]
            got = resolver.resolve(str(req["path"]), base64.b64decode(req["data"]), sites, req.get("roots", ()))
            out = {
                "targets": [[t.ref_id, t.path, t.line, t.name] for t in got.found],
                "checked": sorted(got.checked),
                "elsewhere": sorted(got.elsewhere),
            }
        out["logs"] = []
        if kept is not None:
            out["logs"], kept.lines = kept.lines, []
        answers.write(json.dumps(out) + "\n")
        answers.flush()


def main() -> None:
    # Answers go to the stdout the worker was started with; anything else that prints goes to stderr, so a
    # stray print cannot break the protocol.
    answers = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    # The worker's whole log goes back with its answers: set here, in the worker process only.
    kept = _Kept()
    top = logging.getLogger("codeithax")
    top.setLevel(logging.INFO)
    top.handlers[:] = [kept]
    top.propagate = False  # nothing reaches Python's last-resort handler unredacted
    serve(sys.stdin, answers, kept)


if __name__ == "__main__":
    main()
