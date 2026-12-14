"""Logging: JSON lines to a rotating file, and plain lines to stderr for the person watching the terminal.
Nothing ever goes to stdout, because stdout carries the MCP protocol in stdio mode (principal-engineer
review, gap 7)."""

from __future__ import annotations

import contextvars
import json
import logging
import logging.handlers
import re
import sys
from pathlib import Path

request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
job_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("job_id", default=None)

# Secrets that must never reach a log file. The same patterns redact LLM payloads (Phase 5).
_SECRET_PATTERNS = [
    # A keyword may sit inside a longer name (AWS_SECRET_ACCESS_KEY = ...), as config constants are named:
    # the keyword matches anywhere and up to 40 name characters may follow it (bounded, so linear time).
    # Error text and logs (TRACE-11): bearer tokens first, so "Authorization: Bearer x" loses both words.
    re.compile(r"(?i)(?<=\bbearer )[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(
        r"(?i)((?:api[_-]?key|access[_-]?key|private[_-]?key|token|secret|passw(?:or)?d|authorization)[A-Za-z0-9_]{0,40})"
        r"(\s*[=:]\s*[\"']?|[\"']\s*:\s*[\"'])([^\s\"',;]{6,})"
    ),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16})\b"),
    # JWTs, Slack tokens, a URL's user:password, private keys.
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<=://)[^:/@\s]+:[^@/\s]+(?=@)"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
]


# Code, not a secret (PR 301 review): written with spaces around the `=` or after the `:`, as source is,
# the whole value is a dotted name with one closed call or subscript and no digit anywhere (`tokenize(text)`,
# `Optional[int]`); or a plain number under a name that counts (`max_tokens=4096`). Anything else is
# redacted: `.env` lines (`KEY=value`), passwords with brackets or digits, numeric keys (PR 306 reviews).
_CODE_VALUE = re.compile(r"[A-Za-z_][A-Za-z_.]*[(\[][A-Za-z_.\[\]()]*[)\]]")
_COUNT_NAME = re.compile(r"(?i)(?:tokens|count|len|length|size|limit)$")


def _mask(m: re.Match[str]) -> str:
    if not (m.lastindex and m.lastindex >= 3):
        return "[redacted]"
    name, sep, value = m.group(1), m.group(2), m.group(3)
    quoted = any(q in sep for q in "\"'")
    code = not quoted and sep != sep.strip() and _CODE_VALUE.fullmatch(value)
    if code or (not quoted and value.isdigit() and _COUNT_NAME.search(name)):
        return m.group(0)
    return name + sep + "[redacted]"


def redact(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub(_mask, text)
    return text


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "t": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if (rid := request_id.get()) is not None:
            out["request_id"] = rid
        if (jid := job_id.get()) is not None:
            out["job_id"] = jid
        if record.exc_info:
            out["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False)


class _PlainFormatter(logging.Formatter):
    """One readable line per record for a terminal (beta run: JSON lines there read as noise): the time,
    the level, the part of Code-Ithax and the redacted message; an exception adds its redacted traceback."""

    def format(self, record: logging.LogRecord) -> str:
        line = (
            f"{self.formatTime(record, '%H:%M:%S')} {record.levelname.lower()} "
            f"{record.name.removeprefix('codeithax.')}: {redact(record.getMessage())}"
        )
        if record.exc_info:
            line += "\n" + redact(self.formatException(record.exc_info))
        return line


def setup_logging(log_dir: Path, level: str = "INFO", to_stderr: bool = True, stderr_level: str | None = None) -> None:
    """Every record at ``level`` goes to the log file as JSON; with ``to_stderr``, those at ``stderr_level``
    (default ``level``) and above also go to stderr as plain lines."""
    root = logging.getLogger("codeithax")
    root.setLevel(level)
    root.handlers.clear()
    root.propagate = False
    log_dir.mkdir(parents=True, exist_ok=True)
    fh = logging.handlers.RotatingFileHandler(
        log_dir / "codeithax.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    fh.setFormatter(_JsonFormatter())
    root.addHandler(fh)
    if to_stderr:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(_PlainFormatter())
        sh.setLevel(stderr_level or level)
        root.addHandler(sh)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"codeithax.{name}")
