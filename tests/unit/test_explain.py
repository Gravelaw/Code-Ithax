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

import httpx
import pygit2
import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core import llm_config
from codeithax.core.errors import CodeIthaxError
from codeithax.core.policy import set_policy
from codeithax.core.trust import set_trusted
from codeithax.llm import client as llm_client
from codeithax.mcp.lean import unpack
from codeithax.mcp.server import RemoteBackend, build_mcp
from codeithax.services import blocks, explain, suspects
from codeithax.services.core import Services
from conftest import make_venv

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
    set_trusted(root, True)  # the model gets this folder's code: ADR-18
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
        {"title": "Explanation", "text": "It is a typo in square().", "check": None, "symbol_id": None, "case": None}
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


def test_the_latest_change_is_the_uncommitted_edit_else_the_last_commit(tmp_path: Path, services: Services) -> None:
    repo = pygit2.init_repository(str(tmp_path))
    when = 1_700_000_000

    def commit(text: str) -> None:
        nonlocal when
        (tmp_path / "calc.py").write_text(text)
        repo.index.add_all()
        repo.index.write()
        when += 1
        who = pygit2.Signature("Dev", "dev@example.invalid", when, 0)
        parents = [] if repo.head_is_unborn else [repo.head.target]
        repo.create_commit("HEAD", who, who, "step", repo.index.write_tree(), parents)

    commit("def add(a, b):\n    return a + b\n")
    commit("def add(a, b):\n    total = a + b\n    return total\n")
    wid = str(services.open_workspace(tmp_path)["id"])
    services.jobs.wait(services.start_history_walk(wid)["job_id"], timeout=60)
    ws = services.workspaces.get(wid)
    got = explain._latest_change(ws, "py:calc.py:add")  # no edit since: the commit that last changed it
    assert got is not None and "-    return a + b" in got and "+    total = a + b" in got
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return b + a  # api_key=sk-live-0123456789abcdef\n")
    got = explain._latest_change(ws, "py:calc.py:add")  # an uncommitted edit comes first
    assert got is not None and "+    return b + a" in got and "0123456789abcdef" not in got


def test_suspect_code_is_redacted_and_never_read_outside_the_root(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside.py"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    password = 'hunter2hunter2'\n" + "    x = 1\n" * 200)
    outside.write_text("def g():\n    return 'elsewhere'\n")
    try:
        (root / "link.py").symlink_to(outside)
    except OSError:  # Windows without the symlink privilege: the path check below still runs
        pass
    (root / "big.py").write_text("x = 1\n" * (explain.MAX_FILE_BYTES // 6 + 1))
    ws: Any = SimpleNamespace(root=root)
    code = explain._code(ws, "a.py", 1, 202)
    assert code is not None and "hunter2hunter2" not in code and len(code.split("\n")) == explain.MAX_CODE_LINES
    if (root / "link.py").is_symlink():
        assert explain._code(ws, "link.py", 1, 2) is None
    assert explain._code(ws, "../outside.py", 1, 2) is None
    assert explain._code(ws, "big.py", 1, 2) is None


AREA = """def area(r):
    if not isinstance(r, (int, float)):
        raise TypeError("radius must be a number")
    return 3 * r * r


def total(radii):
    return sum(area(r) for r in radii)


class Ring:
    def __init__(self, r):
        if not isinstance(r, (int, float)):
            raise TypeError("radius must be a number")
        self.r = r

    def size(self):
        return area(self.r)


def each(radii):
    for r in radii:
        yield area(r)
"""
AREA_TRACE = (
    "Traceback (most recent call last):\n"
    '  File "/ci/geo/shapes.py", line 8, in total\n'
    '  File "/ci/geo/shapes.py", line 23, in each\n'
    '  File "/ci/geo/shapes.py", line 3, in area\n'
    "TypeError: radius must be a number\n"
)


def _checked(services: Services, wid: str, job: str) -> dict[str, Any]:
    done = _finish(services, wid, job)
    assert done["state"] == "done", done
    return dict(done["result"])


def test_a_check_runs_the_case_and_confirms_or_rules_out(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "geo"
    root.mkdir()
    (root / "geo").mkdir()
    (root / "geo" / "shapes.py").write_text(AREA)
    make_venv(root)
    set_trusted(root, True)  # the model gets this folder's code: ADR-18
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    err = services.trace_error(wid, AREA_TRACE)["id"]
    llm_config.save(llm_config.check(LOCAL))
    answer = {"hypotheses": [
        {"title": "A string radius", "why": "area refuses strings", "symbol_id": "py:geo/shapes.py:area",
         "check": "area('2')", "case": {"args": ["2"]}},
        {"title": "A negative radius", "why": "maybe", "symbol_id": "py:geo/shapes.py:area", "case": {"args": [-1]}},
        {"title": "Bad kwargs", "why": "x", "symbol_id": "py:geo/shapes.py:area", "case": {"args": "no"}},
        {"title": "Nothing to call", "why": "y", "case": {"args": [1]}},
        {"title": "Each radius", "why": "z", "symbol_id": "py:geo/shapes.py:each", "case": {"args": [["x"]]}},
    ]}  # fmt: skip
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: json.dumps(answer))
    assert _finish(services, wid, services.explain_error(wid, err)["job_id"])["state"] == "done"
    items = {h["title"]: h for h in services.error_hypotheses(wid, err)["items"]}
    assert items["A string radius"]["case"] == {"symbol_id": "py:geo/shapes.py:area", "inputs": {"args": ["2"]}}
    assert items["Bad kwargs"]["case"] is None and items["Nothing to call"]["case"] is None  # not runnable

    set_trusted(root, False)
    with pytest.raises(CodeIthaxError) as e:  # runs project code: needs trust
        services.check_hypothesis(wid, err, items["A string radius"]["id"])
    assert e.value.code == "untrusted_workspace"
    set_trusted(root, True)
    events: list[tuple[str, Any]] = []
    publish = services.bus.publish
    monkeypatch.setattr(
        services.bus,
        "publish",
        lambda kind, *a, **kw: (events.append((kind, kw.get("verdict"))), publish(kind, *a, **kw)),
    )
    deciding = services.check_hypothesis(wid, err, items["A string radius"]["id"])["job_id"]
    got = _checked(services, wid, deciding)
    assert got["verdict"] == "confirmed" and got["run"]["status"] == "raised"
    assert events.count(("hypothesis.checked", "confirmed")) == 1
    # Inputs that do not fit the signature raise a TypeError before area runs: that decides nothing, and
    # the earlier verdict stands with the run that decided it.
    job = services.check_hypothesis(wid, err, items["A string radius"]["id"], {"args": ["a", "b"]})["job_id"]
    got = _checked(services, wid, job)
    assert got["verdict"] == "inconclusive" and got["run"]["status"] == "raised"
    kept = next(h for h in services.error_hypotheses(wid, err)["items"] if h["title"] == "A string radius")
    assert (kept["status"], kept["check_status"], kept["check_job_id"]) == ("confirmed", "raised", deciding)
    assert [e for e in events if e[0] == "hypothesis.checked"] == [("hypothesis.checked", "confirmed")]
    # A generator's body runs only when iterated: the call returning one never reached area.
    got = _checked(services, wid, services.check_hypothesis(wid, err, items["Each radius"]["id"])["job_id"])
    assert got["verdict"] == "inconclusive" and got["run"]["value"]["type"] == "builtins.generator"
    got = _checked(services, wid, services.check_hypothesis(wid, err, items["A negative radius"]["id"])["job_id"])
    assert got["verdict"] == "ruled_out" and got["run"]["status"] == "returned"
    with pytest.raises(CodeIthaxError) as e:
        services.check_hypothesis(wid, err, items["Bad kwargs"]["id"])  # no case stored: inputs are needed
    assert e.value.code == "bad_request"
    job = services.check_hypothesis(wid, err, items["Bad kwargs"]["id"], {"args": [None]})["job_id"]
    assert _checked(services, wid, job)["verdict"] == "confirmed"  # the user's own inputs
    with pytest.raises(CodeIthaxError) as e:
        services.check_hypothesis(wid, err, items["Nothing to call"]["id"], {"args": [1]})
    assert e.value.code == "bad_request"
    with pytest.raises(CodeIthaxError) as e:
        services.check_hypothesis(wid, "other", items["A string radius"]["id"])
    assert e.value.code == "not_found"
    after = {h["title"]: h for h in services.error_hypotheses(wid, err)["items"]}
    titles = ("A string radius", "A negative radius", "Bad kwargs", "Nothing to call", "Each radius")
    assert [after[t]["status"] for t in titles] == ["confirmed", "ruled_out", "confirmed", "pending", "pending"]
    assert after["Each radius"]["check_job_id"] is None and after["Each radius"]["checked_at"] is None
    assert after["A negative radius"]["check_status"] == "returned" and after["A negative radius"]["checked_at"]

    # A raise while the instance is built counts when it comes from the method's class, not when the
    # constructor refuses the arguments.
    ws = services.workspaces.get(wid)
    for init_args, inside in ((["x"], True), ([1, 2], False)):
        job = services.start_block_run(wid, "py:geo/shapes.py:Ring.size", {"init_args": init_args})["job_id"]
        run = _checked(services, wid, job)
        assert (run["status"], run["error"]["phase"]) == ("raised", "init")
        with ws.store.snapshot():
            assert explain.reached(ws, "py:geo/shapes.py:Ring.size", run) is inside

    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        url = f"/api/v1/ws/{wid}/errors/{err}/hypotheses/{items['A negative radius']['id']}/check"
        job = c.post(url, json={"inputs": {"args": ["x"]}}).json()["job_id"]
        assert _checked(services, wid, job)["verdict"] == "confirmed"
        assert c.post(url, json={"command": "rm"}).status_code == 422  # nothing but inputs
        assert c.get(f"/api/v1/ws/{wid}/errors/{err}/hypotheses?limit=0").status_code == 400
        assert c.get(f"/api/v1/ws/{wid}/errors/{err}/hypotheses?limit=501").status_code == 400


def test_runs_that_never_reach_the_code_leave_the_hypothesis_as_it_was() -> None:
    assert (
        explain.verdict("TypeError", {"status": "raised", "error": {"type": "builtins.TypeError", "phase": "call"}})
        == "confirmed"
    )
    assert explain.verdict("ValueError", {"status": "raised", "error": {"type": "builtins.TypeError"}}) == "ruled_out"
    assert explain.verdict("std::out_of_range", {"status": "crashed", "error": {"type": "out_of_range"}}) == "confirmed"
    for run in (
        {"status": "raised", "error": {"type": "builtins.ImportError", "phase": "import"}},
        {"status": "timeout"}, {"status": "memory"}, {"status": "stopped"}, {"status": "build_failed"},
        {"status": "crashed"},
    ):  # fmt: skip
        assert explain.verdict("TypeError", run) is None


def test_a_raise_with_no_trace_counts_only_where_arguments_cannot_fail_to_bind() -> None:
    def ws_with(lang: str) -> Any:
        return SimpleNamespace(store=SimpleNamespace(get_symbol=lambda sid: SimpleNamespace(lang=lang, parent_id=None)))

    run = {"status": "raised", "error": {"type": "std::out_of_range", "phase": "call"}}  # no stack, no error_id
    assert explain.reached(ws_with("cpp"), "cpp:a.cpp:f", run) and explain.reached(ws_with("js"), "js:a.js:f", run)
    assert not explain.reached(ws_with("py"), "py:a.py:f", run)
    assert explain.verdict("", {"status": "raised", "error": {"type": "builtins.TypeError"}}) is None  # no type


def test_long_lines_are_cut_so_the_prompt_stays_bounded(tmp_path: Path) -> None:
    (tmp_path / "min.js").write_text("function f(){" + "x+1;" * 100_000 + "}\n" + "y;\n" * 100)
    code = explain._code(SimpleNamespace(root=tmp_path), "min.js", 1, 101)  # type: ignore[arg-type]
    assert code is not None and len(code) <= explain.MAX_CODE
    assert max(len(line) for line in code.split("\n")) <= explain.MAX_LINE


def test_explaining_the_same_error_again_gets_the_running_job_and_a_cancel_stores_nothing(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    err = services.trace_error(wid, TRACE)["id"]
    llm_config.save(llm_config.check(LOCAL))
    go, job = threading.Event(), {}

    def cancelled_as_it_answers(*a: Any, **kw: Any) -> str:
        assert go.wait(10)
        services.cancel_job(wid, job["id"])
        return "It broke."

    monkeypatch.setattr(llm_client, "complete", cancelled_as_it_answers)
    job["id"] = services.explain_error(wid, err)["job_id"]
    assert services.explain_error(wid, err)["job_id"] == job["id"]
    go.set()
    assert _finish(services, wid, job["id"])["state"] == "cancelled"
    assert services.error_hypotheses(wid, err)["items"] == []


def test_a_check_decides_only_if_no_later_check_has_and_a_cancel_or_delete_records_nothing(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    root = Path(services.workspaces.get(wid).root)
    make_venv(root)
    set_trusted(root, True)
    err = services.trace_error(wid, TRACE)["id"]
    llm_config.save(llm_config.check(LOCAL))
    answer = {"hypotheses": [{"title": "Ints", "why": "w", "symbol_id": "py:pkg/app.py:total_area",
                              "case": {"args": [[1]]}}]}  # fmt: skip
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: json.dumps(answer))
    assert _finish(services, wid, services.explain_error(wid, err)["job_id"])["state"] == "done"
    hid = services.error_hypotheses(wid, err)["items"][0]["id"]
    go, during = threading.Event(), {}

    def fake_run(ws: Any, ctx: Any, sid: str, inputs: dict[str, Any], lim: Any) -> dict[str, Any]:
        if inputs["args"] == ["slow"]:
            assert go.wait(10)
        during.get(inputs["args"][0], lambda ctx: None)(ctx)
        return {"status": "returned", "value": {"type": "builtins.int", "repr": "1"}}

    monkeypatch.setattr(blocks, "run", fake_run)
    events: list[str] = []
    publish = services.bus.publish
    monkeypatch.setattr(services.bus, "publish", lambda kind, *a, **kw: (events.append(kind), publish(kind, *a, **kw)))

    def stored() -> dict[str, Any]:
        return dict(services.error_hypotheses(wid, err)["items"][0])

    # Two overlapping checks: the one asked for later decides, though the earlier one ends last.
    slow = services.check_hypothesis(wid, err, hid, {"args": ["slow"]})["job_id"]
    fast = services.check_hypothesis(wid, err, hid, {"args": ["fast"]})["job_id"]
    assert _checked(services, wid, fast)["decided"] is True
    go.set()
    got = _checked(services, wid, slow)
    assert (got["verdict"], got["decided"]) == ("ruled_out", False)  # the later-asked check had decided
    assert stored()["check_job_id"] == fast and events.count("hypothesis.checked") == 1

    # A check cancelled while it runs leaves the hypothesis as it was and sends nothing.
    before = stored()
    during["cancel"] = lambda ctx: services.jobs.cancel(ctx.job_id)
    job = services.check_hypothesis(wid, err, hid, {"args": ["cancel"]})["job_id"]
    assert _finish(services, wid, job)["state"] == "cancelled"
    assert stored() == before and events.count("hypothesis.checked") == 1

    # An error deleted while its check runs: nothing to record and no event.
    during["delete"] = lambda ctx: services.delete_error(wid, err)
    got = _checked(services, wid, services.check_hypothesis(wid, err, hid, {"args": ["delete"]})["job_id"])
    assert (got["verdict"], got["decided"]) == ("ruled_out", False) and events.count("hypothesis.checked") == 1
    ws = services.workspaces.get(wid)
    with ws.store.snapshot():
        assert ws.store.get_hypothesis(hid) is None


def test_checks_asked_for_in_the_same_instant_still_have_an_order(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime

    frozen = datetime(2026, 12, 13, tzinfo=UTC)
    monkeypatch.setattr(
        explain, "datetime", SimpleNamespace(now=lambda tz: frozen, fromisoformat=datetime.fromisoformat)
    )
    monkeypatch.setattr(explain, "_last_stamp", "")
    first, second = explain.stamp(), explain.stamp()
    assert first < second  # the later-asked check is the newer one, so a tie cannot let the earlier win
    # After a restart with the clock set back, a new check still comes after the stored deciding one.
    monkeypatch.setattr(explain, "_last_stamp", "")
    stored = "2027-01-01T00:00:00.000+00:00"  # a stamp from before the fix had milliseconds
    assert explain.stamp(stored) == "2027-01-01T00:00:00.000001+00:00" > stored
    assert explain.verdict("TypeError", {"status": "returned", "value": {"type": "Generator"}}) == "ruled_out"
    assert explain.verdict("TypeError", {"status": "returned", "value": {"type": "Generator", "lazy": True}}) is None


async def test_an_agent_explains_an_error_under_the_folder_policy(tmp_path: Path, services: Services) -> None:
    wid = _open(services, tmp_path)
    root = tmp_path / "py_small"
    err = services.trace_error(wid, TRACE)["id"]
    remote = RemoteBackend(BASE, TOKEN)
    await remote.client.aclose()
    remote.client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, TOKEN, PORT)),
        base_url=BASE,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    mcp = build_mcp(remote)  # as `codeithax mcp` runs it: every call goes over REST

    async def tool(name: str, **args: Any) -> dict[str, Any]:
        res = await mcp.call_tool(name, {"workspace": wid, "error_id": err, **args})
        sc = getattr(res, "structuredContent", None)
        out = sc.get("result", sc) if sc else unpack(json.loads(res.content[0].text))  # type: ignore[union-attr]
        assert isinstance(out, dict), res
        return out

    def refused(code: str, hypotheses: Any, approval: str | None = None, error: str = err) -> None:
        with pytest.raises(CodeIthaxError) as e:
            services.agent_save_explanation(wid, error, hypotheses, approval)
        assert e.value.code == code

    try:
        ctx = await tool("get_error_context")  # no model set up, and no approval to read
        assert ctx["type"] == "TypeError" and "hunter22" not in json.dumps(ctx) and "'case'" in ctx["how_to_answer"]
        sid = "py:pkg/app.py:total_area"
        assert sid in [s["symbol_id"] for s in ctx["suspects"]]
        given = [
            {"title": "A radius is text", "why": "It is passed on as it came.", "symbol_id": sid,
             "check": "call it", "case": {"args": [["1"]]}},
            {"why": "Or the caller is wrong."},
        ]  # fmt: skip
        for bad in ([], [{}], [{"title": " "}], [{"title": "x"}] * 9, ["x"], [{"title": "x", "symbol_id": "py:no:f"}],
                    [{"title": "x", "symbol_id": [sid]}], [{"title": "x" * 201}], [{"why": "x" * 2001}],
                    [{"title": "x", "check": "x" * 2001}], [{"title": "x", "check": 1}], [{"title": "x", "note": "y"}],
                    [{"title": "x", "case": {"args": []}}], [{"title": "x", "symbol_id": sid, "case": [1]}],
                    [{"title": "x", "symbol_id": sid, "case": {"arg": [1]}}]):  # fmt: skip
            refused("bad_request", bad)
        refused("not_found", given, error="missing")
        assert services.list_approvals(wid)["items"] == []  # the user is never asked about what cannot be saved

        asked = await tool("save_explanation", hypotheses=given)
        assert asked["state"] == "pending" and services.error_hypotheses(wid, err)["items"] == []
        aid = asked["approval_id"]
        refused("bad_request", given[:1], aid)  # an approval is for the causes the user saw
        services.decide_approval(wid, aid, "allow")
        numbers = [{"title": "n", "symbol_id": sid, "case": {"args": [n]}} for n in (1, True, 1.0)]
        one = services.agent_save_explanation(wid, err, numbers[:1])["approval_id"]
        services.decide_approval(wid, one, "allow")
        for other in numbers[1:]:
            refused("bad_request", [other], one)  # equal in Python, but not what the user saw
        seq = services.bus.seq
        saved = await tool("save_explanation", hypotheses=given, approval_id=aid)
        assert (saved["state"], saved["hypotheses"]) == ("saved", 2)
        assert [e.data["error"] for e in services.bus.since(seq) or [] if e.type == "error.explained"] == [err]
        items = services.error_hypotheses(wid, err)["items"]
        assert [(h["title"], h["symbol_id"], h["status"], h["suggestion"]) for h in items] == [
            ("A radius is text", sid, "pending", True),
            ("Or the caller is wrong.", None, "pending", True),
        ]
        assert items[0]["case"] and items[0]["batch"] == saved["batch"]
        refused("not_approved", given, aid)  # used once
        set_policy(root, "save_explanation", "deny")
        refused("policy_denied", given)
    finally:
        await remote.client.aclose()


def test_an_approval_is_given_back_when_an_agents_explanation_was_not_saved(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    err = services.trace_error(wid, TRACE)["id"]
    given = [{"title": "A guess"}]
    aid = services.agent_save_explanation(wid, err, given)["approval_id"]
    services.decide_approval(wid, aid, "allow")

    def full(*a: Any) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(explain, "save", full)
        with pytest.raises(OSError):
            services.agent_save_explanation(wid, err, given, aid)
    assert services.agent_save_explanation(wid, err, given, aid)["state"] == "saved"


def test_the_editors_model_gets_the_prompt_of_a_trusted_folder_and_its_answer_is_kept(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    wid = _open(services, tmp_path)
    root = tmp_path / "py_small"
    err = services.trace_error(wid, TRACE)["id"]
    sid = "py:pkg/app.py:total_area"
    with TestClient(create_app(services, TOKEN, PORT), base_url=BASE) as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        url = f"/api/v1/ws/{wid}/errors/{err}"
        asked = c.get(f"{url}/prompt").json()  # no model set up with codeithax llm
        assert asked["system"] == explain.SYSTEM and sid in asked["user"] and "hunter22" not in asked["user"]
        answer = json.dumps({"hypotheses": [{"title": "Text", "why": "w", "symbol_id": sid}]})
        shown = asked["suspects"]
        assert sid in shown
        sent = {"answer": f"```json\n{answer}\n```", "model": " GPT\n5 ", "suspects": shown}
        with monkeypatch.context() as ranked:  # ranked otherwise while the model wrote
            ranked.setattr(suspects, "suspects", lambda *a: {"items": []})
            got = c.post(f"{url}/answer", json=sent)
        assert got.status_code == 200 and got.json()["hypotheses"] == 1
        item = c.get(f"{url}/hypotheses").json()["items"][0]
        assert (item["title"], item["symbol_id"], item["author"], item["route"], item["status"]) == (
            "Text", sid, "vscode:GPT 5", "subscription", "pending")  # fmt: skip
        for bad in ({"answer": " "}, {"model": " "}):
            assert c.post(f"{url}/answer", json=sent | bad).status_code == 400
        # A symbol it was not shown, or that is no longer indexed, is not blamed.
        gone = json.dumps({"hypotheses": [{"title": "Gone", "symbol_id": "py:no:f"}]})
        for body in (sent | {"suspects": []}, sent | {"answer": gone, "suspects": ["py:no:f"]}):
            assert c.post(f"{url}/answer", json=body).status_code == 200
        blamed = [h["symbol_id"] for h in c.get(f"{url}/hypotheses").json()["items"]]
        assert sorted(blamed, key=str) == [None, None, sid]
        assert c.get(f"/api/v1/ws/{wid}/errors/missing/prompt").status_code == 404

        base = f"/api/v1/ws/{wid}/summaries"
        told = c.get(f"{base}/prompt", params={"path": "pkg"}).json()
        assert told["path"] == "pkg" and "total_area" in told["user"]
        (root / "pkg" / "README.md").write_text("# Mine\n")  # changed while the model wrote
        body = {k: told[k] for k in ("path", "source_hash", "doc_hash")} | {"answer": "# pkg\n", "model": "GPT"}
        draft = c.post(f"{base}/answer", json=body).json()
        assert (draft["status"], draft["author"], draft["route"]) == ("draft", "vscode:GPT", "subscription")
        assert c.get(f"{base}/{draft['id']}").json()["doc_changed"] is True
        assert (root / "pkg" / "README.md").read_text() == "# Mine\n"

        set_trusted(root, False)
        for path in (f"{url}/prompt", f"{base}/prompt"):
            r = c.get(path)
            assert (r.status_code, r.json()["code"]) == (403, "untrusted_workspace")
