"""The ChatGPT plan as an LLM route (DOC-07, ADR-95): sign-in through the browser, the saved account, its
renewal and end, the streamed answer, and the commands. OpenAI is a stand-in that signs real ID tokens."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from codeithax.cli import main
from codeithax.core import chatgpt_account as account
from codeithax.core import llm_config
from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.llm import chatgpt
from codeithax.llm import client as llm_client
from codeithax.services.core import Services

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ALL = chatgpt.SCOPE
SUBSCRIPTION = {"route": "subscription", "provider": "chatgpt", "model": "gpt-x"}


class OpenAI:
    """Both sides of the sign-in: the browser's visit (``browse``) and OpenAI's endpoints (``transport``)."""

    def __init__(self) -> None:
        self.asked: dict[str, str] = {}
        self.forms: list[dict[str, str]] = []
        self.claims: dict[str, Any] = {}
        self.signer = KEY
        self.scope = ALL
        self.issued = "oaiapp_1"
        self.refresh: Callable[[], httpx.Response] | None = None
        self.revoke_status = 200
        self.extra: dict[str, str] = {}
        self.pages: list[int] = []
        self.count = 0
        self.transport = httpx.MockTransport(self.answer)

    def browse(self, url: str) -> None:
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://auth.openai.com/api/accounts/authorize"
        self.asked = {k: v[0] for k, v in parse_qs(parts.query).items()}
        back = {"code": "the-code", "state": self.asked["state"]}
        if self.asked["client_id"] == "dynamic_agent_client":
            back["client_id"] = self.issued
        back |= self.extra

        def visit() -> None:
            here = self.asked["redirect_uri"]
            with httpx.Client(trust_env=False) as c:
                self.pages.append(c.get(here.replace("/auth/callback", "/favicon.ico")).status_code)
                self.pages.append(c.get(here, params={"code": "evil", "state": "é"}).status_code)
                self.pages.append(c.get(here, params=back).status_code)

        threading.Thread(target=visit, daemon=True).start()

    def answer(self, r: httpx.Request) -> httpx.Response:
        url = str(r.url)
        if url == chatgpt.JWKS_URL:
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())) | {"kid": "k1", "use": "sig"}
            return httpx.Response(200, json={"keys": [jwk]})
        if url == "https://api.openai.com/v1/models":
            assert r.headers["authorization"].startswith("Bearer access-")
            rows = [{"slug": "gpt-hidden", "visibility": "hide"}, {"slug": "gpt-x", "visibility": "list"}]
            return httpx.Response(200, json={"models": [*rows, {"slug": "gpt-y", "visibility": "list"}]})
        form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
        self.forms.append(form)
        if url == chatgpt.REVOKE_URL:
            return httpx.Response(self.revoke_status)
        assert url == chatgpt.TOKEN_URL
        if form["grant_type"] == "refresh_token" and self.refresh:
            return self.refresh()
        self.count += 1
        out: dict[str, Any] = {"access_token": f"access-{self.count}", "refresh_token": f"refresh-{self.count}"}
        out |= {"expires_in": 3600, "scope": self.scope}
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == self.asked["code_challenge"]
            assert form["redirect_uri"] == self.asked["redirect_uri"] and form["code"] == "the-code"
            now = int(time.time())
            claims = {"iss": "https://auth.openai.com", "aud": form["client_id"], "sub": "user-1", "iat": now}
            claims |= {"exp": now + 600, "nonce": self.asked["nonce"], "email": "a@example.com"} | self.claims
            out["id_token"] = jwt.encode(claims, self.signer, algorithm="RS256", headers={"kid": "k1"})
        return httpx.Response(200, json=out)

    def login(self, say: Callable[[str], Any] = lambda _: None, **kw: Any) -> dict[str, Any]:
        return chatgpt.login(say, open_browser=self.browse, wait_s=10, transport=self.transport, **kw)


@pytest.fixture
def openai(isolated_home: Path) -> Iterator[OpenAI]:
    yield OpenAI()


def _expire() -> None:
    account.save(account.load() | {"expires_at": time.time() + 60})  # inside the margin: about to end


def test_signing_in_registers_once_and_keeps_the_account(openai: OpenAI, isolated_home: Path) -> None:
    record = openai.login()
    first = dict(openai.asked)
    assert openai.pages == [404, 400, 200]  # a stray visit or a wrong state neither ends nor answers the sign-in
    assert first["client_id"] == "dynamic_agent_client" and first["agent_name_hint"] == "Code-Ithax"
    assert first["scope"].split() == ALL.split() and first["resource"] == "https://api.openai.com/v1"
    assert first["redirect_uri"].startswith("http://127.0.0.1:") and first["code_challenge_method"] == "S256"
    assert first["ext_agent_host_id"].startswith("urn:uuid:")
    assert openai.forms[0]["client_id"] == "oaiapp_1"  # the issued ID, never the entry point's
    assert account.usable(record) and account.load() == record
    assert (record["email"], record["subject"]) == ("a@example.com", "user-1") and "id_token" not in record
    if os.name == "posix":
        assert (isolated_home / "chatgpt.json").stat().st_mode & 0o777 == 0o600

    openai.login()  # again: the same registration and machine, and no name to choose
    assert openai.asked["client_id"] == "oaiapp_1" and openai.asked["login_hint"] == "a@example.com"
    assert "agent_name_hint" not in openai.asked and "prompt" not in openai.asked
    assert openai.asked["ext_agent_host_id"] == first["ext_agent_host_id"]
    assert openai.asked["state"] != first["state"] and openai.asked["nonce"] != first["nonce"]


@pytest.mark.parametrize(
    "claims", [{"aud": "someone-else"}, {"iss": "https://evil"}, {"nonce": "old"}, {"exp": 1000}, {"sub": None}]
)
def test_a_sign_in_that_does_not_check_saves_nothing(openai: OpenAI, claims: dict[str, Any]) -> None:
    openai.claims = claims
    with pytest.raises(llm_client.LlmError, match="did not check"):
        openai.login()
    assert not account.usable(account.load())


def test_a_forged_or_wrong_answer_saves_nothing(openai: OpenAI) -> None:
    openai.signer = OTHER_KEY
    with pytest.raises(llm_client.LlmError, match="did not check"):
        openai.login()
    openai.signer = KEY
    for extra, said in [
        ({"error": "access_denied"}, "declined"),
        ({"iss": "https://evil"}, "another issuer"),
        ({"client_id": "dynamic_agent_client"}, "incomplete"),
    ]:
        openai.extra = extra
        with pytest.raises(llm_client.LlmError, match=said):
            openai.login()
    assert not account.usable(account.load())
    with pytest.raises(llm_client.LlmError, match="nobody signed in"):
        chatgpt.login(lambda _: None, open_browser=lambda _: None, wait_s=0.1, transport=openai.transport)


def test_another_account_is_refused_unless_asked_for(openai: OpenAI, monkeypatch: pytest.MonkeyPatch) -> None:
    openai.login()
    openai.claims = {"sub": "user-2"}
    with pytest.raises(llm_client.LlmError, match="--new-account"):
        openai.login()
    # The refused account's new session is ended, not left open.
    assert openai.forms[-1] == {"token": "refresh-2", "token_type_hint": "refresh_token", "client_id": "oaiapp_1"}
    openai.extra = {"client_id": "oaiapp_other"}  # nor may the answer swap the registration
    with pytest.raises(llm_client.LlmError, match="incomplete"):
        openai.login()
    assert account.load()["subject"] == "user-1" and account.load()["access_token"] == "access-1"
    openai.extra, openai.issued = {}, "oaiapp_2"
    openai.revoke_status = 503
    monkeypatch.setattr(chatgpt.time, "sleep", lambda _: None)
    said: list[str] = []
    openai.login(said.append, new_account=True)
    assert "did not confirm that the other account is signed out" in said[-1]
    assert (account.load()["subject"], account.load()["client_id"]) == ("user-2", "oaiapp_2")
    assert openai.forms[-1] == {"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": "oaiapp_1"}


def test_a_sign_in_without_the_plan_is_kept_but_not_used(openai: OpenAI) -> None:
    openai.scope = "openid profile email offline_access"
    assert not account.usable(openai.login())
    llm_config.save(llm_config.check(SUBSCRIPTION))
    assert llm_config.describe()["signed_in"] is False
    with pytest.raises(llm_client.LlmError):
        chatgpt.access_token(openai.transport)
    openai.scope = ALL
    assert account.usable(openai.login()) and openai.asked["prompt"] == "consent"


def test_a_token_is_renewed_once_and_a_passing_failure_keeps_the_sign_in(openai: OpenAI) -> None:
    openai.login()
    assert chatgpt.access_token(openai.transport) == "access-1" and len(openai.forms) == 1  # still good
    _expire()
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(chatgpt.access_token(openai.transport))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert got == ["access-2"] * 4 and len(openai.forms) == 2  # each refresh token is spent once
    form = {"grant_type": "refresh_token", "client_id": "oaiapp_1", "refresh_token": "refresh-1"}
    assert openai.forms[1] == form | {"resource": "https://api.openai.com/v1"}
    assert account.load()["refresh_token"] == "refresh-2"

    _expire()
    openai.refresh = lambda: httpx.Response(503, json={"error": {"code": "server_error"}})
    with pytest.raises(llm_client.LlmError, match="server_error"):
        chatgpt.access_token(openai.transport)
    assert account.usable(account.load())
    openai.refresh = lambda: httpx.Response(400, json={"error": "invalid_grant"})
    with pytest.raises(llm_client.LlmError, match="has ended"):
        chatgpt.access_token(openai.transport)
    left = account.load()
    assert not account.usable(left) and "refresh_token" not in left and left["client_id"] == "oaiapp_1"


def test_signing_out_ends_the_session_and_keeps_the_registration(
    openai: OpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chatgpt.time, "sleep", lambda _: None)
    openai.login()
    assert chatgpt.logout(openai.transport) is True
    assert openai.forms[-1] == {"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": "oaiapp_1"}
    left = account.load()
    assert set(left) == {"host_id", "client_id", "subject", "email"}
    openai.login()
    openai.revoke_status = 503
    assert chatgpt.logout(openai.transport) is False and not account.usable(account.load())


def _sse(*events: dict[str, Any]) -> httpx.Response:
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def _delta(text: str) -> dict[str, Any]:
    return {"type": "response.output_text.delta", "delta": text}


def test_the_plan_answers_as_a_stream_and_only_a_complete_one_counts() -> None:
    cfg = llm_config.check(SUBSCRIPTION)
    seen: list[httpx.Request] = []

    def ask(reply: httpx.Response) -> str:
        def answer(r: httpx.Request) -> httpx.Response:
            seen.append(r)
            return reply

        return llm_client.complete(cfg, "tok", "sys", "usr", transport=httpx.MockTransport(answer))

    assert ask(_sse(_delta("# A"), _delta("\nb"), {"type": "response.completed", "response": {}})) == "# A\nb"
    assert str(seen[0].url) == "https://api.openai.com/v1/responses"
    assert seen[0].headers["authorization"] == "Bearer tok"
    assert json.loads(seen[0].content) == {
        "model": "gpt-x", "instructions": "sys", "input": [{"role": "user", "content": "usr"}],
        "store": False, "stream": True,
    }  # fmt: skip
    limit = {"code": "subscription_sharing_usage_limit_exceeded", "message": "raw"}
    refused = [
        (_sse(_delta("half")), "stopped before it was complete"),
        (_sse(_delta("half"), {"type": "response.failed", "response": {"error": limit}}), "limit is reached"),
        (_sse({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "cap"}}}), "short: cap"),
        (_sse({"type": "error", "code": "x", "message": "bad thing"}), "bad thing"),
        (_sse({"type": "response.completed", "response": {}}), "was empty"),
        (httpx.Response(200, text="data: nope\n\n"), "not JSON"),
        (httpx.Response(429, json={"error": limit}), r"HTTP 429: .*chatgpt\.com/settings/usage"),
        (httpx.Response(401, json={"error": {"message": "wrong: tok"}}), r"HTTP 401: wrong: \[redacted\]$"),
        (httpx.Response(403, json={"detail": "not in this region"}), "HTTP 403: not in this region"),
    ]
    for reply, said in refused:
        with pytest.raises(llm_client.LlmError, match=said):
            ask(reply)
    done = llm_client._events(["data: [DONE]", "", 'data: {"type":', 'data: "x"}', ""], time.monotonic() + 9)
    assert list(done) == [{"type": "x"}]
    with pytest.raises(llm_client.LlmError, match="too long"):
        llm_client.streamed_text([": keepalive"], time.monotonic() - 1)  # no event at all


@pytest.mark.parametrize("key", ["eyJ" + "a" * 500 + ".eyJ" + "b" * 500 + "." + "c" * 300, "plain" + "k" * 60])
def test_no_piece_of_a_quoted_key_is_left_in_an_error(key: str) -> None:
    says = "x" * 270 + " refused: " + key  # the key crosses the length a message is cut to
    plan = llm_config.check(SUBSCRIPTION)
    hosted = llm_config.check({"route": "api_key", "provider": "openai", "model": "m"})
    replies = [
        (plan, httpx.Response(401, json={"error": {"message": says}})),
        (plan, _sse({"type": "error", "message": says})),
        (plan, _sse({"type": "response.failed", "response": {"error": {"message": says}}})),
        (hosted, httpx.Response(401, json={"error": {"message": says}})),
        (hosted, httpx.Response(502, text=says)),
    ]
    for cfg, reply in replies:
        transport = httpx.MockTransport(lambda _, reply=reply: reply)
        with pytest.raises(llm_client.LlmError) as e:
            llm_client.complete(cfg, None, "s", "u", transport=transport, get_key=lambda: key)
        assert key[:8] not in str(e.value) and "refused" in str(e.value)


def test_a_cancel_does_not_wait_for_the_sign_in() -> None:
    gate, sent = threading.Event(), []
    transport = httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200))
    start = time.monotonic()
    with pytest.raises(llm_client.LlmCancelled):
        llm_client.complete(
            llm_config.check(SUBSCRIPTION), None, "s", "u", lambda: True, transport=transport,
            get_key=lambda: "k" if gate.wait(10) else "",
        )  # fmt: skip
    assert time.monotonic() - start < 3
    gate.set()
    for t in threading.enumerate():
        if t.name == "codeithax-llm":
            t.join(5)
    assert sent == []  # nothing leaves after the cancel


def test_the_commands_sign_in_and_set_the_route(
    openai: OpenAI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    real, models, logout = chatgpt.login, chatgpt.models, chatgpt.logout
    monkeypatch.setattr(
        chatgpt, "login", lambda say, **kw: real(say, open_browser=openai.browse, transport=openai.transport, **kw)
    )
    monkeypatch.setattr(chatgpt, "models", lambda: models(openai.transport))
    monkeypatch.setattr(chatgpt, "logout", lambda: logout(openai.transport))
    openai.scope = "openid"
    assert main(["llm", "login"]) == 1 and llm_config.load() is None  # no plan: no route is set
    assert "without permission to use your ChatGPT plan" in capsys.readouterr().out
    openai.scope = ALL
    assert main(["llm", "login"]) == 0
    said = capsys.readouterr().out
    assert "You're using your ChatGPT plan, as a@example.com, with the model gpt-x." in said  # the first one listed
    assert "https://chatgpt.com/settings/usage" in said and "access-" not in said and "refresh-" not in said
    assert llm_config.load() == llm_config.check(SUBSCRIPTION)
    assert "access-" not in (isolated_home / "llm.json").read_text()
    assert main(["llm", "models"]) == 0 and capsys.readouterr().out.split() == ["gpt-x", "gpt-x", "gpt-y", "gpt-y"]
    assert main(["llm", "login", "--model", "gpt-y"]) == 0
    assert llm_config.describe() == SUBSCRIPTION | {
        "model": "gpt-y", "max_tokens": 4096, "cli": "codeithax llm set", "signed_in": True,
    }  # fmt: skip
    capsys.readouterr()

    def down() -> list[dict[str, str]]:
        raise llm_client.LlmError("HTTP 503: down")

    monkeypatch.setattr(chatgpt, "models", down)
    assert main(["llm", "login", "--model", "gpt-z"]) == 0  # named: the list is not needed
    assert llm_config.describe()["model"] == "gpt-z"
    capsys.readouterr()
    assert main(["llm", "login"]) == 1
    said = capsys.readouterr().out
    assert "Signed in as a@example.com" in said and "HTTP 503" in said and "--model NAME" in said
    monkeypatch.setattr(chatgpt, "models", lambda: models(openai.transport))
    assert main(["llm", "logout"]) == 0 and "Signed out of ChatGPT." in capsys.readouterr().out
    assert llm_config.describe()["signed_in"] is False
    assert main(["llm", "models"]) == 1 and "codeithax llm login" in capsys.readouterr().out
    assert main(["llm", "set", "--route", "subscription", "--provider", "anthropic", "--model", "m"]) == 2


def test_a_summary_uses_the_plan_and_says_when_signed_out(
    openai: OpenAI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "p" / "pkg").mkdir(parents=True)
    (tmp_path / "p" / "pkg" / "core.py").write_text("def base():\n    return 1\n")
    set_trusted(tmp_path / "p", True)
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(tmp_path / "p")["id"])
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
        llm_config.save(llm_config.check(SUBSCRIPTION))
        with pytest.raises(CodeIthaxError) as e:
            services.start_summary(wid, "pkg")
        assert e.value.code == "unsupported" and "codeithax llm login" in e.value.detail
        openai.login()
        keys: list[Any] = []
        monkeypatch.setattr(llm_client, "complete", lambda *a, get_key, **kw: keys.append(get_key()) or "# pkg\n")
        job = services.start_summary(wid, "pkg")["job_id"]
        services.jobs.wait(job, timeout=60)
        result = services.job_status(wid, job)["result"]
        draft = services.get_summary(wid, result["summary_id"])
        assert keys == ["access-1"] and (draft["author"], draft["route"]) == ("chatgpt:gpt-x", "subscription")
    finally:
        services.close()


def test_only_openais_errors_are_put_in_openais_words() -> None:
    def said(cfg: dict[str, Any]) -> str:
        refusal = httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": "LM Studio wants a token"}})
        with pytest.raises(llm_client.LlmError) as e:
            llm_client.complete(
                llm_config.check(cfg), "k-1", "s", "u", transport=httpx.MockTransport(lambda _: refusal)
            )
        return str(e.value)

    local = {"route": "local", "model": "m", "base_url": "http://127.0.0.1:1234/v1"}
    assert said(local) == "HTTP 401: LM Studio wants a token"
    for hosted in (SUBSCRIPTION, {"route": "api_key", "provider": "openai", "model": "m"}):
        assert "OpenAI did not accept the key" in said(hosted)
