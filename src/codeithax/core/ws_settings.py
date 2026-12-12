"""Per-user workspace settings kept in the workspace's data folder, never in the repository (WS-02,
ADR-71): folders and files to leave out of the index (``skip.json``, read by `IgnoreRules` next to
the root `.codeithaxignore`) and the time limit of one test run (``tests.json``).

These hold no command: a program the server runs is chosen only from the CLI (ADR-30, ADR-36), so the
settings endpoint can write this file and nothing that runs.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import workspace_data_dir

MAX_SKIP, MAX_PATTERN = 200, 400
TEST_RUN_TIMEOUT_S = 3600  # the default limit of one test or coverage run
MIN_TIMEOUT_S, MAX_TIMEOUT_S = 30, 86_400
_lock = threading.Lock()


def _read(root: Path, name: str) -> Any:
    try:
        return json.loads((workspace_data_dir(root) / name).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _write(root: Path, name: str, value: Any) -> None:
    data = workspace_data_dir(root)
    data.mkdir(parents=True, exist_ok=True)
    tmp = data / f"{name}.tmp"
    tmp.write_text(json.dumps(value), "utf-8")
    tmp.replace(data / name)


def check_skip(globs: Any) -> list[str]:
    """Gitignore-style lines, relative to the workspace root."""
    if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
        raise CodeIthaxError("bad_request", "skip must be a list of strings")
    out = [g.strip() for g in globs if g.strip()]
    if len(out) > MAX_SKIP or any(len(g) > MAX_PATTERN for g in out):
        raise CodeIthaxError("bad_request", f"skip takes at most {MAX_SKIP} patterns of {MAX_PATTERN} characters")
    if any(c in g for g in out for c in "\0\r\n"):
        raise CodeIthaxError("bad_request", "a skip pattern holds a line break or NUL character")
    return out


def load_skip(root: Path) -> list[str]:
    """The user's skip patterns; [] when none are set or the file is unreadable."""
    raw = _read(root, "skip.json")
    try:
        return check_skip(raw.get("skip") if isinstance(raw, dict) else None)
    except CodeIthaxError:
        return []


def save_skip(root: Path, globs: Any) -> list[str]:
    checked = check_skip(globs)
    with _lock:
        _write(root, "skip.json", {"skip": checked})
    return checked


def check_timeout(seconds: Any) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not MIN_TIMEOUT_S <= seconds <= MAX_TIMEOUT_S:
        raise CodeIthaxError(
            "bad_request", f"test_run_timeout_s must be a whole number from {MIN_TIMEOUT_S} to {MAX_TIMEOUT_S}"
        )
    return seconds


def load_test_timeout(root: Path) -> int:
    raw = _read(root, "tests.json")
    try:
        return check_timeout(raw.get("run_timeout_s") if isinstance(raw, dict) else None)
    except CodeIthaxError:
        return TEST_RUN_TIMEOUT_S


def save_test_timeout(root: Path, seconds: Any) -> int:
    checked = check_timeout(seconds)
    with _lock:
        _write(root, "tests.json", {"run_timeout_s": checked})
    return checked
