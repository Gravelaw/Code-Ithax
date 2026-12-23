"""Suggested targets of low-confidence calls from the user's LLM (TRACE-09, ADR-78)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core import llm_config
from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.llm import client as llm_client
from codeithax.services import call_suggest
from codeithax.services.core import Services

LOCAL = {"route": "local", "model": "qwen", "base_url": "http://127.0.0.1:11434/v1"}
TOKEN, PORT = "t" * 32, 8765
BASE = f"http://127.0.0.1:{PORT}"
RUN = "py:c/main.py:run"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


def _project(root: Path) -> None:
    files = {
        "a/one.py": "def helper(x):\n    return x\n",
        "c/helper.py": "def helper(x):\n    return -x\n",
        "lib/u.py": "def util(x):\n    return x\n\n\nclass Box:\n    def util(self):\n        return 1\n",
        "lib/v.py": "def solo(x):\n    return x\n",
        "lib/net.py": "def connect(password, key='sk-abcdefghijklmnopqrstuvwx'):\n    return 1\n",
        "c/main.py": (
            "import os\n\n\ndef run():\n"
            "    token = 'password=hunter22'\n"
            "    return helper(1) + util(2) + nowhere(3) + os.getcwd() + solo(4) + helper(5) + "
            "connect(password='hunter22secret')\n\n\n"
            "def plain():\n    return os.getcwd()\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _open(services: Services, tmp_path: Path) -> str:
    root = tmp_path / "proj"
    _project(root)
    set_trusted(root, True)  # the model gets this folder's code: ADR-18
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _finish(services: Services, wid: str, job: str) -> dict[str, Any]:
    services.jobs.wait(job, timeout=60)
    return services.job_status(wid, job)


def test_the_model_sees_the_weak_calls_and_their_candidates(tmp_path: Path, services: Services) -> None:
    wid = _open(services, tmp_path)
    ws = services.workspaces.get(wid)
    with ws.store.snapshot():
        ctx = call_suggest.context(ws, RUN)
        with pytest.raises(CodeIthaxError) as e:  # only a library call: nothing to ask, nothing sent
            call_suggest.context(ws, "py:c/main.py:plain")
        assert e.value.code == "bad_request"
        with pytest.raises(CodeIthaxError) as e:
            call_suggest.context(ws, "py:c/main.py:gone")
        assert e.value.code == "not_found"
    assert "hunter22" not in ctx["symbol"]["code"] and "def run():" in ctx["symbol"]["code"]
    calls = [(c["name"], c["args"], c["bound_to"], [x["id"] for x in c["candidates"]]) for c in ctx["calls"]]
    assert calls == [
        ("helper", "(1)", None, ["py:c/helper.py:helper", "py:a/one.py:helper"]),  # the caller's folder first
        ("util", "(2)", None, ["py:lib/u.py:util", "py:lib/u.py:Box.util"]),
        ("solo", "(4)", "py:lib/v.py:solo", ["py:lib/v.py:solo"]),  # bound by bare name: low confidence
        ("connect", "(password='[redacted]')", "py:lib/net.py:connect", ["py:lib/net.py:connect"]),
    ]  # nowhere has no candidate; os.getcwd is a library call; helper(5) is the same call written again
    assert [c["call"] for c in ctx["calls"]] == [1, 2, 3, 4]
    sent = json.dumps(ctx)  # redacted wherever the text comes from: code, arguments, signatures
    assert "hunter22" not in sent and "sk-abcdefghijklmnopqrstuvwx" not in sent


def test_a_call_a_trace_has_confirmed_is_not_asked_about(tmp_path: Path, services: Services) -> None:
    wid = _open(services, tmp_path)
    trace = (
        "Traceback (most recent call last):\n"
        '  File "/ci/c/main.py", line 6, in run\n'
        '  File "/ci/lib/v.py", line 2, in solo\n'
        "ValueError: no\n"
    )
    services.trace_error(wid, trace)
    ws = services.workspaces.get(wid)
    with ws.store.snapshot():
        names = [c["name"] for c in call_suggest.context(ws, RUN)["calls"]]
    assert names == ["helper", "util", "connect"]  # solo's edge is high now: runtime evidence


def test_picks_are_stored_as_suggestions_and_never_change_an_edge(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    with pytest.raises(CodeIthaxError) as e:  # nothing set up: nothing sent
        services.suggest_calls(wid, RUN)
    assert e.value.code == "unsupported"
    llm_config.save(llm_config.check(LOCAL))
    with pytest.raises(CodeIthaxError) as e:
        services.suggest_calls(wid, "py:c/main.py:plain")
    assert e.value.code == "bad_request"
    sent: list[str] = []
    answer = {"suggestions": [
        {"call": 1, "target": "py:a/one.py:helper", "why": "x stays positive"},
        {"call": 1, "target": "py:c/helper.py:helper", "why": "a second pick for the same call"},
        {"call": 2, "target": "py:pkg/invented.py:util", "why": "not a candidate"},
        {"call": 3, "target": None, "why": "cannot tell"},
        {"call": 9, "target": "py:lib/v.py:solo", "why": "no such call"},
        {"call": "2", "target": "py:lib/u.py:util", "why": "not a number"},
        {"call": 2, "target": "py:lib/u.py:util", "why": " a plain function call " + "w" * 2000},
    ]}  # fmt: skip
    monkeypatch.setattr(
        llm_client, "complete", lambda cfg, key, system, user, stop, **kw: sent.append(user) or json.dumps(answer)
    )
    events: list[tuple[str, Any]] = []
    publish = services.bus.publish
    monkeypatch.setattr(
        services.bus,
        "publish",
        lambda kind, *a, **kw: (events.append((kind, kw.get("symbol"))), publish(kind, *a, **kw)),
    )
    before = services.get_symbol(wid, RUN)
    done = _finish(services, wid, services.suggest_calls(wid, RUN)["job_id"])
    assert done["state"] == "done", done
    assert (done["result"]["suggestions"], done["result"]["calls"]) == (2, 4)
    assert "hunter22" not in sent[0] and "py:a/one.py:helper" in sent[0]
    items = services.call_suggestions(wid, RUN)["items"]
    assert [(i["name"], i["line"], i["target"], i["suggestion"], i["target_exists"]) for i in items] == [
        ("helper", 6, "py:a/one.py:helper", True, True),
        ("util", 6, "py:lib/u.py:util", True, True),
    ]
    assert items[1]["why"].startswith("a plain function call") and len(items[1]["why"]) == call_suggest.MAX_WHY
    assert items[0]["author"] == "local:qwen" and items[0]["batch"] == done["result"]["batch"]
    assert ("calls.suggested", RUN) in events
    assert services.get_symbol(wid, RUN) == before  # the graph is as it was

    # An answer that is not the JSON asked for stores nothing.
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "I think helper is the one.")
    done = _finish(services, wid, services.suggest_calls(wid, RUN)["job_id"])
    assert done["result"]["suggestions"] == 0 and "batch" not in done["result"]
    assert len(services.call_suggestions(wid, RUN)["items"]) == 2

    # A target the index no longer has is still listed, marked as gone.
    (Path(services.workspaces.get(wid).root) / "a" / "one.py").unlink()
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    items = services.call_suggestions(wid, RUN)["items"]
    assert [i["target_exists"] for i in items] == [False, True]

    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        got = c.get(f"/api/v1/ws/{wid}/symbol/call-suggestions", params={"id": RUN})
        assert got.status_code == 200 and len(got.json()["items"]) == 2
        assert c.get(f"/api/v1/ws/{wid}/symbol/call-suggestions", params={"id": RUN, "limit": 0}).status_code == 400
        bad = c.post(f"/api/v1/ws/{wid}/symbol/suggest-calls", params={"id": "py:c/main.py:plain"})
        assert bad.status_code == 400
        job = c.post(f"/api/v1/ws/{wid}/symbol/suggest-calls", params={"id": RUN}).json()["job_id"]
        assert _finish(services, wid, job)["state"] == "done"


def test_a_cancelled_request_stores_nothing(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    llm_config.save(llm_config.check(LOCAL))
    job: dict[str, str] = {}

    def cancelled_as_it_answers(*a: Any, **kw: Any) -> str:
        services.jobs.cancel(job["id"])
        return json.dumps({"suggestions": [{"call": 1, "target": "py:a/one.py:helper", "why": "w"}]})

    monkeypatch.setattr(llm_client, "complete", cancelled_as_it_answers)
    job["id"] = services.suggest_calls(wid, RUN)["job_id"]
    assert _finish(services, wid, job["id"])["state"] == "cancelled"
    assert services.call_suggestions(wid, RUN)["items"] == []


def test_the_request_is_capped_and_a_fenced_answer_is_read(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "many"
    for i in range(call_suggest.MAX_CANDIDATES + 2):  # more definitions of `dup` than are shown
        (root / f"d{i}").mkdir(parents=True)
        (root / f"d{i}" / "dup.py").write_text("def dup(x):\n    return x\n")
    (root / "d3" / "far.py").write_text(
        "def caller():\n"
        + "".join(f"    dup({'x' * 300}{n})\n" for n in range(call_suggest.MAX_CALLS + 5))  # one call a line
    )
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    ws = services.workspaces.get(wid)
    with ws.store.snapshot():
        ctx = call_suggest.context(ws, "py:d3/far.py:caller")
    assert len(ctx["calls"]) == call_suggest.MAX_CALLS
    cands = ctx["calls"][0]["candidates"]
    assert len(cands) == call_suggest.MAX_CANDIDATES and cands[0]["id"] == "py:d3/dup.py:dup"  # its folder first
    assert all(len(c["args"]) == call_suggest.MAX_ARGS for c in ctx["calls"])
    fenced = "```json\n" + json.dumps({"suggestions": [{"call": 2, "target": cands[1]["id"], "why": "w"}]}) + "\n```"
    assert call_suggest.parse(fenced, ctx) == [{"name": "dup", "line": 3, "target": cands[1]["id"], "why": "w"}]
