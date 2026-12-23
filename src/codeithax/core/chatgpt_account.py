"""The ChatGPT account Code-Ithax is signed in to (ADR-95): one record in ``~/.codeithax/chatgpt.json``, readable
only by the user, as OpenAI's guide for local apps asks. Its tokens are never logged, shown or served.

``host_id`` names this machine and is kept for good. ``client_id``, ``subject`` and ``email`` name the account and
outlive a sign-out, so signing in again does not register Code-Ithax twice."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.locks import OwnerLock
from codeithax.core.paths import home

PLAN_SCOPE = "chatgpt.tokens.use.direct"  # the user let the app use their plan
TOKENS = ("access_token", "refresh_token", "expires_at", "scopes")
LOCK_S = 60.0


def _file() -> Path:
    return home() / "chatgpt.json"


def load() -> dict[str, Any]:
    """The record, empty when there is none."""
    try:
        data = json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(record: dict[str, Any]) -> None:
    """Replace the record whole; the file is the user's alone from the moment it exists."""
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=1)
    tmp.replace(path)


@contextmanager
def locked() -> Iterator[None]:
    """Hold the record: a refresh token works once, so two processes must not both spend it."""
    lock = OwnerLock(_file().with_suffix(".lock"))
    deadline = time.monotonic() + LOCK_S
    while not lock.acquire():
        if time.monotonic() > deadline:
            raise CodeIthaxError("busy", "another Code-Ithax process is using the ChatGPT sign-in; try again")
        time.sleep(0.05)
    try:
        yield
    finally:
        lock.release()


def host_id() -> str:
    """This machine's opaque ID, made once before the first sign-in."""
    with locked():
        record = load()
        if not isinstance(record.get("host_id"), str):
            record["host_id"] = f"urn:uuid:{uuid.uuid4()}"
            save(record)
        return str(record["host_id"])


def signed_out(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in TOKENS}


def usable(record: dict[str, Any]) -> bool:
    """Whether the user is signed in and let Code-Ithax use their plan."""
    return bool(record.get("refresh_token")) and PLAN_SCOPE in (record.get("scopes") or [])
