"""Build the project before its C++ tests are listed or run (WS-02, ADR-36).

The command is the user's own for the workspace (``codeithax build set``), or by default, for a CMake
project (``CMakeLists.txt`` at the root): configure ``build`` with ``compile_commands.json`` when no build
folder has one yet, then ``cmake --build`` the build folder. A project that is not CMake and has no
command builds nothing. It runs in the workspace folder through ``run_limited`` (allowlisted environment,
time and memory limits), so the caller must have checked workspace trust (ADR-18).
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from codeithax.core.build_config import load_command
from codeithax.core.logging import get_logger
from codeithax.lang.base import RunOptions
from codeithax.lang.cpp.adapter import find_compile_commands
from codeithax.runner.editor import check_batch, resolve
from codeithax.runner.limits import Limits, run_limited, safe_env

log = get_logger(__name__)

BUILD_TIMEOUT_S = 3600.0
BUILD_MAX_RSS_MB = 16384  # a parallel C++ build, linker included
TAIL = 4000  # the end of a failed build's output kept in its error
OUTPUT_MAX = 64_000_000  # run_limited keeps the head of the output; a build's error is at its end
# The user's choice of compiler and generator: tool settings, not secrets, that a configure needs.
BUILD_ENV = ("CC", "CXX", "CMAKE_GENERATOR", "CMAKE_BUILD_PARALLEL_LEVEL", "CMAKE_PREFIX_PATH")


CANNOT_START = "build command cannot start"  # the program is missing: the environment's fault, not the code's


@dataclass(frozen=True, slots=True)
class BuildStep:
    argv: list[str]
    why: str  # configure | build | user


def plan(root: Path) -> list[BuildStep]:
    """The commands to run, in order; empty when there is nothing to build."""
    own = load_command(root)
    if own is not None:
        return [BuildStep(own, "user")] if own else []
    if not (root / "CMakeLists.txt").is_file():
        return []
    steps: list[BuildStep] = []
    db = find_compile_commands(root)
    folder = db.parent if db is not None else root / "build"
    if not (folder / "CMakeCache.txt").is_file():  # no compilation database from CMake yet
        configure = ["cmake", "-S", ".", "-B", "build", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
        steps.append(BuildStep(configure, "configure"))
        folder = root / "build"
    steps.append(BuildStep(["cmake", "--build", folder.relative_to(root).as_posix()], "build"))
    return steps


def build(root: Path, opts: RunOptions) -> list[str]:
    """Run the plan. Returns the commands run; raises RuntimeError with the end of the output when one
    fails, cannot start or is stopped. A default build with no ``cmake`` on PATH is skipped (tests use
    whatever build folder there is)."""
    env = safe_env({k: v for k in BUILD_ENV if (v := os.environ.get(k))})
    ran: list[str] = []
    for step in plan(root):
        try:
            program = resolve(step.argv[0], env.get("PATH"))
            check_batch(program, step.argv[1:], sys.platform == "win32")
        except OSError as e:
            if step.why != "user":
                log.info("no build before C++ tests: %s", e)
                return ran
            raise RuntimeError(f"{CANNOT_START}: {e}") from e
        if opts.cancelled is not None and opts.cancelled():
            raise RuntimeError("build stopped")
        limits = Limits(timeout_s=BUILD_TIMEOUT_S, max_rss_mb=BUILD_MAX_RSS_MB, max_output_bytes=OUTPUT_MAX)
        res = run_limited([program, *step.argv[1:]], root, limits, env=env, stop=opts.cancelled)
        shown = " ".join(step.argv)
        ran.append(shown)
        if res.returncode != 0 or res.timed_out or res.killed_for_memory:
            if res.timed_out:
                why = "stopped or timed out"
            else:
                why = "ran out of memory" if res.killed_for_memory else f"exit code {res.returncode}"
            out = (res.stdout[-TAIL:] + res.stderr[-TAIL:]).decode("utf-8", "replace")
            raise RuntimeError(f"build failed ({shown}: {why})\n{out}")
    return ran
