"""Call one Python function with JSON arguments, in the project's own interpreter (RUN-01, ADR-57).

Run as ``python -X utf8 codeithax_block.py REQUEST RESULT``. REQUEST is a JSON file::

    {"root": "/abs/project", "file": "/abs/project/src/pkg/mod.py", "qualname": "Cart.total",
     "method": true, "args": [], "kwargs": {}, "init_args": [], "init_kwargs": {}}

The module is imported by its name from its source root, the nearest folder above the file that is not a
package, as Python finds it when run from there; the project root comes next on ``sys.path``. A method is
called on an instance built with ``init_args`` and ``init_kwargs``, a static or class method on the class.
A coroutine is run to its end. The answer goes to RESULT, never to stdout: the function's own output is
the process's stdout and stderr. This file runs in the project's interpreter, so it imports only the
standard library and keeps to Python 3.8.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
import sys
import traceback
from types import TracebackType
from typing import Any

if sys.path and os.path.abspath(sys.path[0]) == os.path.dirname(os.path.abspath(__file__)):
    del sys.path[0]  # this script's folder never shadows a project module

MAX_REPR = 10_000
MAX_JSON = 100_000


def _module(file: str) -> tuple[str, str]:
    """The module name of ``file`` and its source root."""
    folder, name = os.path.split(file)
    parts = [] if name == "__init__.py" else [name[: -len(".py")]]
    while os.path.isfile(os.path.join(folder, "__init__.py")) and os.path.dirname(folder) != folder:
        folder, pkg = os.path.split(folder)
        parts.insert(0, pkg)
    return ".".join(parts), folder


def _value(v: object) -> dict[str, Any]:
    out: dict[str, Any] = {"type": type(v).__module__ + "." + type(v).__qualname__, "repr": _shown(repr, v, "repr")}
    if not _plain(v, 0):  # a tuple or an int key would come back from JSON as something else
        return out
    try:
        text = json.dumps(v, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return out
    if len(text) <= MAX_JSON:
        out["json"] = v
    return out


def _plain(v: object, depth: int) -> bool:
    """Whether ``v`` is made only of JSON's own types, so that it reads back from JSON equal to itself."""
    if depth > 100:
        return False
    if v is None or type(v) in (bool, int, float, str):
        return True
    if type(v) is list:
        return all(_plain(x, depth + 1) for x in v)  # type: ignore[attr-defined]
    if type(v) is dict:
        return all(type(k) is str and _plain(x, depth + 1) for k, x in v.items())  # type: ignore[attr-defined]
    return False


def _shown(f: Any, v: object, what: str) -> str:
    try:
        return str(f(v))[:MAX_REPR]
    except Exception as e:  # a broken __repr__ or __str__ still leaves the type
        return "<" + what + " failed: " + type(e).__name__ + ">"


def _error(e: BaseException, phase: str) -> dict[str, str]:
    tb: TracebackType | None = e.__traceback__
    while tb is not None and tb.tb_frame.f_code.co_filename == __file__:  # the harness's own frames
        tb = tb.tb_next
    return {
        "phase": phase,
        "type": type(e).__module__ + "." + type(e).__qualname__,
        "message": _shown(str, e, "str"),
        "traceback": "".join(traceback.format_exception(type(e), e, tb))[-50_000:],
    }


def _call(req: dict[str, Any]) -> dict[str, Any]:
    name, source_root = _module(req["file"])
    for p in (req["root"], source_root):
        if p not in sys.path:
            sys.path.insert(0, p)
    phase = "import"
    try:
        target: Any = importlib.import_module(name)
        found = getattr(target, "__file__", None)
        if not found or not os.path.samefile(found, req["file"]):
            # a name Python had loaded already, such as scripts/json.py against the standard json
            raise ImportError("module " + name + " is already loaded from " + str(found) + ", not from this file")
        *owners, last = req["qualname"].split(".")
        for part in owners:
            target = getattr(target, part)
        if req.get("method") and isinstance(target, type):
            raw = inspect.getattr_static(target, last)
            if not isinstance(raw, (staticmethod, classmethod)):
                phase = "init"
                target = target(*req.get("init_args", []), **req.get("init_kwargs", {}))
        phase = "call"  # a property runs on this getattr
        fn = getattr(target, last)
        got = fn(*req.get("args", []), **req.get("kwargs", {})) if callable(fn) else fn
        if inspect.iscoroutine(got):
            got = asyncio.run(got)
    except BaseException as e:
        return {"status": "raised", "error": _error(e, phase)}
    return {"status": "returned", "value": _value(got)}


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        req = json.load(f)
    os.chdir(req["root"])
    out = _call(req)
    sys.stdout.flush()
    sys.stderr.flush()
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(out, f)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)  # the answer is written: a thread or atexit hook the code left never holds the run open


if __name__ == "__main__":
    main()
