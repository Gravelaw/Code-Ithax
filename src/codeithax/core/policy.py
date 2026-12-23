"""Agent policy per workspace folder (ADR-37).

What an agent over MCP may do in a folder: ``allow`` (run at once), ``ask`` (the user approves each call
in the UI) or ``deny``. The default is ``ask``, except for ``run_block``, which is off (``deny``) until the
user turns it on for a folder (ADR-58). Only the command line sets it, in the user's own
``~/.codeithax/policy.json``, so no REST or MCP caller can change it. A setting on a folder covers the
folders inside it; the nearest one wins.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import home

#: Tools that run code or write data, and so follow the policy.
GATED_TOOLS = ("run_tests", "add_note", "run_block", "save_summary", "save_explanation")
CHOICES = ("allow", "ask", "deny")
DEFAULT = "ask"
#: Tools with another default: calling any function with any arguments is off until the user turns it on.
DEFAULTS = {"run_block": "deny"}

_lock = threading.Lock()


def _file() -> Path:
    return home() / "policy.json"


def _load() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(folder): {str(t): str(c) for t, c in tools.items() if c in CHOICES}
        for folder, tools in data.items()
        if isinstance(tools, dict)
    }


def _key(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def policy_for(root: Path, tool: str) -> str:
    """The choice for ``tool`` in ``root``: from the nearest folder that sets one, else the tool's default."""
    data = _load()
    resolved = root.resolve()
    for folder in [resolved, *resolved.parents]:
        choice = data.get(_key(folder), {}).get(tool)
        if choice:
            return choice
    return DEFAULTS.get(tool, DEFAULT)


def set_policy(root: Path, tool: str, choice: str | None) -> None:
    """Set ``tool`` to ``choice`` for ``root``; None removes the folder's own setting."""
    if tool not in GATED_TOOLS:
        raise CodeIthaxError("bad_request", f"unknown tool {tool!r}; one of {', '.join(GATED_TOOLS)}")
    if choice is not None and choice not in CHOICES:
        raise CodeIthaxError("bad_request", f"policy must be one of {', '.join(CHOICES)}")
    with _lock:
        data = _load()
        tools = data.setdefault(_key(root), {})
        if choice is None:
            tools.pop(tool, None)
        else:
            tools[tool] = choice
        if not tools:
            data.pop(_key(root))
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), "utf-8")
        tmp.replace(f)
