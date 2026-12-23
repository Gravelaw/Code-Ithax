from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

import pytest

from codeithax.cli import doctor_checks, main
from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.logging import get_logger, redact, setup_logging
from codeithax.core.trust import is_trusted, set_trusted
from codeithax.runner.limits import Limits, run_limited, safe_env
from codeithax.services.workspaces import WorkspaceRegistry


def test_problem_details() -> None:
    e = CodeIthaxError("untrusted_workspace", "tests run code")
    p = e.problem("/x")
    assert p["status"] == 403 and p["code"] == "untrusted_workspace" and p["instance"] == "/x"
    with pytest.raises(ValueError):
        CodeIthaxError("made_up")


def test_event_bus_since() -> None:
    bus = EventBus(buffer=3)
    for i in range(5):
        bus.publish("x", None, i=i)
    assert [e.seq for e in bus.since(3) or []] == [4, 5]
    assert bus.since(5) == []
    assert bus.since(0) is None  # too old: client must resync


def test_redaction() -> None:
    assert "abc123secret" not in redact("api_key=abc123secret")
    assert "sk-" not in redact("token sk-ABCDEFGHIJKLMNOPQRSTUV")
    assert redact("{'password': 'hunter2xyz'}") == "{'password': '[redacted]'}"  # a Python dict's repr
    assert redact('{"token": "abcdefgh1"}') == '{"token": "[redacted]"}'


def test_logs_are_json_and_redacted(tmp_path: Path) -> None:
    setup_logging(tmp_path, to_stderr=False)
    get_logger("t").info("password=hunter2hunter2")
    for h in logging.getLogger("codeithax").handlers:
        h.flush()
    line = json.loads((tmp_path / "codeithax.log").read_text().splitlines()[-1])
    assert "hunter2" not in line["msg"] and line["level"] == "info"


def test_the_terminal_gets_plain_redacted_lines_from_its_level(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Beta run: JSON lines in the terminal that started the server. The terminal gets one plain line per
    record at its own level (here WARNING); the file keeps every record as JSON."""
    try:
        setup_logging(tmp_path, "INFO", to_stderr=True, stderr_level="WARNING")
        get_logger("watcher").info("pass done")
        get_logger("watcher").warning("cannot read a.py: token=abcdefgh123")
        err = capsys.readouterr().err.splitlines()
        assert len(err) == 1 and not err[0].startswith("{")
        assert err[0].endswith(" warning watcher: cannot read a.py: token=[redacted]")
        for h in logging.getLogger("codeithax").handlers:
            h.flush()
        lines = [json.loads(x) for x in (tmp_path / "codeithax.log").read_text().splitlines()]
        assert [x["msg"] for x in lines][-2:] == ["pass done", "cannot read a.py: token=[redacted]"]
    finally:
        setup_logging(tmp_path, to_stderr=False)  # no handler left on a stream pytest closes


def test_trust_is_inherited(tmp_path: Path) -> None:
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    assert not is_trusted(sub)
    set_trusted(tmp_path / "a", True)
    assert is_trusted(sub)
    set_trusted(tmp_path / "a", False)
    assert not is_trusted(sub)


def test_a_folder_revoked_inside_a_trusted_one_stays_untrusted(tmp_path: Path) -> None:
    """The nearest setting wins (security review, 2026-12): revoking a cloned folder inside a trusted
    parent used to leave it trusted."""
    clone, inner = tmp_path / "code" / "clone", tmp_path / "code" / "clone" / "pkg"
    inner.mkdir(parents=True)
    set_trusted(tmp_path / "code", True)
    set_trusted(clone, False)
    assert is_trusted(tmp_path / "code") and not is_trusted(clone) and not is_trusted(inner)
    set_trusted(inner, True)  # trusting a folder inside the revoked one trusts it again
    assert is_trusted(inner) and not is_trusted(clone)


def test_untrusted_workspace_blocks_code_runs(py_small: Path) -> None:
    reg = WorkspaceRegistry()
    ws = reg.open(py_small)
    with pytest.raises(CodeIthaxError) as e:
        ws.require_trust("Run tests")
    assert e.value.code == "untrusted_workspace"
    set_trusted(py_small, True)
    ws.require_trust("Run tests")
    reg.close_all()


def test_owner_lock_is_exclusive(py_small: Path) -> None:
    a, b = WorkspaceRegistry(), WorkspaceRegistry()
    a.open(py_small)
    if sys.platform != "win32":  # flock is per open file description, so a second registry is refused
        with pytest.raises(CodeIthaxError) as e:
            b.open(py_small)
        assert e.value.code == "conflict"
    a.close_all()
    b.open(py_small)
    b.close_all()


def _gone(pid_file: Path) -> bool:
    import psutil

    deadline = time.monotonic() + 5
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    pid = int(pid_file.read_text())
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


def test_limits_timeout_kills_tree(tmp_path: Path) -> None:
    pid = tmp_path / "grandchild.pid"
    code = (
        "import subprocess,sys,time; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        f"open({str(pid)!r},'w').write(str(p.pid)); time.sleep(60)"
    )
    res = run_limited([sys.executable, "-c", code], tmp_path, Limits(timeout_s=1.0))
    assert res.timed_out and res.duration_s < 10
    assert _gone(pid)  # the grandchild too, not only the child run_limited waits on


@pytest.mark.skipif(sys.platform == "win32", reason="double fork and setsid are POSIX")
@pytest.mark.parametrize("timed_out", [True, False])
def test_a_daemon_that_left_the_tree_does_not_outlive_the_run(tmp_path: Path, timed_out: bool) -> None:
    """A double-forked, setsid daemon is reparented out of the tree and its group; the run then times out,
    or exits normally and leaves it behind. Either way it is killed when the run ends (security review)."""
    pid = tmp_path / "daemon.pid"
    daemon = (
        "import os,sys,time\n"
        "if os.fork(): sys.exit(0)\n"
        "os.setsid()\n"
        "if os.fork(): sys.exit(0)\n"
        f"open({str(pid)!r},'w').write(str(os.getpid())); time.sleep(120)\n"
    )
    wait = 60 if timed_out else 0.2
    code = (  # the run goes on until the daemon has written its pid, so it is surely running
        "import os,subprocess,sys,time\n"
        f"subprocess.run([sys.executable,'-c',{daemon!r}])\n"
        f"while not os.path.exists({str(pid)!r}): time.sleep(0.02)\n"
        f"time.sleep({wait})\n"
    )
    res = run_limited([sys.executable, "-c", code], tmp_path, Limits(timeout_s=3.0 if timed_out else 30.0))
    assert res.timed_out == timed_out
    assert _gone(pid)


@pytest.mark.parametrize("seconds", [30.0, 3.0])
def test_a_run_takes_its_temporary_folder_with_it(tmp_path: Path, seconds: float) -> None:
    code = (
        "import pathlib, tempfile, time; f = pathlib.Path(tempfile.mkdtemp()) / 'big'; f.write_text('x');"
        f" print(f.parent.parent, flush=True); time.sleep({0 if seconds > 5 else 60})"
    )
    res = run_limited([sys.executable, "-c", code], tmp_path, Limits(timeout_s=seconds))
    folder = Path(res.stdout.decode().strip())
    assert folder.name.startswith("codeithax-run-") and not folder.exists()


def test_limits_env_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    assert "OPENAI_API_KEY" not in safe_env()
    res = run_limited([sys.executable, "-c", "import os; print(os.environ.get('OPENAI_API_KEY'))"], tmp_path)
    assert res.stdout.strip() == b"None"


def test_doctor_and_cli(py_small: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert all(c["ok"] for c in doctor_checks() if c["check"] in {"sqlite", "fts5", "tree-sitter python grammar"})
    assert main(["index", str(py_small)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["counts"]["symbols"] == 11
    # counts, not a line per file: the first index of a large project printed every path (beta run)
    assert out["written"] == out["changed"] > 0
    assert main(["trust", str(py_small)]) == 0
    assert json.loads(capsys.readouterr().out)["trusted"] is True


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ('AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY1"', "wJalrXUtnFEMIK7MDENG"),
        ('SOME_VERY_LONG_SERVICE_NAME_FOR_PRODUCTION_ENVIRON_TOKEN = "abcdefghij123"', "abcdefghij123"),
        ("db_password: s3cr3t-value", "s3cr3t-value"),
        ('{"apiKey": "k-123456789"}', "k-123456789"),
    ],
)
def test_a_secret_keyword_inside_a_longer_name_is_redacted(text: str, secret: str) -> None:
    from codeithax.core.logging import redact

    assert secret not in redact(text) and "[redacted]" in redact(text)


@pytest.mark.parametrize(
    "code",
    [
        "max_tokens: Optional[int] = None",
        "self.tokens = tokenize(text)",
        "tokenizer = AutoTokenizer.from_pretrained(name)",
        "secret_santa_list = load()",
        "max_tokens=100000",
        "token_count: 123456",
    ],
)
def test_code_that_names_a_secret_word_is_not_redacted(code: str) -> None:
    from codeithax.core.logging import redact

    assert redact(code) == code  # PR 301 review: calls, subscripts, types and plain numbers are code


@pytest.mark.parametrize(
    "line",
    [
        "DB_PASSWORD=Xk9(aB3!qZ",
        "PASSWORD=[s3cr3tPass]",
        "secret: abc[def]ghij",
        "export TOKEN=tok(en)value123",
        "API_KEY=12345678901234",
        "DB_PASSWORD=Hunter2(x)",
        "PASSWORD=MyPa55word[1]",
        "GITHUB_TOKEN=Abcdef(ghi)",
        "password: P4ss.w0rd()",
        "password = Abc(1)",
    ],
)
def test_a_secret_with_brackets_or_digits_is_still_redacted(line: str) -> None:
    from codeithax.core.logging import redact

    assert redact(line).endswith("[redacted]")  # PR 306 review


def test_a_quoted_number_or_call_is_still_taken_for_a_secret() -> None:
    from codeithax.core.logging import redact

    assert redact('password = "123456789"') == 'password = "[redacted]"'
    assert "hunter2(" not in redact("password: 'hunter2(x)'")


def test_redaction_takes_linear_time() -> None:
    import time

    from codeithax.core.logging import redact

    t0 = time.perf_counter()
    for text in ("a" * 1_000_000, "token" * 200_000, "x_" * 500_000):
        redact(text)
    assert time.perf_counter() - t0 < 10  # a quadratic pattern takes minutes on these


def test_the_mcp_proxy_starts_its_server_in_the_home_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not in the caller's folder, often the project: Windows looks for programs there first (security
    review, 2026-12); and with -P, so that folder is not on the server's import path (ADR-18)."""
    import subprocess

    from codeithax import cli

    started: list[dict[str, object]] = []
    answers = iter([None, {"port": 1, "token": "t"}])
    monkeypatch.setattr(cli, "_read_discovery", lambda: next(answers))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: started.append({"argv": argv, **kw}))
    assert cli._ensure_server() == {"port": 1, "token": "t"}
    assert len(started) == 1 and started[0]["cwd"] == Path.home() and "-P" in started[0]["argv"]  # type: ignore[operator]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners and modes")
def test_the_discovery_file_is_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The runtime folder is 0700 (tightened if it was opened up), the discovery file 0600, and a link in
    the folder's place is refused (threat model: another local user reads the token)."""
    import stat as st

    from codeithax import cli
    from codeithax.core import paths

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    d = paths.runtime_dir()
    assert st.S_IMODE(d.stat().st_mode) == 0o700
    d.chmod(0o755)
    assert st.S_IMODE(paths.runtime_dir().stat().st_mode) == 0o700
    cli._write_discovery(1, "tok")
    assert st.S_IMODE((d / "server.json").stat().st_mode) == 0o600
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(other))
    (other / "codeithax").symlink_to(d, target_is_directory=True)
    with pytest.raises(RuntimeError, match="not a folder of this user"):
        paths.runtime_dir()


def test_a_stale_port_never_receives_the_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A program that took a dead server's port and answers 200 to everything is not taken for the server,
    and never sees the token: the proof comes first (security review, 2026-12)."""
    import http.server
    import threading

    from codeithax import cli

    seen: list[str] = []

    class Squatter(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(f"{self.path} {self.headers.get('Authorization')}")
            body = b'{"proof": "0", "version": "x", "api_version": "1"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        cli._write_discovery(srv.server_address[1], "the-secret-token")
        assert cli._read_discovery() is None
    finally:
        srv.shutdown()
    assert seen and all("the-secret-token" not in s for s in seen)
    assert all(s.startswith("/api/v1/prove?challenge=") for s in seen)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owners and modes")
def test_a_refused_runtime_folder_is_a_message_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """doctor reports the folder as a failed check; serve stops with the message (PR 308 review)."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "codeithax").symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    run = next(c for c in doctor_checks() if c["check"] == "runtime folder")
    assert not run["ok"] and "not a folder of this user" in run["value"]
    assert next(c for c in doctor_checks() if c["check"] == "server")["value"] == "not running"
    assert main(["serve", "--headless", "--no-watch"]) == 2
    assert "not a folder of this user" in capsys.readouterr().err
    assert main(["mcp"]) == 2  # said at once, no server started in the background
    assert "not a folder of this user" in capsys.readouterr().err
    for odd in ("dangling", "file"):  # a link to nothing, or a plain file, in its place (PR 308 review)
        (tmp_path / "run" / "codeithax").unlink()
        if odd == "dangling":
            (tmp_path / "run" / "codeithax").symlink_to(tmp_path / "missing", target_is_directory=True)
        else:
            (tmp_path / "run" / "codeithax").write_text("x")
        run = next(c for c in doctor_checks() if c["check"] == "runtime folder")
        assert not run["ok"] and "not a folder of this user" in run["value"], odd
        assert main(["mcp"]) == 2, odd


def test_an_older_server_is_named_not_started_beside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A live server without /prove (it answers 401 there) is reported, so no second server starts beside
    it holding none of its workspaces (PR 308 review)."""
    import http.server
    import os
    import threading

    from codeithax import cli

    class Older(http.server.BaseHTTPRequestHandler):
        status, body = 401, b'{"code": "unauthorized"}'

        def do_GET(self) -> None:
            self.send_response(self.status)
            self.send_header("Content-Length", str(len(self.body)))
            self.end_headers()
            self.wfile.write(self.body)

        def log_message(self, *args: object) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Older)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    started: list[object] = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: started.append(a))
    try:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        cli._write_discovery(srv.server_address[1], "tok")
        assert cli._read_discovery() is None
        with pytest.raises(SystemExit, match=f"older version is running \\(process {os.getpid()}"):
            cli._ensure_server()
        # Any other program on a stale file's port (a dev server answering 404) is not named (review 2).
        Older.status, Older.body = 404, b"Not Found"
        assert cli._older_server() is None
    finally:
        srv.shutdown()
    assert started == []
    assert cli._older_server() is None  # nothing answers on the port any more
