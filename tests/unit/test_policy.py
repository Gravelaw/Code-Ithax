"""Agent policy per folder (ADR-37): set only from the command line, nearest folder wins, ask by default."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codeithax.cli import main
from codeithax.core.errors import CodeIthaxError
from codeithax.core.policy import policy_for, set_policy


def test_policy_defaults_to_ask_and_the_nearest_folder_wins(tmp_path: Path) -> None:
    inner = tmp_path / "a" / "b"
    inner.mkdir(parents=True)
    assert policy_for(inner, "run_tests") == "ask"
    set_policy(tmp_path / "a", "run_tests", "allow")
    assert policy_for(inner, "run_tests") == "allow"
    set_policy(inner, "run_tests", "deny")
    assert policy_for(inner, "run_tests") == "deny" and policy_for(tmp_path / "a", "run_tests") == "allow"
    set_policy(inner, "run_tests", None)
    assert policy_for(inner, "run_tests") == "allow"
    set_policy(inner, "add_note", "allow")  # each tool on its own
    assert policy_for(inner, "add_note") == "allow" and policy_for(tmp_path / "a", "add_note") == "ask"
    with pytest.raises(CodeIthaxError):
        set_policy(inner, "delete_note", "allow")  # not a gated tool
    with pytest.raises(CodeIthaxError):
        set_policy(inner, "run_tests", "always")


def test_run_block_is_off_until_the_user_turns_it_on(tmp_path: Path) -> None:
    """ADR-58: calling any function is off by default; a folder's setting turns it on, and removing the
    setting turns it off again."""
    assert policy_for(tmp_path, "run_block") == "deny"
    set_policy(tmp_path, "run_block", "ask")
    assert policy_for(tmp_path / "inner", "run_block") == "ask" and policy_for(tmp_path, "run_tests") == "ask"
    set_policy(tmp_path, "run_block", None)
    assert policy_for(tmp_path, "run_block") == "deny"


def test_policy_file_with_bad_entries_falls_back_to_ask(tmp_path: Path) -> None:
    from codeithax.core.paths import home

    home().mkdir(parents=True, exist_ok=True)
    (home() / "policy.json").write_text(json.dumps({str(tmp_path.resolve()): {"run_tests": "yes"}}))
    assert policy_for(tmp_path, "run_tests") == "ask"
    (home() / "policy.json").write_text("[1]")
    assert policy_for(tmp_path, "run_tests") == "ask"


def test_policy_command_sets_and_shows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["policy", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["run_tests"] == "ask"
    assert main(["policy", str(tmp_path), "allow"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "folder": str(tmp_path.resolve()),
        "run_tests": "allow",
        "add_note": "ask",
        "run_block": "deny",
        "save_summary": "ask",
        "save_explanation": "ask",
    }
    assert main(["policy", str(tmp_path), "allow", "--tool", "add_note"]) == 0
    assert json.loads(capsys.readouterr().out)["add_note"] == "allow"
    assert main(["policy", str(tmp_path), "deny", "--tool", "run_tests"]) == 0
    assert json.loads(capsys.readouterr().out)["run_tests"] == "deny"
    assert main(["policy", str(tmp_path), "default"]) == 0
    assert json.loads(capsys.readouterr().out)["run_tests"] == "ask"
    assert main(["policy", str(tmp_path), "allow", "--tool", "run_block"]) == 0
    got = capsys.readouterr()
    assert json.loads(got.out)["run_block"] == "allow" and "any function" in got.err  # #220 review
    assert main(["policy", str(tmp_path), "ask", "--tool", "run_block"]) == 0
    assert capsys.readouterr().err == ""
