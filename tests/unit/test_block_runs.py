"""Run one function or method with given inputs, under limits, and keep named cases (RUN-01 to RUN-03)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.services.core import Services
from conftest import make_venv

CART = """import asyncio
import os
import sys
import time

from shop.money import rate


def total(prices, tax=0.0):
    print("adding", len(prices))
    return round(sum(prices) * (1 + tax + rate()), 2)


class Cart:
    def __init__(self, owner):
        self.owner = owner

    def greet(self, word):
        return f"{word}, {self.owner}"

    @staticmethod
    def zero():
        return 0

    @classmethod
    def label(cls):
        return cls.__name__

    async def later(self):
        await asyncio.sleep(0)
        return [1, 2]

    class Line:
        def size(self):
            return {"n": 1}


def broken(x):
    return helper(x)


def helper(x):
    raise ValueError(f"bad {x}")


def opaque():
    return object()


def outer():
    def inner():
        return 1

    return inner


def slow():
    time.sleep(60)


def hungry():
    keep = b"x" * (300 * 1024 * 1024)
    time.sleep(10)
    return len(keep)


def gone():
    os._exit(3)


def big(n):
    return list(range(n))


def loud():
    print("x" * 100_000)


def mark():
    open("ran", "w").close()


def crlf():
    sys.stdout.buffer.write(b"one\\r\\n")  # these bytes on every platform, as Windows prints a line
    sys.stdout.buffer.flush()
"""


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    pkg = root / "src" / "shop"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "money.py").write_text("def rate():\n    return 0.5\n")
    (pkg / "cart.py").write_text(CART)
    (pkg / "bad.py").write_text("raise RuntimeError('no import')\n\n\ndef f():\n    return 1\n")
    make_venv(root)
    return root


def _open(services: Services, project: Path) -> str:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _run(services: Services, wid: str, name: str, **kw: Any) -> dict[str, Any]:
    path = "src/shop/bad.py" if name == "f" else "src/shop/cart.py"
    job = services.start_block_run(wid, f"py:{path}:{name}", **kw)["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "done", got
    return dict(got["result"])


def test_blocks_run_functions_and_methods_with_json_inputs(project: Path, services: Services) -> None:
    wid = _open(services, project)
    with pytest.raises(CodeIthaxError) as e:
        services.start_block_run(wid, "py:src/shop/cart.py:total")
    assert e.value.code == "untrusted_workspace"
    set_trusted(project, True)

    out = _run(services, wid, "total", inputs={"args": [[1, 2]], "kwargs": {"tax": 0.5}})
    assert out["status"] == "returned" and out["value"]["json"] == 6.0 and out["value"]["type"] == "builtins.float"
    assert out["stdout"] == "adding 2\n" and out["symbol_id"] == "py:src/shop/cart.py:total"
    assert _run(services, wid, "crlf")["stdout"] == "one\n"  # Windows line ends read as \\n
    greet = _run(services, wid, "Cart.greet", inputs={"args": ["hi"], "init_kwargs": {"owner": "ann"}})
    assert greet["value"]["json"] == "hi, ann"
    assert _run(services, wid, "Cart.zero")["value"]["json"] == 0  # static: no instance, so no owner needed
    assert _run(services, wid, "Cart.label")["value"]["json"] == "Cart"
    assert _run(services, wid, "Cart.later", inputs={"init_args": ["x"]})["value"]["json"] == [1, 2]
    assert _run(services, wid, "Cart.Line.size")["value"]["json"] == {"n": 1}
    opaque = _run(services, wid, "opaque")["value"]
    assert "json" not in opaque and opaque["type"] == "builtins.object" and opaque["repr"].startswith("<object")

    with pytest.raises(CodeIthaxError, match="inside another function"):
        services.start_block_run(wid, "py:src/shop/cart.py:outer.inner")
    with pytest.raises(CodeIthaxError, match="only a Python function"):
        services.start_block_run(wid, "py:src/shop/cart.py:Cart")
    with pytest.raises(CodeIthaxError) as e:
        services.start_block_run(wid, "py:src/shop/cart.py:nope")
    assert e.value.code == "not_found"
    with pytest.raises(CodeIthaxError, match="must be a JSON array"):
        services.start_block_run(wid, "py:src/shop/cart.py:total", inputs={"args": {"a": 1}})
    with pytest.raises(CodeIthaxError, match="unknown inputs"):
        services.start_block_run(wid, "py:src/shop/cart.py:total", inputs={"argz": []})
    with pytest.raises(CodeIthaxError, match="timeout_s"):
        services.start_block_run(wid, "py:src/shop/cart.py:total", timeout_s=0)
    with pytest.raises(CodeIthaxError, match="timeout_s"):
        services.start_block_run(wid, "py:src/shop/cart.py:total", max_rss_mb=10**6)


def test_a_raised_error_is_traced_with_its_phase(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = _open(services, project)
    mark = services.bus.seq
    out = _run(services, wid, "broken", inputs={"args": [3]})
    err = out["error"]
    assert out["status"] == "raised" and err["phase"] == "call" and err["type"] == "builtins.ValueError"
    assert err["message"] == "bad 3" and "codeithax_block" not in err["traceback"]
    traced = services.get_error(wid, err["error_id"])
    assert traced["source"] == "block"
    assert [f["symbol_id"] for f in traced["frames"]] == ["py:src/shop/cart.py:broken", "py:src/shop/cart.py:helper"]
    events = [e for e in services.bus.since(mark) or [] if e.type == "error.traced"]
    assert [e.data["error"] for e in events] == [err["error_id"]]

    init = _run(services, wid, "Cart.greet", inputs={"args": ["hi"]})  # no owner for __init__
    assert init["error"]["phase"] == "init" and init["error"]["type"] == "builtins.TypeError"
    imported = _run(services, wid, "f")
    assert imported["error"]["phase"] == "import" and imported["error"]["message"] == "no import"


def test_every_run_has_a_time_and_memory_limit(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = _open(services, project)
    slow = _run(services, wid, "slow", timeout_s=1)
    assert slow["status"] == "timeout" and slow["duration_ms"] < 10_000
    assert _run(services, wid, "hungry", max_rss_mb=128)["status"] == "memory"
    gone = _run(services, wid, "gone")
    assert gone["status"] == "crashed" and gone["exit_code"] == 3

    job = services.start_block_run(wid, "py:src/shop/cart.py:slow")["job_id"]
    time.sleep(1)
    services.jobs.cancel(job)
    services.jobs.wait(job, timeout=30)
    assert services.job_status(wid, job)["result"]["status"] == "stopped"


def test_named_cases_are_saved_and_run(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = _open(services, project)
    sid = "py:src/shop/cart.py:total"
    case = services.add_block_case(wid, sid, " two items ", {"args": [[1, 3]]})
    assert case["name"] == "two items" and case["inputs"] == {"args": [[1, 3]]}
    services.add_block_case(wid, "py:src/shop/cart.py:Cart.zero", "none", {})
    assert [c["id"] for c in services.list_block_cases(wid, sid)["items"]] == [case["id"]]
    assert _run(services, wid, "total", case_id=case["id"])["value"]["json"] == 6.0
    with pytest.raises(CodeIthaxError, match="not both"):
        services.start_block_run(wid, sid, inputs={"args": []}, case_id=case["id"])
    with pytest.raises(CodeIthaxError, match="not both"):
        services.start_block_run(wid, "py:src/shop/cart.py:opaque", case_id=case["id"])
    with pytest.raises(CodeIthaxError, match="needs a name"):
        services.add_block_case(wid, sid, "  ", {})
    with pytest.raises(CodeIthaxError, match="only a Python function"):
        services.add_block_case(wid, "py:src/shop/cart.py:Cart", "x", {})
    services.delete_block_case(wid, case["id"])
    assert services.list_block_cases(wid, sid)["items"] == []
    with pytest.raises(CodeIthaxError) as e:
        services.delete_block_case(wid, case["id"])
    assert e.value.code == "not_found"


def test_rest_routes_for_blocks(project: Path, services: Services) -> None:
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    port, token = 47125, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        wid = c.post("/api/v1/ws", json={"root": str(project)}).json()["id"]
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
        sid = "py:src/shop/cart.py:total"
        r = c.post(f"/api/v1/ws/{wid}/blocks/run", json={"symbol_id": sid})
        assert r.status_code >= 400 and r.json()["code"] == "untrusted_workspace"
        set_trusted(project, True)
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases", json={"symbol_id": sid, "name": "one", "inputs": {"args": [[2]]}})
        assert r.status_code == 201
        case = r.json()
        assert c.get(f"/api/v1/ws/{wid}/blocks/cases", params={"id": sid}).json() == {"items": [case]}
        job = c.post(f"/api/v1/ws/{wid}/blocks/run", json={"symbol_id": sid, "case_id": case["id"]}).json()["job_id"]
        services.jobs.wait(job, timeout=60)
        assert c.get(f"/api/v1/ws/{wid}/jobs/{job}").json()["result"]["value"]["json"] == 3.0
        assert c.delete(f"/api/v1/ws/{wid}/blocks/cases/{case['id']}").status_code == 204
        assert "blocks.run" in c.get("/api/v1/hello").json()["capabilities"]


def test_size_caps_hold(project: Path, services: Services) -> None:
    """#216 review: inputs and names are refused past their caps; a large value keeps its type and a cut
    repr but no JSON; output is cut."""
    set_trusted(project, True)
    wid = _open(services, project)
    sid = "py:src/shop/cart.py:big"
    with pytest.raises(CodeIthaxError, match="at most 64000 characters"):
        services.start_block_run(wid, sid, inputs={"args": ["x" * 64_000]})
    with pytest.raises(CodeIthaxError, match="needs a name"):
        services.add_block_case(wid, sid, "n" * 201, {})
    assert services.add_block_case(wid, sid, "n" * 200, {})["name"] == "n" * 200
    small = _run(services, wid, "big", inputs={"args": [10]})["value"]
    assert small["json"] == list(range(10))
    large = _run(services, wid, "big", inputs={"args": [30_000]})["value"]  # JSON well over 100,000 characters
    assert "json" not in large and large["type"] == "builtins.list" and len(large["repr"]) == 10_000
    loud = _run(services, wid, "loud")
    assert len(loud["stdout"]) == 64_000 and set(loud["stdout"]) == {"x"}


def test_a_queued_run_checks_trust_again_when_it_starts(project: Path, services: Services) -> None:
    """#216 review: trust withdrawn between the request and the start fails the job, and nothing runs."""
    from types import SimpleNamespace

    from codeithax.runner.jobs import JobFailed
    from codeithax.services import blocks

    set_trusted(project, True)
    wid = _open(services, project)
    ws = services.workspaces.get(wid)
    ctx = SimpleNamespace(job_id="j", cancelled=lambda: False, progress=lambda *a, **k: None)
    lim = blocks.limits(None, None)
    set_trusted(project, False)  # withdrawn after the run was asked for
    with pytest.raises(JobFailed) as e:
        blocks.run(ws, ctx, "py:src/shop/cart.py:mark", {}, lim)  # type: ignore[arg-type]
    assert e.value.cause == "untrusted" and not (project / "ran").exists()
    set_trusted(project, True)
    assert blocks.run(ws, ctx, "py:src/shop/cart.py:mark", {}, lim)["status"] == "returned"  # type: ignore[arg-type]
    assert (project / "ran").exists()  # the same call runs once trusted: the check is what stopped it
