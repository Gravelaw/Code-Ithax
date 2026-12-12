"""Run a single function or method with given inputs, and keep named input cases (RUN-01 to RUN-03, ADR-57).

A block is a Python function at the top of its module or a method of a class reachable from there (nested
classes included). It runs in the project's own interpreter (``find_python``), under a time and a memory
limit, as a ``blocks.run`` job; it runs project code, so the workspace must be trusted. A traceback it
raises is traced as an error with source ``block`` (TRACE-01). Saved cases are kept in state.db by symbol
ID: a case is one person's, and a renamed function leaves its cases under the old ID.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.runner.blocks import PyBlock, run_python_block
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.runner.limits import Limits
from codeithax.services import errors as errors_service
from codeithax.services.testing import NO_PYTHON, _check_trust
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow, now
from codeithax.tests_sub.python_env import find_python

TIMEOUT_S, MAX_TIMEOUT_S = 10.0, 600.0
MEMORY_MB, MAX_MEMORY_MB = 512, 8192
MAX_INPUTS = 64_000  # characters of a block's inputs as JSON
MAX_NAME = 200
_PARTS = {"args": list, "kwargs": dict, "init_args": list, "init_kwargs": dict}


def target(ws: Workspace, symbol_id: str) -> tuple[SymbolRow, bool]:
    """The symbol to run and whether it is a method; ``bad_request`` for anything else."""
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    if sym.lang != "py" or sym.kind not in {"function", "method"} or not sym.path.endswith(".py"):
        raise CodeIthaxError("bad_request", "only a Python function or method in a .py file can run as a block")
    owner = ws.store.get_symbol(sym.parent_id) if sym.parent_id else None
    while owner is not None and owner.kind == "class":
        owner = ws.store.get_symbol(owner.parent_id) if owner.parent_id else None
    if owner is not None and owner.kind != "module":
        raise CodeIthaxError("bad_request", "a function defined inside another function cannot be reached to run")
    return sym, sym.kind == "method"


def inputs(given: dict[str, Any] | None) -> dict[str, Any]:
    """Inputs as stored and run: ``args``, ``kwargs``, ``init_args`` and ``init_kwargs``, each optional."""
    given = given or {}
    if bad := set(given) - set(_PARTS):
        raise CodeIthaxError("bad_request", f"unknown inputs {sorted(bad)}; use {sorted(_PARTS)}")
    for key, kind in _PARTS.items():
        if key in given and not isinstance(given[key], kind):
            raise CodeIthaxError("bad_request", f"inputs.{key} must be a JSON {'array' if kind is list else 'object'}")
    if len(json.dumps(given)) > MAX_INPUTS:
        raise CodeIthaxError("bad_request", f"inputs have at most {MAX_INPUTS} characters of JSON")
    return {k: given[k] for k in _PARTS if k in given}


def limits(timeout_s: float | None, max_rss_mb: int | None) -> Limits:
    """A run's limits (RUN-03): 10 s and 512 MB unless the request asks for others, up to the caps."""
    t = TIMEOUT_S if timeout_s is None else timeout_s
    m = MEMORY_MB if max_rss_mb is None else max_rss_mb
    if not 0 < t <= MAX_TIMEOUT_S or not 0 < m <= MAX_MEMORY_MB:
        raise CodeIthaxError(
            "bad_request", f"timeout_s is above 0 and at most {MAX_TIMEOUT_S:g}; max_rss_mb at most {MAX_MEMORY_MB}"
        )
    return Limits(timeout_s=t, max_rss_mb=m)


def run(ws: Workspace, ctx: JobContext, symbol_id: str, given: dict[str, Any], lim: Limits) -> dict[str, Any]:
    """The job: call the block once and trace what it raised. The symbol is looked up again, because the
    index may have changed since the run was asked for."""
    _check_trust(ws)
    sym, method = target(ws, symbol_id)
    env = find_python(ws.root)
    if env is None:
        raise JobFailed(NO_PYTHON, "environment")
    block = PyBlock(ws.root / sym.path, sym.qualname, method, **given)
    got = run_python_block(env.python, ws.root, block, lim, stop=ctx.cancelled)
    out: dict[str, Any] = {"symbol_id": symbol_id, "python": str(env.python), **got}
    error = got.get("error")
    if error and error.get("traceback"):
        try:
            traced = errors_service.trace(ws, error["traceback"], "block")
            out["error"] = {**error, "error_id": traced["id"], "repeated": traced["repeated"]}
        except CodeIthaxError:  # no frame to read: the result still has the traceback
            pass
    return out


def listing(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    return {"items": ws.store.block_cases(symbol_id=symbol_id)}


def add_case(ws: Workspace, symbol_id: str, name: str, given: dict[str, Any] | None) -> dict[str, Any]:
    """A named set of inputs for a block (RUN-02)."""
    target(ws, symbol_id)
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise CodeIthaxError("bad_request", f"a case needs a name of at most {MAX_NAME} characters")
    case_id = uuid.uuid4().hex
    ws.store.add_block_case(case_id, symbol_id, name, inputs(given), now())
    return get_case(ws, case_id)


def get_case(ws: Workspace, case_id: str) -> dict[str, Any]:
    found = ws.store.block_cases(case_id=case_id)
    if not found:
        raise CodeIthaxError("not_found", f"no block case {case_id}")
    return found[0]


def delete_case(ws: Workspace, case_id: str) -> None:
    if not ws.store.delete_block_case(case_id):
        raise CodeIthaxError("not_found", f"no block case {case_id}")
