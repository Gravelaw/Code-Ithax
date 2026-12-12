"""The trust command in an untrusted_workspace refusal is safe to paste for any folder name (ADR-18)."""

from __future__ import annotations

import shlex
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.services.workspaces import Workspace, trust_command


@pytest.mark.parametrize("name", ["plain", 'say "hi"', "cost $HOME", "it's", "a b; rm -rf x", "R&D"])
def test_posix_the_folder_is_one_literal_shell_argument(name: str) -> None:
    root = PurePosixPath("/home/me") / name
    assert shlex.split(trust_command(root, windows=False)) == ["codeithax", "trust", str(root)]


@pytest.mark.parametrize("name", ["proj", "R&D", "a b; c", "x(1)"])
def test_windows_the_folder_is_always_in_double_quotes(name: str) -> None:
    root = PureWindowsPath("C:/src") / name
    assert trust_command(root, windows=True) == f'codeithax trust "{root}"'


@pytest.mark.parametrize("name", ["100%", "%TEMP%", "cost $x", "a`b"])
def test_windows_names_the_shells_expand_in_quotes_get_trust_dot(name: str) -> None:
    root = PureWindowsPath("C:/src") / name
    assert trust_command(root, windows=True) == "codeithax trust ."


def test_windows_a_drive_root_keeps_its_closing_quote() -> None:
    assert trust_command(PureWindowsPath("C:/"), windows=True) == 'codeithax trust "C:\\\\"'


def test_trust_dot_is_said_to_run_in_the_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import codeithax.services.workspaces as w

    monkeypatch.setattr(w, "trust_command", lambda root: "codeithax trust .")
    ws = Workspace.__new__(Workspace)
    ws.root = tmp_path
    with pytest.raises(CodeIthaxError) as e:
        ws.require_trust("test discovery")
    assert e.value.detail.endswith(f"trust this workspace first in {tmp_path}, run: codeithax trust .")
    assert e.value.extra["folder"] == str(tmp_path)


def test_the_refusal_carries_the_command(tmp_path: Path) -> None:
    root = tmp_path / "cost $HOME"
    root.mkdir()
    ws = Workspace.__new__(Workspace)
    ws.root = root
    with pytest.raises(CodeIthaxError) as e:
        ws.require_trust("test discovery")
    assert e.value.extra["command"] == trust_command(root)
    assert e.value.extra["command"] in e.value.detail
