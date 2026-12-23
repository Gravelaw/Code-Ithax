"""Sign in with ChatGPT, OpenAI's way for an open-source app on the user's machine to use the user's own plan
(ADR-95; https://developers.openai.com/siwc/token-sharing-open-source). The browser signs in at OpenAI and
comes back to a listener on 127.0.0.1; Code-Ithax never sees a password. Only the CLI signs in or out.

Nothing here logs a token, a code or an authorization URL. Errors name OpenAI's error code, never its body.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from codeithax.core import chatgpt_account as account
from codeithax.llm.client import LlmError

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
NEW_CLIENT = "dynamic_agent_client"  # asks OpenAI to register this app for the user; never a client ID to keep
CALLBACK = "/auth/callback"
SCOPE = f"openid profile email offline_access resource.invoke {account.PLAN_SCOPE}"
SIGN_IN_S = 600.0
EARLY_S = 120  # refresh this long before the access token ends
#: Refresh errors after which the saved tokens will never work again.
_SPENT = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}
SIGN_IN_AGAIN = "the ChatGPT sign-in has ended; run `codeithax llm login` again"


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(timeout=30.0, transport=transport)


def _send(client: httpx.Client, method: str, url: str, **kw: Any) -> httpx.Response:
    try:
        return client.request(method, url, **kw)
    except httpx.HTTPError as e:
        raise LlmError(f"OpenAI could not be reached: {type(e).__name__}") from e


def _json(r: httpx.Response) -> dict[str, Any]:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _code(r: httpx.Response) -> str:
    """The error code of a refusal, from either shape OpenAI uses."""
    err = _json(r).get("error")
    code = err.get("code") or err.get("type") if isinstance(err, dict) else err
    return str(code)[:80] if code else f"HTTP {r.status_code}"


class _Listener(HTTPServer):
    """Takes one answer, the one with this attempt's ``state``; anything else is refused and waited past."""

    allow_reuse_address = False
    answer: dict[str, str] | None = None

    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.state = state
        self.timeout = 0.5

    def wait(self, seconds: float) -> dict[str, str]:
        deadline = time.monotonic() + seconds
        while self.answer is None:
            if time.monotonic() > deadline:
                raise LlmError("nobody signed in within ten minutes; run `codeithax llm login` again")
            self.handle_request()
        return self.answer


class _Handler(BaseHTTPRequestHandler):
    server: _Listener
    timeout = 5  # a connection that says nothing does not hold the listener

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        given = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path != CALLBACK:
            return self._page(404, "Not found.")
        if not hmac.compare_digest(given.get("state", "").encode(), self.server.state.encode()):
            return self._page(400, "This is not the sign-in Code-Ithax is waiting for.")
        self.server.answer = given
        self._page(200, "Code-Ithax has the answer. Close this tab and go back to the terminal.")

    def _page(self, status: int, text: str) -> None:
        body = f"<!doctype html><meta charset=utf-8><title>Code-Ithax</title><p>{text}</p>".encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """The request line holds the code: it is never printed."""


def _identity(client: httpx.Client, token: Any, client_id: str, nonce: str) -> dict[str, Any]:
    """The checked claims of an ID token: OpenAI's signature, issuer, this client, not expired, this attempt."""
    keys = _json(_send(client, "GET", JWKS_URL))
    try:
        kid = jwt.get_unverified_header(str(token)).get("kid")
        key = next(k for k in jwt.PyJWKSet.from_dict(keys).keys if k.key_id == kid)
        claims: dict[str, Any] = jwt.decode(
            str(token),
            key.key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=ISSUER,
            leeway=60,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except (jwt.PyJWTError, StopIteration) as e:
        raise LlmError(f"the sign-in did not check: {type(e).__name__}") from e
    if not hmac.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise LlmError("the sign-in did not check: it answers another attempt")
    return claims


def _with_tokens(record: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """The record with a token response's credentials, replaced together."""
    if not data.get("access_token") or not (data.get("refresh_token") or record.get("refresh_token")):
        raise LlmError("OpenAI's answer held no usable sign-in")
    try:
        lasts = float(data.get("expires_in", 3600))
    except (TypeError, ValueError):
        lasts = 3600.0
    scopes = str(data["scope"]).split() if data.get("scope") else record.get("scopes", [])
    return record | {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or record["refresh_token"],
        "expires_at": time.time() + lasts,
        "scopes": scopes,
    }


def login(
    say: Callable[[str], None],
    new_account: bool = False,
    open_browser: Callable[[str], Any] = webbrowser.open,
    wait_s: float = SIGN_IN_S,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Sign in through the browser and keep the account. The account saved before is kept until the new
    sign-in has checked. The result may lack the plan's permission: see ``account.usable``."""
    host = account.host_id()
    before = account.load()
    known = None if new_account else before.get("client_id")
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with _Listener(state) as listener, _client(transport) as client:
        redirect = f"http://127.0.0.1:{listener.server_port}{CALLBACK}"
        query = {
            "client_id": known or NEW_CLIENT,
            "ext_agent_host_id": host,
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPE,
            "resource": RESOURCE,
            "state": state,
            "nonce": nonce,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
        if not known:
            query["agent_name_hint"] = "Code-Ithax"
        elif before.get("email"):
            query["login_hint"] = str(before["email"])
        if known and before.get("refresh_token") and not account.usable(before):
            query["prompt"] = "consent"  # signed in without the plan: ask for it again
        url = f"{AUTHORIZE_URL}?{urlencode(query)}"
        say("Continue with ChatGPT in your browser. If it did not open, open this address on this computer:")
        say(url)
        open_browser(url)
        answer = listener.wait(wait_s)
        if answer.get("iss", ISSUER) != ISSUER:
            raise LlmError("the sign-in did not check: it came from another issuer")
        if error := answer.get("error"):
            declined = error == "access_denied"
            raise LlmError("the sign-in was declined" if declined else f"OpenAI refused the sign-in: {error[:80]}")
        client_id = answer.get("client_id") or known
        if not client_id or client_id == NEW_CLIENT or (known and client_id != known) or not answer.get("code"):
            raise LlmError("OpenAI's answer to the sign-in was incomplete; run `codeithax llm login` again")
        form = {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": answer["code"],
            "code_verifier": verifier,
            "redirect_uri": redirect,
            "resource": RESOURCE,
        }
        r = _send(client, "POST", TOKEN_URL, data=form)
        if not r.is_success:
            raise LlmError(f"OpenAI refused the sign-in: {_code(r)}")
        data = _json(r)
        claims = _identity(client, data.get("id_token"), client_id, nonce)
        if known and before.get("subject") not in (None, claims["sub"]):
            _revoke(client, client_id, str(data.get("refresh_token")))  # it is dropped here: leave no session open
            raise LlmError("that is another ChatGPT account; add --new-account to use it")
        who = {"host_id": host, "client_id": client_id, "subject": claims["sub"], "email": claims.get("email")}
        record = _with_tokens(who, data)
        with account.locked():
            old = account.load().get("refresh_token")
            account.save(record)
        other = before.get("client_id") != client_id
        if old and other and not _revoke(client, str(before.get("client_id")), old):
            say("OpenAI did not confirm that the other account is signed out: disconnect Code-Ithax in its settings.")
    return record


def access_token(transport: httpx.BaseTransport | None = None) -> str:
    """A token good for one request to the plan's route, renewed when it is about to end. One process renews
    at a time, since each refresh token works once. A failure that may pass keeps the sign-in."""
    with account.locked():
        record = account.load()
        if not account.usable(record):
            raise LlmError(SIGN_IN_AGAIN)
        if record.get("access_token") and float(record.get("expires_at") or 0) - EARLY_S > time.time():
            return str(record["access_token"])
        form = {
            "grant_type": "refresh_token",
            "client_id": record.get("client_id"),
            "refresh_token": record["refresh_token"],
            "resource": RESOURCE,
        }
        with _client(transport) as client:
            r = _send(client, "POST", TOKEN_URL, data=form)
        if not r.is_success:
            code = _code(r)
            if code in _SPENT:
                account.save(account.signed_out(record))
                raise LlmError(SIGN_IN_AGAIN)
            raise LlmError(f"OpenAI did not renew the ChatGPT sign-in: {code}")
        record = _with_tokens(record, _json(r))
        account.save(record)
        if not account.usable(record):
            raise LlmError("Code-Ithax may no longer use your ChatGPT plan; run `codeithax llm login` to allow it")
        return str(record["access_token"])


def _revoke(client: httpx.Client, client_id: str, token: str) -> bool:
    form = {"token": token, "token_type_hint": "refresh_token", "client_id": client_id}
    for pause in (0.5, 1.0, None):
        try:
            r = client.post(REVOKE_URL, data=form)
            if r.status_code < 500:
                return r.is_success
        except httpx.HTTPError:
            pass
        if pause:
            time.sleep(pause)
    return False


def logout(transport: httpx.BaseTransport | None = None) -> bool:
    """End the sign-in here and at OpenAI; False when OpenAI did not confirm it."""
    with account.locked():
        record = account.load()
        token = record.get("refresh_token")
        with _client(transport) as client:
            confirmed = not token or _revoke(client, str(record.get("client_id")), str(token))
        if token:
            account.save(account.signed_out(record))
        return confirmed


def models(transport: httpx.BaseTransport | None = None) -> list[dict[str, str]]:
    """The models the signed-in account may use, in OpenAI's order."""
    headers = {"authorization": f"Bearer {access_token(transport)}"}
    with _client(transport) as client:
        r = _send(client, "GET", f"{RESOURCE}/models", headers=headers)
    if not r.is_success:
        raise LlmError(f"OpenAI did not list the models: {_code(r)}")
    listed = [m for m in _json(r).get("models") or [] if isinstance(m, dict) and m.get("visibility") == "list"]
    return [{"slug": str(m["slug"]), "name": str(m.get("display_name") or m["slug"])} for m in listed if m.get("slug")]
