"""The build before C++ tests (WS-02, ADR-36) and finding the project's environments (TEST-08)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from codeithax.cli import main
from codeithax.core import build_config
from codeithax.core.build_config import load_command, save_command
from codeithax.core.errors import CodeIthaxError
from codeithax.lang.base import RunOptions, SubProject
from codeithax.tests_sub import python_env
from codeithax.tests_sub.cpp import GoogleTestAdapter, build_folder
from codeithax.tests_sub.cpp import build as cpp_build
from codeithax.tests_sub.js.common import RunnerMissing, bin_argv, package_manager
from codeithax.tests_sub.python_env import find_python

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stand-ins for cmake")


def fake_cmake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int = 0) -> Path:
    """A `cmake` on PATH that logs its arguments and its working folder, prints, and exits with `code`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "cmake.log"
    script = bin_dir / "cmake"
    script.write_text(f'#!/bin/sh\necho "$PWD $*" >> {log}\necho "compiling" \necho "error: boom" >&2\nexit {code}\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    return log


def venv_at(folder: Path) -> Path:
    """A virtual environment folder as uv, Poetry and venv leave it: pyvenv.cfg and bin/python."""
    (folder / "bin").mkdir(parents=True)
    (folder / "pyvenv.cfg").write_text("home = /usr\n")
    (folder / "bin" / "python").write_text("")
    return folder / "bin" / "python"


def steps(root: Path) -> list[list[str]]:
    return [s.argv for s in cpp_build.plan(root)]


def ctest_folder(folder: Path, cache: bool = True) -> None:
    """A build folder as CMake leaves it for a project with tests (cache optional: Bear and the like)."""
    folder.mkdir(exist_ok=True)
    (folder / "compile_commands.json").write_text("[]")
    (folder / "CTestTestfile.cmake").write_text("")
    if cache:
        (folder / "CMakeCache.txt").write_text("")


def test_a_cmake_project_is_configured_once_then_built(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    assert steps(root) == []  # not CMake, no command: nothing to build
    (root / "CMakeLists.txt").write_text("project(p)\nenable_testing()\n")
    configure = ["cmake", "-S", ".", "-B", "build", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    assert steps(root) == [configure, ["cmake", "--build", "build"]]
    ctest_folder(root / "cmake-build-debug")  # configured by an IDE, with the compilation database
    assert steps(root) == [["cmake", "--build", "cmake-build-debug"]]
    (root / "cmake-build-debug" / "CMakeCache.txt").unlink()  # a database CMake did not write
    assert steps(root) == [configure, ["cmake", "--build", "build"]]
    (root / "build").mkdir()  # `cmake -B build` without the export: configure again to write the database
    (root / "build" / "CMakeCache.txt").write_text("")
    assert steps(root) == [configure, ["cmake", "--build", "build"]]
    (root / "compile_commands.json").write_text("[]")  # Bear's at the root: no tests there, so not read
    ctest_folder(root / "build")
    assert steps(root) == [["cmake", "--build", "build"]]
    assert cpp_build.test_folder(root) == root / "build"
    ctest_folder(root)  # an in-source build comes first
    assert steps(root) == [["cmake", "--build", "."]]


def test_the_default_build_leaves_the_folder_the_adapters_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "CMakeLists.txt").write_text("project(p)\nenable_testing()\n")
    ctest_folder(root / "build-x", cache=False)  # sorts before build-y; Bear's, with a stray CTestTestfile
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cmake = bin_dir / "cmake"  # configure writes what CMake writes, in the folder it is given
    cmake.write_text(
        '#!/bin/sh\nif [ "$1" = "-S" ]; then mkdir -p "$4" && cd "$4" && '
        "touch compile_commands.json CTestTestfile.cmake CMakeCache.txt; fi\nexit 0\n"
    )
    cmake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    (root / "build-x" / "CTestTestfile.cmake").unlink()
    assert cpp_build.build(root, RunOptions())[-1] == "cmake --build build"
    project = SubProject(root, ".", "cmake")
    assert build_folder(project) == root / "build" and GoogleTestAdapter(root).detect(project)
    assert steps(root) == [["cmake", "--build", "build"]]  # configured once


def test_cmake_without_tests_at_the_top_is_not_built_by_default(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "CMakeLists.txt").write_text("project(ext)\npybind11_add_module(ext ext.cpp)\n")  # a Python extension
    assert steps(root) == []
    (root / "tests").mkdir()  # CTest on only below the top: no CTestTestfile.cmake where the adapters read it
    (root / "tests" / "CMakeLists.txt").write_text("include(CTest)\nadd_test(NAME t COMMAND t)\n")
    assert steps(root) == []
    (root / "CMakeLists.txt").write_text("project(p)\n  include( CTest )\nadd_subdirectory(tests)\n")
    assert steps(root)[-1] == ["cmake", "--build", "build"]


def test_the_users_own_command_or_none(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    save_command(root, ["make", "-j8", "tests"])
    assert steps(root) == [["make", "-j8", "tests"]]
    (root / "CMakeLists.txt").write_text("project(p)\nenable_testing()\n")
    assert steps(root) == [["make", "-j8", "tests"]]  # it replaces the default
    save_command(root, [])
    assert steps(root) == [] and load_command(root) == []
    save_command(root, None)
    assert load_command(root) is None and steps(root)[-1] == ["cmake", "--build", "build"]


def test_build_runs_in_the_workspace_and_a_failure_keeps_the_end_of_its_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "CMakeLists.txt").write_text("project(p)\nenable_testing()\n")
    log = fake_cmake(tmp_path, monkeypatch)
    ran = cpp_build.build(root, RunOptions())
    assert ran == ["cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON", "cmake --build build"]
    assert log.read_text().splitlines() == [f"{root} {r.removeprefix('cmake ')}" for r in ran]

    fake_cmake(tmp_path, monkeypatch, code=2)
    with pytest.raises(RuntimeError) as e:
        cpp_build.build(root, RunOptions())
    assert str(e.value).startswith("build failed (cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON: exit code 2)")
    assert "compiling" in str(e.value) and "error: boom" in str(e.value)

    with pytest.raises(RuntimeError, match="build stopped"):
        cpp_build.build(root, RunOptions(cancelled=lambda: True))


def test_the_build_sees_the_compiler_settings_and_nothing_else(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    root.mkdir()
    out = tmp_path / "env.txt"
    save_command(root, ["sh", "-c", f"env > {out}"])
    monkeypatch.setenv("CXX", "clang++-18")
    monkeypatch.setenv("CMAKE_BUILD_PARALLEL_LEVEL", "4")
    monkeypatch.setenv("GITHUB_TOKEN", "secret-value")
    cpp_build.build(root, RunOptions())
    seen = out.read_text()
    assert "CXX=clang++-18" in seen and "CMAKE_BUILD_PARALLEL_LEVEL=4" in seen
    assert "GITHUB_TOKEN" not in seen and "secret-value" not in seen


def test_a_build_stopped_while_it_runs(tmp_path: Path) -> None:
    import time

    root = tmp_path / "p"
    root.mkdir()
    save_command(root, ["sleep", "30"])
    start = time.monotonic()
    with pytest.raises(RuntimeError, match=r"build failed \(sleep 30: stopped or timed out\)"):
        cpp_build.build(root, RunOptions(cancelled=lambda: time.monotonic() - start > 0.5))
    assert time.monotonic() - start < 10


def test_a_missing_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "CMakeLists.txt").write_text("project(p)\nenable_testing()\n")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert cpp_build.build(root, RunOptions()) == []  # no cmake: the default build is skipped
    save_command(root, ["ninja", "-C", "out"])
    with pytest.raises(RuntimeError, match="build command cannot start: 'ninja' is not on PATH"):
        cpp_build.build(root, RunOptions())
    save_command(root, [str(tmp_path / "gone" / "tool")])  # an absolute path that is not there
    with pytest.raises(RuntimeError, match=r"build command cannot start: .*No such file"):
        cpp_build.build(root, RunOptions())
    script = tmp_path / "build.sh"
    script.write_text("#!/bin/sh\nexit 0\n")  # not executable
    save_command(root, [str(script)])
    with pytest.raises(RuntimeError, match=r"build command cannot start: .*Permission denied"):
        cpp_build.build(root, RunOptions())
    # A program named by a relative path would be the repository's own: only bare names or absolute paths.
    with pytest.raises(CodeIthaxError, match="bare name on PATH or an absolute path"):
        save_command(root, ["./build.sh"])  # refused when set, not when a job runs
    with pytest.raises(CodeIthaxError, match="NUL"):
        save_command(root, ["make", "a\0b"])
    # A file edited by hand to hold either is not a command: the default applies.
    build_config._file(root).write_text('{"command": ["scripts/b.sh"]}')
    assert load_command(root) is None


def test_cli_sets_the_build_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "p"
    root.mkdir()

    def out(*argv: str) -> object:
        assert main(["build", *argv]) == 0
        return json.loads(capsys.readouterr().out)["command"]

    assert out("show", str(root)) is None
    assert out("set", str(root), "--", "cmake", "--build", "out") == ["cmake", "--build", "out"]
    assert load_command(root.resolve()) == ["cmake", "--build", "out"]
    assert out("none", str(root)) == []
    assert out("clear", str(root)) is None
    assert main(["build", "set", str(root)]) == 2
    assert main(["build", "set", str(root), "--", "./build.sh"]) == 2
    assert "bare name on PATH" in capsys.readouterr().out


def test_uv_and_poetry_environments_outside_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_PREFIX", raising=False)
    root = tmp_path / "p"
    root.mkdir()
    (root / "uv.lock").write_text("")
    elsewhere = venv_at(tmp_path / "uvenv")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(tmp_path / "uvenv"))
    env = find_python(root)
    assert env is not None and env.how == "uv" and env.python == elsewhere

    # Poetry names the environment from the project's name and path; these were checked against
    # Poetry 2.4.3, which created my_proj-uCMgoQ2X-py3.13 for "My Proj" in /tmp/pp/proj.
    (root / "uv.lock").unlink()
    (root / "pyproject.toml").write_text('[tool.poetry]\nname = "My Proj"\n')
    store = tmp_path / "virtualenvs"
    monkeypatch.setenv("POETRY_VIRTUALENVS_PATH", str(store))
    monkeypatch.setattr(python_env.os.path, "realpath", lambda p: "/tmp/pp/proj")
    older = venv_at(store / "my_proj-uCMgoQ2X-py3.9")
    newer = venv_at(store / "my_proj-uCMgoQ2X-py3.13")
    venv_at(store / "my_proj-XXXXXXXX-py3.13")  # the same name in another folder
    env = find_python(root)
    assert env is not None and env.how == "poetry" and env.python == newer != older
    # Poetry canonicalizes the name first: Poetry 2.4.3 made my-proj-x-uCMgoQ2X-py3.13 for "My_Proj.X".
    for odd in ('tool = "x"\n', "[tool]\npoetry = 1\n", "project = []\n"):  # the repository's file: any shape
        (root / "pyproject.toml").write_text(odd)
        assert python_env._poetry_python(root) is None
    (root / "pyproject.toml").write_text('[tool.poetry]\nname = "My_Proj.X"\n')
    canonical = venv_at(store / "my-proj-x-uCMgoQ2X-py3.13")
    env = find_python(root)
    assert env is not None and env.python == canonical
    venv_at(root / ".venv")  # an in-project environment comes first
    env = find_python(root)
    assert env is not None and env.how == "venv"


def test_the_conda_environment_an_environment_file_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.delenv("CONDA_EXE", raising=False)
    root = tmp_path / "p"
    root.mkdir()
    (root / "environment.yml").write_text("name: science\ndependencies:\n  - python=3.12\n")
    base = tmp_path / "miniforge3"
    named = base / "envs" / "science" / "bin" / "python"
    named.parent.mkdir(parents=True)
    named.write_text("")
    active = base / "envs" / "other" / "bin" / "python"
    active.parent.mkdir(parents=True)
    active.write_text("")
    monkeypatch.setenv("CONDA_PREFIX", str(active.parent.parent))  # the server runs in another env
    env = find_python(root)
    assert env is not None and env.how == "conda" and env.python == named
    (root / "environment.yml").write_text("name: missing\n")
    env = find_python(root)
    assert env is not None and env.how == "conda" and env.python == active  # the one it was started in


def test_package_managers_and_yarn_plug_n_play(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    assert package_manager([root]) is None
    (root / "yarn.lock").write_text("")
    assert package_manager([root]) == "yarn"
    (root / "pnpm-lock.yaml").write_text("")
    assert package_manager([root]) == "pnpm"
    with pytest.raises(RunnerMissing, match=r"vitest\); install the project's packages with `pnpm install`"):
        bin_argv(root, "vitest", root)
    (root / ".pnp.cjs").write_text("")
    with pytest.raises(RunnerMissing, match=r"Yarn Plug'n'Play.*nodeLinker: node-modules"):
        bin_argv(root, "vitest", root)


def test_build_folders_are_tried_root_first_then_by_name(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    for name in ("out", "cmake-build-debug", "build-release"):
        ctest_folder(root / name)
    assert cpp_build.test_folder(root) == root / "build-release"  # then cmake-build-*, then out
    ctest_folder(root / "build")
    assert cpp_build.test_folder(root) == root / "build"
    ctest_folder(root)
    assert cpp_build.test_folder(root) == root
