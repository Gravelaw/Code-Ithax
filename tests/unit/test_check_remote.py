"""The check of a remote machine (scripts/check_remote.py, VSC-10), run against this installation."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "check_remote.py"
    spec = importlib.util.spec_from_file_location("scripts_check_remote", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load()


@pytest.mark.parametrize(
    ("env", "in_container", "kind"),
    [
        ({"CODESPACES": "true", "SSH_CONNECTION": "x"}, True, "GitHub Codespaces"),
        ({"WSL_DISTRO_NAME": "Ubuntu"}, False, "WSL"),
        ({"SSH_CONNECTION": "x"}, True, "container"),
        ({"SSH_CONNECTION": "x"}, False, "SSH host"),
        ({}, False, "no remote seen"),
    ],
)
def test_the_kind_of_machine(env: dict[str, str], in_container: bool, kind: str) -> None:
    assert check.kind_of_machine(env, in_container) == kind


def test_an_installation_that_works_passes_and_leaves_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    command = shutil.which("codeithax", path=str(Path(sys.executable).parent))
    assert command
    mine = tmp_path / "mine"  # the person's own home for Code-Ithax
    monkeypatch.setenv("CODEITHAX_HOME", str(mine))
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # asks the server itself, never a proxy
    code = check.main(["--command", command, "--folder", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    lines = out.splitlines()[1:]
    assert len(lines) == (7 if os.name == "posix" else 6) and all(line.startswith("[ok] ") for line in lines)
    assert str(tmp_path) not in out  # it can be pasted into an issue
    assert not mine.exists() and list(tmp_path.iterdir()) == []


def test_a_server_that_does_not_start_or_is_missing_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "wait_for", lambda ask, seconds=0.5: ask() or None)
    assert check.main(["--command", sys.executable, "--folder", str(tmp_path)]) == 1  # not Code-Ithax
    out = capsys.readouterr().out
    assert "[FAIL] codeithax doctor finds nothing wrong" in out and "[FAIL] the server starts" in out
    assert check.main(["--command", "no-such-program"]) == 1
    assert "Install it on this machine first" in capsys.readouterr().err


def test_what_fails_is_named_without_a_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    said = (
        f"[ok ] python: 3.13\n[FAIL] runtime folder: {tmp_path} is not a folder of this user  (fix: move it)\n"
        "[FAIL] websocket library  (fix: reinstall codeithax (websockets))\n[FAIL] fts5\n"
    )

    def doctor(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout=said, stderr="")

    monkeypatch.setattr(check.subprocess, "run", doctor)
    monkeypatch.setattr(check, "wait_for", lambda ask, seconds=0.5: None)
    assert check.main(["--command", sys.executable, "--folder", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "finds nothing wrong: runtime folder, websocket library, fts5, run `codeithax doctor` to see why" in out
    assert str(tmp_path) not in out
    assert check.main(["--command", sys.executable, "--folder", str(tmp_path / "missing")]) == 1
    err = capsys.readouterr().err
    assert "--folder is not a folder" in err and str(tmp_path) not in err
    assert check.main(["--command", str(tmp_path / "codeithax")]) == 1
    err = capsys.readouterr().err
    assert "Install it on this machine first" in err and str(tmp_path) not in err


@pytest.mark.parametrize("refused", ["looking", "home", "project"])
def test_a_folder_that_refuses_is_said_without_a_path(
    refused: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no(*_: object, **__: object) -> bool:
        raise PermissionError(13, "Permission denied", str(tmp_path))

    made = check.tempfile.TemporaryDirectory
    homes = tmp_path / "homes"
    homes.mkdir()

    def make(prefix: str, dir: Path | None = None, ignore_cleanup_errors: bool = False) -> object:
        return no() if refused in ("home" if "home" in prefix else "project") else made(prefix=prefix, dir=homes)

    if refused == "looking":
        monkeypatch.setattr(check.Path, "is_dir", no)
    monkeypatch.setattr(check.tempfile, "TemporaryDirectory", make)
    assert check.main(["--command", sys.executable, "--folder", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "Can you write there?" in err and str(tmp_path) not in err
    assert not list(homes.iterdir()), "the first folder goes when the second cannot be made"


def test_a_program_that_cannot_start_is_said_without_a_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(*_: object, **__: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", str(tmp_path / "codeithax"))

    monkeypatch.setattr(check.subprocess, "run", gone)
    assert check.main(["--command", sys.executable, "--folder", str(tmp_path)]) == 1
    both = capsys.readouterr()
    assert "[FAIL] the program starts: it was found but could not be started" in both.out
    assert str(tmp_path) not in both.out + both.err
