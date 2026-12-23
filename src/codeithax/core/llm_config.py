"""Which LLM writes summaries (DOC-07, ADR-75, ADR-95): the route, kept in ``~/.codeithax/llm.json``, and a
provider's API key, kept in the operating system's keychain. A subscription's sign-in is kept by
``core.chatgpt_account``.

Only the CLI writes either (``codeithax llm``): no HTTP route and no MCP tool can, so holding the server's
session token is not enough to choose where code is sent (DOC-04, NFR-09). A local server must be on this
machine (a loopback address). The key never touches a settings file, the index or a log.
"""

from __future__ import annotations

import ipaddress
import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from codeithax.core import chatgpt_account
from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import home

ROUTES = ("subscription", "api_key", "local")
#: Hosted providers and the endpoint each one is called at; the user picks one, never a URL.
PROVIDERS = {
    "anthropic": "https://api.anthropic.com/v1/messages",
    "openai": "https://api.openai.com/v1/chat/completions",
}
#: Subscriptions whose provider lets another app use them, and the endpoint each one is called at (ADR-95).
SUBSCRIPTIONS = {"chatgpt": "https://api.openai.com/v1/responses"}
KEYRING_SERVICE = "codeithax"
MAX_TOKENS = (256, 32_000)
_lock = threading.Lock()


@dataclass(frozen=True)
class LlmConfig:
    route: str  # subscription | api_key | local
    model: str
    provider: str | None = None  # api_key: a key of PROVIDERS; subscription: a key of SUBSCRIPTIONS
    base_url: str | None = None  # local: an OpenAI-compatible server on this machine, e.g. http://127.0.0.1:11434/v1
    max_tokens: int = 4096  # a subscription sets its own limit and is sent none

    def endpoint(self) -> str:
        if self.route == "subscription":
            return SUBSCRIPTIONS[str(self.provider)]
        if self.route == "api_key":
            return PROVIDERS[str(self.provider)]
        return str(self.base_url).rstrip("/") + "/chat/completions"


def _file() -> Path:
    return home() / "llm.json"


def _loopback(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return False
    if parts.hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


def check(data: Any) -> LlmConfig:
    """A stored or given route, checked: an unknown route, provider or a local URL off this machine is
    ``bad_request``."""
    if not isinstance(data, dict):
        raise CodeIthaxError("bad_request", "the LLM setting must be an object")
    route, model = data.get("route"), data.get("model")
    if route not in ROUTES:
        raise CodeIthaxError("bad_request", f"route must be one of {', '.join(ROUTES)}")
    if not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise CodeIthaxError("bad_request", "give the model name")
    tokens = data.get("max_tokens", 4096)
    if not isinstance(tokens, int) or isinstance(tokens, bool) or not MAX_TOKENS[0] <= tokens <= MAX_TOKENS[1]:
        raise CodeIthaxError("bad_request", f"max_tokens must be between {MAX_TOKENS[0]} and {MAX_TOKENS[1]}")
    if route == "subscription":
        plan = data.get("provider", "chatgpt")
        if plan not in SUBSCRIPTIONS:
            raise CodeIthaxError("bad_request", f"a subscription's provider must be {', '.join(SUBSCRIPTIONS)}")
        return LlmConfig("subscription", model.strip(), provider=plan, max_tokens=tokens)
    if route == "api_key":
        provider = data.get("provider")
        if provider not in PROVIDERS:
            raise CodeIthaxError("bad_request", f"provider must be one of {', '.join(PROVIDERS)}")
        return LlmConfig("api_key", model.strip(), provider=provider, max_tokens=tokens)
    url = data.get("base_url")
    if not isinstance(url, str) or not _loopback(url):
        raise CodeIthaxError("bad_request", "a local model's base_url must be http(s) on this machine (localhost)")
    return LlmConfig("local", model.strip(), base_url=url, max_tokens=tokens)


def load() -> LlmConfig | None:
    """The route the user set, or None when none is set (or the file no longer checks)."""
    try:
        data = json.loads(_file().read_text("utf-8"))
    except (OSError, ValueError):
        return None
    try:
        return check(data)
    except CodeIthaxError:
        return None


def save(cfg: LlmConfig | None) -> None:
    """Store the route (None removes it). For the CLI only."""
    with _lock:
        path = _file()
        if cfg is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: v for k, v in asdict(cfg).items() if v is not None}, indent=1), "utf-8")
        tmp.replace(path)


def get_key(provider: str) -> str | None:
    """The provider's API key from the keychain; None when none is stored. A keychain that cannot be
    reached is ``unsupported``."""
    import keyring
    from keyring.errors import KeyringError

    try:
        return keyring.get_password(KEYRING_SERVICE, provider)
    except KeyringError as e:
        raise CodeIthaxError("unsupported", f"the OS keychain cannot be reached: {type(e).__name__}") from e


def set_key(provider: str, key: str | None) -> None:
    """Store (or, with None, delete) the provider's API key in the keychain. For the CLI only."""
    import keyring
    from keyring.errors import KeyringError, PasswordDeleteError

    if provider not in PROVIDERS:
        raise CodeIthaxError("bad_request", f"provider must be one of {', '.join(PROVIDERS)}")
    try:
        if key is None:
            try:
                keyring.delete_password(KEYRING_SERVICE, provider)
            except PasswordDeleteError:
                pass
        else:
            keyring.set_password(KEYRING_SERVICE, provider, key)
    except KeyringError as e:
        raise CodeIthaxError("unsupported", f"the OS keychain cannot be reached: {type(e).__name__}") from e


def describe() -> dict[str, Any]:
    """The setting as the UI may show it: never the key, only whether one is stored."""
    cfg = load()
    if cfg is None:
        return {"route": None, "cli": "codeithax llm set"}
    out: dict[str, Any] = {k: v for k, v in asdict(cfg).items() if v is not None}
    out["cli"] = "codeithax llm set"
    if cfg.route == "api_key":
        try:
            out["key_stored"] = get_key(str(cfg.provider)) is not None
        except CodeIthaxError:
            out["key_stored"] = False
    if cfg.route == "subscription":
        out["signed_in"] = chatgpt_account.usable(chatgpt_account.load())
    return out
