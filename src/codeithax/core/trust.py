"""Workspace trust (ADR-18; principal-engineer review, gap 2).

An untrusted workspace gets structural indexing only: tree-sitter reads files, nothing runs.
Test discovery, test runs, precise indexers that probe environments or run builds, and
block runs all need trust. Mirrors VS Code Workspace Trust; a host may pass its own answer.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from codeithax.core.paths import home

_lock = threading.Lock()


def _file() -> Path:
    return home() / "trust.json"


def _load() -> dict[str, bool]:
    try:
        data = json.loads(_file().read_text("utf-8"))
        return {str(k): bool(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _key(root: Path) -> str:
    return os.path.normcase(str(root.resolve()))


def is_trusted(root: Path) -> bool:
    data = _load()
    key = _key(root)
    # Trusting a folder trusts everything inside it.
    return any(data.get(p, False) for p in [key, *[_key(x) for x in root.resolve().parents]])


def set_trusted(root: Path, trusted: bool) -> None:
    with _lock:
        data = _load()
        data[_key(root)] = trusted
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), "utf-8")
        tmp.replace(f)
