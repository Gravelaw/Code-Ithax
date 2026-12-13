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
When the worker cannot start or stops, the server checks in its own process, as before.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import IO, Any

from codeithax.core.logging import get_logger
from codeithax.precise.jedi_upgrade import CallSite, JediResolver, Target, helper_env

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


class JediProcess:
    """``JediResolver.resolve`` for one workspace, answered by a worker process. Close it when done."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._proc: subprocess.Popen[str] | None = None
        self._local: JediResolver | None = None  # used once the worker cannot answer
        self._lock = threading.Lock()

    def resolve(self, path: str, data: bytes, sites: list[CallSite]) -> tuple[list[Target], set[int]]:
        with self._lock:
            if self._local is None:
                answer = self._ask(path, data, sites)
                if answer is not None:
                    return answer
                log.warning("jedi: the worker process stopped; checking in the server process from now on")
                self._stop()
                self._local = JediResolver(self.root)
            return self._local.resolve(path, data, sites)

    def _ask(self, path: str, data: bytes, sites: list[CallSite]) -> tuple[list[Target], set[int]] | None:
        request = {
            "root": str(self.root),
            "path": path,
            "data": base64.b64encode(data).decode("ascii"),
            "sites": [[s.ref_id, s.line, s.col, s.name, s.read] for s in sites],
        }
        try:
            if self._proc is None:
                self._proc = subprocess.Popen(
                    command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    env=helper_env(),
                    cwd=tempfile.gettempdir(),
                    text=True,
                    encoding="utf-8",
                )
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
        return [Target(*t) for t in answer["targets"]], set(answer["checked"])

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


def serve(requests: IO[str], answers: IO[str]) -> None:
    """The worker's loop: one request per line, one answer per line, until the input ends."""
    resolvers: dict[str, JediResolver] = {}
    for line in requests:
        req: dict[str, Any] = json.loads(line)
        root = str(req["root"])
        resolver = resolvers.get(root) or resolvers.setdefault(root, JediResolver(Path(root)))
        sites = [CallSite(int(r), int(n), int(c), str(name), bool(read)) for r, n, c, name, read in req["sites"]]
        found, checked = resolver.resolve(str(req["path"]), base64.b64decode(req["data"]), sites)
        answers.write(json.dumps({"targets": [[t.ref_id, t.path, t.line, t.name] for t in found],
                                  "checked": sorted(checked)}) + "\n")  # fmt: skip
        answers.flush()


def main() -> None:
    # Answers go to the stdout the worker was started with; anything else that prints goes to stderr, so a
    # stray print cannot break the protocol.
    answers = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    serve(sys.stdin, answers)


if __name__ == "__main__":
    main()
