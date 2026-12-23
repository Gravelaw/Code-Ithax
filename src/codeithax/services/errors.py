"""Traced errors: a pasted or captured stack trace, its frames mapped to symbols, repeats grouped
(TRACE-02, -03, -10, -11; ADR-50).

A trace is parsed (``codeithax.errors``), each frame is mapped to the indexed file and the innermost
symbol whose lines hold the frame's line, and frames in installed packages or the standard library are
marked as library frames. A project frame whose file the index does not hold is kept, unmapped. Secrets
are redacted from the message and the trace before anything is stored, so no later reader (the Errors
screen, an agent, an LLM route in Phase 5) sees them. Errors with the same exception type and the same
project frames are one entry with a count and the time last seen.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from itertools import pairwise
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import unquote

from codeithax.core.errors import CodeIthaxError
from codeithax.core.logging import redact
from codeithax.core.models import Confidence, EdgeKind
from codeithax.errors import cpp, node, python, sourcemap
from codeithax.services.workspaces import Workspace
from codeithax.store.repo import now

MAX_TRACE = 1_000_000  # characters of one pasted trace
MAX_FRAMES = 1_000  # a deeper trace (runaway recursion) keeps its outermost and innermost frames
SOURCES = frozenset({"paste", "mcp", "test", "block"})
_LIBRARY_PARTS = frozenset({"site-packages", "dist-packages", "node_modules"})
_BODIES = frozenset({"function", "method", "test"})  # symbols whose code runs in a frame of its own
_PYTHON_DIR = re.compile(r"^python3(?:\.?\d+)?$")  # python3, python3.12, Python312


def _norm(file: str) -> str:
    return file.replace("\\", "/")


def _is_absolute(file: str) -> bool:
    return PurePosixPath(file).is_absolute() or PureWindowsPath(file).is_absolute()


def _library(file: str) -> bool:
    """A frame in an installed package, the standard library or code with no file (``<frozen ...>``,
    ``<string>``)."""
    if file.startswith(("<", "node:")):  # also Node's own modules (node:internal/...)
        return True
    parts = _norm(file).split("/")
    if _LIBRARY_PARTS & set(parts):
        return True
    # A standard library file: .../lib/python3.12/x.py (lib64 on Fedora and RHEL), or C:/Python312/Lib/x.py.
    low = [p.lower() for p in parts]
    return any(
        _PYTHON_DIR.match(p)
        and ((i > 0 and low[i - 1] in ("lib", "lib64")) or (i + 1 < len(low) and low[i + 1] == "lib"))
        for i, p in enumerate(low)
    )


def _in_root(ws: Workspace, file: str) -> str | None:
    """The frame's path relative to the workspace root, or None when it lies outside."""
    norm = _norm(file)
    root = _norm(str(ws.root)).rstrip("/") + "/"
    if norm.startswith(root) or (PureWindowsPath(file).drive and norm.lower().startswith(root.lower())):
        return norm[len(root) :]
    return None


def _by_name(indexed: set[str], names: dict[str, list[str]]) -> dict[str, list[str]]:
    """Indexed paths by file name, built into ``names`` on first need."""
    if not names:
        for p in indexed:
            names.setdefault(p.rsplit("/", 1)[-1], []).append(p)
    return names


def _project_path(ws: Workspace, file: str, indexed: set[str], names: dict[str, list[str]]) -> str | None:
    """The indexed path a frame's file names: relative to the workspace root, or else the longest
    indexed path its path ends with (a trace from another checkout or a CI machine). A bare file name
    (lldb prints only that) names the one indexed file of that name, if there is exactly one; ``names``
    caches indexed paths by file name."""
    norm = _norm(file)
    if (rel := _in_root(ws, file)) is not None:
        return rel if rel in indexed else None
    if not _is_absolute(file) and (rel := norm.removeprefix("./")) in indexed:
        return rel
    parts = [p for p in norm.split("/") if p]
    if len(parts) == 1 and not file.startswith("<") and not _is_absolute(file):
        same = _by_name(indexed, names).get(parts[0], [])
        return same[0] if len(same) == 1 else None
    for i in range(1, len(parts) - 1):  # the longest tail first, never a file name alone
        if (tail := "/".join(parts[i:])) in indexed:
            return tail
    return None


def _symbol(ws: Workspace, path: str, line: int, name: str, named: dict[str, dict[str, list[str]]]) -> str | None:
    """The innermost symbol whose lines hold ``line`` (a JavaScript constructor for a ``new Class``
    frame). When it is not the function the frame names (a trace from an older or newer version of
    the file, whose lines have moved), the one symbol of the file with that name, if there is exactly
    one."""
    around = ws.store.symbols_around(path, line)
    inner = around[-1] if around else None
    # `new Widget` names the class whose constructor ran: keep the constructor.
    ctor = (
        inner is not None
        and inner.name == "constructor"
        and any(sym.id == inner.parent_id and sym.name == name for sym in around)
    )
    if not name or name.startswith("<") or ctor or (inner is not None and inner.name == name):
        return inner.id if inner else None
    if path not in named:
        named[path] = {}
        for sym in ws.store.symbols_in_file(path):
            named[path].setdefault(sym.name, []).append(sym.id)
    same = named[path].get(name, [])
    if len(same) == 1:
        return same[0]
    return inner.id if inner else None


def _outside(lang: str, file: str, rel: str | None, names: dict[str, list[str]]) -> bool:
    """A frame the index does not hold that is library code all the same: one of Node's own modules
    as Node 14 and older print them (``internal/modules/cjs/loader.js``), or a C or C++ file of a
    system header, the C library or a sanitizer's runtime: an absolute path outside the workspace, a
    path relative to where that library was built (``./nptl/pthread_kill.c``, ``../csu/libc-start.c``),
    or a bare file name (lldb). Any C or C++ file whose name an indexed file has (a project file traced
    from another checkout, a bare name two indexed files share), or a relative path the index does not
    hold, stays unmapped."""
    if lang == "javascript":
        return file.startswith("internal/") and PurePosixPath(file).suffix in ("", ".js")
    if lang != "cpp" or rel is not None:
        return False
    norm = _norm(file)
    if names.get(norm.rsplit("/", 1)[-1]):
        return False
    return _is_absolute(file) or norm.startswith(("./", "../")) or "/" not in norm


_COMPILED = (".js", ".mjs", ".cjs")
_TAIL = 200_000  # bytes read from the end of a compiled file for its sourceMappingURL comment


def _on_disk(root: Path, file: str) -> Path | None:
    """The file a frame or a map names, when it lies inside the workspace (never outside it, links
    resolved) and is a file."""
    try:
        path = (root / file).resolve() if not _is_absolute(file) else Path(file).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, ValueError):
        return None


def _map_of(root: Path, js: Path) -> sourcemap.SourceMap | None:
    """The source map a compiled file names: inline, or a file beside it inside the workspace."""
    try:
        size = js.stat().st_size
        with js.open("rb") as fh:
            fh.seek(max(size - _TAIL, 0))
            tail = fh.read().decode("utf-8", "replace")
            url = sourcemap.url_of(tail)
            # The last line starts before the tail (a long inline map): read the whole file, if a map may be that
            # long once its Base64 is decoded (4 characters for 3 bytes; read() checks MAX_MAP on the JSON).
            if (
                url is None
                and size > _TAIL
                and "\n" not in tail.rstrip()
                and size <= sourcemap.MAX_MAP * 4 // 3 + _TAIL
            ):
                fh.seek(0)
                url = sourcemap.url_of(fh.read().decode("utf-8", "replace"), whole=True)
        if url is None:
            return None
        text = sourcemap.inline(url)
        if text is None:
            if "://" in url or url.startswith("data:"):
                return None
            where = _on_disk(root, str(js.parent / unquote(url)))
            if where is None or where.stat().st_size > sourcemap.MAX_MAP:
                return None
            text = where.read_text("utf-8", "replace")
        found = sourcemap.read(text)
    except (OSError, sourcemap.MapError):
        return None
    found.sources = [_source_path(js.parent, src) for src in found.sources]
    return found


def _source_path(folder: Path, src: str) -> str:
    """Where a map's source lies: relative to the map's folder, or a ``file://`` path; "" for a source with
    another URL scheme (``webpack://``), which names no file."""
    if src.startswith("file://"):
        src = node.file_url(src)
    elif not src or (re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", src) and not _is_absolute(src)):
        return ""
    return os.path.normpath(folder / unquote(src))


Maps = dict[tuple[Path, int, int], sourcemap.SourceMap | None]  # by compiled file, its mtime and size


def _through_maps(ws: Workspace, frames: list[python.Frame], maps: Maps) -> list[python.Frame]:
    """Each frame in compiled JavaScript inside the workspace, at the source line its source map gives
    (TRACE-02, ADR-50 addendum 4): the original file (relative to the map), line and column, the frame's
    function name kept. A frame with no map, a map that cannot be read or a position it does not cover
    is kept as it is; so is a source with a URL scheme (``webpack://``) this cannot place on disk. ``maps``
    keeps the maps read, for the other traces of one test run."""
    root = ws.root.resolve()
    out: list[python.Frame] = []
    for f in frames:
        js = None if _library(f.file) or not f.file.endswith(_COMPILED) else _on_disk(root, _norm(f.file))
        smap = None
        if js is not None:
            try:
                st = js.stat()
            except OSError:
                st = None
            if st is not None:
                key = (js, st.st_mtime_ns, st.st_size)
                if key not in maps:
                    maps[key] = _map_of(root, js)
                smap = maps[key]
        hit = smap.find(f.line, f.column) if smap is not None else None
        if hit is None or not hit[0]:
            out.append(f)
            continue
        out.append(python.Frame(hit[0], hit[1], f.name, hit[2]))
    return out


def _prepare(ws: Workspace, lang: str, parsed: python.ParsedError, maps: Maps) -> None:
    """Cut a trace deeper than ``MAX_FRAMES`` (a gap frame between the halves, so no step crosses the cut),
    then move its compiled JavaScript frames to their sources. Reads files only, so it runs before the
    index lock is taken."""
    frames = parsed.frames
    if len(frames) > MAX_FRAMES:
        gap = python.Frame(f"<{len(frames) - MAX_FRAMES} frames left out>", 0, "")
        frames = [*frames[: MAX_FRAMES // 2], gap, *frames[-MAX_FRAMES // 2 :]]
    parsed.frames = _through_maps(ws, frames, maps) if lang == "javascript" else frames


def _frames(ws: Workspace, parsed: python.ParsedError, lang: str) -> list[dict[str, Any]]:
    frames = parsed.frames
    indexed = ws.store.indexed_paths()
    named: dict[str, dict[str, list[str]]] = {}  # path -> function name -> symbol ids
    names: dict[str, list[str]] = {}  # file name -> indexed paths, filled on first need
    out: list[dict[str, Any]] = []
    for i, f in enumerate(frames):
        rel = _in_root(ws, f.file)  # only the part inside the root says library (.venv), not the root's own path
        library = _library(rel if rel is not None else f.file)
        path = None if library else _project_path(ws, f.file, indexed, names)
        library = library or (path is None and _outside(lang, f.file, rel, _by_name(indexed, names)))
        symbol_id = None if path is None else _symbol(ws, path, f.line, f.name, named)
        out.append(
            {
                "idx": i,
                "file": redact(f.file),
                "line": f.line,
                "name": f.name,
                "path": path,
                "symbol_id": symbol_id,
                "is_library": library,
            }
        )
    return out


def _fingerprint(error_type: str, frames: list[dict[str, Any]]) -> str:
    """The exception type and the project frames (their symbols; file and function when unmapped), so
    the same failure is one entry whatever its message, line numbers or library frames."""
    own = [f for f in frames if not f["is_library"]] or frames
    keys = [f["symbol_id"] or f"{f['path'] or f['file']}:{f['name']}" for f in own]
    return hashlib.sha256("\n".join([error_type, *keys]).encode()).hexdigest()


def _steps(ws: Workspace, frames: list[dict[str, Any]]) -> None:
    """Mark each frame whose caller (the frame before it) has a call edge to it in the index: ``True``
    or ``False`` when both are symbols, ``None`` otherwise. A ``False`` step is a call the static index
    does not know (a dynamic call, or one it could not resolve)."""
    ids = sorted({f["symbol_id"] for f in frames if f["symbol_id"]})
    calls = {
        (src, e.other_id)
        for src, e in ws.store.edges_of(ids, "out", [EdgeKind.CALLS], Confidence.LOW, include_disputed=True)
    }
    prev: str | None = None
    for f in frames:
        sid = f["symbol_id"]
        if prev is None or sid is None:
            f["edge_from_caller"] = None
        else:
            f["edge_from_caller"] = sid == prev or (prev, sid) in calls  # a recursive call is its own edge
        prev = sid


def _state(frame: dict[str, Any]) -> str:
    if frame["is_library"]:
        return "library"
    return "mapped" if frame["symbol_id"] else "unmapped"


def _served(ws: Workspace, err: dict[str, Any]) -> dict[str, Any]:
    if "frames" in err:
        for f in err["frames"]:
            f["state"] = _state(f)
        _steps(ws, err["frames"])
    return err


def _parse(text: str) -> tuple[str, python.ParsedError] | None:
    for lang, parser in (("python", python.parse), ("javascript", node.parse), ("cpp", cpp.parse)):
        if (parsed := parser(text)) is not None:
            return lang, parsed
    return None


def _store(
    ws: Workspace, text: str, lang: str, parsed: python.ParsedError, source: str, test: tuple[str, str] | None = None
) -> tuple[str, bool, int]:
    """Map and store one parsed trace and keep the calls it shows; ``test`` is the (test ID, run ID) of a
    failing test it came from. Returns (error id, repeated, how many new calls were kept). The caller
    holds ``ws.index_lock`` and syncs the edges once new calls were kept."""
    frames = _frames(ws, parsed, lang)
    err = {
        "id": uuid.uuid4().hex,
        "source": source,
        "lang": lang,
        "error_type": parsed.type,
        "message": redact(parsed.message),
        "causes": [redact(c) for c in parsed.causes],
        "path_fingerprint": _fingerprint(parsed.type, frames),
        "last_seen": now(),
        "test_id": test[0] if test else None,
        "run_id": test[1] if test else None,
    }
    error_id, repeated = ws.store.record_error(err, redact(text.replace("\r\n", "\n")), frames)
    return error_id, repeated, _record_calls(ws, error_id, frames)


def trace(ws: Workspace, text: str, source: str = "paste") -> dict[str, Any]:
    """Parse a stack trace, map its frames and store it, or count it as a repeat (``repeated``). The work
    waits for an index pass that is running, so that frames are checked against one index."""
    if source not in SOURCES:
        raise CodeIthaxError("bad_request", f"source must be one of {sorted(SOURCES)}")
    if len(text) > MAX_TRACE:
        raise CodeIthaxError("bad_request", f"a trace has at most {MAX_TRACE} characters")
    found = _parse(text)
    if found is None:
        raise CodeIthaxError(
            "bad_request",
            "no Python traceback, pytest failure report, Node stack, sanitizer report or gdb or lldb backtrace "
            "found in the text",
        )
    _prepare(ws, *found, {})
    with ws.index_lock:  # check and store the calls against one index, and sync edges as a pass does
        error_id, repeated, new = _store(ws, text, *found, source)
        if new:
            ws.store.relink_tests()  # the calls become runtime edges now, as after a coverage run
    return {**get(ws, error_id), "repeated": repeated}


_JS_TYPE = re.compile(r"^([A-Z][\w$]*(?: \[[A-Z_]+\])?): ")  # TypeError: , AssertionError [ERR_ASSERTION]:


def _failure(message: str | None, stack: str) -> tuple[str, tuple[str, python.ParsedError] | None]:
    """A failing test's trace text and what it parses to. A pytest report, or a Node stack with its head
    (Mocha keeps ``err.stack`` whole), is a trace as it is. A JavaScript
    stack (``    at`` lines) follows its message, as Node prints an error; the type is the one the
    message's first line names (``TypeError: ...``), else ``Error``, and the message is the rest, kept
    whole: a matcher's ``Expected: 3`` lines below it never become the type."""
    if not stack.lstrip().startswith("at "):
        text = stack[-MAX_TRACE:]
        return text, _parse(text)
    msg = (message or "").strip()
    text = f"{msg}\n{stack}"[-MAX_TRACE:] if msg else stack[-MAX_TRACE:]
    parsed = node.parse(f"Error: -\n{stack}"[-MAX_TRACE:])
    if parsed is None:
        return text, None
    m = _JS_TYPE.match(msg)
    parsed.type, parsed.message = (m.group(1), msg[m.end() :]) if m else ("Error", msg)
    return text, ("javascript", parsed)


def capture_failures(ws: Workspace, run_id: str, failures: list[tuple[str, str | None, str]]) -> list[tuple[str, bool]]:
    """Store the error of each failing test of a run, (test ID, message, stack), with source ``test``
    (TRACE-01): a stack no parser reads (an assertion report with no frames) is left out. The calls the
    traces show are kept as for a pasted trace, and the edges synced once for the run. Returns (error id,
    repeated) for each stored error."""
    out: list[tuple[str, bool]] = []
    if not failures:
        return out
    maps: Maps = {}  # one read of each map for the whole run
    traces = []
    for test_id, message, stack in failures:
        text, found = _failure(message, stack)
        if found is not None:
            _prepare(ws, *found, maps)
            traces.append((test_id, text, found))
    with ws.index_lock:
        new = 0
        for test_id, text, found in traces:
            error_id, repeated, kept = _store(ws, text, *found, "test", (test_id, run_id))
            new += kept
            out.append((error_id, repeated))
        if new:
            ws.store.relink_tests()
    return out


def calls_run(error_id: str) -> str:
    """The run ID under which a traced error's calls are kept in ``observed_calls``."""
    return f"error:{error_id}"


def _class_named(ws: Workspace, ctor: Any, name: str) -> bool:
    """A ``new Widget`` frame names the class whose constructor ran."""
    parent = ws.store.get_symbol(ctor.parent_id) if ctor.parent_id and name else None
    return parent is not None and parent.name == name


def _record_calls(ws: Workspace, error_id: str, frames: list[dict[str, Any]]) -> int:
    """Keep each call the trace shows between two project symbols as runtime evidence (TRACE-08, ADR-53
    addendum): two frames next to each other, each mapped to a symbol whose current span holds the
    frame's line and that the frame names (a ``<genexpr>``-like frame counts for the function around it
    as the caller only; ``<module>`` only in module-level code), which catches most traces of another
    version of the files (not one where the function kept its name and lines); the callee a different
    symbol than the caller. Called under ``ws.index_lock``. Stored like a test run's calls (ADR-35),
    against the files' indexed content, so an edit to either file retires it, and kept when the error is
    deleted: the call still happened. Returns how many calls were new (not kept already against the same
    content)."""
    syms = {sid: ws.store.get_symbol(sid) for sid in {f["symbol_id"] for f in frames if f["symbol_id"]}}

    def placed(f: dict[str, Any], callee: bool) -> Any:
        s = syms.get(f["symbol_id"]) if f["symbol_id"] else None
        if s is None or not s.start_line <= f["line"] <= s.end_line:
            return None
        name = f["name"] or ""
        last = name.rsplit("::", 1)[-1].rsplit(".", 1)[-1]
        # The frame names the function whose lines hold it. A "<lambda>"-like frame stands for the function
        # around it only as a caller: as a callee the call went to the lambda, not to that function.
        same = s.name in (name, last) or (s.name == "constructor" and _class_named(ws, s, last))
        if not callee and name == "<module>":  # module-level code: no function, method or test holds the line
            around = ws.store.symbols_around(s.path, f["line"])
            if around and around[0].kind == "module" and not any(x.kind in _BODIES for x in around):
                return around[0]
            return None
        if not callee and name.startswith("<"):
            same = True
        return s if same else None

    calls: list[tuple[str, int, str, int, str, int, str]] = []
    for a, b in pairwise(frames):
        caller, callee = placed(a, False), placed(b, True)
        if caller is None or callee is None or caller.id == callee.id:
            continue
        calls.append(
            (caller.path, caller.start_line, caller.name, a["line"], callee.path, callee.start_line, callee.name)
        )
    if not calls:
        return 0
    hashes = {p: h for p in {c[0] for c in calls} | {c[4] for c in calls} if (h := ws.store.file_hash(p))}
    # A call already kept against the same content proves nothing new: no row and no edge sync for it.
    known = ws.store.known_calls(calls, hashes)
    calls = [c for c in dict.fromkeys(calls) if c not in known]
    if calls:
        ws.store.record_calls(calls_run(error_id), calls, hashes)
    return len(calls)


def get(ws: Workspace, error_id: str) -> dict[str, Any]:
    err = ws.store.get_error(error_id)
    if err is None:
        raise CodeIthaxError("not_found", f"no error {error_id}")
    return _served(ws, err)


def listing(ws: Workspace, limit: int = 100, offset: int = 0, test_id: str = "") -> dict[str, Any]:
    """Traced errors, last seen first, one entry per repeated path (TRACE-10); ``test_id`` keeps to those
    that test's latest run raised."""
    if not 1 <= limit <= 1000 or offset < 0:
        raise CodeIthaxError("bad_request", "limit is 1 to 1000 and offset 0 or more")
    total, items = ws.store.errors(limit, offset, test_id)
    return {"items": items, "total": total}


def delete(ws: Workspace, error_id: str) -> None:
    """Delete a traced error. The calls it showed stay runtime evidence (ADR-53 addendum): a test run or
    another error may hold the same row, and the call happened whatever becomes of the error."""
    if not ws.store.delete_error(error_id):
        raise CodeIthaxError("not_found", f"no error {error_id}")
