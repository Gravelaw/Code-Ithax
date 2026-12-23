"""Run a single function or method with given inputs, and keep named input cases (RUN-01 to RUN-03, ADR-57).

A block is a Python function at the top of its module or a method of a class reachable from there (nested
classes included). It runs in the project's own interpreter (``find_python``), under a time and a memory
limit, as a ``blocks.run`` job; it runs project code, so the workspace must be trusted. A traceback it
raises is traced as an error with source ``block`` (TRACE-01). Saved cases are kept in state.db by symbol
ID: a case is one person's, and a renamed function leaves its cases under the old ID.
"""

from __future__ import annotations

import ast
import json
import keyword
import os
import re
import shutil
import sys
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.errors import cpp as cpp_errors
from codeithax.lang.base import RunOptions
from codeithax.runner.blocks import PyBlock, module_of, run_js_block, run_js_block_in_runner, run_python_block
from codeithax.runner.cpp_blocks import CppBlock, needs_other_files, parameters, project_code, run_cpp_block
from codeithax.runner.cpp_blocks import literal as cpp_literal
from codeithax.runner.jobs import JobContext, JobFailed
from codeithax.runner.limits import Limits, safe_env
from codeithax.services import errors as errors_service
from codeithax.services import js_export
from codeithax.services.testing import NO_PYTHON, _check_trust
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import SymbolRow, now
from codeithax.tests_sub.cpp.build import CANNOT_START
from codeithax.tests_sub.cpp.build import build as cpp_build
from codeithax.tests_sub.js.common import RunnerMissing, bin_argv, package_json, uses
from codeithax.tests_sub.js.runners import Jest, Vitest
from codeithax.tests_sub.python_env import find_python

TIMEOUT_S, MAX_TIMEOUT_S = 10.0, 600.0
MEMORY_MB, MAX_MEMORY_MB = 512, 8192
MAX_INPUTS = 64_000  # characters of a block's inputs as JSON
MAX_NAME = 200
_PARTS = {"args": list, "kwargs": dict, "init_args": list, "init_kwargs": dict}
#: The files a block can run from, by symbol language (ADR-57, ADR-59).
SUFFIXES = {
    "py": (".py",), "js": (".js", ".mjs", ".cjs", ".jsx"), "ts": (".ts", ".mts", ".cts", ".tsx"),
    "cpp": (".cpp", ".cc", ".cxx", ".c++"),
}  # fmt: skip
NO_NODE = "no Node.js found on PATH: install Node 22.6 or later to run JavaScript and TypeScript blocks"


def target(ws: Workspace, symbol_id: str) -> tuple[SymbolRow, bool]:
    """The symbol to run and whether it is a method; ``bad_request`` for anything else."""
    sym = ws.store.get_symbol(symbol_id)
    if sym is None:
        raise CodeIthaxError("not_found", f"no symbol {symbol_id}")
    if sym.path.endswith((".tsx", ".jsx")) and js_runner(ws, ws.root / sym.path) is None:
        raise CodeIthaxError(
            "bad_request", "a .tsx or .jsx file runs in the project's Vitest or Jest, and this project has neither"
        )
    if sym.lang == "cpp" and sym.path.endswith(".c"):  # C is indexed as C++ (ADR-74) but built as C++ here
        raise CodeIthaxError("bad_request", "a function in a .c file (C) cannot run as a block, only C++ ones")
    if sym.kind not in {"function", "method"} or not sym.path.endswith(SUFFIXES.get(sym.lang, ())):
        raise CodeIthaxError(
            "bad_request", "only a Python, JavaScript, TypeScript or C++ function or method can run as a block"
        )
    if sym.lang in {"js", "ts"} and sym.name.startswith("#"):
        raise CodeIthaxError("bad_request", "a private #method cannot be reached from outside its class")
    parts = sym.qualname.split("#")[0].split("::")
    if sym.lang == "cpp" and _is_template(ws, sym):
        raise CodeIthaxError(
            "bad_request", "a function template needs its template arguments: run a function that calls it"
        )
    if sym.lang == "cpp" and parts == ["main"]:
        raise CodeIthaxError("bad_request", "main is the program itself, not a block: run the code it calls")
    if sym.lang == "cpp" and sym.kind == "method" and len(parts) > 1 and sym.name.lstrip("~") == parts[-2]:
        raise CodeIthaxError(
            "bad_request", "a constructor or destructor is not a block: give init_args to a method instead"
        )
    owner = ws.store.get_symbol(sym.parent_id) if sym.parent_id else None
    while owner is not None and owner.kind in {"class", "struct", "namespace"}:
        owner = ws.store.get_symbol(owner.parent_id) if owner.parent_id else None
    if owner is not None and owner.kind != "module":
        raise CodeIthaxError("bad_request", "a function defined inside another function cannot be reached to run")
    return sym, sym.kind == "method"


#: Suffixes that run in Node even in a Jest project (ADR-64): Jest's default file patterns leave out
#: their scratch tests, and it loads ES modules only behind a Node flag.
JEST_IN_NODE = (".mjs", ".cjs", ".mts", ".cts")


def _jest_in_node(file: Path, top: Path) -> bool:
    """Whether a block in a Jest project runs in Node instead (ADR-64): an `.mjs`, `.cjs`, `.mts` or
    `.cts` file, whose scratch test Jest's default patterns never take; or a `.js` file in a package whose
    nearest package.json says `"type": "module"`, since Jest runs ES modules only behind a Node flag that
    Code-Ithax does not pass (#239 review). Jest reads that field for `.js` only: `.ts`, `.tsx` and `.jsx`
    are ES modules to it only when its config says so, so they stay in Jest (#241 review)."""
    if file.suffix in JEST_IN_NODE:
        return True
    if file.suffix != ".js":
        return False
    for d in [file.parent, *file.parent.parents]:
        pkg = package_json(d) if (d / "package.json").is_file() else None
        if pkg is not None:
            return pkg.get("type") == "module"
        if d == top:  # the workspace root: the folder that names Jest may have only a jest.config
            break
    return False


def js_runner(ws: Workspace, file: Path) -> tuple[str, Path] | None:
    """The project's own test runner that a JavaScript or TypeScript block runs in (ADR-64): Vitest or
    Jest, named by the nearest package.json or config file from the block's folder up to the workspace
    root, with the folder that names it. None when there is neither: the block then runs in Node."""
    for d in [file.parent, *file.parent.parents]:
        if not d.is_relative_to(ws.root):
            break
        for runner in (Vitest, Jest):
            if uses(d, runner.package, runner.configs):
                return runner.framework, d
    return None


def _overloads(ws: Workspace, sym: SymbolRow, qualname: str) -> tuple[bool, bool]:
    """Whether a C++ name has more than one overload anywhere in the index (a header's declaration
    counts, and so do `const` and `&` qualifiers after the parameters), and whether a declaration with
    the block's parameters says `static`, which an out-of-line definition does not repeat."""
    keys: set[object] = set()
    static = False
    mine = _overload_key(sym.signature or "", sym.name, sym.id)
    for s in ws.store.symbols_named(sym.name, "cpp"):
        if s.qualname.split("#")[0] == qualname and s.kind in {"function", "method"}:
            key = _overload_key(s.signature or "", sym.name, s.id)
            keys.add(key)
            static = static or (key == mine and says_static(s.signature or "", sym.name))
    return len(keys) > 1, static


def says_static(signature: str, name: str) -> bool:
    """Whether a C++ signature has ``static`` before the function's name, wherever among the other
    specifiers and attributes (``inline static``, ``[[nodiscard]] static``)."""
    found = re.search(rf"\b{re.escape(name)}\s*\(", signature)
    return re.search(r"\bstatic\b", signature[: found.start()] if found else "") is not None


def _overload_key(signature: str, name: str, symbol_id: str = "") -> object:
    """Parameter types and the qualifiers after them (`const`, `volatile`, `&`, `&&`), each type in one
    spelling (`T const&` as `const T&`; a by-value parameter's own `const` dropped, as C++ ignores it).
    A list that cannot be read (variadic, function pointers, a cut signature) is keyed by the overload
    tag of the symbol ID, which the C++ adapter computes from the parameters alike in every file."""
    types = parameters(signature, name)
    if types is None:
        return symbol_id.rpartition("#")[2] if "#" in symbol_id else signature
    close = _closing_paren(signature, name)
    tail = re.findall(r"\bconst\b|\bvolatile\b|&&|&", signature[close + 1 :].split("{")[0].split("->")[0])
    return (tuple(_one_spelling(t) for t in types), tuple(tail))


def _one_spelling(t: str) -> str:
    """One spelling of a parameter type, so a declaration and its definition compare equal:
    ``const T&`` and ``T const&`` agree, spaces inside template arguments do not count, and the
    top-level ``const`` or ``volatile`` (``const int``, ``char* const``), which is not part of the
    function's type, is dropped. ``const char*`` and ``char* const`` stay different."""
    words: list[str] = []
    i = 0
    while i < len(t):
        c = t[i]
        if c.isspace():
            i += 1
        elif t.startswith("&&", i):
            words.append("&&")
            i += 2
        elif c in "&*":
            words.append(c)
            i += 1
        else:
            m = re.match(r"[\w:]+", t[i:])
            j = i + (m.end() if m else 1)
            if j < len(t) and t[j:].lstrip().startswith("<"):  # template arguments, kept whole
                j = t.index("<", j)
                depth, k = 0, j
                while k < len(t):
                    depth += {"<": 1, ">": -1}.get(t[k], 0)
                    k += 1
                    if depth == 0:
                        break
                words.append(t[i:j].strip() + _squeeze(t[j:k]))
                i = k
            else:
                words.append(t[i:j])
                i = j
    # Segments between pointer and reference marks; each one's cv goes first, sorted.
    parts: list[list[str]] = [[]]
    marks: list[str] = []
    for w in words:
        if w in {"*", "&", "&&"}:
            marks.append(w)
            parts.append([])
        else:
            parts[-1].append(w)
    if not marks or marks[-1] == "*":  # the cv of the outermost level is top-level
        parts[-1] = [w for w in parts[-1] if w not in {"const", "volatile"}]
    out: list[str] = []
    for n, part in enumerate(parts):
        cv = sorted(w for w in part if w in {"const", "volatile"})
        out += [*cv, *(w for w in part if w not in {"const", "volatile"})]
        if n < len(marks):
            out.append(marks[n])
    return " ".join(out)


def _squeeze(text: str) -> str:
    """Template arguments without spaces that do not separate two words."""
    text = re.sub(r"\s+", " ", text)
    return re.sub(r" ?([^\w ]) ?", r"\1", text)


def _closing_paren(signature: str, name: str) -> int:
    m = re.search(rf"\b{re.escape(name)}\s*\(", signature)
    if m is None:
        return len(signature)
    depth = 0
    for i in range(m.end() - 1, len(signature)):
        if signature[i] == "(":
            depth += 1
        elif signature[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(signature)


def _is_template(ws: Workspace, sym: SymbolRow) -> bool:
    """Whether a C++ symbol is a template: its definition starts at the ``template`` keyword."""
    try:
        with (ws.root / sym.path).open("rb") as f:
            for _ in range(sym.start_line - 1):
                f.readline()
            line = f.readline()
    except OSError:
        return False
    return re.match(rb"template\b", line[sym.start_col :]) is not None


def _namespace(ws: Workspace, sym: SymbolRow) -> list[str]:
    """The namespaces a C++ symbol is in, outermost first: the leading parts of its qualified name that
    its enclosing namespace symbols account for (``namespace a::b`` is one symbol of two parts)."""
    chain = []
    owner = ws.store.get_symbol(sym.parent_id) if sym.parent_id else None
    while owner is not None and owner.kind in {"class", "struct", "namespace"}:
        chain.append(owner)
        owner = ws.store.get_symbol(owner.parent_id) if owner.parent_id else None
    for o in chain:  # innermost first: the first namespace met holds every part before it
        if o.kind == "namespace":
            return o.qualname.split("#")[0].split("::")
    return []


def inputs(given: dict[str, Any] | None) -> dict[str, Any]:
    """Inputs as stored and run: ``args``, ``kwargs``, ``init_args`` and ``init_kwargs``, each optional."""
    given = given or {}
    if bad := set(given) - set(_PARTS):
        raise CodeIthaxError("bad_request", f"unknown inputs {sorted(bad)}; use {sorted(_PARTS)}")
    for key, kind in _PARTS.items():
        if key in given and not isinstance(given[key], kind):
            raise CodeIthaxError("bad_request", f"inputs.{key} must be a JSON {'array' if kind is list else 'object'}")
    try:
        text = json.dumps(given, allow_nan=False)
    except ValueError as e:  # NaN and Infinity have no literal to write a test with
        raise CodeIthaxError("bad_request", "inputs are plain JSON: no NaN or Infinity") from e
    if len(text) > MAX_INPUTS:
        raise CodeIthaxError("bad_request", f"inputs have at most {MAX_INPUTS} characters of JSON")
    return {k: given[k] for k in _PARTS if k in given}


def check(ws: Workspace, symbol_id: str, given: dict[str, Any]) -> None:
    """The symbol can run as a block with these inputs: JavaScript has no keyword arguments."""
    sym, _ = target(ws, symbol_id)
    if sym.lang != "py" and (given.get("kwargs") or given.get("init_kwargs")):
        raise CodeIthaxError("bad_request", "only Python takes kwargs or init_kwargs; use args and init_args")
    if sym.lang == "cpp":
        for v in [*given.get("args", []), *given.get("init_args", [])]:
            try:
                cpp_literal(v)
            except ValueError as e:
                raise CodeIthaxError("bad_request", str(e)) from e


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
    block = PyBlock(ws.root / sym.path, sym.qualname, method, **given)
    if sym.lang == "py":
        env = find_python(ws.root)
        if env is None:
            raise JobFailed(NO_PYTHON, "environment")
        runtime = {"python": str(env.python)}
        got = run_python_block(env.python, ws.root, block, lim, stop=ctx.cancelled)
    elif sym.lang == "cpp":
        qualname = sym.qualname.split("#")[0]
        overloaded, declared_static = _overloads(ws, sym, qualname)
        mine = _overload_key(sym.signature or "", sym.name, sym.id)
        cpp = CppBlock(
            ws.root / sym.path, qualname, sym.signature or "", method,
            declared_static or says_static(sym.signature or "", sym.name),
            args=given.get("args", []), init_args=given.get("init_args", []), namespace=_namespace(ws, sym),
            overloaded=overloaded, qualifiers=mine[1] if isinstance(mine, tuple) else (),
        )  # fmt: skip
        try:
            got = run_cpp_block(ws.root, cpp, lim, stop=ctx.cancelled)
            if got["status"] == "build_failed" and needs_other_files(got["build"]):
                got = _with_project_code(ws, ctx, cpp, lim, got)
            if got["status"] == "crashed" and sys.platform != "win32" and not ctx.cancelled():
                got = _sanitized(ws, ctx, cpp, lim, got)
        except (LookupError, ValueError) as e:
            raise JobFailed(str(e), "environment") from e
        runtime = {}
        if build := got.get("build"):
            got["build"] = redact(build)
    else:
        node = shutil.which("node", path=safe_env().get("PATH"))
        if node is None:
            raise JobFailed(NO_NODE, "environment")
        found = js_runner(ws, block.file)
        if found and found[0] == "jest" and _jest_in_node(block.file, ws.root):
            found = None
        runtime = {"node": node, "runner": found[0] if found else "node"}
        try:
            if found:
                framework, project = found
                head = bin_argv(project, framework, ws.root)
                got = run_js_block_in_runner(
                    [node, *head[1:]], framework, project, block, lim, _bin_path(project, ws.root), ctx.cancelled
                )
            else:
                got = run_js_block(node, ws.root, block, lim, stop=ctx.cancelled)
        except RunnerMissing as e:
            raise JobFailed(str(e), "environment") from e
        except ValueError as e:  # TypeScript on a Node without type stripping
            raise JobFailed(str(e), "environment") from e
    for key in ("stdout", "stderr"):  # kept in the job's result: redacted as a stored error is (ADR-50)
        got[key] = redact(got.get(key, ""))
    if value := got.get("value"):  # a secret in what the function returned is hidden as in its output
        got["value"] = _redacted_value(value)
    error = got.get("error")
    if error:
        got["error"] = error = {**error, "message": redact(error["message"]), "traceback": redact(error["traceback"])}
    out: dict[str, Any] = {"symbol_id": symbol_id, "inputs": given, **runtime, **got}
    if error and error.get("traceback"):
        try:
            traced = errors_service.trace(ws, error["traceback"], "block")
            out["error"] = {**error, "error_id": traced["id"], "repeated": traced["repeated"]}
        except CodeIthaxError:  # no frame to read: the result still has the traceback
            pass
    return out


def _bin_path(project: Path, top: Path) -> dict[str, str]:
    """PATH with the project's node_modules/.bin folders first, nearest first, as a test run has it, so
    a runner that starts tools by name finds the project's copies (TEST-08)."""
    found = [d / "node_modules" / ".bin" for d in [project, *project.parents] if d.is_relative_to(top)]
    path = [str(b) for b in found if b.is_dir()]
    rest = safe_env().get("PATH")
    return {"PATH": os.pathsep.join([*path, *([rest] if rest else [])])}


def _redacted_value(value: dict[str, Any]) -> dict[str, Any]:
    """The value with its repr redacted; its JSON is dropped when it holds anything redaction would hide,
    so an export never writes a secret into a test: an export against that run is refused, and one
    without a run checks only that the call returns."""
    out = {**value, "repr": redact(value.get("repr", ""))}
    if "json" in value:
        text = json.dumps(value["json"])
        if redact(text) != text:
            del out["json"]
            out["redacted"] = True
    return out


def listing(ws: Workspace, symbol_id: str) -> dict[str, Any]:
    return {"items": ws.store.block_cases(symbol_id=symbol_id)}


def add_case(ws: Workspace, symbol_id: str, name: str, given: dict[str, Any] | None) -> dict[str, Any]:
    """A named set of inputs for a block (RUN-02)."""
    stored = inputs(given)
    check(ws, symbol_id, stored)
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise CodeIthaxError("bad_request", f"a case needs a name of at most {MAX_NAME} characters")
    case_id = uuid.uuid4().hex
    ws.store.add_block_case(case_id, symbol_id, name, stored, now())
    return get_case(ws, case_id)


def get_case(ws: Workspace, case_id: str) -> dict[str, Any]:
    found = ws.store.block_cases(case_id=case_id)
    if not found:
        raise CodeIthaxError("not_found", f"no block case {case_id}")
    return found[0]


def delete_case(ws: Workspace, case_id: str) -> None:
    if not ws.store.delete_block_case(case_id):
        raise CodeIthaxError("not_found", f"no block case {case_id}")


def _literal(v: Any) -> str:
    """A JSON value as Python source."""
    return repr(v)


def _call_text(args: list[Any], kwargs: dict[str, Any]) -> str:
    parts = [_literal(a) for a in args]
    named = {k: v for k, v in kwargs.items() if k.isidentifier() and not keyword.iskeyword(k)}
    parts += [f"{k}={_literal(v)}" for k, v in named.items()]
    if rest := {k: v for k, v in kwargs.items() if k not in named}:
        parts.append(f"**{_literal(rest)}")
    return ", ".join(parts)


def _shape(ws: Workspace, sym: SymbolRow) -> tuple[bool, bool, bool]:
    """Whether the definition is async, whether it is a static or class method, and whether it is a
    property (read, not called): from the parsed ``def`` at the symbol's line in the file now and its
    decorators, by name as written (``staticmethod``, ``classmethod``, ``property``, ``cached_property``,
    plain or dotted)."""
    try:
        tree = ast.parse((ws.root / sym.path).read_bytes())
    except (OSError, SyntaxError, ValueError) as e:
        raise CodeIthaxError("bad_request", f"{sym.path} does not parse as Python now") from e
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name != sym.name:
            continue
        if not sym.start_line <= node.lineno <= sym.end_line:  # the def line, after any decorator lines
            continue
        names = {_decorator_name(d) for d in node.decorator_list}
        static = bool(names & {"staticmethod", "classmethod"})
        prop = bool(names & {"property", "cached_property"})
        return isinstance(node, ast.AsyncFunctionDef), static, prop
    raise CodeIthaxError(
        "conflict", f"{sym.qualname} is no longer at lines {sym.start_line}-{sym.end_line}; index again"
    )


def _decorator_name(d: ast.expr) -> str:
    """The last name of a decorator: ``functools.cached_property`` and ``cached_property()`` give
    ``cached_property``."""
    if isinstance(d, ast.Call):
        d = d.func
    if isinstance(d, ast.Attribute):
        return d.attr
    return d.id if isinstance(d, ast.Name) else ""


def _expected(ws: Workspace, case: dict[str, Any], job_id: str) -> dict[str, Any]:
    job = ws.store.get_job(job_id)
    res = job.result if job is not None else None
    if job is None or job.type != "blocks.run" or job.state != "done" or not res:
        raise CodeIthaxError("bad_request", f"job {job_id} is no finished block run")
    if res.get("symbol_id") != case["symbol_id"] or res.get("inputs") != case["inputs"]:
        raise CodeIthaxError("bad_request", "that run is not of this case's symbol and inputs")
    if res.get("status") == "returned" and "json" in (res.get("value") or {}):
        return {"returns": res["value"]["json"]}
    if res.get("status") == "raised" and res["error"]["phase"] == "call":
        return {"raises": res["error"]["type"].rsplit(".", 1)[-1]}
    raise CodeIthaxError("bad_request", "only a run that returned JSON or raised in the call can be expected")


def export_case(ws: Workspace, case_id: str, job_id: str | None, path: str | None, write: bool) -> dict[str, Any]:
    """A pytest file that calls the case's block with its inputs (RUN-02). With a finished run of the
    case (``job_id``), the test checks what that run returned or the type it raised; without one, only
    that the call returns. Written into the project when ``write``, never over a file."""
    case = get_case(ws, case_id)
    sym, method = target(ws, case["symbol_id"])
    if sym.lang in {"js", "ts"}:
        return _export_js(ws, case, sym, method, job_id, path, write)
    if sym.lang != "py":
        raise CodeIthaxError("bad_request", "only a Python, JavaScript or TypeScript case turns into a test file")
    module, _ = module_of(ws.root / sym.path)
    if module.split(".")[0] in sys.stdlib_module_names:  # the test's import would get the standard module
        raise CodeIthaxError("bad_request", f"module {module} has a standard library name; a test cannot import it")
    inputs(case["inputs"])  # a case stored before NaN was refused has no literal to write
    top, *rest = sym.qualname.split(".")
    is_async, static, prop = _shape(ws, sym)
    given = case["inputs"]
    owner = ".".join([top, *rest[:-1]])
    if method and not static:
        owner += f"({_call_text(given.get('init_args', []), given.get('init_kwargs', {}))})"
    call = f"{owner}.{rest[-1]}" if method else top
    if prop and method:  # the harness reads a property; arguments have nowhere to go
        if given.get("args") or given.get("kwargs"):
            raise CodeIthaxError("bad_request", "a property takes no args or kwargs")
    else:
        call += f"({_call_text(given.get('args', []), given.get('kwargs', {}))})"
    if is_async:
        call = f"asyncio.run({call})"
    expect = _expected(ws, case, job_id) if job_id else {}
    slug = re.sub(r"[^a-z0-9]+", "_", case["name"].lower()).strip("_") or "case"  # ASCII: always a name
    imports = (["import asyncio"] if is_async else []) + (["import pytest"] if "raises" in expect else [])
    lines = [f"# Made by Code-Ithax from the block case {case['name']!r} of {sym.id!r}.", ""]
    lines += [*imports, ""] if imports else []
    lines += [f"from {module} import {top}", "", "", f"def test_{sym.name}_{slug}():"]
    if "raises" in expect:
        lines += ["    with pytest.raises(BaseException) as raised:", f"        {call}"]
        lines += [f"    assert type(raised.value).__name__ == {expect['raises']!r}"]
    elif "returns" in expect:
        lines += [f"    assert {call} == {_literal(expect['returns'])}"]
    else:
        lines += [f"    {call}"]
    text = "\n".join(lines) + "\n"
    rel = path or f"tests/test_{module.rsplit('.', 1)[-1]}_{sym.name}_{slug}.py"
    out = {"path": rel, "text": text, "written": False}
    if write:
        _write(ws, rel, text)
        out["written"] = True
    return out


_SANITIZE_NOTES = {
    "build_failed": "the sanitized build failed (no sanitizer runtime for this compiler?)",
    "memory": "the sanitized run went over the memory limit (the sanitizers use more memory)",
    "timeout": "the sanitized run went over the time limit",
}


def _sanitized(ws: Workspace, ctx: JobContext, cpp: CppBlock, lim: Limits, crashed: dict[str, Any]) -> dict[str, Any]:
    """A crash run again built with the sanitizers (ADR-68): their report is the error, with the stack
    traced as a pasted report is (ADR-50). The first answer stands, with ``sanitized`` false, when the
    sanitized build fails (no sanitizer runtime) or its run shows no report."""
    code = project_code(ws.root, cpp.file) if "linked" in crashed else None
    again = run_cpp_block(ws.root, cpp, lim, stop=ctx.cancelled, code=code, sanitize=True)
    if again["status"] == "stopped":  # stopped while it ran sanitized: the job was stopped (#249 review)
        return again
    report = again.get("stderr", "")
    found = cpp_errors.parse(report) if again["status"] != "build_failed" else None
    if found is None:  # why there is no report, so a false is not read as "the sanitizers saw nothing" (#249 review)
        note = _SANITIZE_NOTES.get(again["status"], "the sanitized run printed no sanitizer report")
        return {**crashed, "sanitized": False, "sanitize_note": note}
    error = {"phase": "call", "type": found.type, "message": found.message, "traceback": report}
    return {**crashed, "stderr": report, "error": error, "sanitized": True}


def _with_project_code(
    ws: Workspace, ctx: JobContext, cpp: CppBlock, lim: Limits, alone: dict[str, Any]
) -> dict[str, Any]:
    """A block whose call needs other files' code, built again against the project's object files
    (ADR-66): after the workspace's build (ADR-36), so they are current, when it has one. The first
    answer stands when there are no objects; a failed build is the answer, with its output."""
    try:
        ran = cpp_build(ws.root, RunOptions(cancelled=ctx.cancelled))
    except RuntimeError as e:
        if str(e).startswith(CANNOT_START):  # the build program is not there: the environment (#247 review)
            raise JobFailed(str(e), "environment") from e
        if ctx.cancelled():  # a stop while the project builds is a stop, as during the stub's build (#247 review)
            return {"status": "stopped", "stdout": "", "stderr": "", "duration_ms": 0, "exit_code": None}
        return {**alone, "build": f"{alone['build']}\nthe project's build, run to link its code, failed: {e}"}
    if ran:
        ctx.progress(0.0, "built: " + "; ".join(ran))
    code = project_code(ws.root, cpp.file)
    if code is None:
        return alone
    got = run_cpp_block(ws.root, cpp, lim, stop=ctx.cancelled, code=code)
    return {**got, "linked": len(code.own) + len(code.objects)}


def _export_js(
    ws: Workspace, case: dict[str, Any], sym: SymbolRow, method: bool, job_id: str | None, path: str | None, write: bool
) -> dict[str, Any]:
    """A JavaScript or TypeScript case as a test for the project's Vitest or Jest, the runner its block
    runs in (ADR-64 addendum); refused where the block runs in Node, which has no test to write."""
    file = ws.root / sym.path
    found = js_runner(ws, file)
    if found is None or (found[0] == "jest" and _jest_in_node(file, ws.root)):
        raise CodeIthaxError(
            "bad_request", "a JavaScript or TypeScript case turns into a test for the project's Vitest or Jest; "
            "this block runs in Node, so there is none to write"
        )  # fmt: skip
    expect = _expected(ws, case, job_id) if job_id else {}
    slug = re.sub(r"[^a-z0-9]+", "_", case["name"].lower()).strip("_") or "case"
    rel = path or js_export.default_path(sym.path, sym.name, slug)
    want = js_export.TEST_SUFFIX[PurePosixPath(sym.path).suffix]
    if PurePosixPath(rel).suffix != want:  # #241 review: a test the runner could not load or would never take
        raise CodeIthaxError("bad_request", f"a test of this block is a *.test{want} or *.spec{want} file")
    text = js_export.test_text(
        found[0], sym.path, rel, sym.qualname, method, case["inputs"], expect, case["name"], sym.id
    )  # fmt: skip
    out = {"path": rel, "text": text, "written": False, "runner": found[0]}
    if write:
        _write(ws, rel, text, js=True)
        out["written"] = True
    return out


def _write(ws: Workspace, rel: str, text: str, js: bool = False) -> None:
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        raise CodeIthaxError("bad_request", "path is a test file inside the workspace, relative to its root")
    if js and not js_export.JS_TEST_NAME.fullmatch(p.name):
        raise CodeIthaxError("bad_request", "path is a *.test.* or *.spec.* JavaScript or TypeScript file")
    if not js and (p.suffix != ".py" or not p.name.startswith("test_")):
        raise CodeIthaxError("bad_request", "path is a test_*.py file inside the workspace, relative to its root")
    dest = ws.root / Path(*p.parts)
    if not dest.parent.resolve().is_relative_to(ws.root.resolve()):
        raise CodeIthaxError("bad_request", "path leaves the workspace")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with dest.open("x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError as e:
        raise CodeIthaxError("conflict", f"{rel} exists; choose another path") from e
