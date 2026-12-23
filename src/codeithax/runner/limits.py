"""Run a child process with resource limits. This is NOT a sandbox (principal-engineer review, gap 6):

- the whole process tree is killed on timeout (process group on POSIX, a new group on Windows), and when
  the run ends every process still carrying the run's marker variable is killed too, so a daemon that
  double-forked out of the tree, or a child left running after a normal exit, does not outlive the run
  (one that clears its environment still can: this is not a sandbox);
- memory is capped by polling the RSS of the whole tree, not RLIMIT_AS (which breaks V8 and is
  ignored on macOS);
- the environment is an explicit allowlist, so tokens and keys in the server's env don't leak;
- scratch files go to a temp folder outside the repo.

There is no file-system or network isolation. Only trusted workspaces may run project code.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psutil

ENV_ALLOW = {
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "PYTHONPATH",
    "NODE_PATH",
    "APPDATA",
    "LOCALAPPDATA",
    "SHELL",
    "USER",
    "LOGNAME",
}


@dataclass
class Limits:
    timeout_s: float = 300.0
    max_rss_mb: int = 2048
    max_output_bytes: int = 5_000_000


@dataclass
class RunResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    killed_for_memory: bool = False
    duration_s: float = 0.0


def safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ENV_ALLOW}
    env.update(extra or {})
    return env


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    try:
        parent = psutil.Process(proc.pid)
        kids = parent.children(recursive=True)
    except psutil.Error:
        kids = []
    if sys.platform != "win32":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for k in kids:
        try:
            k.kill()
        except psutil.Error:
            pass
    try:
        proc.kill()
    except OSError:
        pass


MARK = "CODEITHAX_RUN_ID"  # set on every run; descendants inherit it, wherever they are reparented


def _reap(mark: str) -> None:
    """Kill every process still carrying the run's marker. Not by process group: the leader is reaped by
    now, so its group ID may already belong to an unrelated process (a timed-out run's group was killed
    before the wait, in _kill_tree)."""
    me = os.getpid()
    for _ in range(5):  # again while a pass finds some: one may have forked while the last was scanning
        found = 0
        for p in psutil.process_iter():
            try:
                if p.pid != me and p.environ().get(MARK) == mark:
                    p.kill()
                    found += 1
            except psutil.Error:
                pass  # gone, or another user's process
        if not found:
            break


def _tree_rss(pid: int) -> int:
    try:
        p = psutil.Process(pid)
        procs = [p, *p.children(recursive=True)]
    except psutil.Error:
        return 0
    total = 0
    for q in procs:
        try:
            total += q.memory_info().rss
        except psutil.Error:
            pass
    return total


def run_limited(
    cmd: list[str],
    cwd: Path,
    limits: Limits | None = None,
    env: dict[str, str] | None = None,
    stop: Callable[[], bool] | None = None,
) -> RunResult:
    """Run ``cmd`` to the end, or until the time or memory limit, or until ``stop()`` returns true (the
    whole tree is killed then and the result says ``timed_out``)."""
    limits = limits or Limits()
    # The run's own temporary folder, removed with what the run left in it (a file something still holds stays).
    with tempfile.TemporaryDirectory(prefix="codeithax-run-", ignore_cleanup_errors=True) as scratch:
        return _run(cmd, cwd, limits, env or {}, stop, scratch)


def _run(
    cmd: list[str], cwd: Path, limits: Limits, env: dict[str, str], stop: Callable[[], bool] | None, scratch: str
) -> RunResult:
    mark = uuid.uuid4().hex
    full_env = safe_env({"TMPDIR": scratch, "TEMP": scratch, "TMP": scratch, **env, MARK: mark})
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    start = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, cwd=cwd, env=full_env, stdout=out, stderr=err, stdin=subprocess.DEVNULL, **kwargs)  # type: ignore[call-overload]
        timed_out = mem = False
        while proc.poll() is None:
            if time.monotonic() - start > limits.timeout_s or (stop is not None and stop()):
                timed_out = True
            elif _tree_rss(proc.pid) > limits.max_rss_mb * 1024 * 1024:
                mem = True
            if timed_out or mem:
                _kill_tree(proc)
                break
            time.sleep(0.1)
        proc.wait()
        _reap(mark)
        out.seek(0)
        err.seek(0)
        return RunResult(
            proc.returncode,
            out.read(limits.max_output_bytes),
            err.read(limits.max_output_bytes),
            timed_out,
            mem,
            time.monotonic() - start,
        )
