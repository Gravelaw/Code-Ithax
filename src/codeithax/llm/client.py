"""One request to the LLM the user set up (DOC-07, ADR-75): a hosted provider with the user's API key
(Anthropic Messages, OpenAI chat completions) or an OpenAI-compatible server on this machine (Ollama,
LM Studio, llama.cpp). It sends what it is given and returns the text; it never logs the key or the text.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from typing import Any

import httpx

from codeithax.core.llm_config import PROVIDERS, LlmConfig
from codeithax.core.logging import redact

TIMEOUT_S = 180.0  # the least time an answer may take
TOKENS_PER_S = 20  # a slow model's rate: an answer of max_tokens may take max_tokens / 20 s more
POLL_S = 0.2
ANTHROPIC_VERSION = "2023-06-01"


class LlmError(Exception):
    """The provider could not be reached or refused the request; the message names why, never the key."""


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
    # OpenAI's own API wants max_completion_tokens (its reasoning models refuse max_tokens); local
    # OpenAI-compatible servers know max_tokens.
    limit = "max_completion_tokens" if cfg.provider == "openai" else "max_tokens"
    body = {
        "model": cfg.model,
        limit: cfg.max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    return headers, body


# OpenAI lists every model it has and does not say which ones write text: these families do other work.
_NOT_TEXT = re.compile(
    r"embedding|moderation|whisper|tts|transcribe|translate|audio|realtime|image|dall-e|sora|babbage|davinci|-instruct"
)


def models(provider: str, key: str, transport: httpx.BaseTransport | None = None) -> list[str]:
    """The models a hosted provider's key may use, as the provider orders them: which also shows it works.
    Of OpenAI's, those known not to write text in a chat are left out."""
    headers = {"authorization": f"Bearer {key}"}
    params = {}
    if provider == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
        params = {"limit": "1000"}  # the most a page holds; 20 unless asked
    url = PROVIDERS[provider].split("/v1/")[0] + "/v1/models"
    try:
        with httpx.Client(timeout=30.0, transport=transport) as client:
            r = client.get(url, headers=headers, params=params)
        if not r.is_success:
            raise LlmError(_why(r, key))
        ids = [str(m["id"]) for m in r.json()["data"]]
        # A fine-tuned model is ft:<base>:<organisation>:<any name>: only its base says what it does.
        return [i for i in ids if provider != "openai" or not _NOT_TEXT.search(i.removeprefix("ft:").split(":")[0])]
    except httpx.HTTPError as e:
        raise LlmError(f"the request failed: {type(e).__name__}") from e
    except (ValueError, KeyError, TypeError) as e:
        raise LlmError("the list of models was not in the expected shape") from e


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


def _why(r: httpx.Response, key: str | None) -> str:
    """What the provider says is wrong. It may quote the key it was sent: that is taken out of the whole message
    before it is cut, so no piece of it is left."""
    try:
        data = r.json()
        err = data.get("error", data) if isinstance(data, dict) else data
        msg = err.get("message") if isinstance(err, dict) else err
    except ValueError:
        msg = r.text
    text = str(msg)
    return f"HTTP {r.status_code}: {redact(text.replace(key, '[redacted]') if key else text)[:300]}"


def complete(
    cfg: LlmConfig,
    key: str | None,
    system: str,
    user: str,
    cancelled: Callable[[], bool] = lambda: False,
    timeout_s: float | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Send one completion and return its text. ``cancelled`` is checked while it waits: a cancel closes
    the connection and raises ``LlmCancelled``. A local server is reached directly, never through a
    proxy from the environment."""
    headers, body = request(cfg, key, system, user)
    wait = read_timeout(cfg) if timeout_s is None else timeout_s
    timeout = httpx.Timeout(wait, connect=30.0)
    client = httpx.Client(timeout=timeout, trust_env=cfg.route != "local", transport=transport)
    box: dict[str, Any] = {}

    def send() -> None:
        try:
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
        raise LlmError(f"the request failed: {type(e).__name__}") from e
    r: httpx.Response = box["response"]
    if not r.is_success:
        raise LlmError(_why(r, key))
    try:
        return text_of(cfg, r.json())
    except ValueError as e:
        raise LlmError("the answer was not JSON") from e
