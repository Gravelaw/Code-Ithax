"""Run one block, a single function or method with given inputs, under limits (RUN-01, RUN-03, ADR-57).

Only Python so far: ``codeithax_block.py`` runs in the project's interpreter and writes its answer to a
file in the run's scratch folder. Every run has a time and a memory limit, and the environment is the
filtered one of ``run_limited``; this is not a sandbox, so only trusted workspaces may call it.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.runner.limits import Limits, run_limited

HARNESS = Path(__file__).parent / "py_block" / "codeithax_block.py"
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
    folder = Path(tempfile.mkdtemp(prefix="codeithax-block-"))
    try:
        request, answer = folder / "request.json", folder / "result.json"
        request.write_text(
            json.dumps(
                {
                    "root": str(root),
                    "file": str(block.file),
                    "qualname": block.qualname,
                    "method": block.method,
                    "args": block.args,
                    "kwargs": block.kwargs,
                    "init_args": block.init_args,
                    "init_kwargs": block.init_kwargs,
                }
            ),
            "utf-8",
        )
        cmd = [str(python), "-X", "utf8", str(HARNESS), str(request), str(answer)]
        res = run_limited(cmd, root, limits, env={"PYTHONDONTWRITEBYTECODE": "1"}, stop=stop)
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
