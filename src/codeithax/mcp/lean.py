"""What a tool's answer looks like to an agent (ADR-84): the same facts in fewer tokens, and never more than
``CAP`` of them at once.

- JSON without spaces or line breaks, and without fields that are null.
- A list of objects is a table: ``{"columns": [...], "rows": [[...], ...]}``, so field names are sent once.
  A field inside an object is named by its path, as in ``symbol.id``.
- What does not fit is cut from the longest list and kept: ``cut`` says which list, how much was sent, and
  the handle that ``more`` takes to send the rest. Nothing is lost, and nothing is worked out again.
"""

from __future__ import annotations

import copy
import json
import secrets
from collections import OrderedDict
from typing import Any, NamedTuple

from codeithax.services.explore import CHARS_PER_TOKEN, tokens

CAP = 4_000  # tokens in one answer
KEPT = 64  # lists kept for ``more``, the newest
TABLE = 3  # objects from which a table is shorter
MANY = 8  # different lists cut in one answer, before whole objects are
VERBATIM = frozenset({"json", "inputs"})  # what a function of the project returned or was given: its own data
COLUMNS = 24  # a list of more different fields than this is no table


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _flat(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, dict) and v and not any(isinstance(x, dict | list) for x in v.values()):
            out |= {f"{k}.{inner}": x for inner, x in v.items()}
        else:
            out[k] = v
    return out


def pack(value: Any) -> Any:
    """``value`` without nulls, its lists of objects as tables."""
    if isinstance(value, dict):
        return {k: v if k in VERBATIM else pack(v) for k, v in value.items() if v is not None or k in VERBATIM}
    if not isinstance(value, list | tuple):
        return value
    if len(value) >= TABLE and all(isinstance(v, dict) for v in value):
        rows = [_flat(v) for v in value]
        columns = [c for c in dict.fromkeys(k for r in rows for k in r) if any(r.get(c) is not None for r in rows)]
        if 0 < len(columns) <= COLUMNS:
            return {"columns": columns, "rows": [[pack(r.get(c)) for c in columns] for r in rows]}
    return [pack(v) for v in value]


class _List(NamedTuple):
    path: str  # where it is in the answer
    rows: list[Any]
    columns: list[str] | None  # when it is a table's rows
    own: int  # its length written out, without the lists inside it that can be cut themselves


def _is_table(value: dict[str, Any]) -> bool:
    """Has columns and rows, from ``pack`` or from the tool itself (``query_graph``)."""
    columns, rows = value.get("columns"), value.get("rows")
    return (
        isinstance(columns, list)
        and isinstance(rows, list)
        and all(isinstance(r, list) and len(r) == len(columns) for r in rows)
    )


def _lists(value: Any, path: str = "") -> list[_List]:
    """Every list of two or more that can be cut, the ones inside others too. A table is cut at whole rows."""
    if isinstance(value, dict):
        table = _is_table(value)
        if table and len(value) == 2:
            return _rows(value["rows"], path, value["columns"])
        out: list[_List] = []
        for k, v in value.items():
            at = f"{path}.{k}" if path else str(k)
            if not table or k not in ("columns", "rows"):
                out += _lists(v, at)
            elif k == "rows":
                out += _rows(v, at, value["columns"])
        return out
    return _rows(value, path or "items", None) if isinstance(value, list) else []


def _rows(rows: list[Any], path: str, columns: list[str] | None) -> list[_List]:
    inner: list[_List] = []
    for i, row in enumerate(rows):
        cells = zip(columns, row, strict=True) if columns else [("", row)]
        for name, cell in cells:
            if isinstance(cell, dict | list):
                found = _lists(cell, f"{path}[{i}].{name}" if name else f"{path}[{i}]")
                # A short list in a list is one row (a pair, a point): only what is in it can be cut.
                inner += [x for x in found if name or x.rows is not cell or len(cell) > COLUMNS]
    if len(rows) < 2:
        return inner
    return [_List(path, rows, columns, len(_dumps(rows)) - sum(x.own for x in inner)), *inner]


class _Kept(NamedTuple):
    path: str
    rows: list[Any]
    columns: list[str] | None
    sent: int  # how many rows came before these


class Answers:
    """Writes answers, and keeps what was cut from them for ``more``."""

    def __init__(self) -> None:
        self._kept: OrderedDict[str, _Kept] = OrderedDict()

    def write(self, result: Any) -> str:
        if isinstance(result, str):
            return result
        body = pack(result)
        return self._fit(body if isinstance(body, dict) and set(body) != {"columns", "rows"} else {"items": body}, body)

    def _fit(self, body: dict[str, Any], whole: Any) -> str:
        """``whole`` when it fits, else ``body`` (the same as an object) with its longest lists cut."""
        text = _dumps(whole)
        if tokens(text) <= CAP:
            return text
        rest: dict[int, tuple[_List, list[Any]]] = {}  # id(list) -> the list, and what was cut from it
        while lists := _lists(body):
            # A long text is what was asked for and stays whole. The lists beside it keep a quarter of the cap.
            text_only = tokens(text) - int(sum(x.own for x in lists) / CHARS_PER_TOKEN)
            if tokens(text) <= max(CAP, text_only + CAP // 4) - 60 * max(1, len(rest)):
                break
            # A class with 200 methods is shortened by its methods. After MANY lists, whole objects go instead.
            longest = max(lists, key=lambda x: x.own if len(rest) < MANY else len(_dumps(x.rows)))
            rows = longest.rows
            keep = max(1, len(rows) // 2 if len(rows) < 8 else len(rows) * 3 // 4)
            gone = rest[id(rows)][1] if id(rows) in rest else []
            rest[id(rows)] = (longest, rows[keep:] + gone)
            del rows[keep:]
            here = _ids(body)
            for k in [k for k in rest if k not in here]:  # it was inside what was cut now: it goes along whole
                rest[k][0].rows.extend(rest.pop(k)[1])
            text = _dumps(body)
        cut = [
            {
                "list": x.path,
                "sent": len(x.rows),
                "of": len(x.rows) + len(gone),
                "more": self._keep(x.path, gone, x.columns, len(x.rows)),
            }
            for x, gone in rest.values()
        ]
        return _dumps({"cut": cut, **body}) if cut else text

    def _keep(self, path: str, rows: list[Any], columns: list[str] | None, sent: int) -> str:
        handle = secrets.token_hex(4)
        self._kept[handle] = _Kept(path, rows, columns, sent)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return handle

    def more(self, handle: str) -> str | None:
        """The next part of a list that was cut; None when the handle is not known (any more)."""
        kept = self._kept.get(handle)
        if kept is None:
            return None
        n, room = 0, CAP - 120 - tokens(_dumps(kept.columns or []))
        for row in kept.rows:
            room -= tokens(_dumps(row)) + 1
            if n and room < 0:
                break
            n += 1
        part: Any = kept.rows[:n]
        out: dict[str, Any] = {"list": kept.path, "from": kept.sent + 1, "of": kept.sent + len(kept.rows)}
        if n < len(kept.rows):
            out["more"] = self._keep(kept.path, kept.rows[n:], kept.columns, kept.sent + n)
        out["items"] = copy.deepcopy({"columns": kept.columns, "rows": part} if kept.columns else part)
        return self._fit(out, out)  # one row can be too long by itself


def _ids(value: Any) -> set[int]:
    """The lists in ``value``, by ``id``."""
    if isinstance(value, dict):
        return {i for v in value.values() for i in _ids(v)}
    return {id(value)} | {i for v in value for i in _ids(v)} if isinstance(value, list) else set()


def unpack(value: Any) -> Any:
    """The plain form of a packed answer: tables as lists of objects (their fields still named by path)."""
    if isinstance(value, dict):
        if set(value) == {"columns", "rows"}:
            return [
                {c: unpack(v) for c, v in zip(value["columns"], r, strict=True) if v is not None} for r in value["rows"]
            ]
        return {k: unpack(v) for k, v in value.items()}
    return [unpack(v) for v in value] if isinstance(value, list) else value
