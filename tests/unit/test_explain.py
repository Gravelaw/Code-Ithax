"""LLM explanations of a traced error: what the model gets, how its hypotheses are stored as suggestions,
and one LLM job at a time on the server (TRACE-06, ADR-76; ADR-75 addendum)."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core import llm_config
from codeithax.core.errors import CodeIthaxError
from codeithax.llm import client as llm_client
from codeithax.services import explain
from codeithax.services.core import Services

FIXTURES = Path(__file__).parent.parent / "fixtures"
LOCAL = {"route": "local", "model": "qwen", "base_url": "http://127.0.0.1:11434/v1"}
TRACE = (
    "Traceback (most recent call last):\n"
    '  File "/ci/pkg/app.py", line 9, in main\n'
    '  File "/ci/pkg/app.py", line 5, in total_area\n'
    "TypeError: bad radius password=hunter22\n"
)
TOKEN, PORT = "t" * 32, 8765
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


def _open(services: Services, tmp_path: Path, name: str = "py_small") -> str:
    root = tmp_path / name
    shutil.copytree(FIXTURES / "py_small", root)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    return wid


def _finish(services: Services, wid: str, job: str) -> dict[str, Any]:
    services.jobs.wait(job, timeout=60)
    return services.job_status(wid, job)


def test_the_model_gets_the_redacted_error_and_its_hypotheses_are_suggestions(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    err = services.trace_error(wid, TRACE)["id"]
    with pytest.raises(CodeIthaxError) as e:
        services.explain_error(wid, err)
    assert e.value.code == "unsupported"  # nothing set up: nothing sent
    llm_config.save(llm_config.check(LOCAL))
    asked: list[tuple[str, str]] = []

    def model(cfg: Any, key: Any, system: str, user: str, *a: Any, **kw: Any) -> str:
        asked.append((system, user))
        return "```json\n" + json.dumps(
            {"hypotheses": [
                {"title": "A radius is not a number", "why": "total_area passes radii straight to Circle",
                 "symbol_id": "py:pkg/app.py:total_area", "check": "call total_area(['1'])"},
                {"title": "Made up", "why": "blames code it was not shown", "symbol_id": "py:pkg/nowhere.py:f"},
                {"title": "", "why": ""},
            ]}
        ) + "\n```"  # fmt: skip

    monkeypatch.setattr(llm_client, "complete", model)
    events: list[str] = []
    publish = services.bus.publish
    monkeypatch.setattr(services.bus, "publish", lambda kind, *a, **kw: (events.append(kind), publish(kind, *a, **kw)))
    job = services.explain_error(wid, err)["job_id"]
    done = _finish(services, wid, job)
    assert done["state"] == "done" and done["result"]["hypotheses"] == 2
    _, user = asked[0]
    ctx = json.loads(user.split("\n", 1)[1])
    assert "hunter22" not in user and ctx["type"] == "TypeError"
    assert [f["symbol_id"] for f in ctx["path"]] == ["py:pkg/app.py:main", "py:pkg/app.py:total_area"]
    top = {s["symbol_id"]: s for s in ctx["suspects"]}
    assert "def total_area(radii):" in top["py:pkg/app.py:total_area"]["code"]
    assert top["py:pkg/app.py:total_area"]["reasons"]  # the reasons in words
    items = services.error_hypotheses(wid, err)["items"]
    assert [(h["title"], h["symbol_id"], h["status"], h["suggestion"], h["author"]) for h in items] == [
        ("A radius is not a number", "py:pkg/app.py:total_area", "pending", True, "local:qwen"),
        ("Made up", None, "pending", True, "local:qwen"),  # an id it was not shown is dropped
    ]
    assert items[0]["check"] == "call total_area(['1'])" and items[0]["batch"] == done["result"]["batch"]
    assert "error.explained" in events

    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        got = c.get(f"/api/v1/ws/{wid}/errors/{err}/hypotheses").json()
        assert [h["title"] for h in got["items"]] == ["A radius is not a number", "Made up"]
        job = c.post(f"/api/v1/ws/{wid}/errors/{err}/explain").json()["job_id"]
        assert _finish(services, wid, job)["state"] == "done"
        assert len(c.get(f"/api/v1/ws/{wid}/errors/{err}/hypotheses").json()["items"]) == 4  # newest first
        assert c.post(f"/api/v1/ws/{wid}/errors/nope/explain").status_code == 404
        assert c.get(f"/api/v1/ws/{wid}/errors/nope/hypotheses").status_code == 404


def test_answers_that_are_not_the_json_asked_for() -> None:
    assert explain.parse("It is a typo in square().", set()) == [
        {"title": "Explanation", "text": "It is a typo in square().", "check": None, "symbol_id": None}
    ]
    assert explain.parse("  ", set()) == []
    long = [{"title": "t" * 500, "why": "w" * 5000, "check": 3} for _ in range(20)]
    got = explain.parse(json.dumps(long), set())  # a bare list is read too
    assert len(got) == explain.MAX_HYPOTHESES
    assert len(got[0]["title"]) == explain.MAX_TITLE and len(got[0]["text"]) == explain.MAX_TEXT
    assert got[0]["check"] is None
    assert explain.parse('{"hypotheses": [{"why": "only why\\nmore"}]}', set())[0]["title"] == "only why"


def test_an_empty_answer_fails_and_a_deleted_error_stores_nothing(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    err = services.trace_error(wid, TRACE)["id"]
    llm_config.save(llm_config.check(LOCAL))
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: '{"hypotheses": []}')
    failed = _finish(services, wid, services.explain_error(wid, err)["job_id"])
    assert failed["state"] == "failed" and failed["result"]["cause"] == "environment"

    def deleted_meanwhile(*a: Any, **kw: Any) -> str:
        services.delete_error(wid, err)
        return "It broke."

    monkeypatch.setattr(llm_client, "complete", deleted_meanwhile)
    done = _finish(services, wid, services.explain_error(wid, err)["job_id"])
    assert done["state"] == "done" and done["result"]["deleted"] is True
    ws = services.workspaces.get(wid)
    assert ws.store.hypotheses(err) == []


def test_one_llm_job_at_a_time_on_the_server(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _open(services, tmp_path, "a"), _open(services, tmp_path, "b")
    err = services.trace_error(second, TRACE)["id"]
    llm_config.save(llm_config.check(LOCAL))
    go = threading.Event()
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "# a\n" if go.wait(10) else "")
    job = services.start_summary(first, "pkg")["job_id"]
    assert services.start_summary(first, "pkg")["job_id"] == job
    for start in (lambda: services.explain_error(second, err), lambda: services.start_summary(second, "pkg")):
        with pytest.raises(CodeIthaxError) as e:
            start()  # another workspace waits too: model waits never fill the job pool
        assert e.value.code == "busy"
    go.set()
    assert _finish(services, first, job)["state"] == "done"
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "It broke.")
    assert _finish(services, second, services.explain_error(second, err)["job_id"])["state"] == "done"


def test_secrets_are_redacted_before_the_diff_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "ghp_" + "a1B2" * 9  # a GitHub token
    text = "x" * (explain.MAX_DIFF - 20) + f"\n+url = {secret}\n"  # the cut falls inside the token
    monkeypatch.setattr(explain.history, "diff", lambda *a, **kw: {"diff": text})
    ws: Any = SimpleNamespace(store=SimpleNamespace(symbol_history=lambda sid, limit: []))
    got = explain._latest_change(ws, "py:pkg/app.py:main")
    assert got is not None and len(got) <= explain.MAX_DIFF
    assert "ghp_" not in got and "a1B2" not in got
