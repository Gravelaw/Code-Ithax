"""Open a symbol in the user's editor (NAV-03, ADR-30)."""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.cli import main
from codeithax.core.editor_config import load_command, save_command
from codeithax.core.errors import CodeIthaxError
from codeithax.index.indexer import index_workspace
from codeithax.services.core import Services

SQUARE = "py:pkg/geometry.py:square"


@pytest.fixture
def ws(py_small: Path) -> Iterator[tuple[Services, str, Path]]:
    services = Services(workers=1)
    wid = str(services.open_workspace(py_small)["id"])
    w = services.workspaces.get(wid)
    index_workspace(w.root, w.store)
    yield services, wid, py_small
    services.close()


def _wait_for(path: Path, timeout: float = 10.0) -> str:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and path.stat().st_size:
            return path.read_text()
        time.sleep(0.05)
    pytest.fail(f"{path} was not written")


def test_links_name_the_file_and_line(ws: tuple[Services, str, Path]) -> None:
    services, wid, root = ws
    out = services.editor_links(wid, SQUARE)
    full = (root / "pkg/geometry.py").resolve()
    line = services.get_symbol(wid, SQUARE)["start_line"]
    assert (out["path"], out["line"], out["column"], out["command"]) == (str(full), line, 1, False)
    assert out["links"]["vscode"] == f"vscode://file/{full.as_posix().lstrip('/')}:{line}:1"
    jetbrains = out["links"]["jetbrains"]
    assert jetbrains.startswith("idea://open?file=") and jetbrains.endswith(f"&line={line}&column=1")
    with pytest.raises(CodeIthaxError) as e:
        services.editor_links(wid, "py:pkg/geometry.py:nope")
    assert e.value.code == "not_found"


def test_the_column_is_where_the_definition_starts(ws: tuple[Services, str, Path], tmp_path: Path) -> None:
    services, wid, root = ws
    area = "py:pkg/geometry.py:Circle.area"
    line = services.get_symbol(wid, area)["start_line"]
    text = (root / "pkg/geometry.py").read_text().splitlines()[line - 1]
    out = services.editor_links(wid, area)
    assert out["column"] == len(text) - len(text.lstrip()) + 1 > 1  # an indented method
    assert out["links"]["vscode"].endswith(f":{line}:{out['column']}")
    # Editors count characters, the index counts bytes: "é" is two bytes and one column.
    (tmp_path / "m.js").write_text('const é = "é"; function later() {}\n', encoding="utf-8")
    other = Services(workers=1)
    try:
        oid = str(other.open_workspace(tmp_path)["id"])
        w = other.workspaces.get(oid)
        index_workspace(w.root, w.store)
        assert other.editor_links(oid, "js:m.js:later")["column"] == len('const é = "é"; ') + 1
    finally:
        other.close()


@pytest.mark.parametrize(
    "command",
    [
        "code -g {path}",  # a string would need a shell
        ["", "{path}"],
        ["{path}"],  # the program itself cannot be a placeholder
        ["ed", "{file}"],
        ["ed", "{path"],
        ["ed", 3],
        ["ed"] * 33,
        ["ed", "{line:>999999999}"],  # a format spec could build a huge string
        ["ed", "{path!r}"],
    ],
)
def test_bad_commands_are_refused(command: object) -> None:
    with pytest.raises(CodeIthaxError) as e:
        save_command(command)
    assert e.value.code == "bad_request"
    assert load_command() == []


def test_the_command_runs_without_a_shell_and_with_a_filtered_environment(
    ws: tuple[Services, str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services, wid, root = ws
    with pytest.raises(CodeIthaxError) as e:
        services.open_in_editor(wid, SQUARE)
    assert e.value.code == "conflict"  # nothing set yet
    monkeypatch.setenv("CODEITHAX_TEST_SECRET", "hunter2")
    out = tmp_path / "opened.json"
    script = (
        "import json, os, sys; "
        f"open({str(out)!r}, 'w').write(json.dumps(dict(argv=sys.argv[1:], env=sorted(os.environ), cwd=os.getcwd())))"
    )
    cmd = [sys.executable, "-c", script, "{path}:{line}", "$HOME;echo {column} {{x}}"]
    assert save_command(cmd) == cmd and services.editor_command() == {"command": cmd}
    assert services.editor_links(wid, SQUARE)["command"] is True
    got = services.open_in_editor(wid, SQUARE)
    seen = json.loads(_wait_for(out))
    full = (root / "pkg/geometry.py").resolve()
    assert got == {"launched": True, "path": str(full), "line": got["line"]}
    assert seen["argv"] == [f"{full}:{got['line']}", "$HOME;echo 1 {x}"]  # passed as is: no shell
    assert "CODEITHAX_TEST_SECRET" not in seen["env"]
    assert Path(seen["cwd"]).resolve() == Path.home().resolve() != root.resolve()  # never the workspace
    assert save_command([]) == []  # removed
    assert services.editor_links(wid, SQUARE)["command"] is False


def test_a_command_without_a_path_gets_the_file_last(ws: tuple[Services, str, Path], tmp_path: Path) -> None:
    services, wid, root = ws
    out = tmp_path / "argv.json"
    script = f"import json, sys; open({str(out)!r}, 'w').write(json.dumps(sys.argv[1:]))"
    save_command([sys.executable, "-c", script, "--line", "{line}"])
    got = services.open_in_editor(wid, SQUARE)
    assert json.loads(_wait_for(out)) == ["--line", str(got["line"]), str((root / "pkg/geometry.py").resolve())]


def test_a_file_opens_at_its_first_line(ws: tuple[Services, str, Path], tmp_path: Path) -> None:
    services, wid, root = ws
    full = (root / "pkg/app.py").resolve()
    out = services.editor_links(wid, path="pkg/app.py")
    assert (out["path"], out["line"], out["column"]) == (str(full), 1, 1)
    assert out["links"]["vscode"] == f"vscode://file/{full.as_posix().lstrip('/')}:1:1"
    argv_file = tmp_path / "argv.json"
    script = f"import json, sys; open({str(argv_file)!r}, 'w').write(json.dumps(sys.argv[1:]))"
    save_command([sys.executable, "-c", script, "{path}:{line}"])
    assert services.open_in_editor(wid, path="pkg/app.py")["path"] == str(full)
    assert json.loads(_wait_for(argv_file)) == [f"{full}:1"]
    (root / "notes.txt").write_text("not indexed\n")
    try:
        for kwargs, code in [
            ({"path": "notes.txt"}, "not_found"),  # only files the index holds
            ({"path": "../outside.py"}, "bad_request"),
            ({"path": "/etc/passwd"}, "bad_request"),
            ({}, "bad_request"),  # neither
            ({"symbol_id": SQUARE, "path": "pkg/app.py"}, "bad_request"),  # both
        ]:
            for call in (services.editor_links, services.open_in_editor):
                with pytest.raises(CodeIthaxError) as e:
                    call(wid, **kwargs)
                assert e.value.code == code, (call, kwargs)
    finally:
        (root / "notes.txt").unlink()


def test_a_missing_program_is_reported(ws: tuple[Services, str, Path]) -> None:
    services, wid, _ = ws
    save_command(["codeithax-no-such-editor-xyz", "{path}"])
    with pytest.raises(CodeIthaxError) as e:
        services.open_in_editor(wid, SQUARE)
    assert e.value.code == "unsupported" and "codeithax-no-such-editor-xyz" in e.value.detail


def test_only_the_cli_sets_the_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["editor", "set", "--", "code", "-g", "{path}:{line}"]) == 0
    assert load_command() == ["code", "-g", "{path}:{line}"]
    assert main(["editor", "set", "--", "code", "{file}"]) == 2  # refused, the old command kept
    assert load_command() == ["code", "-g", "{path}:{line}"]
    assert main(["editor", "clear"]) == 0 and load_command() == []
    capsys.readouterr()


def test_the_program_is_never_found_in_the_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codeithax.runner.editor import resolve

    bindir, repo = tmp_path / "bin", tmp_path / "repo"
    bindir.mkdir()
    repo.mkdir()
    exe_name = "myeditor.exe" if sys.platform == "win32" else "myeditor"
    for d in (bindir, repo):
        exe = d / exe_name
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    path_var = os.pathsep.join(["", ".", "repo", str(bindir)])  # empty and relative entries are skipped
    assert os.path.normcase(resolve("myeditor", path_var)) == os.path.normcase(str(bindir / exe_name))
    monkeypatch.chdir(repo)  # the server started inside a repository that ships its own "editor"
    with pytest.raises(FileNotFoundError):
        resolve("myeditor", os.pathsep.join(["", ".", "repo"]))
    assert os.path.normcase(resolve("myeditor", path_var)) == os.path.normcase(str(bindir / exe_name))
    with pytest.raises(OSError, match="bare program name"):
        resolve("repo/myeditor", path_var)
    assert resolve(str(repo / exe_name), None) == str(repo / exe_name)  # the user named it in full


@pytest.mark.parametrize("name", ["a&calc&.py", "a|b.py", "a%PATH%.py", "a^b.py", 'a".py', "a(b).py"])
def test_a_batch_program_never_gets_a_cmd_metacharacter(name: str) -> None:
    from codeithax.runner.editor import check_batch

    with pytest.raises(OSError, match="batch file"):
        check_batch(r"C:\Tools\code.cmd", ["-g", rf"C:\repo\{name}:3"], windows=True)
    check_batch(r"C:\Tools\code.exe", ["-g", rf"C:\repo\{name}:3"], windows=True)  # not run by cmd.exe
    check_batch("/usr/bin/code.cmd", [name], windows=False)
    check_batch(r"C:\Tools\code.CMD", [r"C:\repo\plain_name.py:3"], windows=True)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_file_that_leads_outside_the_workspace_is_refused(ws: tuple[Services, str, Path], tmp_path: Path) -> None:
    services, wid, root = ws
    outside = tmp_path / "outside.py"
    outside.write_text("def far():\n    pass\n")
    (root / "pkg" / "far.py").symlink_to(outside)
    w = services.workspaces.get(wid)
    index_workspace(w.root, w.store)
    far = "py:pkg/far.py:far"
    if services.get_symbol(wid, far) is None:  # pragma: no cover - the indexer skipped the link
        pytest.skip("symlinked files are not indexed")
    save_command([sys.executable, "-c", "pass"])
    for call in (services.editor_links, services.open_in_editor):
        with pytest.raises(CodeIthaxError) as e:
            call(wid, far)
        assert e.value.code == "bad_request"
