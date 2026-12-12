"""Run one block, a single function or method with given inputs, under limits (RUN-01, RUN-03, ADR-57).

Python: ``py_block/codeithax_block.py`` runs in the project's interpreter. JavaScript and TypeScript
(ADR-59): ``js_block/codeithax_block.mjs`` runs in Node. Each writes its answer to a file in the run's
scratch folder. Every run has a time and a memory limit, and the environment is the
filtered one of ``run_limited``; this is not a sandbox, so only trusted workspaces may call it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.runner.limits import Limits, run_limited, safe_env

HARNESS = Path(__file__).parent / "py_block" / "codeithax_block.py"
JS_HARNESS = Path(__file__).parent / "js_block" / "codeithax_block.mjs"
TS_SUFFIXES = (".ts", ".mts", ".cts")
MAX_OUTPUT = 64_000  # bytes of stdout and of stderr kept with a result


@dataclass
class PyBlock:
    file: Path  # absolute
    qualname: str
    method: bool
    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)
    init_args: list[Any] = field(default_factory=list)
    init_kwargs: dict[str, Any] = field(default_factory=dict)


def module_of(file: Path) -> tuple[str, Path]:
    """A Python file's module name and its source root, the nearest folder above it that is not a
    package, as the harness imports it."""
    folder, parts = file.parent, [] if file.name == "__init__.py" else [file.stem]
    while (folder / "__init__.py").is_file() and folder.parent != folder:
        parts.insert(0, folder.name)
        folder = folder.parent
    return ".".join(parts), folder


def _text(data: bytes) -> str:
    """Output as text, with Windows line ends read as ``\\n``."""
    return data[:MAX_OUTPUT].decode("utf-8", "replace").replace("\r\n", "\n")


def run_python_block(
    python: Path, root: Path, block: PyBlock, limits: Limits, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """The result of calling ``block`` with ``python`` from ``root``. ``status`` is ``returned`` (with
    ``value``: type, repr and, when it is JSON, ``json``), ``raised`` (with ``error``: phase import, init
    or call, type, message, traceback), ``timeout``, ``memory`` (a limit was hit), ``stopped``, or
    ``crashed`` (the process ended with no answer); stdout and stderr come with each."""
    request = {
        "root": str(root), "file": str(block.file), "qualname": block.qualname, "method": block.method,
        "args": block.args, "kwargs": block.kwargs, "init_args": block.init_args, "init_kwargs": block.init_kwargs,
    }  # fmt: skip
    head = [str(python), "-X", "utf8", str(HARNESS)]
    return _run(head, request, root, limits, {"PYTHONDONTWRITEBYTECODE": "1"}, stop)


def node_flags(node: str, file: Path) -> list[str]:
    """Node's flags to load ``file``: a TypeScript file needs Node's type stripping, from Node 22.6, and
    behind a flag before 22.18 and 23.6. Raises ``ValueError`` for a ``.tsx`` file, which needs a build,
    and for TypeScript on an older Node."""
    if file.suffix == ".tsx":
        raise ValueError("a .tsx file needs a build to run; run a block in a .ts or .js file")
    if file.suffix not in TS_SUFFIXES:
        return []
    version = node_version(node)
    if version < (22, 6):
        shown = ".".join(map(str, version)) if version else "unknown"
        raise ValueError(f"TypeScript blocks need Node 22.6 or later (this Node is {shown})")
    on = version >= (23, 6) or (22, 18) <= version < (23, 0)
    return [] if on else ["--experimental-strip-types"]


_versions: dict[tuple[str, int], tuple[int, ...]] = {}


def node_version(node: str) -> tuple[int, ...]:
    """The version of this Node as numbers, or ``()`` when it cannot be read. A version read is kept per
    path and file time, so a Node upgraded in place is read again; a failed read is never kept."""
    try:
        key = (node, os.stat(node).st_mtime_ns)
    except OSError:
        return ()
    if key in _versions:
        return _versions[key]
    try:
        got = subprocess.run(
            [node, "-p", "process.versions.node"],
            capture_output=True, text=True, timeout=30, env=safe_env(), check=False,
        )  # fmt: skip
        version = tuple(int(x) for x in got.stdout.strip().split("."))
    except (OSError, subprocess.SubprocessError, ValueError):
        return ()
    _versions[key] = version
    return version


def run_js_block(
    node: str, root: Path, block: PyBlock, limits: Limits, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """As ``run_python_block``, for a JavaScript or TypeScript function or method run by ``node``.
    JavaScript has no keyword arguments, so ``kwargs`` and ``init_kwargs`` must be empty."""
    request = {
        "root": str(root), "file": str(block.file), "qualname": block.qualname, "method": block.method,
        "args": block.args, "init_args": block.init_args,
    }  # fmt: skip
    head = [node, *node_flags(node, block.file), "--no-warnings", str(JS_HARNESS)]
    return _run(head, request, root, limits, {}, stop)


def _run(
    head: list[str],
    request: dict[str, Any],
    root: Path,
    limits: Limits,
    env: dict[str, str],
    stop: Callable[[], bool] | None,
) -> dict[str, Any]:
    folder = Path(tempfile.mkdtemp(prefix="codeithax-block-"))
    try:
        req, answer = folder / "request.json", folder / "result.json"
        req.write_text(json.dumps(request), "utf-8")
        res = run_limited([*head, str(req), str(answer)], root, limits, env=env, stop=stop)
        out: dict[str, Any] = {
            "stdout": _text(res.stdout),
            "stderr": _text(res.stderr),
            "duration_ms": round(res.duration_s * 1000),
            "exit_code": res.returncode,
        }
        if res.killed_for_memory:
            return {"status": "memory", **out}
        if res.timed_out:
            return {"status": "stopped" if stop is not None and stop() else "timeout", **out}
        try:
            got = json.loads(answer.read_text("utf-8"))
        except (OSError, ValueError):
            return {"status": "crashed", **out}
        return {**got, **out}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
