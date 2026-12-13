from __future__ import annotations

import json
import logging
import sys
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


def test_trust_is_inherited(tmp_path: Path) -> None:
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    assert not is_trusted(sub)
    set_trusted(tmp_path / "a", True)
    assert is_trusted(sub)
    set_trusted(tmp_path / "a", False)
    assert not is_trusted(sub)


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


def test_limits_timeout_kills_tree(tmp_path: Path) -> None:
    code = (
        "import subprocess,sys,time; "
        "subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); time.sleep(60)"
    )
    res = run_limited([sys.executable, "-c", code], tmp_path, Limits(timeout_s=1.0))
    assert res.timed_out and res.duration_s < 10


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


def test_redaction_takes_linear_time() -> None:
    import time

    from codeithax.core.logging import redact

    t0 = time.perf_counter()
    for text in ("a" * 1_000_000, "token" * 200_000, "x_" * 500_000):
        redact(text)
    assert time.perf_counter() - t0 < 10  # a quadratic pattern takes minutes on these
