"""Command line: serve, mcp, index, doctor, trust, editor, build, policy, llm."""

from __future__ import annotations

import argparse
import hmac
import importlib.util
import json
import os
import secrets
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from codeithax import API_VERSION, __version__
from codeithax.core.paths import RuntimeFolderError, home, logs_dir, prove_token, runtime_dir
from codeithax.core.policy import GATED_TOOLS
from codeithax.store.db import MIN_SQLITE, sqlite_capabilities


def _discovery_file() -> Path:
    return runtime_dir() / "server.json"


def _read_discovery() -> dict[str, Any] | None:
    """The running server named by the discovery file, or None. The server must first prove it holds the
    file's token (`/api/v1/prove`); only then is the token sent, so a program listening on a dead server's
    port never receives it (security review, 2026-12)."""
    try:
        f = _discovery_file()
        st = os.lstat(f)
        if not stat.S_ISREG(st.st_mode) or (os.name == "posix" and st.st_uid != os.getuid()):
            return None
        info = json.loads(f.read_text("utf-8"))
        port, token = int(info["port"]), str(info["token"])
    except (OSError, ValueError, KeyError, TypeError, RuntimeFolderError):
        return None
    try:
        import httpx

        base = f"http://127.0.0.1:{port}/api/v1"
        challenge = secrets.token_urlsafe(24)
        r = httpx.get(f"{base}/prove", params={"challenge": challenge}, timeout=2)
        if r.status_code != 200 or not hmac.compare_digest(
            str(r.json().get("proof", "")).encode(), prove_token(token, challenge).encode()
        ):
            return None
        r = httpx.get(f"{base}/hello", headers={"Authorization": f"Bearer {token}"}, timeout=2)
        return info if r.status_code == 200 else None
    except Exception:
        return None


def _older_server() -> str | None:
    """A message when the discovery file names a live server from before `/api/v1/prove`: starting another
    beside it would leave two servers holding workspace locks (PR 308 review). It answers 401 or 404 there,
    where a server of this version answers 200 or 422."""
    try:
        info = json.loads(_discovery_file().read_text("utf-8"))
        pid, port = int(info["pid"]), int(info["port"])
        if os.name == "posix":
            os.kill(pid, 0)
        import httpx

        base = f"http://127.0.0.1:{port}/api/v1"
        r = httpx.get(f"{base}/prove", params={"challenge": "c" * 16}, timeout=2)
        # Only a Code-Ithax answer counts: its token refusal is problem+json with code `unauthorized`. Any
        # other program on a stale file's port is not named, and a new server starts (PR 308 review 2).
        h = httpx.get(f"{base}/hello", timeout=2)
        ours = h.status_code == 401 and h.json().get("code") == "unauthorized"
    except Exception:
        return None
    if r.status_code in (401, 404) and ours:
        return (
            f"a Code-Ithax server of an older version is running (process {pid}, port {port}); stop it, then try again"
        )
    return None


def _write_discovery(port: int, token: str) -> None:
    f = _discovery_file()
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "port": port, "token": token, "version": __version__}, fh)
    tmp.replace(f)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ------------------------------------------------------------------------------ commands
def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from codeithax.api.app import create_app
    from codeithax.core.logging import get_logger, setup_logging
    from codeithax.services.core import Services

    # The terminal shows warnings and errors; the log file has everything at --log-level. A level asked for
    # below INFO (DEBUG) shows in the terminal too.
    level = args.log_level.upper()
    setup_logging(logs_dir(), level, to_stderr=not args.quiet, stderr_level=level if level == "DEBUG" else "WARNING")
    log = get_logger("cli")
    runtime_dir()  # a refused runtime folder stops us before anything starts
    if (existing := _read_discovery()) is not None:
        print(f"Code-Ithax is already running on port {existing['port']}", file=sys.stderr)
        return 1
    if (older := _older_server()) is not None:
        print(older, file=sys.stderr)
        return 1
    port = args.port or _free_port()
    token = secrets.token_urlsafe(32)
    services = Services(watch=not args.no_watch, precise=not args.no_precise)
    for folder in args.open or []:
        ws = services.open_workspace(Path(folder))
        if not args.no_index:
            services.start_index(ws["id"])
    app = create_app(services, token, port)
    _write_discovery(port, token)
    log.info("serving on 127.0.0.1:%s", port)
    if not args.headless:
        print(f"Open http://127.0.0.1:{port}/launch?token={token}", file=sys.stderr)
    try:
        # ws="websockets-sansio": fail at start, not on every connect, if the WebSocket library is missing.
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", log_config=None, ws="websockets-sansio")
    finally:
        services.close()
        try:
            if json.loads(_discovery_file().read_text("utf-8")).get("pid") == os.getpid():
                _discovery_file().unlink()
        except (OSError, ValueError):
            pass
    return 0


def _ensure_server() -> dict[str, Any]:
    runtime_dir()  # a refused runtime folder is said at once, not after a server fails to start
    info = _read_discovery()
    if info is not None:
        return info
    if (older := _older_server()) is not None:
        raise SystemExit(older)
    # Start a headless owner server; never write to our stdout (it carries MCP).
    subprocess.Popen(
        # -P: the server never has the caller's folder (often the project) on its import path (ADR-18).
        [sys.executable, "-P", "-m", "codeithax", "serve", "--headless", "--quiet"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        # Not the caller's folder (often the project): Windows looks for programs there first.
        cwd=Path.home(),
        start_new_session=(sys.platform != "win32"),
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        time.sleep(0.25)
        if (info := _read_discovery()) is not None:
            return info
    raise SystemExit("could not start the Code-Ithax server (see ~/.codeithax/logs)")


def cmd_mcp(args: argparse.Namespace) -> int:
    import logging

    from codeithax.core.logging import setup_logging
    from codeithax.mcp.server import RemoteBackend, build_mcp

    setup_logging(logs_dir(), "INFO", to_stderr=True)  # stderr only: stdout is the protocol
    logging.getLogger("httpx").setLevel(logging.WARNING)
    info = _ensure_server()
    try:
        here: Path | None = Path.cwd()  # the agent's project: the workspace a call that names none uses
    except OSError:  # a folder deleted under the agent
        here = None
    mcp = build_mcp(RemoteBackend(f"http://127.0.0.1:{info['port']}", info["token"], here), args.tools)
    mcp.run("stdio")
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from codeithax.core.logging import setup_logging
    from codeithax.index.indexer import index_workspace
    from codeithax.services.workspaces import WorkspaceRegistry

    setup_logging(logs_dir(), "WARNING", to_stderr=True)
    reg = WorkspaceRegistry()
    try:
        ws = reg.open(Path(args.folder))
        start = time.monotonic()
        rep = index_workspace(ws.root, ws.store)
        out = {
            **asdict(rep),
            "written": len(rep.written),  # how many, not which: a first index would list every file
            "counts": ws.store.counts(),
            "seconds": round(time.monotonic() - start, 2),
        }
        print(json.dumps(out, indent=2))
    finally:
        reg.close_all()
    return 0


def doctor_checks() -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    py_ok = sys.version_info >= (3, 12)
    checks.append({"check": "python", "ok": py_ok, "value": sys.version.split()[0], "need": ">=3.12"})
    cap = sqlite_capabilities()
    checks.append(
        {
            "check": "sqlite",
            "ok": cap["version_ok"],
            "value": cap["version"],
            "need": ".".join(map(str, MIN_SQLITE)),
            "fix": None if cap["version_ok"] else "use a uv-managed Python (uv python install 3.13)",
        }
    )
    fts = bool(cap["fts5"])
    checks.append({"check": "fts5", "ok": fts})
    try:
        from codeithax.lang.python.adapter import PythonAdapter

        PythonAdapter().extract("x.py", b"def f():\n    pass\n")
        ts = True
    except Exception:
        ts = False
    checks.append({"check": "tree-sitter python grammar", "ok": ts})
    ws_ok = importlib.util.find_spec("websockets") is not None
    checks.append(
        {"check": "websocket library", "ok": ws_ok, "fix": None if ws_ok else "reinstall codeithax (websockets)"}
    )
    checks.append({"check": "home", "ok": True, "value": str(home())})
    try:
        run: dict[str, Any] = {"check": "runtime folder", "ok": True, "value": str(runtime_dir())}
    except RuntimeFolderError as e:
        run = {"check": "runtime folder", "ok": False, "value": str(e), "fix": "remove that folder or link"}
    checks.append(run)
    checks.append({"check": "server", "ok": True, "value": "running" if _read_discovery() else "not running"})
    return checks


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor_checks()
    if args.json:
        print(json.dumps({"version": __version__, "api_version": API_VERSION, "checks": checks}, indent=2))
    else:
        for c in checks:
            mark = "ok " if c["ok"] else "FAIL"
            print(
                f"[{mark}] {c['check']}"
                + (f": {c['value']}" if c.get("value") else "")
                + (f"  (fix: {c['fix']})" if c.get("fix") else "")
            )
    return 0 if all(c["ok"] for c in checks) else 1


def cmd_trust(args: argparse.Namespace) -> int:
    from codeithax.core.trust import is_trusted, set_trusted

    folder = Path(args.folder)
    if args.revoke:
        set_trusted(folder, False)
    elif not args.status:
        set_trusted(folder, True)
    print(json.dumps({"folder": str(folder.resolve()), "trusted": is_trusted(folder)}))
    return 0


def cmd_editor(args: argparse.Namespace) -> int:
    """Set, clear or show the editor command that "Open in editor" runs (NAV-03, ADR-30)."""
    from codeithax.core.editor_config import load_command, save_command
    from codeithax.core.errors import CodeIthaxError

    try:
        if args.action == "set":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                print("give the program and its arguments: codeithax editor set -- code -g {path}:{line}")
                return 2
            save_command(command)
        elif args.action == "clear":
            save_command([])
    except CodeIthaxError as e:
        print(e.detail)
        return 2
    print(json.dumps({"command": load_command()}))
    return 0


def cmd_llm(args: argparse.Namespace) -> int:
    """Set, clear or show the LLM that writes summaries, and store a provider's API key in the OS
    keychain (DOC-07, ADR-75). The key is read from standard input, never from an argument. ``login`` signs
    in with ChatGPT and makes the user's plan the route (ADR-95)."""
    import getpass

    from codeithax.core import llm_config
    from codeithax.core.errors import CodeIthaxError
    from codeithax.llm.client import LlmError

    try:
        if args.action in ("login", "logout", "models"):
            return _llm_account(args)
        if args.action == "set":
            given = {"route": args.route, "model": args.model, "provider": args.provider, "base_url": args.base_url}
            given = {k: v for k, v in given.items() if v is not None} | {"max_tokens": args.max_tokens}
            llm_config.save(llm_config.check(given))
        elif args.action == "clear":
            llm_config.save(None)
        elif args.action == "key":
            if not args.provider:
                print("give the provider: codeithax llm key --provider anthropic")
                return 2
            if args.delete:
                llm_config.set_key(args.provider, None)
            else:
                key = getpass.getpass("API key: ") if sys.stdin.isatty() else sys.stdin.readline()
                if not key.strip():
                    print("no key given")
                    return 2
                llm_config.set_key(args.provider, key.strip())
    except CodeIthaxError as e:
        print(e.detail)
        return 2
    except LlmError as e:
        print(e)
        return 1
    print(json.dumps(llm_config.describe()))
    return 0


def _llm_account(args: argparse.Namespace) -> int:
    """The ChatGPT account of the subscription route: sign in, sign out, list its models (ADR-95)."""
    from codeithax.core import chatgpt_account, llm_config
    from codeithax.llm import chatgpt
    from codeithax.llm.client import USAGE_URL, LlmError

    if args.action == "logout":
        if chatgpt.logout():
            print("Signed out of ChatGPT.")
        else:
            print("Signed out here, but OpenAI did not confirm it: disconnect Code-Ithax in ChatGPT's settings.")
        return 0
    if args.action == "login":
        record = chatgpt.login(print, new_account=args.new_account)
        who = record.get("email") or "ChatGPT"
        if not chatgpt_account.usable(record):
            print(f"Signed in as {who}, but without permission to use your ChatGPT plan.")
            print("Run `codeithax llm login` again to allow it, or set an API key with `codeithax llm set`.")
            return 1
        model = args.model
        if model is None:
            try:
                models = chatgpt.models()
            except LlmError as e:
                print(f"Signed in as {who}, but the list of models could not be read: {e}")
                print("Name one yourself: `codeithax llm set --route subscription --provider chatgpt --model NAME`.")
                return 1
            model = models[0]["slug"] if models else None
        if model is None:
            print(f"Signed in as {who}, but the account lists no model; name one with --model.")
            return 1
        llm_config.save(llm_config.check({"route": "subscription", "provider": "chatgpt", "model": model}))
        print(f"You're using your ChatGPT plan, as {who}, with the model {model}.")
        print("Code-Ithax sends code only when you ask for a summary, an explanation or call suggestions.")
        print(f"Those requests count toward your plan's limits. Manage usage: {USAGE_URL}")
        print("Other models: `codeithax llm models`, then `codeithax llm set --route subscription --model NAME`.")
        return 0
    for m in chatgpt.models():
        print(f"{m['slug']}  {m['name']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    """Set, clear or show the command that builds a workspace before its C++ tests (WS-02, ADR-36)."""
    from codeithax.core.build_config import load_command, save_command
    from codeithax.core.errors import CodeIthaxError

    folder = Path(args.folder).resolve()
    try:
        if args.action == "set":
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            if not command:
                print("give the program and its arguments: codeithax build set FOLDER -- cmake --build build")
                return 2
            save_command(folder, command)
        elif args.action == "none":
            save_command(folder, [])
        elif args.action == "clear":
            save_command(folder, None)
    except CodeIthaxError as e:
        print(e.detail)
        return 2
    print(json.dumps({"folder": str(folder), "command": load_command(folder)}))
    return 0


def cmd_policy(args: argparse.Namespace) -> int:
    """Set or show what agents over MCP may do in a folder: allow, ask or deny (ADR-37)."""
    from codeithax.core.errors import CodeIthaxError
    from codeithax.core.policy import policy_for, set_policy

    folder = Path(args.folder)
    try:
        if args.choice:
            set_policy(folder, args.tool, None if args.choice == "default" else args.choice)
    except CodeIthaxError as e:
        print(e.detail)
        return 2
    if args.choice == "allow" and args.tool == "run_block":  # ADR-58: say what the user just turned on
        print(
            "warning: agents may now call any function in this folder with any arguments, without asking",
            file=sys.stderr,
        )
    print(json.dumps({"folder": str(folder.resolve()), **{t: policy_for(folder, t) for t in GATED_TOOLS}}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codeithax", description="Local-first codebase understanding.")
    p.add_argument("--version", action="version", version=f"codeithax {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the local server (UI, REST, WebSocket, MCP over HTTP)")
    s.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: a free one)")
    s.add_argument("--open", action="append", metavar="FOLDER", help="open a workspace (repeatable)")
    s.add_argument("--no-index", action="store_true", help="open the --open folders without indexing them")
    s.add_argument("--no-watch", action="store_true", help="do not re-index files when they are saved")
    s.add_argument(
        "--no-precise", action="store_true", help="do not upgrade Python call edges with Jedi after indexing"
    )
    s.add_argument("--headless", action="store_true", help="do not print the address to open")
    s.add_argument(
        "--quiet",
        action="store_true",
        help="log to the log folder only; without it the terminal shows warnings and errors",
    )
    s.add_argument("--log-level", default="INFO", help="DEBUG, INFO, WARNING or ERROR")
    s.set_defaults(fn=cmd_serve)

    m = sub.add_parser("mcp", help="MCP over stdio (proxies to the server, starting it if needed)")
    m.add_argument(
        "--tools",
        choices=("all", "core"),
        default="all",
        help="core: only the 15 tools for most work, for a client that loads every tool description at the start",
    )
    m.set_defaults(fn=cmd_mcp)

    i = sub.add_parser("index", help="index a folder once and print counts")
    i.add_argument("folder", help="the project folder")
    i.set_defaults(fn=cmd_index)

    d = sub.add_parser("doctor", help="check Python, SQLite, FTS5 and grammars")
    d.add_argument("--json", action="store_true", help="print the checks as JSON")
    d.set_defaults(fn=cmd_doctor)

    t = sub.add_parser("trust", help="trust a folder so tests and builds may run its code")
    t.add_argument("folder", help="the project folder")
    g = t.add_mutually_exclusive_group()
    g.add_argument("--revoke", action="store_true", help="stop trusting the folder")
    g.add_argument("--status", action="store_true", help="say whether the folder is trusted")
    t.set_defaults(fn=cmd_trust)

    e = sub.add_parser("editor", help="set the command that opens a file in your editor ({path}, {line}, {column})")
    e.add_argument("action", choices=["set", "clear", "show"], help="clear: back to the default")
    e.add_argument("command", nargs=argparse.REMAINDER, help="after set: -- PROGRAM ARGS")
    e.set_defaults(fn=cmd_editor)

    b = sub.add_parser("build", help="set the command that builds a workspace before its C++ tests")
    b.add_argument("action", choices=["set", "none", "clear", "show"], help="none: no build; clear: the default")
    b.add_argument("folder", help="the workspace folder")
    b.add_argument("command", nargs=argparse.REMAINDER, help="after set: -- PROGRAM ARGS")
    b.set_defaults(fn=cmd_build)

    lm = sub.add_parser("llm", help="use your ChatGPT plan, an API key or a local model for summaries and explanations")
    lm.add_argument(
        "action",
        choices=["login", "logout", "models", "set", "clear", "show", "key"],
        help="login: use your ChatGPT plan; models: what it offers; key: read an API key from standard input",
    )
    lm.add_argument(
        "--route",
        choices=["subscription", "api_key", "local"],
        help="your ChatGPT plan, a provider's API key, or a local server",
    )
    lm.add_argument("--provider", choices=["anthropic", "openai"], help="api_key: whose API")
    lm.add_argument("--model", help="the model name the provider or server knows")
    lm.add_argument("--base-url", dest="base_url", help="local: an OpenAI-compatible server on this machine")
    lm.add_argument("--max-tokens", dest="max_tokens", type=int, default=4096, help="longest answer, in tokens")
    lm.add_argument("--delete", action="store_true", help="with key: remove the stored key")
    lm.add_argument("--new-account", action="store_true", help="with login: sign in to another ChatGPT account")
    lm.set_defaults(fn=cmd_llm)

    po = sub.add_parser(
        "policy", help="set what agents over MCP may do in a folder: allow, ask or deny (default ask; run_block deny)"
    )
    po.add_argument("folder", help="the project folder")
    po.add_argument("choice", nargs="?", choices=["allow", "ask", "deny", "default"], help="omit to show")
    po.add_argument("--tool", default="run_tests", choices=list(GATED_TOOLS), help="the gated tool (default run_tests)")
    po.set_defaults(fn=cmd_policy)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except RuntimeFolderError as e:  # a message, not a traceback (PR 308 review)
        print(f"codeithax: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
