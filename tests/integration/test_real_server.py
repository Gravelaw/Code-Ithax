"""The real server (uvicorn over a socket, not the test client) speaks WebSocket (ADR-19)."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from websockets.sync.client import connect

from codeithax.api.app import create_app
from codeithax.services.core import Services

TOKEN = "t" * 40


@pytest.fixture
def server() -> Iterator[int]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    services = Services(workers=1, watch=False)
    config = uvicorn.Config(
        create_app(services, TOKEN, port), host="127.0.0.1", port=port, log_level="warning", ws="websockets-sansio"
    )
    srv = uvicorn.Server(config)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while not srv.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert srv.started
    try:
        yield port
    finally:
        srv.should_exit = True
        t.join(10)
        services.close()


def test_hello_requests_and_events_over_a_real_socket(server: int, tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "a.py").write_text("def f():\n    pass\n")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    wid = httpx.post(f"http://127.0.0.1:{server}/api/v1/ws", json={"root": str(tmp_path / "p")}, headers=auth).json()
    with connect(f"ws://127.0.0.1:{server}/api/v1/events", additional_headers=auth, open_timeout=10) as ws:
        ws.send(json.dumps({"type": "hello"}))
        hello = json.loads(ws.recv(timeout=10))
        assert hello["type"] == "hello" and "capabilities" in hello
        ws.send(json.dumps({"type": "request", "id": 1, "method": "start_index", "params": {"wid": wid["id"]}}))
        messages: list[dict[str, Any]] = []
        while not (
            any(m["type"] == "response" for m in messages) and any(m["type"] == "job.created" for m in messages)
        ):
            messages.append(json.loads(ws.recv(timeout=10)))
    reply = next(m for m in messages if m["type"] == "response")
    assert reply["id"] == 1 and "job_id" in reply["result"]
    # An event goes out as itself: its own type (job.created, index.updated, ...) and a sequence number.
    events = [m for m in messages if m["type"] != "response"]
    assert all(m["type"] != "event" and isinstance(m["seq"], int) and "data" in m for m in events)


def test_a_connection_without_the_token_is_refused(server: int) -> None:
    from websockets.exceptions import ConnectionClosed, InvalidStatus

    url = f"ws://127.0.0.1:{server}/api/v1/events"
    with pytest.raises((ConnectionClosed, InvalidStatus)), connect(url, open_timeout=10) as ws:
        ws.send(json.dumps({"type": "hello"}))
        ws.recv(timeout=10)
