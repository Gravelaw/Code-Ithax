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


def _tool(bin_dir: Path, name: str, output: str = "", status: int = 0) -> None:
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\necho '{output}'\nexit {status}\n", "utf-8")
    path.chmod(0o755)


def _run(
    tmp_path: Path, tools: dict[str, str], later: dict[str, str] | None = None, pnpm: str | None = None
) -> subprocess.CompletedProcess[str]:
    """The script with only stand-ins on PATH, so a real node, pnpm or uv on this machine is never found.
    ``later`` are stand-ins in a second folder after the first on PATH (a pnpm installed by npm behind
    corepack's); ``pnpm`` is the value of $PNPM. A stand-in output starting ``!`` fails with that text."""
    dirs = []
    for name, group in (("bin", tools), ("later", later or {})):
        d = tmp_path / name
        d.mkdir()
        for tool, output in group.items():
            _tool(d, tool, output.lstrip("!"), 1 if output.startswith("!") else 0)
        dirs.append(str(d))
    utils = tmp_path / "utils"  # what a found pnpm needs to be put first on PATH
    utils.mkdir()
    for tool in ("mktemp", "ln", "rm"):
        real = shutil.which(tool, path="/usr/bin:/bin")
        assert real
        (utils / tool).symlink_to(real)
    assert BASH
    env = {"PATH": ":".join([*dirs, str(utils)]), "HOME": str(tmp_path), "LC_ALL": "C"}
    if pnpm is not None:
        env["PNPM"] = pnpm
    return subprocess.run([BASH, str(SCRIPT)], env=env, capture_output=True, text=True, check=False)


ALL = {"uv": "", "node": "v22.22.2", "pnpm": "10.28.0"}
TLS = (
    "!Internal Error: Error when performing the request to https://registry.npmjs.org/pnpm/-/pnpm-10.28.0.tgz; "
    "for troubleshooting help, see https://github.com/nodejs/corepack#troubleshooting"
)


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


def test_a_pnpm_installed_past_a_broken_corepack_one_is_used(tmp_path: Path) -> None:
    """Owner's WSL build: corepack's pnpm could not download pnpm through a TLS-intercepting proxy. A pnpm
    10 found later on PATH (npm install -g) is used instead, and the script says which."""
    result = _run(tmp_path, {**ALL, "pnpm": TLS}, later={"pnpm": "10.12.1"})
    assert result.returncode == 0, result.stderr
    assert f"Using the pnpm at {tmp_path / 'later' / 'pnpm'}" in result.stderr


def test_the_pnpm_named_by_pnpm_comes_first(tmp_path: Path) -> None:
    mine = tmp_path / "mine"
    mine.mkdir()
    _tool(mine, "pnpm", "10.28.0")
    result = _run(tmp_path, {**ALL, "pnpm": TLS}, pnpm=str(mine / "pnpm"))
    assert result.returncode == 0, result.stderr
    assert f"Using the pnpm at {mine / 'pnpm'}" in result.stderr


def test_a_pnpm_that_cannot_start_is_named_with_how_to_get_one(tmp_path: Path) -> None:
    result = _run(tmp_path, {**ALL, "pnpm": TLS}, later={"pnpm": "9.15.0"})  # pnpm 9 is not pnpm 10
    assert result.returncode == 1
    assert "pnpm 10 could not start" in result.stderr
    assert "registry.npmjs.org" in result.stderr  # corepack's own words, from the first pnpm on PATH
    assert "npm install -g pnpm@10.28.0" in result.stderr and "NODE_EXTRA_CA_CERTS" in result.stderr


def test_build_release_checks_before_it_deletes_anything() -> None:
    build = (SCRIPT.parent / "build_release.sh").read_text("utf-8").splitlines()
    assert build.index("scripts/release_prereqs.sh") < build.index("rm -rf dist")
