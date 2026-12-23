"""Run one function or method with given inputs, under limits, and keep named cases (RUN-01 to RUN-03)."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.mcp.lean import unpack
from codeithax.services.core import Services
from codeithax.services.workspaces import trust_command
from conftest import make_venv

CART = """import asyncio
import functools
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

    @property
    def size(self):
        return 3

    @property
    def boom(self):
        raise KeyError("no boom")

    class Line:
        def size(self):
            return {"n": 1}

    @functools.cached_property
    def cached(self):
        return 4

    @(
        staticmethod
    )
    def odd():
        return 5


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


def lingering():
    import threading

    threading.Thread(target=time.sleep, args=(30,)).start()
    return 1


def leaky():
    print("key sk-abcdefghijklmnopqrstuvwx")
    raise ValueError("token ghp_abcdefghijklmnopqrstuvwxyz0123")


def pair(**kw):
    return (1, 2)


def keyed():
    return {1: "a"}


def mark():
    open("ran", "w").close()


def crlf():
    sys.stdout.buffer.write(b"one\\r\\n")  # these bytes on every platform, as Windows prints a line
    sys.stdout.buffer.flush()


class Mute(Exception):
    def __str__(self):
        raise RuntimeError("no text")


def mute():
    raise Mute()


def secret():
    return {"key": "sk-abcdefghijklmnopqrstuvwx"}


def password():
    print({"password": "hunter2xyz"})
    return {"password": "hunter2xyz", "api_key": "abcdef123456"}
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
    (root / "scripts").mkdir()
    (root / "scripts" / "json.py").write_text("def dumps(x):\n    return 'mine'\n")
    make_venv(root)
    return root


def _open(services: Services, project: Path) -> str:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _run(services: Services, wid: str, name: str, **kw: Any) -> dict[str, Any]:
    path = {"f": "src/shop/bad.py", "dumps": "scripts/json.py"}.get(name, "src/shop/cart.py")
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
    assert e.value.extra["command"] == trust_command(services.workspaces.get(wid).root)
    assert e.value.extra["command"] in e.value.detail  # the way to trust it, where it is refused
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
    with pytest.raises(CodeIthaxError, match="function or method can run as a block"):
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
    # #216 review: an exception whose __str__ fails is still a raised error, traced
    mute = _run(services, wid, "mute")
    assert mute["status"] == "raised" and mute["error"]["message"] == "<str failed: RuntimeError>"
    assert mute["error"]["type"].endswith("Mute") and mute["error"].get("error_id")
    # #216 review: scripts/json.py is named json, which Python has loaded already: never the standard one
    shadowed = _run(services, wid, "dumps", inputs={"args": [1]})
    assert shadowed["status"] == "raised" and shadowed["error"]["phase"] == "import"
    assert "already loaded" in shadowed["error"]["message"]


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
    with pytest.raises(CodeIthaxError, match="function or method can run as a block"):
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
        takes = c.get(f"/api/v1/ws/{wid}/blocks/params", params={"id": sid})  # reads only: no trust needed
        assert takes.status_code == 200 and takes.json()["init"] == []
        assert [(p["name"], p["kind"], p["required"]) for p in takes.json()["params"]] == [
            ("prices", "positional", True),
            ("tax", "positional", False),
        ]
        (project / "src/shop/cart.py").write_bytes((cart := (project / "src/shop/cart.py").read_bytes()) + b"\ndef (")
        assert c.get(f"/api/v1/ws/{wid}/blocks/params", params={"id": sid}).json() == {"params": None, "init": []}
        (project / "src/shop/cart.py").write_bytes(cart)
        r = c.get(f"/api/v1/ws/{wid}/blocks/params", params={"id": "py:src/shop/cart.py:<module>"})
        assert r.status_code == 400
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
        # #217 review: the export route, without a body, with write and a run, and over an existing file
        case = c.post(
            f"/api/v1/ws/{wid}/blocks/cases", json={"symbol_id": sid, "name": "two", "inputs": {"args": [[2]]}}
        )
        cid = case.json()["id"]
        job = c.post(f"/api/v1/ws/{wid}/blocks/run", json={"symbol_id": sid, "case_id": cid}).json()["job_id"]
        services.jobs.wait(job, timeout=60)
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases/{cid}/export")
        assert r.status_code == 200 and r.json()["written"] is False and "    total([2])\n" in r.json()["text"]
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases/{cid}/export", json={"job_id": job, "write": True})
        assert r.json()["written"] and (project / r.json()["path"]).read_text() == r.json()["text"]
        assert "    assert total([2]) == 3.0\n" in r.json()["text"]
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases/{cid}/export", json={"job_id": job, "write": True})
        assert r.status_code == 409 and r.json()["code"] == "conflict"
        assert c.post(f"/api/v1/ws/{wid}/blocks/cases/nope/export").status_code == 404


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


def test_a_case_turns_into_a_pytest_file(project: Path, services: Services) -> None:
    set_trusted(project, True)
    wid = _open(services, project)
    (project / "pytest.ini").write_text("[pytest]\npythonpath = src\n")
    total = services.add_block_case(
        wid, "py:src/shop/cart.py:total", "Two items!", {"args": [[1, 3]], "kwargs": {"tax": 0.5}}
    )
    job = services.start_block_run(wid, total["symbol_id"], case_id=total["id"])["job_id"]
    services.jobs.wait(job, timeout=60)
    out = services.export_block_case(wid, total["id"], job, write=True)
    assert out["path"] == "tests/test_cart_total_two_items.py" and out["written"]
    assert "from shop.cart import total\n" in out["text"]
    assert "    assert total([1, 3], tax=0.5) == 8.0\n" in out["text"]
    with pytest.raises(CodeIthaxError) as e:
        services.export_block_case(wid, total["id"], job, write=True)
    assert e.value.code == "conflict"

    greet = services.add_block_case(
        wid, "py:src/shop/cart.py:Cart.greet", "hi", {"args": ["hi"], "init_kwargs": {"owner": "ann"}}
    )
    assert "    Cart(owner='ann').greet('hi')\n" in services.export_block_case(wid, greet["id"])["text"]
    later = services.add_block_case(wid, "py:src/shop/cart.py:Cart.later", "x", {"init_args": ["x"]})
    assert "asyncio.run(Cart('x').later())" in services.export_block_case(wid, later["id"])["text"]
    size = services.add_block_case(wid, "py:src/shop/cart.py:Cart.size", "s", {"init_args": ["x"]})
    run_size = services.start_block_run(wid, size["symbol_id"], case_id=size["id"])["job_id"]
    services.jobs.wait(run_size, timeout=60)
    sized = services.export_block_case(wid, size["id"], run_size, path="tests/test_size.py", write=True)
    assert "    assert Cart('x').size == 3\n" in sized["text"]  # #217 review: a property is read, not called
    bad = services.add_block_case(wid, "py:src/shop/cart.py:Cart.size", "args", {"args": [1]})
    with pytest.raises(CodeIthaxError, match="property takes no"):
        services.export_block_case(wid, bad["id"])
    zero = services.add_block_case(wid, "py:src/shop/cart.py:Cart.zero", "z", {})
    assert "    Cart.zero()\n" in services.export_block_case(wid, zero["id"])["text"]
    broken = services.add_block_case(wid, "py:src/shop/cart.py:broken", "three", {"args": [3]})
    run = services.start_block_run(wid, broken["symbol_id"], case_id=broken["id"])["job_id"]
    services.jobs.wait(run, timeout=60)
    services.export_block_case(wid, broken["id"], run, path="tests/test_raises.py", write=True)
    with pytest.raises(CodeIthaxError, match="not of this case"):
        services.export_block_case(wid, broken["id"], job)
    for bad in ("../test_x.py", "/tmp/test_x.py", "tests/x.py"):
        with pytest.raises(CodeIthaxError, match="inside the workspace"):
            services.export_block_case(wid, zero["id"], path=bad, write=True)

    # the written files are real tests: the project's own pytest runs and passes them
    discover = services.start_test_discovery(wid)["job_id"]
    services.jobs.wait(discover, timeout=60)
    ran = services.start_test_run(
        wid,
        [
            "pytest:tests/test_cart_total_two_items.py::test_total_two_items",
            "pytest:tests/test_raises.py::test_broken_three",
            "pytest:tests/test_size.py::test_size_s",
        ],
    )["job_id"]
    services.jobs.wait(ran, timeout=120)
    assert services.job_status(wid, ran)["result"]["counts"]["passed"] == 3


def test_runs_end_when_answered_and_keep_no_secrets(project: Path, services: Services) -> None:
    """#216 review: a call that returned is not held open by a thread it left; a property's error is a
    call error; the job's result is redacted as the stored error is."""
    set_trusted(project, True)
    wid = _open(services, project)
    lingering = _run(services, wid, "lingering", timeout_s=20)
    assert lingering["status"] == "returned" and lingering["value"]["json"] == 1 and lingering["duration_ms"] < 15_000
    boom = _run(services, wid, "Cart.boom", inputs={"init_args": ["x"]})
    assert boom["error"]["phase"] == "call" and boom["error"]["type"] == "builtins.KeyError"
    leaky = _run(services, wid, "leaky")
    text = json.dumps(leaky)
    assert "sk-abcdefghijklmnop" not in text and "ghp_abcdefghijklmnop" not in text
    assert "[redacted]" in leaky["stdout"] and "[redacted]" in leaky["error"]["message"]


def test_exports_only_check_values_json_keeps_and_always_compile(project: Path, services: Services) -> None:
    """#217 review: a tuple or an int-keyed dict has no json (it would read back as something else), so
    no export checks it; keyword names and odd case names still give a file that compiles; NaN inputs
    are refused."""
    set_trusted(project, True)
    wid = _open(services, project)
    for name in ("pair", "keyed"):
        value = _run(services, wid, name)["value"]
        assert "json" not in value and value["repr"] in ("(1, 2)", "{1: 'a'}")
    case = services.add_block_case(wid, "py:src/shop/cart.py:pair", 'odd """ \\N name', {"kwargs": {"class": 1}})
    job = services.start_block_run(wid, case["symbol_id"], case_id=case["id"])["job_id"]
    services.jobs.wait(job, timeout=60)
    with pytest.raises(CodeIthaxError, match="returned JSON"):
        services.export_block_case(wid, case["id"], job)
    text = services.export_block_case(wid, case["id"])["text"]
    compile(text, "test_x.py", "exec")
    assert "pair(**{'class': 1})" in text
    with pytest.raises(CodeIthaxError, match="no NaN"):
        services.start_block_run(wid, "py:src/shop/cart.py:total", inputs={"args": [float("nan")]})


def test_review_minors_of_217(project: Path, services: Services) -> None:
    """#217 review: a returned secret is redacted and never exported; decorators are read from the parsed
    file (a parenthesized or dotted one too); a module with a standard library name, a case stored with
    NaN, a run that is no block run and a path through a link out of the workspace are refused; a case
    name of any letters gives an ASCII test name."""
    set_trusted(project, True)
    wid = _open(services, project)
    secret = _run(services, wid, "secret")
    assert "sk-abcdefghijklmnop" not in json.dumps(secret)
    assert "json" not in secret["value"] and secret["value"]["redacted"] is True
    assert "[redacted]" in secret["value"]["repr"]
    pw = _run(services, wid, "password")  # #220 review: Python's repr form of a secret is redacted too
    assert "hunter2xyz" not in json.dumps(pw) and "abcdef123456" not in json.dumps(pw)
    assert "json" not in pw["value"] and "[redacted]" in pw["value"]["repr"] and "[redacted]" in pw["stdout"]
    case = services.add_block_case(wid, "py:src/shop/cart.py:secret", "s", {})
    job = services.start_block_run(wid, case["symbol_id"], case_id=case["id"])["job_id"]
    services.jobs.wait(job, timeout=60)
    with pytest.raises(CodeIthaxError, match="returned JSON"):
        services.export_block_case(wid, case["id"], job)

    odd = services.add_block_case(wid, "py:src/shop/cart.py:Cart.odd", "x²", {})
    out = services.export_block_case(wid, odd["id"])
    assert "    Cart.odd()\n" in out["text"] and out["path"] == "tests/test_cart_odd_x.py"
    compile(out["text"], "test_x.py", "exec")
    cached = services.add_block_case(wid, "py:src/shop/cart.py:Cart.cached", "c", {"init_args": [1]})
    assert "    Cart(1).cached\n" in services.export_block_case(wid, cached["id"])["text"]

    dumps = services.add_block_case(wid, "py:scripts/json.py:dumps", "d", {"args": [1]})
    with pytest.raises(CodeIthaxError, match="standard library name"):
        services.export_block_case(wid, dumps["id"])
    ws = services.workspaces.get(wid)
    ws.store.add_block_case("nan", "py:src/shop/cart.py:total", "nan", {"args": [float("nan")]}, "2026-12-12")
    with pytest.raises(CodeIthaxError, match="no NaN"):
        services.export_block_case(wid, "nan")
    index_job = services.start_index(wid)["job_id"]
    services.jobs.wait(index_job, timeout=60)
    with pytest.raises(CodeIthaxError, match="no finished block run"):
        services.export_block_case(wid, odd["id"], index_job)
    outside = project.parent / "outside"
    outside.mkdir()
    try:
        (project / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here")
    with pytest.raises(CodeIthaxError, match="leaves the workspace"):
        services.export_block_case(wid, odd["id"], path="linked/test_x.py", write=True)
    assert not list(outside.iterdir())


async def test_agent_block_runs_are_off_until_the_folder_allows_them(project: Path, services: Services) -> None:
    """MCP run_block (ADR-58): refused by default; under ask the user allows the exact call (a case's
    inputs filled in, the limits) and it runs once, as the agent's; under allow it runs at once; trust
    still holds; a start that fails for a reason a retry can fix gives the approval back."""
    import httpx

    from codeithax.api.app import create_app
    from codeithax.core.policy import set_policy
    from codeithax.mcp.server import LocalBackend, RemoteBackend, build_mcp

    wid = _open(services, project)
    mcp = build_mcp(LocalBackend(services))
    total = "py:src/shop/cart.py:total"

    async def run(**args: object) -> dict[str, Any]:
        res = await mcp.call_tool("run_block", {"workspace": wid, **args})
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))
        assert isinstance(out, dict), res
        return out

    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_block(wid, total, {"args": [[1]]})
    assert e.value.code == "policy_denied"  # off by default, before trust or arguments are looked at
    set_policy(project, "run_block", "ask")
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_block(wid, total, {"args": [[1]]})
    assert e.value.code == "untrusted_workspace"
    set_trusted(project, True)

    case = services.add_block_case(wid, total, "two", {"args": [[1, 3]]})
    seq = services.bus.seq
    asked = await run(symbol_id=total, case_id=case["id"])
    assert asked["state"] == "pending"
    aid = str(asked["approval_id"])
    events = [e for e in services.bus.since(seq) or [] if e.type == "approval.requested"]
    assert [e.data["arguments"] for e in events] == [
        {"symbol_id": total, "inputs": {"args": [[1, 3]]}, "timeout_s": 10.0, "max_rss_mb": 512}
    ]
    assert (await run(symbol_id=total, inputs={"args": [[1, 3]]}))["approval_id"] == aid  # the same call
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_block(wid, total, {"args": [[9]]}, approval_id=aid)
    assert e.value.code == "bad_request"  # an approval is for the call the user saw
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_block(wid, total, {"args": [[1, 3]]}, timeout_s=600, approval_id=aid)
    assert e.value.code == "bad_request"  # limits included
    services.decide_approval(wid, aid, "allow")

    real = services.start_block_run

    def busy(*a: Any, **k: Any) -> dict[str, Any]:
        raise CodeIthaxError("busy", "try later")

    services.start_block_run = busy  # type: ignore[method-assign]
    try:
        with pytest.raises(CodeIthaxError, match="try later"):
            services.agent_run_block(wid, total, case_id=case["id"], approval_id=aid)
    finally:
        services.start_block_run = real  # type: ignore[method-assign]
    started = await run(symbol_id=total, case_id=case["id"], approval_id=aid)  # the yes was given back
    assert started["state"] == "started"
    job = str(started["job_id"])
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["started_by"] == "agent" and got["result"]["value"]["json"] == 6.0
    with pytest.raises(CodeIthaxError) as e:
        services.agent_run_block(wid, total, case_id=case["id"], approval_id=aid)
    assert e.value.code == "not_approved"  # used once
    store = services.workspaces.get(wid).store
    outcomes = [r[0] for r in store._read("SELECT outcome FROM agent_activity WHERE tool = 'run_block'")]
    assert "denied by policy" in outcomes and f"job {job} with approval {aid}" in outcomes
    assert "not started: busy" in outcomes

    gone = str(services.agent_run_block(wid, "py:src/shop/cart.py:big", {"args": [2]})["approval_id"])
    services.decide_approval(wid, gone, "allow")
    (project / "src" / "shop" / "cart.py").write_text("def other():\n    return 1\n")
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    with pytest.raises(CodeIthaxError) as e:  # the allowed block is gone: no retry can start it
        services.agent_run_block(wid, "py:src/shop/cart.py:big", {"args": [2]}, approval_id=gone)
    assert e.value.code == "not_found"

    set_policy(project.parent, "run_block", "allow")
    set_policy(project, "run_block", None)  # the nearest folder that sets one wins: the parent's allow
    port, token = 47132, "t" * 40
    remote = RemoteBackend(f"http://127.0.0.1:{port}", token)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        got = await remote.call("agent_run_block", workspace=wid, symbol_id="py:src/shop/cart.py:other")
        assert got["state"] == "started" and set(got) == {"state", "job_id"}
        services.jobs.wait(str(got["job_id"]), timeout=60)
        assert services.job_status(wid, str(got["job_id"]))["result"]["value"]["json"] == 1
        set_policy(project, "run_block", "deny")
        with pytest.raises(ToolError, match="policy_denied"):
            await remote.call("agent_run_block", workspace=wid, symbol_id="py:src/shop/cart.py:other")
    finally:
        await remote.client.aclose()
        set_policy(project.parent, "run_block", None)
