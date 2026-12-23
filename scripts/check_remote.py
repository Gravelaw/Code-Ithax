"""Check an installed Code-Ithax on this machine: a remote host, WSL, a container or a codespace (guides/remote.md).

Usage: python3 scripts/check_remote.py [--command codeithax] [--folder FOLDER]

It needs Python 3.10 or newer alone, so this one file can be copied to the machine; where python3 is older,
``uv run --python 3.12 check_remote.py`` runs it. It makes a small project and a home for
Code-Ithax in new folders, starts the server on them, asks what the editors ask, and removes both: the settings and
the server of the person are not touched. ``--folder`` is where the project goes, to check a place whose saves may not
be noticed (a mounted Windows or network folder). What it prints holds no path and no name of the machine.
Exits with 1 when a check fails.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

# What the server needs of the environment; a key or token that is set there stays out of it.
_KEEP = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "PATHEXT")
WAIT = 30.0  # seconds for a start, an index pass, a save


def kind_of_machine(env: dict[str, str], in_container: bool) -> str:
    if env.get("CODESPACES") == "true":
        return "GitHub Codespaces"
    if env.get("WSL_DISTRO_NAME"):
        return "WSL"
    if in_container:
        return "container"
    return "SSH host" if env.get("SSH_CONNECTION") else "no remote seen"


class Server:
    """The answers of the server on ``port``: (HTTP status, body)."""

    def __init__(self, port: int, token: str) -> None:
        self.port, self.token = port, token
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # never through a proxy

    def get(self, path: str, host: str = "", token: bool = True) -> tuple[int, Any]:
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            with self._open(
                urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1{path}", headers=headers), timeout=10
            ) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None
        except (OSError, ValueError):
            return 0, None


def wait_for(ask: Callable[[], Any], seconds: float = WAIT) -> Any:
    """The first true answer of ``ask``, or None after ``seconds``."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := ask():
            return got
        time.sleep(0.2)
    return None


def _discovery(run: Path) -> dict[str, Any] | None:
    try:
        return dict(json.loads((run / "codeithax" / "server.json").read_text("utf-8")))
    except (OSError, ValueError):
        return None


def _finds(server: Server, name: str) -> bool:
    _, spaces = server.get("/ws")
    if not spaces:
        return False
    _, got = server.get(f"/ws/{spaces[0]['id']}/symbols?q={name}")
    return bool(got) and any(s["name"] == name for s in got["items"])


def checks(command: str, project: Path, home: Path) -> list[tuple[str, bool, str]]:
    """Each check with whether it passed and what helps when it did not."""
    run = home / "run"
    run.mkdir(mode=0o700)
    env = {k: v for k in _KEEP if (v := os.environ.get(k))}
    env |= {"CODEITHAX_HOME": str(home / "home"), "XDG_RUNTIME_DIR": str(run), "PYTHONUTF8": "1"}
    out: list[tuple[str, bool, str]] = []
    try:
        doctor = subprocess.run(
            [command, "doctor"], env=env, capture_output=True, text=True, encoding="utf-8", check=False
        )
    except OSError:  # such as a script whose Python is gone
        return [("the program starts", False, "it was found but could not be started. Install it again")]
    # Only the names of what failed: the rest of a line can hold a path.
    bad = [
        m[1]
        for line in doctor.stdout.splitlines()
        if (m := re.match(r"\[(?!ok )[^]]*\] (.*?)(?:: |  \(fix: |$)", line))
    ]
    help_ = ", ".join([*bad, "run `codeithax doctor` to see why"])
    out.append(("codeithax doctor finds nothing wrong", doctor.returncode == 0, help_))
    (project / "area.py").write_text("def area(w, h):\n    return w * h\n", "utf-8")
    serve = subprocess.Popen(
        [command, "serve", "--headless", "--quiet", "--open", str(project)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        info = wait_for(lambda: _discovery(run))
        out.append(("the server starts and says where it is", info is not None, "run `codeithax serve` to see why"))
        if info is None:
            return out
        server = Server(int(info["port"]), str(info["token"]))
        found = wait_for(lambda: _finds(server, "area"))
        help_ = "run `codeithax index` on a small project to see why"
        out.append(("it indexes a project and finds a function", bool(found), help_))
        (project / "area.py").write_text("def area(w, h):\n    return w * h\n\n\ndef added():\n    return 1\n", "utf-8")
        help_ = "saves are not noticed in this folder: keep the project on the machine's own disk, or press Sync"
        out.append(("it notices a saved file", bool(wait_for(lambda: _finds(server, "added"))), help_))
        refused = server.get("/ws", token=False)[0] == 401
        out.append(("it answers nobody without its token", refused, "report this as a security problem"))
        other = server.get("/ws", host=f"example.com:{server.port}")[0] == 403
        out.append(("it answers no other host name", other, "report this as a security problem"))
        if os.name == "posix":
            mode = (run / "codeithax" / "server.json").stat().st_mode & 0o077
            out.append(
                ("only this user can read its token", mode == 0, "the folder's file system keeps no permissions")
            )
        return out
    finally:
        serve.terminate()
        try:
            serve.wait(10)
        except subprocess.TimeoutExpired:
            serve.kill()
            serve.wait()


def two_folders(where: Path | None) -> tuple[tempfile.TemporaryDirectory[str], tempfile.TemporaryDirectory[str]]:
    """A home of its own for the server, and a folder for the small project."""
    # The server may still be closing a file as its folders go (Windows).
    home = tempfile.TemporaryDirectory(prefix="codeithax-home-", ignore_cleanup_errors=True)
    try:
        return home, tempfile.TemporaryDirectory(prefix="codeithax-check-", dir=where, ignore_cleanup_errors=True)
    except OSError:
        home.cleanup()
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--command", default="codeithax", help="the program, where it is not on PATH")
    ap.add_argument("--folder", type=Path, help="where to make the small project (default: the temporary folder)")
    args = ap.parse_args(argv)
    command = shutil.which(args.command)
    if command is None:
        print("check_remote: the program is not on PATH here. Install it on this machine first.", file=sys.stderr)
        return 1
    try:
        if args.folder and not args.folder.is_dir():
            print("check_remote: --folder is not a folder here.", file=sys.stderr)
            return 1
        own_home, place = two_folders(args.folder)
    except OSError:
        where = "--folder or the temporary folder" if args.folder else "the temporary folder"
        print(f"check_remote: no folder could be made in {where}. Can you write there?", file=sys.stderr)
        return 1
    in_container = Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
    machine = kind_of_machine(dict(os.environ), in_container)
    print(f"{machine}: {platform.system()} {platform.machine()}, Python {platform.python_version()}")
    with own_home as home, place as project:
        found = checks(command, Path(project), Path(home))
    for says, ok, help_ in found:
        print(f"[{'ok' if ok else 'FAIL'}] {says}" + ("" if ok or not help_ else f": {help_}"))
    return 0 if all(ok for _, ok, _ in found) else 1


if __name__ == "__main__":
    raise SystemExit(main())
