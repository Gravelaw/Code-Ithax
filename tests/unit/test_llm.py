"""Summaries written by an LLM the user set up: the route and key, the provider request, and the summary
job (DOC-01, DOC-04, DOC-07; ADR-75)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import KeyringLocked, NoKeyringError

from codeithax.api.app import create_app
from codeithax.cli import main
from codeithax.core import llm_config
from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.llm import client as llm_client
from codeithax.services import summaries
from codeithax.services.core import Services


class MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.items.pop((service, username), None)


class NoKeyring(MemoryKeyring):
    def get_password(self, service: str, username: str) -> str | None:
        raise NoKeyringError("none")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise NoKeyringError("none")


@pytest.fixture
def ring() -> Iterator[MemoryKeyring]:
    before = keyring.get_keyring()
    mem = MemoryKeyring()
    keyring.set_keyring(mem)
    yield mem
    keyring.set_keyring(before)


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


LOCAL = {"route": "local", "model": "qwen", "base_url": "http://127.0.0.1:11434/v1"}


def test_the_route_is_checked_and_a_local_server_must_be_on_this_machine(isolated_home: Path) -> None:
    for url in ("http://127.0.0.1:1234/v1", "http://localhost:8080/v1", "https://[::1]:9/v1"):
        assert llm_config.check(LOCAL | {"base_url": url}).endpoint() == url.rstrip("/") + "/chat/completions"
    bad: list[dict[str, Any]] = [
        LOCAL | {"base_url": "http://192.168.1.5:11434/v1"},  # another machine on the network
        LOCAL | {"base_url": "https://example.com/v1"},
        LOCAL | {"base_url": "http://u:p@127.0.0.1/v1"},
        LOCAL | {"base_url": "file:///tmp/x"},
        LOCAL | {"model": " "},
        LOCAL | {"max_tokens": 10},
        LOCAL | {"max_tokens": True},
        {"route": "api_key", "model": "m", "provider": "elsewhere"},
        {"route": "sampling", "model": "m"},
        ["local"],
    ]
    for data in bad:
        with pytest.raises(CodeIthaxError) as e:
            llm_config.check(data)
        assert e.value.code == "bad_request", data
    hosted = llm_config.check({"route": "api_key", "model": "m", "provider": "anthropic", "base_url": "http://x"})
    assert hosted.base_url is None and hosted.endpoint() == llm_config.PROVIDERS["anthropic"]  # never a URL

    assert llm_config.load() is None and llm_config.describe()["route"] is None
    llm_config.save(llm_config.check(LOCAL))
    assert llm_config.load() == llm_config.check(LOCAL)
    (isolated_home / "llm.json").write_text(json.dumps(LOCAL | {"base_url": "http://10.0.0.1/v1"}))
    assert llm_config.load() is None  # an edited file that no longer checks sends nothing
    llm_config.save(None)
    assert not (isolated_home / "llm.json").exists()


def test_the_key_lives_in_the_keychain_and_is_never_shown(
    isolated_home: Path, ring: MemoryKeyring, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["llm", "set", "--route", "api_key", "--provider", "anthropic", "--model", "claude-x"]) == 0
    assert json.loads(capsys.readouterr().out)["key_stored"] is False
    monkeypatch.setattr("sys.stdin", io.StringIO("sk-secret-123\n"))
    assert main(["llm", "key", "--provider", "anthropic"]) == 0
    shown = capsys.readouterr().out
    assert "sk-secret" not in shown and json.loads(shown)["key_stored"] is True
    assert ring.items == {("codeithax", "anthropic"): "sk-secret-123"}
    assert "sk-secret" not in (isolated_home / "llm.json").read_text()
    assert main(["llm", "key", "--provider", "anthropic", "--delete"]) == 0
    assert json.loads(capsys.readouterr().out)["key_stored"] is False and not ring.items
    assert main(["llm", "set", "--route", "local", "--base-url", "http://10.1.1.1/v1", "--model", "m"]) == 2
    assert main(["llm", "key"]) == 2
    assert main(["llm", "clear"]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["route"] is None

    keyring.set_keyring(NoKeyring())
    with pytest.raises(CodeIthaxError) as e:
        llm_config.get_key("anthropic")
    assert e.value.code == "unsupported"  # a headless machine with no keychain says so
    with pytest.raises(CodeIthaxError) as e:
        llm_config.set_key("anthropic", "k")
    assert e.value.code == "unsupported"


def test_requests_have_each_providers_shape(ring: MemoryKeyring) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.anthropic.com":
            return httpx.Response(200, json={"content": [{"type": "text", "text": "# A\n"}]})
        if request.url.host == "api.openai.com":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "# L\n"}}]})

    t = httpx.MockTransport(answer)
    anthropic = llm_config.check({"route": "api_key", "model": "c", "provider": "anthropic", "max_tokens": 900})
    assert llm_client.complete(anthropic, "k1", "sys", "usr", transport=t) == "# A\n"
    r = seen[-1]
    assert r.headers["x-api-key"] == "k1" and "authorization" not in r.headers
    assert json.loads(r.content) == {
        "model": "c", "max_tokens": 900, "system": "sys", "messages": [{"role": "user", "content": "usr"}],
    }  # fmt: skip
    local = llm_config.check(LOCAL)
    assert llm_client.complete(local, None, "sys", "usr", transport=t) == "# L\n"
    r = seen[-1]
    assert str(r.url) == "http://127.0.0.1:11434/v1/chat/completions" and "authorization" not in r.headers
    assert json.loads(r.content)["messages"][0] == {"role": "system", "content": "sys"}
    openai = llm_config.check({"route": "api_key", "model": "g", "provider": "openai"})
    with pytest.raises(llm_client.LlmError) as e:
        llm_client.complete(openai, "sk-openai-secret", "s", "u", transport=t)
    assert str(e.value) == "HTTP 401: bad key" and seen[-1].headers["authorization"] == "Bearer sk-openai-secret"
    for bad in ({"choices": []}, {"content": [{"type": "text", "text": " "}]}):
        with pytest.raises(llm_client.LlmError):
            llm_client.text_of(anthropic if "content" in bad else local, bad)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(llm_client.LlmError, match="ConnectError"):
        llm_client.complete(local, None, "s", "u", transport=httpx.MockTransport(refuse))


def test_a_cancel_stops_the_wait() -> None:
    release = threading.Event()

    def slow(request: httpx.Request) -> httpx.Response:
        release.wait(10)
        return httpx.Response(200, json={"choices": [{"message": {"content": "late"}}]})

    asked = time.monotonic() + 0.3
    start = time.monotonic()
    with pytest.raises(llm_client.LlmCancelled):
        llm_client.complete(
            llm_config.check(LOCAL),
            None,
            "s",
            "u",
            lambda: time.monotonic() > asked,
            transport=httpx.MockTransport(slow),
        )
    assert time.monotonic() - start < 3
    release.set()


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "core.py").write_text('def base():\n    """The base."""\n    return 1\n')
    (root / "pkg" / "use.py").write_text("from pkg.core import base\n\n\ndef twice():\n    return base() * 2\n")
    return root


def _open(services: Services, tmp_path: Path) -> tuple[Path, str]:
    root = _project(tmp_path)
    set_trusted(root, True)  # the model gets this folder's code: ADR-18
    wid = str(services.open_workspace(root)["id"])
    job = services.start_index(wid)["job_id"]
    services.jobs.wait(job, timeout=120)
    return root, wid


def _finish(services: Services, wid: str, job: str) -> dict[str, Any]:
    services.jobs.wait(job, timeout=60)
    return services.job_status(wid, job)


def test_the_summary_job_writes_a_draft_with_the_route_set_up(
    tmp_path: Path, services: Services, ring: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, wid = _open(services, tmp_path)
    with pytest.raises(CodeIthaxError) as e:
        services.start_summary(wid, "pkg")
    assert e.value.code == "unsupported"  # nothing set up: nothing sent (DOC-04)
    llm_config.save(llm_config.check({"route": "api_key", "model": "c", "provider": "anthropic"}))
    with pytest.raises(CodeIthaxError) as e:
        services.start_summary(wid, "pkg")
    assert e.value.code == "unsupported" and "llm key --provider anthropic" in e.value.detail

    llm_config.save(llm_config.check(LOCAL))
    asked: list[tuple[str, str]] = []

    def fake(cfg: Any, key: Any, system: str, user: str, cancelled: Any = None, **kw: Any) -> str:
        asked.append((system, user))
        return "```markdown\n# pkg\n\nBase values.\n```"

    monkeypatch.setattr(llm_client, "complete", fake)
    seq = services.bus.seq
    done = _finish(services, wid, services.start_summary(wid, "/pkg")["job_id"])
    assert done["state"] == "done" and done["result"]["route"] == "local"
    system, user = asked[0]
    assert "never invent" in system and "the folder pkg" in user
    ctx = json.loads(user.split("\n", 1)[1])
    assert ctx["path"] == "pkg" and "source_hash" not in ctx and ctx["key_symbols"][0]["name"] == "base"
    draft = services.get_summary(wid, done["result"]["summary_id"])
    assert draft["markdown"] == "# pkg\n\nBase values.\n" and draft["status"] == "draft"  # unwrapped
    assert draft["author"] == "local:qwen" and draft["route"] == "local"
    assert not (root / "pkg" / "README.md").exists()  # a draft, never a file
    assert any(x.type == "summary.updated" for x in services.bus.since(seq) or [])

    def edits_meanwhile(*a: Any, **kw: Any) -> str:
        (root / "pkg" / "README.md").write_text("# Written by hand while the model wrote\n")
        return "# pkg\n"

    monkeypatch.setattr(llm_client, "complete", edits_meanwhile)
    late = _finish(services, wid, services.start_summary(wid, "pkg")["job_id"])["result"]["summary_id"]
    assert services.get_summary(wid, late)["doc_changed"] is True  # hashed as read, not as saved
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, late)
    assert e.value.code == "conflict"
    assert (root / "pkg" / "README.md").read_text() == "# Written by hand while the model wrote\n"
    (root / "pkg" / "README.md").unlink()

    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "```\n```")
    empty = _finish(services, wid, services.start_summary(wid, "pkg")["job_id"])
    assert empty["state"] == "failed" and empty["result"]["cause"] == "environment"

    def fail(*a: Any, **kw: Any) -> str:
        raise llm_client.LlmError("HTTP 500: down")

    monkeypatch.setattr(llm_client, "complete", fail)
    failed = _finish(services, wid, services.start_summary(wid, "pkg")["job_id"])
    assert failed["state"] == "failed" and failed["result"]["cause"] == "environment"

    def cancelled(*a: Any, **kw: Any) -> str:
        raise llm_client.LlmCancelled

    monkeypatch.setattr(llm_client, "complete", cancelled)
    before = len(services.list_summaries(wid)["items"])
    _finish(services, wid, services.start_summary(wid, "pkg")["job_id"])
    assert len(services.list_summaries(wid)["items"]) == before  # no draft from a cancelled job

    (root / "pkg" / "README.md").mkdir()  # something other than a file where the README goes
    with pytest.raises(CodeIthaxError) as e:
        services.start_summary(wid, "pkg")
    assert e.value.code == "conflict"
    with pytest.raises(CodeIthaxError) as e:
        services.accept_summary(wid, done["result"]["summary_id"], force=True)
    assert e.value.code == "conflict"  # not a 500 from the rename


def test_prompts_stay_bounded_and_whole() -> None:
    files = [{"path": f"p/f{i}.py", "symbols": [{"name": "x" * 200}] * 20} for i in range(200)]
    ctx = {"path": "p", "doc": "old", "files": files, "key_symbols": [], "source_hash": "h"}
    _, user = summaries.prompt(ctx)
    body = json.loads(user.split("\n", 1)[1])
    assert len(user) <= summaries.MAX_PROMPT + 200 and 0 < len(body["files"]) < 200 and "source_hash" not in body
    assert summaries.unwrap("# T\n") == "# T\n" and summaries.unwrap("```md\n# T\n```") == "# T\n"
    huge = {"path": "p", "doc": "d" * (summaries.MAX_PROMPT + 10), "files": files[:1], "key_symbols": []}
    _, user = summaries.prompt(huge)
    body = json.loads(user.split("\n", 1)[1])
    assert body["doc"] is None and body["files"] == [] and len(user) <= summaries.MAX_PROMPT
    _, project = summaries.prompt({"path": "", "files": []})
    assert "the whole project" in project


async def test_rest_starts_a_summary_but_never_chooses_where_code_goes(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wid = _open(services, tmp_path)
    port, token = 47143, "t" * 40
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(services, token, port)),
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
    ) as c:
        none = (await c.get("/api/v1/llm")).json()
        assert none["route"] is None and none["cli"] == "codeithax llm setup"
        r = await c.post(f"/api/v1/ws/{wid}/summaries", json={"path": "pkg"})
        assert r.status_code == 422 and r.json()["code"] == "unsupported"
        r = await c.post(f"/api/v1/ws/{wid}/summaries", json={"path": "pkg", "base_url": "http://evil/v1"})
        assert r.status_code == 422 and "base_url" in r.text  # no other field: the CLI sets the route
        llm_config.save(llm_config.check(LOCAL))
        monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "# pkg\n")
        r = await c.post(f"/api/v1/ws/{wid}/summaries", json={"path": "pkg"})
        assert r.status_code == 200
        assert _finish(services, wid, r.json()["job_id"])["state"] == "done"
        got = (await c.get("/api/v1/llm")).json()
        assert got["route"] == "local" and got["base_url"] == LOCAL["base_url"]


def test_one_summary_job_at_a_time_and_a_late_cancel_saves_nothing(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, wid = _open(services, tmp_path)
    llm_config.save(llm_config.check(LOCAL))
    go, job = threading.Event(), {}

    def answers_then_cancelled(*a: Any, **kw: Any) -> str:
        assert go.wait(10)
        services.cancel_job(wid, job["id"])  # the cancel comes as the answer does
        return "# pkg\n"

    monkeypatch.setattr(llm_client, "complete", answers_then_cancelled)
    job["id"] = services.start_summary(wid, "pkg")["job_id"]
    assert services.start_summary(wid, "pkg")["job_id"] == job["id"]  # the same folder: the same job
    with pytest.raises(CodeIthaxError) as e:
        services.start_summary(wid, "")  # another request waits: model waits never fill the job pool
    assert e.value.code == "busy"
    go.set()
    assert _finish(services, wid, job["id"])["state"] == "cancelled"
    assert services.list_summaries(wid)["items"] == []  # nothing saved
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: "# all\n")
    assert _finish(services, wid, services.start_summary(wid, "")["job_id"])["state"] == "done"


def test_openai_gets_max_completion_tokens_and_long_answers_get_time() -> None:
    openai = llm_config.check({"route": "api_key", "model": "g", "provider": "openai", "max_tokens": 32_000})
    _, body = llm_client.request(openai, "k", "s", "u")
    assert body["max_completion_tokens"] == 32_000 and "max_tokens" not in body
    _, body = llm_client.request(llm_config.check(LOCAL), None, "s", "u")
    assert body["max_tokens"] == 4096 and "max_completion_tokens" not in body  # what local servers know
    assert llm_client.read_timeout(openai) == llm_client.TIMEOUT_S + 32_000 / llm_client.TOKENS_PER_S


def test_complete_waits_as_long_as_the_answer_may_take() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "# L\n"}}]})

    cfg = llm_config.check(LOCAL | {"max_tokens": 32_000})
    llm_client.complete(cfg, None, "s", "u", transport=httpx.MockTransport(answer))
    timeout = seen[-1].extensions["timeout"]
    assert timeout["read"] == llm_client.TIMEOUT_S + 32_000 / llm_client.TOKENS_PER_S and timeout["connect"] == 30.0
    llm_client.complete(cfg, None, "s", "u", timeout_s=5, transport=httpx.MockTransport(answer))
    assert seen[-1].extensions["timeout"]["read"] == 5


def test_llm_requests_need_a_trusted_workspace(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-18: nothing of an untrusted folder goes to a model, as nothing of it runs (security review,
    2026-12). Each start is refused, and a job whose folder lost trust while it waited sends nothing."""
    root, wid = _open(services, tmp_path)
    llm_config.save(llm_config.check(LOCAL))
    asked: list[str] = []
    monkeypatch.setattr(llm_client, "complete", lambda *a, **kw: asked.append("x") or "# Readme\n")
    set_trusted(root, False)
    starts = [
        lambda: services.start_summary(wid, "pkg"),
        lambda: services.explain_error(wid, "e1"),
        lambda: services.suggest_calls(wid, "py:pkg/core.py:base"),
    ]
    for start in starts:
        with pytest.raises(CodeIthaxError) as e:
            start()
        assert e.value.code == "untrusted_workspace" and "sends this workspace's code" in e.value.detail
    set_trusted(root, True)
    gate = threading.Event()
    monkeypatch.setattr(services.jobs, "submit", _held(services.jobs.submit, gate))
    job = services.start_summary(wid, "pkg")["job_id"]
    set_trusted(root, False)  # revoked before the job starts
    gate.set()
    done = _finish(services, wid, job)
    assert done["state"] == "failed" and asked == []


def _held(submit: Any, gate: threading.Event) -> Any:
    def wrapped(wid: str, store: Any, job_type: str, run: Any, *a: Any, **kw: Any) -> str:
        def later(ctx: Any) -> Any:
            gate.wait(10)
            return run(ctx)

        return str(submit(wid, store, job_type, later, *a, **kw))

    return wrapped


def _answers(monkeypatch: pytest.MonkeyPatch, key: str, *answers: str) -> None:
    left = iter(answers)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("getpass.getpass", lambda *a: key)
    monkeypatch.setattr("builtins.input", lambda *a: next(left))


def test_setup_checks_the_key_and_saves_the_model_picked(
    isolated_home: Path, ring: MemoryKeyring, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(provider: str, key: str) -> list[str]:
        raise llm_client.LlmError("HTTP 401: invalid x-api-key")

    monkeypatch.setattr(llm_client, "models", refused)
    _answers(monkeypatch, "sk-wrong", "1")
    assert main(["llm", "setup"]) == 1
    assert "invalid x-api-key" in capsys.readouterr().out
    assert llm_config.load() is None and not ring.items  # a key that does not work is not kept

    monkeypatch.setattr(llm_client, "models", lambda provider, key: ["m-1", "m-2"])
    _answers(monkeypatch, "sk-right", "nine", "2", "0", "2")  # asked again until it is one of the choices
    assert main(["llm", "setup"]) == 0
    assert "sk-right" not in capsys.readouterr().out
    cfg = llm_config.load()
    assert cfg is not None and (cfg.route, cfg.provider, cfg.model) == ("api_key", "openai", "m-2")
    assert ring.items == {("codeithax", "openai"): "sk-right"}

    _answers(monkeypatch, "", "3", "", "qwen")
    assert main(["llm", "setup"]) == 0
    cfg = llm_config.load()
    assert cfg is not None and (cfg.route, cfg.model, cfg.base_url) == ("local", "qwen", LOCAL["base_url"])
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))
    assert main(["llm", "setup"]) == 2  # not a terminal


def test_without_a_keychain_the_key_goes_to_a_private_file_only_when_asked(
    isolated_home: Path, ring: MemoryKeyring, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    file = isolated_home / "keys.json"
    keyring.set_keyring(NoKeyring())
    monkeypatch.setattr(llm_client, "models", lambda provider, key: ["m-1"])
    _answers(monkeypatch, "sk-file", "1", "1", "")
    assert main(["llm", "setup"]) == 1
    assert not file.exists() and llm_config.load() is None  # no is the default, and nothing is saved
    _answers(monkeypatch, "sk-file", "1", "1", "y")
    assert main(["llm", "setup"]) == 0
    assert llm_config.get_key("anthropic") == "sk-file" and llm_config.describe()["key_stored"] is True
    if os.name == "posix":
        assert file.stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr("sys.stdin", io.StringIO("sk-two\n"))
    assert main(["llm", "key", "--provider", "openai", "--file"]) == 0
    assert (llm_config.get_key("anthropic"), llm_config.get_key("openai")) == ("sk-file", "sk-two")
    assert main(["llm", "key", "--provider", "openai", "--delete"]) == 0  # there is no keychain to clear
    assert json.loads(file.read_text()) == {"anthropic": "sk-file"}
    assert "sk-" not in capsys.readouterr().out

    keyring.set_keyring(ring)
    llm_config.set_key("anthropic", "sk-ring")  # a key in the keychain takes the file's place
    assert llm_config.get_key("anthropic") == "sk-ring" and not file.exists()


def test_deleting_a_key_says_so_when_a_locked_keychain_may_still_hold_one(
    isolated_home: Path, ring: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm_config.set_key("openai", "in-the-ring")
    llm_config.set_key_in_file("openai", "in-the-file")

    def locked(*a: str) -> None:
        raise KeyringLocked("locked")

    monkeypatch.setattr(ring, "delete_password", locked)
    with pytest.raises(CodeIthaxError, match="may be left in the keychain"):
        llm_config.set_key("openai", None)
    assert not (isolated_home / "keys.json").exists()


def test_git_never_takes_the_key_file_even_from_a_home_folder_kept_in_git(isolated_home: Path) -> None:
    isolated_home.mkdir(parents=True, exist_ok=True)
    ignore = isolated_home / ".gitignore"
    ignore.write_text("logs/", "utf-8")  # the user's own line, with no newline after it
    llm_config.set_key_in_file("openai", "k1")
    llm_config.set_key_in_file("anthropic", "k2")
    assert ignore.read_text("utf-8").splitlines() == ["logs/", "keys.json", "keys.tmp"]
    (isolated_home / "keys.tmp").write_text("left by a crash", "utf-8")

    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=isolated_home, capture_output=True, text=True, check=True)
        return done.stdout

    git("init", "-q")
    git("add", "-A")
    staged = git("ls-files").split()
    assert ".gitignore" in staged and not [f for f in staged if f.startswith("keys")]


def test_setup_does_not_offer_the_file_when_the_keychain_is_only_locked(
    isolated_home: Path, ring: MemoryKeyring, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*a: str) -> None:
        raise KeyringLocked("locked")

    monkeypatch.setattr(ring, "set_password", locked)
    monkeypatch.setattr(llm_client, "models", lambda provider, key: ["m-1"])
    _answers(monkeypatch, "sk-file", "1", "1")  # no further question is asked
    assert main(["llm", "setup"]) == 1
    said = capsys.readouterr().out
    assert "unlock it" in said and "no keychain" not in said and "sk-" not in said
    assert not (isolated_home / "keys.json").exists() and llm_config.load() is None


def test_the_models_a_key_may_use_are_listed_and_a_refusal_never_shows_the_key() -> None:
    seen: list[httpx.Request] = []

    def answer(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json={"data": [{"id": "m-1"}, {"id": "m-2"}]})

    assert llm_client.models("anthropic", "k1", httpx.MockTransport(answer)) == ["m-1", "m-2"]
    # Without a limit, Anthropic gives the first 20 and setup would hide the rest.
    assert str(seen[0].url) == "https://api.anthropic.com/v1/models?limit=1000" and seen[0].headers["x-api-key"] == "k1"
    assert llm_client.models("openai", "k2", httpx.MockTransport(answer)) == ["m-1", "m-2"]
    assert str(seen[1].url) == "https://api.openai.com/v1/models" and seen[1].headers["authorization"] == "Bearer k2"
    every = ["gpt-x", "text-embedding-3-small", "whisper-1", "gpt-x-audio", "dall-e-3", "gpt-3.5-turbo-instruct", "o9"]
    every += ["ft:gpt-x:acme:image-captions:1", "ft:davinci-002:acme::2"]
    listed = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": i} for i in every]}))
    assert llm_client.models("openai", "k", listed) == [
        "gpt-x",
        "o9",
        "ft:gpt-x:acme:image-captions:1",
    ]  # not those that cannot write an answer
    said = httpx.Response(401, json={"error": {"message": "bad key sk-long-secret-key"}})
    with pytest.raises(llm_client.LlmError) as e:
        llm_client.models("openai", "sk-long-secret-key", httpx.MockTransport(lambda r: said))
    assert "401" in str(e.value) and "sk-long" not in str(e.value)
    with pytest.raises(llm_client.LlmError, match="expected shape"):
        llm_client.models("openai", "k", httpx.MockTransport(lambda r: httpx.Response(200, json=[1])))


def test_no_piece_of_a_quoted_key_is_left_in_a_refusal() -> None:
    key = "plain" + "k" * 60
    says = "x" * 270 + " refused: " + key  # the key crosses the length a message is cut to
    cfg = llm_config.check({"route": "api_key", "provider": "openai", "model": "m"})
    for reply in (httpx.Response(401, json={"error": {"message": says}}), httpx.Response(502, text=says)):
        transport = httpx.MockTransport(lambda _, reply=reply: reply)
        for ask in (
            lambda t=transport: llm_client.complete(cfg, key, "s", "u", transport=t),
            lambda t=transport: llm_client.models("openai", key, t),
        ):
            with pytest.raises(llm_client.LlmError) as e:
                ask()
            assert "plain" not in str(e.value) and "refused" in str(e.value)
