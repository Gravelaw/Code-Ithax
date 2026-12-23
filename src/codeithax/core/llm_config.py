"""Which LLM writes summaries (DOC-07, ADR-75): the route, kept in ``~/.codeithax/llm.json``, and a
provider's API key, kept in the operating system's keychain, or in a file only the user can read when they
ask for that (ADR-96).

Only the CLI writes either (``codeithax llm``): no HTTP route and no MCP tool can, so holding the server's
session token is not enough to choose where code is sent (DOC-04, NFR-09). A local server must be on this
machine (a loopback address). The key never touches the settings, the index or a log.
"""

from __future__ import annotations

import ipaddress
import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from codeithax.core.errors import CodeIthaxError
from codeithax.core.paths import home, keep_out_of_git

ROUTES = ("api_key", "local")
#: Hosted providers and the endpoint each one is called at; the user picks one, never a URL.
PROVIDERS = {
    "anthropic": "https://api.anthropic.com/v1/messages",
    "openai": "https://api.openai.com/v1/chat/completions",
}
KEYRING_SERVICE = "codeithax"
MAX_TOKENS = (256, 32_000)
_lock = threading.Lock()


@dataclass(frozen=True)
class LlmConfig:
    route: str  # api_key | local
    model: str
    provider: str | None = None  # api_key: a key of PROVIDERS
    base_url: str | None = None  # local: an OpenAI-compatible server on this machine, e.g. http://127.0.0.1:11434/v1
    max_tokens: int = 4096

    def endpoint(self) -> str:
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


def _key_file() -> Path:
    return home() / "keys.json"


def _file_keys() -> dict[str, str]:
    """The keys the user chose to keep in a file (``--file``), by provider."""
    try:
        data = json.loads(_key_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def _save_file_keys(keys: dict[str, str]) -> None:
    path = _key_file()
    if not keys:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    keep_out_of_git(path.parent, path.name, tmp.name)  # before the key is written
    tmp.unlink(missing_ok=True)
    # Made new and closed to others, so the key is never in a file someone else can read.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(keys, fh)
    tmp.replace(path)


def set_key_in_file(provider: str, key: str) -> None:
    """Keep the provider's API key in ``~/.codeithax/keys.json``, readable only by the user: for a machine with
    no keychain, and only when the user asks for it (ADR-96). For the CLI only."""
    if provider not in PROVIDERS:
        raise CodeIthaxError("bad_request", f"provider must be one of {', '.join(PROVIDERS)}")
    with _lock:
        _save_file_keys(_file_keys() | {provider: key})


def get_key(provider: str) -> str | None:
    """The provider's API key, from the file when the user put it there, else from the keychain; None when
    none is stored. A keychain that cannot be reached is ``unsupported``."""
    import keyring
    from keyring.errors import KeyringError

    if key := _file_keys().get(provider):
        return key
    try:
        return keyring.get_password(KEYRING_SERVICE, provider)
    except KeyringError as e:
        raise CodeIthaxError("unsupported", f"the OS keychain cannot be reached: {type(e).__name__}") from e


def set_key(provider: str, key: str | None) -> None:
    """Store the provider's API key in the keychain, or with None delete it there and from the file. A key
    stored here replaces one in the file. For the CLI only."""
    import keyring
    from keyring.errors import KeyringError, NoKeyringError, PasswordDeleteError

    if provider not in PROVIDERS:
        raise CodeIthaxError("bad_request", f"provider must be one of {', '.join(PROVIDERS)}")
    in_file = key is None and _drop_file_key(provider)
    try:
        if key is None:
            try:
                keyring.delete_password(KEYRING_SERVICE, provider)
            except PasswordDeleteError:
                pass
        else:
            keyring.set_password(KEYRING_SERVICE, provider, key)
            _drop_file_key(provider)
    except KeyringError as e:
        if in_file and isinstance(e, NoKeyringError):  # it was only in the file: there is no keychain to clear
            return
        why = f"the OS keychain cannot be reached: {type(e).__name__}"
        if in_file:
            why = f"the key in the file is deleted, but one may be left in the keychain: {why}"
        raise CodeIthaxError("unsupported", why) from e


def _drop_file_key(provider: str) -> bool:
    with _lock:
        keys = _file_keys()
        had = keys.pop(provider, None) is not None
        if had:
            _save_file_keys(keys)
        return had


def describe() -> dict[str, Any]:
    """The setting as the UI may show it: never the key, only whether one is stored."""
    cfg = load()
    if cfg is None:
        return {"route": None, "cli": "codeithax llm setup"}
    out: dict[str, Any] = {k: v for k, v in asdict(cfg).items() if v is not None}
    out["cli"] = "codeithax llm setup"
    if cfg.route == "api_key":
        try:
            out["key_stored"] = get_key(str(cfg.provider)) is not None
        except CodeIthaxError:
            out["key_stored"] = False
    return out
