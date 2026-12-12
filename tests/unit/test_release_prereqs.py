"""scripts/release_prereqs.sh: a release build names a missing or old tool before it starts."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stand-ins for the tools")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "release_prereqs.sh"
BASH = shutil.which("bash")


def _tool(bin_dir: Path, name: str, output: str = "") -> None:
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\necho '{output}'\n", "utf-8")
    path.chmod(0o755)


def _run(tmp_path: Path, tools: dict[str, str]) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, output in tools.items():
        _tool(bin_dir, name, output)
    assert BASH
    # Only the stand-ins are on PATH, so a real node, pnpm or uv on this machine is never found.
    env = {"PATH": str(bin_dir), "HOME": str(tmp_path), "LC_ALL": "C"}
    return subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, check=False)


ALL = {"uv": "", "node": "v22.22.2", "pnpm": ""}


def test_all_tools_present_passes(tmp_path: Path) -> None:
    result = _run(tmp_path, ALL)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


@pytest.mark.parametrize("version", ["v22.22.2", "v22.23.0", "v24.0.0", "v23.0.0-nightly"])
def test_new_enough_node_passes(tmp_path: Path, version: str) -> None:
    result = _run(tmp_path, {**ALL, "node": version})
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("missing", "message"),
    [("uv", "uv is missing"), ("node", "Node.js 22 is missing"), ("pnpm", "corepack enable pnpm")],
)
def test_a_missing_tool_is_named(tmp_path: Path, missing: str, message: str) -> None:
    result = _run(tmp_path, {k: v for k, v in ALL.items() if k != missing})
    assert result.returncode == 1
    assert message in result.stderr


@pytest.mark.parametrize("version", ["v22.22.1", "v22.9.0", "v20.18.0", "v18.20.4"])
def test_an_old_node_is_refused(tmp_path: Path, version: str) -> None:
    result = _run(tmp_path, {**ALL, "node": version})
    assert result.returncode == 1
    assert f"Node.js {version} is too old" in result.stderr


def test_an_unreadable_node_version_is_refused(tmp_path: Path) -> None:
    result = _run(tmp_path, {**ALL, "node": "weird"})
    assert result.returncode == 1
    assert "cannot read the Node.js version" in result.stderr


def test_build_release_checks_before_it_deletes_anything() -> None:
    build = (SCRIPT.parent / "build_release.sh").read_text("utf-8").splitlines()
    assert build.index("scripts/release_prereqs.sh") < build.index("rm -rf dist")
