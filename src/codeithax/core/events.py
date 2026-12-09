"""In-process event bus with sequence numbers (ADR-19).

Every event gets a per-server ``seq``. Subscribers that reconnect pass ``since`` and get
what they missed from a ring buffer, or a ``resync`` event when the gap is too old.
"""

from __future__ import annotations

import asyncio
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    type: str  # e.g. "job.progress", "index.updated"
    workspace: str | None
    data: dict[str, Any] = field(default_factory=dict)
    at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "type": self.type,
            "workspace": self.workspace,
            "data": self.data,
            "at": self.at,
        }


class EventBus:
    def __init__(self, buffer: int = 2000) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._buf: deque[Event] = deque(maxlen=buffer)
        self._subs: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[Event]]] = []

    @property
    def seq(self) -> int:
        return self._seq

    def publish(self, type_: str, workspace: str | None = None, **data: Any) -> Event:
        """Thread-safe: jobs publish from worker threads."""
        with self._lock:
            self._seq += 1
            ev = Event(self._seq, type_, workspace, data, datetime.now(UTC).isoformat(timespec="milliseconds"))
            self._buf.append(ev)
            subs = list(self._subs)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ev)
            except RuntimeError:
                pass  # loop closed; the subscriber is going away
        return ev

    def since(self, seq: int) -> list[Event] | None:
        """Events after ``seq``, or None when the buffer no longer reaches back that far."""
        with self._lock:
            if seq >= self._seq:
                return []
            if not self._buf or self._buf[0].seq > seq + 1:
                return None
            return [e for e in self._buf if e.seq > seq]

    def subscribe(self) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=10_000)
        with self._lock:
            self._subs.append((asyncio.get_running_loop(), q))
        return q

    def unsubscribe(self, q: asyncio.Queue[Event]) -> None:
        with self._lock:
            self._subs = [(lp, s) for lp, s in self._subs if s is not q]
