"""Running a SCIP indexer over a workspace (ADR-70): scip-python for Python, scip-typescript for
JavaScript and TypeScript. Each writes one ``index.scip`` for the whole project, read with
``scip_index.read_index``. The indexers run the project's tooling (Python to find installed packages,
TypeScript with the project's tsconfig), so the caller checks workspace trust first (ADR-18).
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from codeithax.runner.limits import Limits, run_limited, safe_env

INDEXERS = {"py": "scip-python", "ts": "scip-typescript"}  # js files go with ts: one indexer reads both
LIMITS = Limits(timeout_s=1800.0, max_rss_mb=8192, max_output_bytes=1_000_000)  # whole project, minutes


class ScipMissing(LookupError):
    """No indexer program for a language."""


@dataclass
class ScipRun:
    lang: str
    data: bytes | None  # the index; None when the run failed
    error: str = ""
    stopped: bool = False
    missing: bool = False  # no indexer program: the environment, not the project


def find_indexer(root: Path, lang: str) -> str:
    """The indexer program: the project's own (node_modules/.bin) first, then one on PATH."""
    name = INDEXERS[lang]
    local = shutil.which(name, path=str(root / "node_modules" / ".bin"))
    found = local or shutil.which(name, path=safe_env().get("PATH"))
    if found is None:
        raise ScipMissing(
            f"{name} was not found: install it (npm install -g @sourcegraph/{name}) or add it to the project"
        )
    return found


def command(root: Path, lang: str, exe: str, out: Path) -> list[str]:
    if lang == "py":
        # A fixed project name and version: symbols stay the same between runs and need no git. An empty
        # package list (--environment) spares asking pip, which a uv venv does not have: installed
        # packages' symbols are only ever targets outside the project, which is all the upgrade needs.
        env = out.with_name("environment.json")
        env.write_text("[]", "utf-8")
        return [exe, "index", "--project-name", "codeithax-workspace", "--project-version", "0", "--quiet",
                "--environment", str(env), "--output", str(out)]  # fmt: skip
    cmd = [exe, "index", "--output", str(out), "--no-progress-bar"]
    if not (root / "tsconfig.json").is_file():
        # No root tsconfig: one of our own, beside the output, takes every JavaScript and TypeScript
        # file of the workspace. (--infer-tsconfig would write a tsconfig.json into the user's folder.)
        base = root.resolve().as_posix()
        config = {
            "compilerOptions": {"allowJs": True, "checkJs": False, "noEmit": True},
            "include": [f"{glob_literal(base)}/**/*"],
            "exclude": [f"{glob_literal(base)}/**/node_modules"],
        }
        (out.parent / "tsconfig.json").write_text(json.dumps(config), "utf-8")
        cmd.append(str(out.parent))
    return cmd


def glob_literal(path: str) -> str:
    """A path as a tsconfig pattern that matches only itself: ``*``, ``?``, ``[`` and ``{`` escaped
    by brackets (TypeScript reads no backslash escapes)."""
    return "".join(f"[{ch}]" if ch in "*?[{" else ch for ch in path)


def run_indexer(root: Path, lang: str, stop: Callable[[], bool] | None = None, limits: Limits = LIMITS) -> ScipRun:
    """Run one indexer in the workspace root, with the filtered environment and the limits above."""
    exe = find_indexer(root, lang)
    with tempfile.TemporaryDirectory(prefix="codeithax-scip-") as tmp:
        out = Path(tmp) / "index.scip"
        argv = command(root, lang, exe, out)
        if sys.platform == "win32" and exe.lower().endswith((".cmd", ".bat")):
            argv = ["cmd.exe", "/d", "/c", *argv]
        res = run_limited(argv, root, limits, stop=stop)
        if res.timed_out and stop is not None and stop():
            return ScipRun(lang, None, stopped=True)
        if res.timed_out or res.killed_for_memory:
            what = "time" if res.timed_out else "memory"
            return ScipRun(lang, None, f"{INDEXERS[lang]} went over the {what} limit")
        if res.returncode != 0 or not out.is_file():
            tail = res.stderr.decode("utf-8", "replace")[-2000:] or res.stdout.decode("utf-8", "replace")[-2000:]
            return ScipRun(lang, None, f"{INDEXERS[lang]} failed (exit {res.returncode}): {tail.strip()}")
        return ScipRun(lang, out.read_bytes())
