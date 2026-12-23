"""scripts/check_secrets.py: what it refuses, and that this repository passes. Real-looking values are put together
here at run time, so this file holds none."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_secrets.py"
MIXED = "Zq7Rt2Lm9Xc4Vb8Nw3Kj6Hf5Gd1Ps0TyUe"  # 34 letters and digits in no order
HEX = "e3b07f1e" + "93a7bb2f" + "3e10c7f9" + "eb5107fe"  # 32 digits, some often: 3.4 bits each


@pytest.fixture(scope="module")
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scripts_check_secrets", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(root: Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("sk-ant-" + "api03-" + MIXED, "Anthropic or OpenAI key"),
        ("key: sk-" + "proj-" + MIXED, "Anthropic or OpenAI key"),
        ("https://x:" + "ghp_" + MIXED + "@github.com", "GitHub token"),
        ("glpat-" + MIXED[:20], "GitLab token"),
        ("AKIA" + "Q7RT2LM9XC4VB8NW", "AWS key"),
        ("AIza" + MIXED + "a", "Google key"),
        ("xoxb-" + "71904-82-" + MIXED, "Slack token"),
        ("hf_" + MIXED, "Hugging Face token"),
        ("pypi-" + MIXED + MIXED, "PyPI token"),
        ("npm_" + MIXED + "a1", "npm token"),
        (MIXED + MIXED + MIXED[:8] + "AZDO" + "a1B2", "Azure DevOps or Marketplace token"),
        ("eyJ" + MIXED + ".eyJ" + MIXED + "." + MIXED, "JSON web token"),
        ("-----BEGIN RSA PRIVATE" + " KEY-----\n" + MIXED + MIXED, "private key"),
        ('SERVICE_TOKEN = "' + MIXED + '"', "random value under a secret's name"),
        ('{"apiKey": "' + MIXED + '"}', "random value under a secret's name"),
        ("export SERVICE_TOKEN=" + MIXED, "random value under a secret's name"),
        ("  api_key: " + MIXED + "  # ours", "random value under a secret's name"),
        ("token: str = '" + MIXED + "'", "random value under a secret's name"),
        ("{token: " + MIXED + ", a: 1}", "random value under a secret's name"),
        ("PRIVATE_KEY=" + MIXED + ";", "random value under a secret's name"),
        ("curl -H 'x-api-key: " + MIXED + "'", "random value under a secret's name"),
        ("Authorization: Bearer " + MIXED, "random value under a secret's name"),
        ("sk_live_" + MIXED, "Stripe key"),
        ('API_KEY = "' + HEX + '"', "random value under a secret's name"),
        ("password=" + HEX + "e7a0b3f2", "random value under a secret's name"),
        ("-----BEGIN PGP PRIVATE" + " KEY BLOCK-----\nVersion: 1\n\n" + MIXED + MIXED, "private key"),
        (
            "-----BEGIN RSA PRIVATE"
            + " KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,0F\n\n"
            + MIXED
            + MIXED,
            "private key",
        ),
    ],
)
def test_each_kind_of_credential_is_found(check: ModuleType, text: str, kind: str) -> None:
    assert check.secrets("one\n" + text + "\n") == [(2, kind)]


@pytest.mark.parametrize(
    "text",
    [
        "sk-abcdefghijklmnopqrstuvwx",
        'AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY1"',
        'token = "the-session-token-of-the-test"',
        'token_type = "' + "a1" * 12 + '"',
        "-----BEGIN RSA PRIVATE KEY-----",
        "ask-the-user-allows-each-call",
        "token: str = secrets.token_urlsafe(32)",
        'TOKEN_HASH = "' + "a1b2" * 8 + '"',
    ],
)
def test_examples_and_plain_words_are_not(check: ModuleType, text: str) -> None:
    assert check.secrets(text) == []


def test_files_and_commits_that_would_be_pushed_are_read(
    check: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    key = "sk-ant-" + MIXED
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "one")
    _git(tmp_path, "branch", "pushed")
    (tmp_path / "ignored.txt").write_text(key)
    assert check.check(tmp_path, "pushed") == []
    (tmp_path / "new.py").write_text(f"x = 1\nKEY = '{key}'\n")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / ".env").write_text("")
    (tmp_path / ".env.example").write_bytes(b"KEY=\n")  # the same size on Windows
    found = ["new.py:2: Anthropic or OpenAI key", "web/.env: a file that holds credentials"]
    assert check.check(tmp_path, "pushed") == found
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "two")
    _git(tmp_path, "rm", "-rq", "new.py", "web")
    _git(tmp_path, "commit", "-qm", "three")  # gone from the files, still in what is pushed
    left = [line.split(" ", 2)[2] for line in check.check(tmp_path, "pushed")]
    assert left == ["new.py: Anthropic or OpenAI key", "web/.env: a file that holds credentials"]
    assert check.check(tmp_path, "nothing") == []  # no such branch here, as in CI
    monkeypatch.setattr(check, "MAX_FILE", 5)
    assert check.check(tmp_path, "nothing") == [
        ".gitignore: too large to search (5 bytes at most)",
    ]
    monkeypatch.undo()
    monkeypatch.setattr(check, "ROOT", tmp_path)
    (tmp_path / "new.py").write_text(key)
    assert check.main() == 1
    err = capsys.readouterr().err
    assert "new.py:1" in err and key not in err


def test_no_git_setting_or_name_hides_what_a_commit_added(check: ModuleType, tmp_path: Path) -> None:
    key = "sk-ant-" + MIXED
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "-qm", "one", "--allow-empty")
    _git(tmp_path, "branch", "pushed")
    _git(tmp_path, "config", "diff.noprefix", "true")
    files = {
        "clé.py": key.encode(),
        "a b.py": key.encode(),
        "data.bin": b"\0\1x\0" + key.encode() + b"\0",
        "marked.txt": key.encode(),  # git is told it is binary
        "return.txt": b"one\r" + key.encode() + b"\x0c" + key.encode(),
        "plus.txt": b"++ " + key.encode(),
        "windows.txt": key.encode("utf-16"),
        ".gitattributes": b"marked.txt binary\n",
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    want = {*files} - {".gitattributes"}
    assert {line.split(":")[0] for line in check.check(tmp_path, "pushed")} == want
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", f"two\n\nit works with {key}")
    _git(tmp_path, "rm", "-rq", ".")
    _git(tmp_path, "commit", "-qm", "three")
    found = {line.split(" ", 2)[2] for line in check.check(tmp_path, "pushed")}
    assert found == {f"{where}: Anthropic or OpenAI key" for where in {*want, "its message"}}


def test_this_repository_holds_no_credential(check: ModuleType) -> None:
    assert check.main() == 0
