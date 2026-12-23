"""LLM explanations of a traced error: hypotheses about its cause, each with a check (TRACE-06, ADR-76).

On the user's request only, the LLM route the user set up gets the error (type, redacted message and
causes), its path through the project, and the top suspects with their reasons, code and latest change.
It answers with hypotheses; each is stored as a suggestion (status ``pending``) until a check confirms or
rules it out. Nothing here changes an edge, a score or a file.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.lang.notebook import source_text
from codeithax.services import blocks, history, suspects
from codeithax.services.workspaces import Workspace

TOP_SUSPECTS = 5  # suspects whose code the model sees
MAX_CODE_LINES = 80  # lines of one suspect's code
MAX_LINE = 500  # characters of one line of it
MAX_CODE = 8000  # characters of one suspect's code
MAX_FILE_BYTES = 1_000_000  # a larger file's code is left out
MAX_DIFF = 3000  # characters of one suspect's latest change
MAX_FRAMES = 40  # path frames sent, the innermost kept
MAX_MESSAGE = 2000
MAX_HYPOTHESES = 8
MAX_TEXT = 2000  # characters of one hypothesis's text or check
MAX_TITLE = 200
_TEXTS = {"title": MAX_TITLE, "why": MAX_TEXT, "check": MAX_TEXT}

SYSTEM = (
    "You help a developer find the cause of an error in their project. You get the error, the path it "
    "took through the project's code (outermost frame first) and the symbols most likely to have caused "
    "it, ranked by test coverage, distance from the raising frame, recent changes and data flow, with "
    "their code. Answer with JSON only: an object with a list 'hypotheses' of at most "
    f"{MAX_HYPOTHESES} items, likeliest first, each with 'title' (one line), 'why' (what in the code or "
    "the error points to it), 'symbol_id' (the suspect it blames, one of the given ids, or null) and "
    "'check' (a concrete way to confirm or rule it out, such as an input to try or an assertion to add). "
    "When calling the blamed suspect with JSON inputs should raise the same error if the hypothesis holds, "
    "add 'case': {'args': [...], 'kwargs': {...}, 'init_args': [...], 'init_kwargs': {...}} (each part "
    "optional; kwargs only for Python; init_args and init_kwargs build the instance a method is called on). "
    "Do not invent code you were not shown."
)


# Python values a call returns before running its body: a generator only runs when iterated (ADR-77). The
# JavaScript harness marks such a value `lazy`.
LAZY_TYPES = frozenset({"builtins.generator", "builtins.async_generator"})
_stamp_lock = threading.Lock()
_last_stamp = ""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def stamp(after: str | None = None) -> str:
    """A time that orders checks: microseconds, strictly after any this process gave before and after
    ``after`` (the stored stamp of the hypothesis's deciding check), so two checks asked for in the same
    instant still have an order, and a clock set back since a restart cannot leave new checks behind an
    old one (ADR-77)."""
    global _last_stamp
    with _stamp_lock:
        got = datetime.now(UTC).isoformat(timespec="microseconds")
        floor = max(_last_stamp, after or "")
        if got <= floor:
            got = (datetime.fromisoformat(floor) + timedelta(microseconds=1)).isoformat(timespec="microseconds")
        _last_stamp = got
        return got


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
    lines = [line[:MAX_LINE] for line in redact(span).split("\n")[:MAX_CODE_LINES]]  # redacted before it is cut
    return "\n".join(lines)[:MAX_CODE]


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


def context(ws: Workspace, error_id: str, edited: dict[str, str]) -> dict[str, Any]:
    """What the model gets for one error (read in one snapshot); ``edited`` is what ``suspects.edits`` gave."""
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    frames = [
        {"name": f["name"], "file": f["path"] or f["file"], "line": f["line"], "symbol_id": f["symbol_id"],
         "library": f["is_library"]}
        for f in err["frames"]
    ][-MAX_FRAMES:]  # fmt: skip
    top = suspects.suspects(ws, error_id, edited, TOP_SUSPECTS)["items"]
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
        return [{"title": "Explanation", "text": body, "check": None, "symbol_id": None, "case": None}] if body else []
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
             "symbol_id": sid if isinstance(sid, str) and sid in known else None,
             "case": h.get("case") if isinstance(h.get("case"), dict) else None}
        )  # fmt: skip
    return out


def _check_case(ws: Workspace, case: Any, symbol_id: str | None) -> None:
    if not isinstance(case, dict) or symbol_id is None:
        raise CodeIthaxError("bad_request", "a case is an object of inputs for the symbol_id it blames")
    try:
        blocks.check(ws, symbol_id, blocks.inputs(case))
    except CodeIthaxError as e:
        raise CodeIthaxError("bad_request", f"the case cannot run, so correct it or leave it out: {e}") from e


def given(ws: Workspace, error_id: str, hypotheses: Any, edited: dict[str, str]) -> list[dict[str, Any]]:
    """An agent's hypotheses, read as a model's answer is. An agent can put a mistake right, so what a
    model's answer would lose without a word is ``bad_request`` here: no hypothesis, too many, one without
    words, text over its length, a field that is not kept, blame on a symbol that is not one of the suspects
    shown, or a case that cannot run (ADR-96)."""
    if not isinstance(hypotheses, list) or not 1 <= len(hypotheses) <= MAX_HYPOTHESES:
        raise CodeIthaxError("bad_request", f"give 1 to {MAX_HYPOTHESES} hypotheses")
    known = {s["symbol_id"] for s in suspects.suspects(ws, error_id, edited, TOP_SUSPECTS)["items"]}
    for h in hypotheses:
        if not isinstance(h, dict) or not (_clip(h.get("title"), 1) or _clip(h.get("why"), 1)):
            raise CodeIthaxError("bad_request", "each hypothesis needs a title or a why")
        if extra := set(h) - {*_TEXTS, "symbol_id", "case"}:
            raise CodeIthaxError("bad_request", f"unknown fields {sorted(extra)} in a hypothesis")
        for field, cap in _TEXTS.items():
            text = h.get(field)
            if text is not None and not (isinstance(text, str) and len(text.strip()) <= cap):
                raise CodeIthaxError("bad_request", f"{field} must be text of at most {cap} characters")
        if h.get("symbol_id") is not None and not (isinstance(h["symbol_id"], str) and h["symbol_id"] in known):
            raise CodeIthaxError(
                "bad_request", "symbol_id must be one of the suspects get_error_context gives, or null"
            )
        if h.get("case") is not None:
            _check_case(ws, h["case"], h.get("symbol_id"))
    return parse(json.dumps({"hypotheses": hypotheses}), known)


def checkable(ws: Workspace, items: list[dict[str, Any]]) -> None:
    """Keep a hypothesis's case only when it can run as a block of the suspect it blames (ADR-77): inputs
    the block runner takes, for a symbol it can run. Anything else leaves the hypothesis without one."""
    for h in items:
        case, h["case"] = h.get("case"), None
        if case is None or h["symbol_id"] is None:
            continue
        try:
            given = blocks.inputs(case)
            blocks.check(ws, h["symbol_id"], given)
        except CodeIthaxError:
            continue
        h["case"] = {"symbol_id": h["symbol_id"], "inputs": given}


def save(ws: Workspace, error_id: str, items: list[dict[str, Any]], author: str, route: str) -> str | None:
    """Store one explanation's hypotheses as suggestions; its batch id, or None when the error was deleted
    meanwhile."""
    batch, when = uuid.uuid4().hex[:16], now()
    rows = [
        {"id": uuid.uuid4().hex[:16], "error_id": error_id, "batch": batch, "title": h["title"], "text": h["text"],
         "check_spec": h["check"], "symbol_id": h["symbol_id"], "status": "pending", "author": author,
         "route": route, "created_at": when, "check_case": json.dumps(h["case"]) if h.get("case") else None}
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
         "created_at": r["created_at"], "suggestion": True,
         "case": json.loads(r["check_case"]) if r["check_case"] else None, "check_status": r["check_status"],
         "check_job_id": r["check_job_id"], "checked_at": r["checked_at"]}
        for r in ws.store.hypotheses(error_id, limit)
    ]  # fmt: skip
    return {"error_id": error_id, "items": items}


def _short(error_type: str | None) -> str:
    """An error type without its module or namespace: ``builtins.TypeError`` and ``TypeError`` match."""
    return re.split(r"[.:]+", error_type or "")[-1]


def reached(ws: Workspace, symbol_id: str, run: dict[str, Any]) -> bool:
    """Whether a raising run got into the blamed code: its traced error has a frame in the blamed symbol,
    or, for a raise while the instance was built, in its class. A Python argument that does not fit the
    signature raises before any frame of the project (ADR-77). A C++ exception carries no stack, and C++
    and JavaScript have no such binding failure, so a raise there with no traced error counts."""
    error = run.get("error") or {}
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        return False
    if not error.get("error_id"):
        return sym.lang != "py"
    err = ws.store.get_error(str(error["error_id"]))
    frames = {f["symbol_id"] for f in (err or {}).get("frames", []) if f["symbol_id"]}
    if symbol_id in frames:
        return True
    if error.get("phase") == "init" and sym.parent_id:
        return any((other := ws.store.get_symbol(f)) is not None and other.parent_id == sym.parent_id for f in frames)
    return False


def verdict(error_type: str | None, run: dict[str, Any], inside: bool = True) -> str | None:
    """What a check's block run says of its hypothesis (ADR-77): ``confirmed`` when the call raised (or
    crashed with) an error of the traced error's type, ``ruled_out`` when it returned or raised another
    type, None (inconclusive) when it never got to call the code: a failed import or build, a timeout, the
    memory limit, a stop, a crash with no error read, a raise that never got ``inside`` the blamed code, or
    a returned generator, whose body has not run yet; and always when the traced error has no type."""
    status, error = run.get("status"), run.get("error") or {}
    if not _short(error_type):  # a traced error with no type: nothing to match a raise against
        return None
    if status == "returned":
        value = run.get("value") or {}
        return None if value.get("type") in LAZY_TYPES or value.get("lazy") else "ruled_out"
    if (
        inside
        and status in ("raised", "crashed")
        and error.get("type")
        and error.get("phase", "call") in ("init", "call")
    ):
        return "confirmed" if _short(error["type"]) == _short(error_type) else "ruled_out"
    return None


def case_for(
    ws: Workspace, hypothesis_id: str, error_id: str, inputs: dict[str, Any] | None
) -> tuple[dict[str, Any], str]:
    """The block run a check makes, and the error type it must reproduce: the user's inputs if given, else
    the stored case, for the suspect the hypothesis blames."""
    h = ws.store.get_hypothesis(hypothesis_id)
    if h is None or h["error_id"] != error_id:
        raise CodeIthaxError("not_found", f"no hypothesis {hypothesis_id} of error {error_id}")
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    stored = json.loads(h["check_case"]) if h["check_case"] else None
    sid = stored["symbol_id"] if stored else h["symbol_id"]
    if sid is None:
        raise CodeIthaxError("bad_request", "this hypothesis blames no symbol to call")
    if inputs is None and stored is None:
        raise CodeIthaxError("bad_request", "this hypothesis has no case to run: give inputs")
    given = blocks.inputs(stored["inputs"] if inputs is None and stored else inputs)
    blocks.check(ws, sid, given)
    return {"symbol_id": sid, "inputs": given}, str(err["error_type"] or "")
