"""The trust command in an untrusted_workspace refusal is safe to paste for any folder name (ADR-18)."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.services.workspaces import Workspace, trust_arg


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell quoting")
@pytest.mark.parametrize("name", ["plain", 'say "hi"', "cost $HOME", "it's", "a b; rm -rf x"])
def test_the_folder_is_one_literal_shell_argument(tmp_path: Path, name: str) -> None:
    root = tmp_path / name
    assert shlex.split(f"codeithax trust {trust_arg(root)}") == ["codeithax", "trust", str(root)]


def test_the_refusal_carries_the_quoted_command(tmp_path: Path) -> None:
    root = tmp_path / "cost $HOME"
    root.mkdir()
    ws = Workspace.__new__(Workspace)
    ws.root = root
    with pytest.raises(CodeIthaxError) as e:
        ws.require_trust("test discovery")
    assert e.value.extra["command"] == f"codeithax trust {trust_arg(root)}"
    assert e.value.extra["command"] in e.value.detail
