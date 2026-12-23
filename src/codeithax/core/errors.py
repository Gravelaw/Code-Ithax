"""Error codes shared by REST (RFC 9457 problem details) and MCP tool errors.

Codes are stable API: add new ones, never rename. Job failures carry a ``cause`` of
``user_code``, ``environment`` or ``internal`` so the UI can say whose problem it is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CODES: dict[str, tuple[int, str]] = {
    "not_found": (404, "Not found"),
    "unknown_test": (404, "No such test"),
    "bad_request": (400, "Bad request"),
    "not_git": (400, "Not in a git repository"),
    "bad_symbol_id": (400, "Malformed symbol ID"),
    "unauthorized": (401, "Missing or wrong session token"),
    "forbidden_origin": (403, "Request origin not allowed"),
    "untrusted_workspace": (403, "Workspace is not trusted"),
    "policy_denied": (403, "The workspace's agent policy denies this tool"),
    "not_approved": (403, "The user denied this request, or it expired unanswered"),
    "method_not_allowed": (405, "Method not allowed"),
    "conflict": (409, "Conflict"),
    "busy": (409, "Another job of this kind is running"),
    "unsupported": (422, "Not supported for this language or project"),
    "internal": (500, "Internal error"),
}


@dataclass
class CodeIthaxError(Exception):
    code: str
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in CODES:
            raise ValueError(f"unknown error code {self.code!r}")
        super().__init__(self.detail or self.code)

    @property
    def status(self) -> int:
        return CODES[self.code][0]

    def problem(self, instance: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": f"https://codeithax.dev/errors/{self.code}",
            "title": CODES[self.code][1],
            "status": self.status,
            "code": self.code,
            "detail": self.detail,
        }
        if instance:
            out["instance"] = instance
        out.update(self.extra)
        return out
