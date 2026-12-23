"""One request to the LLM the user set up (DOC-07, ADR-75, ADR-95): the user's ChatGPT plan (OpenAI
Responses, streamed), a hosted provider with the user's API key (Anthropic Messages, OpenAI chat
completions), or an OpenAI-compatible server on this machine (Ollama, LM Studio, llama.cpp). It sends what
it is given and returns the text; it never logs the key or the text.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import httpx

from codeithax.core.errors import CodeIthaxError
from codeithax.core.llm_config import LlmConfig
from codeithax.core.logging import redact

TIMEOUT_S = 180.0  # the least time an answer may take
TOKENS_PER_S = 20  # a slow model's rate: an answer of max_tokens may take max_tokens / 20 s more
STREAM_S = 1800.0  # the longest a streamed answer may take in all
POLL_S = 0.2
USAGE_URL = "https://chatgpt.com/settings/usage"
ANTHROPIC_VERSION = "2023-06-01"


class LlmError(Exception):
    """The provider could not be reached or refused the request; the message names why, never the key."""


#: What refusals of a ChatGPT plan, and of a key, mean for the user, by OpenAI's error code.
_KNOWN_ERRORS = {
    "subscription_sharing_usage_limit_exceeded": f"your ChatGPT plan's limit is reached; see {USAGE_URL}",
    "subscription_sharing_user_not_eligible": "this ChatGPT account or workspace may not use its plan in other apps",
    "subscription_sharing_usage_unavailable": "OpenAI could not check your ChatGPT plan's usage; try again later",
    "subscription_sharing_user_unavailable": "OpenAI could not check your ChatGPT account; try again later",
    "invalid_api_key": "OpenAI did not accept the key or sign-in",
    "subscription_sharing_invalid_user": "OpenAI did not accept the sign-in; run `codeithax llm login` again",
}


class LlmCancelled(Exception):
    pass


def request(cfg: LlmConfig, key: str | None, system: str, user: str) -> tuple[dict[str, str], dict[str, Any]]:
    """The headers and JSON body for one completion."""
    headers = {"content-type": "application/json"}
    if cfg.route == "api_key" and cfg.provider == "anthropic":
        headers |= {"x-api-key": str(key), "anthropic-version": ANTHROPIC_VERSION}
        body: dict[str, Any] = {
            "model": cfg.model,
            "max_tokens": cfg.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        return headers, body
    if key:
        headers["authorization"] = f"Bearer {key}"
    if cfg.route == "subscription":  # the plan's route takes no length limit and only streams (ADR-95)
        return headers, {
            "model": cfg.model,
            "instructions": system,
            "input": [{"role": "user", "content": user}],
            "store": False,
            "stream": True,
        }
    # OpenAI's own API wants max_completion_tokens (its reasoning models refuse max_tokens); local
    # OpenAI-compatible servers know max_tokens.
    limit = "max_completion_tokens" if cfg.provider == "openai" else "max_tokens"
    body = {
        "model": cfg.model,
        limit: cfg.max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    return headers, body


def read_timeout(cfg: LlmConfig) -> float:
    """How long to wait for a whole answer: the server sends nothing until it is written, so the wait
    grows with max_tokens. A cancel ends it sooner."""
    return TIMEOUT_S + cfg.max_tokens / TOKENS_PER_S


def text_of(cfg: LlmConfig, data: Any) -> str:
    """The answer's text, from either response shape."""
    try:
        if cfg.route == "api_key" and cfg.provider == "anthropic":
            parts = [b["text"] for b in data["content"] if isinstance(b, dict) and b.get("type") == "text"]
            text = "".join(str(p) for p in parts)
        else:
            text = str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as e:
        raise LlmError("the answer had no text in the expected shape") from e
    if not text.strip():
        raise LlmError("the answer was empty")
    return text


def _reason(err: Any, key: str | None, openai: bool) -> str:
    """An error object's message or, from OpenAI (``openai``), what its code means for the user. A provider may
    quote the key it was sent: it is taken out of the whole message before that is cut, so no piece is left."""
    msg = err
    if isinstance(err, dict):
        known = _KNOWN_ERRORS.get(str(err.get("code"))) if openai else None
        msg = known or err.get("message") or err.get("detail") or err.get("code") or "no reason given"
    text = str(msg)
    return redact(text.replace(key, "[redacted]") if key else text)[:300]


def _why(r: httpx.Response, key: str | None, openai: bool) -> str:
    try:
        data = r.json()
    except ValueError:
        data = r.text
    return (
        f"HTTP {r.status_code}: {_reason(data.get('error') or data if isinstance(data, dict) else data, key, openai)}"
    )


def _events(lines: Iterable[str], deadline: float) -> Iterator[dict[str, Any]]:
    """The JSON events of a server-sent event stream, read until ``deadline`` even when it only keeps alive."""
    data: list[str] = []
    for line in lines:
        if time.monotonic() > deadline:
            raise LlmError("the answer took too long")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            text, data = "\n".join(data), []
            if text == "[DONE]":
                continue
            try:
                event = json.loads(text)
            except ValueError as e:
                raise LlmError("the answer's stream was not JSON") from e
            if isinstance(event, dict):
                yield event


def streamed_text(lines: Iterable[str], deadline: float, key: str | None = None) -> str:
    """The text of a streamed Responses answer. Only ``response.completed`` ends one: a stream that stops
    before it, or says it failed or was cut short, is an error, never half an answer."""
    parts: list[str] = []
    for event in _events(lines, deadline):
        kind, response = event.get("type"), event.get("response") or {}
        if kind == "response.output_text.delta":
            parts.append(str(event.get("delta", "")))
        elif kind == "response.completed":
            text = "".join(parts)
            if not text.strip():
                raise LlmError("the answer was empty")
            return text
        elif kind == "response.failed":
            raise LlmError(_reason(response.get("error") or {}, key, openai=True))
        elif kind == "response.incomplete":
            raise LlmError(f"the answer was cut short: {(response.get('incomplete_details') or {}).get('reason')}")
        elif kind == "error":
            raise LlmError(_reason(event.get("error") or event, key, openai=True))
    raise LlmError("the answer stopped before it was complete")


def complete(
    cfg: LlmConfig,
    key: str | None,
    system: str,
    user: str,
    cancelled: Callable[[], bool] = lambda: False,
    timeout_s: float | None = None,
    transport: httpx.BaseTransport | None = None,
    get_key: Callable[[], str] | None = None,
) -> str:
    """Send one completion and return its text. ``cancelled`` is checked while it waits: a cancel closes
    the connection and raises ``LlmCancelled``. A local server is reached directly, never through a
    proxy from the environment. ``get_key`` gives the key when the request is sent, on the thread that waits
    for the answer: a cancel does not wait for it, and a renewal under way still ends and is saved."""
    wait = read_timeout(cfg) if timeout_s is None else timeout_s
    timeout = httpx.Timeout(wait, connect=30.0)
    client = httpx.Client(timeout=timeout, trust_env=cfg.route != "local", transport=transport)
    box: dict[str, Any] = {}

    def send() -> None:
        try:
            sent = box["key"] = get_key() if get_key else key
            headers, body = request(cfg, sent, system, user)
            if cfg.route == "subscription":
                with client.stream("POST", cfg.endpoint(), headers=headers, json=body) as r:
                    if not r.is_success:
                        r.read()
                        raise LlmError(_why(r, sent, openai=True))
                    box["text"] = streamed_text(r.iter_lines(), time.monotonic() + STREAM_S, sent)
                return
            box["response"] = client.post(cfg.endpoint(), headers=headers, json=body)
        except Exception as e:  # handed to the waiting thread
            box["error"] = e

    worker = threading.Thread(target=send, name="codeithax-llm", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            if cancelled():
                raise LlmCancelled
            worker.join(POLL_S)
    finally:
        client.close()
    if "error" in box:
        e = box["error"]
        if isinstance(e, (LlmError, CodeIthaxError)):
            raise e
        raise LlmError(f"the request failed: {type(e).__name__}") from e
    if "text" in box:
        return str(box["text"])
    r: httpx.Response = box["response"]
    if not r.is_success:
        raise LlmError(_why(r, box["key"], openai=cfg.provider == "openai"))
    try:
        return text_of(cfg, r.json())
    except ValueError as e:
        raise LlmError("the answer was not JSON") from e
