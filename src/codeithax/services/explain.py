"""LLM explanations of a traced error: hypotheses about its cause, each with a check (TRACE-06, ADR-76).

On the user's request only, the LLM route the user set up gets the error (type, redacted message and
causes), its path through the project, and the top suspects with their reasons, code and latest change.
It answers with hypotheses; each is stored as a suggestion (status ``pending``) until a check confirms or
rules it out. Nothing here changes an edge, a score or a file.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.lang.notebook import source_text
from codeithax.services import history, suspects
from codeithax.services.workspaces import Workspace

TOP_SUSPECTS = 5  # suspects whose code the model sees
MAX_CODE_LINES = 80  # lines of one suspect's code
MAX_FILE_BYTES = 1_000_000  # a larger file's code is left out
MAX_DIFF = 3000  # characters of one suspect's latest change
MAX_FRAMES = 40  # path frames sent, the innermost kept
MAX_MESSAGE = 2000
MAX_HYPOTHESES = 8
MAX_TEXT = 2000  # characters of one hypothesis's text or check
MAX_TITLE = 200

SYSTEM = (
    "You help a developer find the cause of an error in their project. You get the error, the path it "
    "took through the project's code (outermost frame first) and the symbols most likely to have caused "
    "it, ranked by test coverage, distance from the raising frame, recent changes and data flow, with "
    "their code. Answer with JSON only: an object with a list 'hypotheses' of at most "
    f"{MAX_HYPOTHESES} items, likeliest first, each with 'title' (one line), 'why' (what in the code or "
    "the error points to it), 'symbol_id' (the suspect it blames, one of the given ids, or null) and "
    "'check' (a concrete way to confirm or rule it out, such as an input to try or an assertion to add). "
    "Do not invent code you were not shown."
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _code(ws: Workspace, path: str, start: int, end: int) -> str | None:
    """Lines ``start``..``end`` of an indexed file, at most ``MAX_CODE_LINES``, with secrets redacted;
    None when the file cannot be read or leads outside the root."""
    root = ws.root.resolve()
    full = (root / path).resolve()
    if not full.is_relative_to(root):
        return None
    try:
        with full.open("rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_FILE_BYTES:
        return None
    lines = source_text(path, data).decode("utf-8", errors="replace").split("\n")
    span = "\n".join(s.removesuffix("\r") for s in lines[max(start, 1) - 1 : end])
    return "\n".join(redact(span).split("\n")[:MAX_CODE_LINES])  # redacted before it is cut


def _latest_change(ws: Workspace, sid: str) -> str | None:
    """The symbol's uncommitted edit, else the commit that last changed it, as a unified diff; None
    without git or history."""
    tries: list[tuple[str, str | None]] = [("HEAD", None)]
    rows = ws.store.symbol_history(sid, limit=1)
    if rows and (parent := ws.store.commit_parent(rows[0].rev)):  # a root commit's change is left out
        tries.append((parent, rows[0].rev))
    for old, new in tries:
        try:
            text = str(history.diff(ws, sid, old, new)["diff"])
        except CodeIthaxError:
            continue
        if text:
            return redact(text)[:MAX_DIFF]
    return None


def context(ws: Workspace, error_id: str) -> dict[str, Any]:
    """What the model gets for one error (read in one snapshot)."""
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    frames = [
        {"name": f["name"], "file": f["path"] or f["file"], "line": f["line"], "symbol_id": f["symbol_id"],
         "library": f["is_library"]}
        for f in err["frames"]
    ][-MAX_FRAMES:]  # fmt: skip
    top = suspects.suspects(ws, error_id, TOP_SUSPECTS)["items"]
    ranked = []
    for s in top:
        sym = ws.store.get_symbol(s["symbol_id"])
        code = _code(ws, sym.path, sym.start_line, sym.end_line) if sym is not None else None
        ranked.append(
            {"symbol_id": s["symbol_id"], "name": s["name"], "kind": s["kind"], "path": s["path"],
             "line": s["line"], "on_path": s["on_path"], "score": s["score"],
             "reasons": [r["detail"] for r in s["reasons"]], "code": code,
             "latest_change": _latest_change(ws, s["symbol_id"])}
        )  # fmt: skip
    return {
        "error_id": error_id,
        "type": err["error_type"],
        "message": redact(err["message"] or "")[:MAX_MESSAGE],
        "causes": [redact(c)[:MAX_MESSAGE] for c in (err["causes"] or [])][:5],
        "lang": err["lang"],
        "path": frames,
        "suspects": ranked,
    }


def prompt(ctx: dict[str, Any]) -> tuple[str, str]:
    """The system and user text for one explanation. The context is bounded by its own caps: 40 frames,
    five suspects of 80 lines and a 3,000-character diff each, 2,000-character messages."""
    text = json.dumps(ctx, separators=(",", ":"), ensure_ascii=False)
    return SYSTEM, f"Explain this error. Context (JSON):\n{text}"


_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n(.*)\n```\s*$", re.S)


def _clip(value: Any, cap: int) -> str:
    return value.strip()[:cap] if isinstance(value, str) else ""


def parse(answer: str, known: set[str]) -> list[dict[str, Any]]:
    """The hypotheses of an answer: its JSON object's list, or, when the answer is not that JSON, the
    whole answer as one hypothesis. A ``symbol_id`` not among the suspects shown is dropped."""
    text = answer.strip()
    if m := _FENCE.match(text):
        text = m.group(1).strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    items = data.get("hypotheses") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(items, list):
        body = _clip(answer, MAX_TEXT)
        return [{"title": "Explanation", "text": body, "check": None, "symbol_id": None}] if body else []
    out = []
    for h in items[:MAX_HYPOTHESES]:
        if not isinstance(h, dict):
            continue
        title, why = _clip(h.get("title"), MAX_TITLE), _clip(h.get("why"), MAX_TEXT)
        if not (title or why):
            continue
        sid = h.get("symbol_id")
        out.append(
            {"title": title or why.split("\n")[0][:MAX_TITLE], "text": why,
             "check": _clip(h.get("check"), MAX_TEXT) or None,
             "symbol_id": sid if isinstance(sid, str) and sid in known else None}
        )  # fmt: skip
    return out


def save(ws: Workspace, error_id: str, items: list[dict[str, Any]], author: str, route: str) -> str | None:
    """Store one explanation's hypotheses as suggestions; its batch id, or None when the error was deleted
    meanwhile."""
    batch, when = uuid.uuid4().hex[:16], _now()
    rows = [
        {"id": uuid.uuid4().hex[:16], "error_id": error_id, "batch": batch, "title": h["title"], "text": h["text"],
         "check_spec": h["check"], "symbol_id": h["symbol_id"], "status": "pending", "author": author,
         "route": route, "created_at": when}
        for h in items
    ]  # fmt: skip
    return batch if ws.store.add_hypotheses(rows) else None


def listing(ws: Workspace, error_id: str, limit: int = 100) -> dict[str, Any]:
    """An error's hypotheses, newest explanation first. Every one is a suggestion: ``pending`` until a
    check confirms or rules it out."""
    if not 1 <= limit <= 500:
        raise CodeIthaxError("bad_request", "limit is 1 to 500")
    if ws.store.get_error(error_id) is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    items = [
        {"id": r["id"], "batch": r["batch"], "title": r["title"] or "", "text": r["text"], "check": r["check_spec"],
         "symbol_id": r["symbol_id"], "status": r["status"], "author": r["author"], "route": r["route"],
         "created_at": r["created_at"], "suggestion": True}
        for r in ws.store.hypotheses(error_id, limit)
    ]  # fmt: skip
    return {"error_id": error_id, "items": items}
