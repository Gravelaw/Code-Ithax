"""Run one block, a single function or method with given inputs, under limits (RUN-01, RUN-03, ADR-57).

Python: ``py_block/codeithax_block.py`` runs in the project's interpreter. JavaScript and TypeScript
(ADR-59): ``js_block/codeithax_block.mjs`` runs in Node, or, in a project with Vitest or Jest, a scratch
test with the same code runs in that runner (ADR-64). Each writes its answer to a file in the run's
scratch folder. Every run has a time and a memory limit, and the environment is the
filtered one of ``run_limited``; this is not a sandbox, so only trusted workspaces may call it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.runner.limits import Limits, RunResult, run_limited, safe_env

HARNESS = Path(__file__).parent / "py_block" / "codeithax_block.py"
JS_HARNESS = Path(__file__).parent / "js_block" / "codeithax_block.mjs"
TS_SUFFIXES = (".ts", ".mts", ".cts")
MAX_OUTPUT = 64_000  # bytes of stdout and of stderr kept with a result
MAX_ANSWER = 4_000_000  # bytes of an answer file: the harnesses cap what they write well below it


@dataclass
class PyBlock:
    file: Path  # absolute
    qualname: str
    method: bool
    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)
    init_args: list[Any] = field(default_factory=list)
    init_kwargs: dict[str, Any] = field(default_factory=dict)


def module_of(file: Path) -> tuple[str, Path]:
    """A Python file's module name and its source root, the nearest folder above it that is not a
    package, as the harness imports it."""
    folder, parts = file.parent, [] if file.name == "__init__.py" else [file.stem]
    while (folder / "__init__.py").is_file() and folder.parent != folder:
        parts.insert(0, folder.name)
        folder = folder.parent
    return ".".join(parts), folder


def _text(data: bytes) -> str:
    """Output as text, with Windows line ends read as ``\\n``."""
    return data[:MAX_OUTPUT].decode("utf-8", "replace").replace("\r\n", "\n")


def run_python_block(
    python: Path, root: Path, block: PyBlock, limits: Limits, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """The result of calling ``block`` with ``python`` from ``root``. ``status`` is ``returned`` (with
    ``value``: type, repr and, when it is JSON, ``json``), ``raised`` (with ``error``: phase import, init
    or call, type, message, traceback), ``timeout``, ``memory`` (a limit was hit), ``stopped``, or
    ``crashed`` (the process ended with no answer); stdout and stderr come with each."""
    request = {
        "root": str(root), "file": str(block.file), "qualname": block.qualname, "method": block.method,
        "args": block.args, "kwargs": block.kwargs, "init_args": block.init_args, "init_kwargs": block.init_kwargs,
    }  # fmt: skip
    head = [str(python), "-X", "utf8", str(HARNESS)]
    return _run(head, request, root, limits, {"PYTHONDONTWRITEBYTECODE": "1"}, stop)


def node_flags(node: str, file: Path) -> list[str]:
    """Node's flags to load ``file``: a TypeScript file needs Node's type stripping, from Node 22.6, and
    behind a flag before 22.18 and 23.6. Raises ``ValueError`` for a ``.tsx`` file, which needs a build,
    and for TypeScript on an older Node."""
    if file.suffix == ".tsx":
        raise ValueError("a .tsx file needs a build to run; run a block in a .ts or .js file")
    if file.suffix not in TS_SUFFIXES:
        return []
    version = node_version(node)
    if version < (22, 6):
        shown = ".".join(map(str, version)) if version else "unknown"
        raise ValueError(f"TypeScript blocks need Node 22.6 or later (this Node is {shown})")
    on = version >= (23, 6) or (22, 18) <= version < (23, 0)
    return [] if on else ["--experimental-strip-types"]


_versions: dict[tuple[str, int], tuple[int, ...]] = {}


def node_version(node: str) -> tuple[int, ...]:
    """The version of this Node as numbers, or ``()`` when it cannot be read. A version read is kept per
    path and file time, so a Node upgraded in place is read again; a failed read is never kept."""
    try:
        key = (node, os.stat(node).st_mtime_ns)
    except OSError:
        return ()
    if key in _versions:
        return _versions[key]
    try:
        got = subprocess.run(
            [node, "-p", "process.versions.node"],
            capture_output=True, text=True, timeout=30, env=safe_env(), check=False,
        )  # fmt: skip
        version = tuple(int(x) for x in got.stdout.strip().split("."))
    except (OSError, subprocess.SubprocessError, ValueError):
        return ()
    _versions[key] = version
    return version


def run_js_block(
    node: str, root: Path, block: PyBlock, limits: Limits, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """As ``run_python_block``, for a JavaScript or TypeScript function or method run by ``node``.
    JavaScript has no keyword arguments, so ``kwargs`` and ``init_kwargs`` must be empty."""
    request = {
        "root": str(root), "file": str(block.file), "qualname": block.qualname, "method": block.method,
        "args": block.args, "init_args": block.init_args,
    }  # fmt: skip
    head = [node, *node_flags(node, block.file), "--no-warnings", str(JS_HARNESS)]
    return _run(head, request, root, limits, {}, stop)


#: The scratch test's suffix for a block's file: one the runners' default patterns take, of the same dialect.
SCRATCH_SUFFIX = {
    ".tsx": ".tsx", ".jsx": ".jsx", ".ts": ".ts", ".mts": ".mts", ".cts": ".cts",
    ".js": ".js", ".mjs": ".mjs", ".cjs": ".cjs",
}  # fmt: skip
SCRATCH_MARK = ".codeithax-block-"  # in every scratch test's name: `cart.codeithax-block-<hex>.test.tsx`
# Frames of the runner itself, which come after the project's in a stack trace.
_RUNNER_FRAMES = r"[\\/]node_modules[\\/](?:vitest|@vitest|vite-node|tinypool|jest-[\w-]+|@jest|expect)[\\/]"


def scratch_test(framework: str, block: PyBlock, result: Path, timeout_ms: int) -> str:
    """The text of the scratch test that runs a block in the project's Vitest or Jest (ADR-64): the
    Node harness's shared part, with the block's file loaded from its path relative to the test, which
    sits beside it, so the runner's transforms, aliases and environment (jsdom or happy-dom) apply to it
    as to the project's own tests. The answer goes to ``result``.

    Vitest always reads a test as an ES module. Jest reads one as CommonJS unless the project runs it
    with native ES modules, and with no transform it cannot parse ``import`` statements: so the Jest test
    has none, and takes Node's modules and the block's file with ``require`` where there is one (a
    transform makes the file loadable by it) and with ``import()`` where there is not."""
    text = JS_HARNESS.read_text("utf-8")
    shared = text[text.index("// SHARED START") : text.index("// SHARED END")]
    spec = json.dumps("./" + block.file.name)  # with its suffix: never a sibling of the same stem (a built `.js`)
    req = {"qualname": block.qualname, "method": block.method, "args": block.args, "init_args": block.init_args}
    head = ["// @ts-nocheck", "/* eslint-disable */"]
    head.append("// Written by Code-Ithax to run one block, and removed when the run ends (ADR-64).")
    if framework == "vitest":
        head += ['import { writeFileSync } from "node:fs";', 'import { format, inspect } from "node:util";']
        head.append('import { Buffer } from "node:buffer";')  # a DOM environment may have no global Buffer
        head.append('import { test } from "vitest";')
        body = ["  const load = (m) => import(m);", "  const asImported = (ns) => ns;"]
    else:
        head.append("let inspect;")
        body = [
            '  const load = (m) => (typeof require === "function" ? Promise.resolve(require(m)) : import(m));',
            # What require() gives, as import() would give it: a transformed ES module (`__esModule`) is
            # its namespace already; a CommonJS module.exports is the default export (#241 review).
            "  const asImported = (m) =>",
            '    typeof require !== "function" || (m && m.__esModule) ? m : { default: m };',
            '  const { writeFileSync } = await load("node:fs");',
            '  const { format } = await load("node:util");',
            '  const { Buffer } = await load("node:buffer");',
            '  ({ inspect } = await load("node:util"));',
        ]
    # The block's own output, kept apart from the runner's reporter (#239 review): console calls and
    # writes to process.stdout and process.stderr while the call runs.
    body += [
        '  const said = { stdout: "", stderr: "" };',
        "  const kept = [];",
        "  const put = (o, k, v) => { kept.push([o, k, o[k]]); o[k] = v; };",
        # only what still fits is kept, so a block that prints much pays nothing past the cap (#241 review)
        "  const add = (k, t) => {",
        f"    const room = {MAX_OUTPUT} - said[k].length;",
        "    if (room > 0) said[k] += t.slice(0, room);",
        "  };",
        '  const to = (k) => (...a) => add(k, format(...a) + "\\n");',
        '  for (const m of ["log", "info", "debug", "dir", "dirxml", "table"]) put(console, m, to("stdout"));',
        '  for (const m of ["warn", "error"]) put(console, m, to("stderr"));',
        '  put(console, "trace", (...a) => {',
        '    add("stderr", `Trace: ${format(...a)}\\n${new Error().stack.split("\\n").slice(2).join("\\n")}\\n`);',
        "  });",
        '  put(console, "assert", (ok, ...a) => {',
        '    if (!ok) add("stderr", `Assertion failed${a.length ? ": " + format(...a) : ""}\\n`);',
        "  });",
        # a stream's write: Buffers decoded, and a callback given last called as the stream would (#241 review)
        "  const writer = (k) => (c, ...rest) => {",
        '    const enc = typeof rest[0] === "string" ? rest[0] : "utf8";',
        '    add(k, typeof c === "string" ? c : Buffer.from(c.buffer ?? c, c.byteOffset, c.byteLength).toString(enc));',
        '    const done = rest.find((r) => typeof r === "function");',
        "    if (done) queueMicrotask(() => done());",
        "    return true;",
        "  };",
        '  put(process.stdout, "write", writer("stdout"));',
        '  put(process.stderr, "write", writer("stderr"));',
        "  let out;",
        "  try {",
        f"    out = await call({json.dumps(req)}, () => load({spec}).then(asImported), ours);",
        "  } finally {",
        "    for (const [o, k, v] of kept.reverse()) o[k] = v;",
        "  }",
        f'  writeFileSync({json.dumps(str(result))}, JSON.stringify({{ ...out, ...said }}), "utf-8");',
    ]
    lines = [
        *head,
        shared,
        f"const ours = (l) => l.includes({json.dumps(SCRATCH_MARK)}) ||",
        f"  new RegExp({json.dumps(_RUNNER_FRAMES)}).test(l);",
        'test("codeithax block", async () => {',
        *body,
        f"}}, {timeout_ms});",
        "",
    ]
    return "\n".join(lines)


def run_js_block_in_runner(
    head: list[str],
    framework: str,
    project: Path,
    block: PyBlock,
    limits: Limits,
    env: dict[str, str],
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """As ``run_js_block``, in the project's own Vitest or Jest (``head`` starts it: ``node <entry>``),
    run in ``project``, the folder whose package.json names the runner. The scratch test is written
    beside the block's file under a name no other file has, and removed when the run ends; the answer
    goes to a file outside the project. No answer means the runner never ran the test: its output says
    why (a file pattern that leaves the name out, a config that fails to load)."""
    folder = Path(tempfile.mkdtemp(prefix="codeithax-block-"))
    suffix = SCRATCH_SUFFIX[block.file.suffix]
    stem = block.file.name.rsplit(".", 1)[0]
    scratch = block.file.with_name(f"{stem}{SCRATCH_MARK}{uuid.uuid4().hex[:12]}.test{suffix}")
    answer = folder / "result.json"
    ms = max(1000, round((limits.timeout_s or 60) * 1000))
    try:
        with scratch.open("x", encoding="utf-8") as f:
            f.write(scratch_test(framework, block, answer, ms))
        rel = scratch.relative_to(project).as_posix()
        if framework == "vitest":
            argv = [*head, "run", rel, f"--testTimeout={ms}", "--coverage.enabled=false", "--reporter=dot"]
        else:
            argv = [*head, "--runTestsByPath", str(scratch), f"--testTimeout={ms}", "--ci", "--forceExit"]
            argv += ["--coverage=false", "--watchman=false"]
        env = {"CI": "true", "NO_COLOR": "1", "FORCE_COLOR": "0", **env}
        res = run_limited(argv, project, limits, env=env, stop=stop)
        return _answer(res, answer, stop)
    finally:
        scratch.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)


def _run(
    head: list[str],
    request: dict[str, Any],
    root: Path,
    limits: Limits,
    env: dict[str, str],
    stop: Callable[[], bool] | None,
) -> dict[str, Any]:
    folder = Path(tempfile.mkdtemp(prefix="codeithax-block-"))
    try:
        req, answer = folder / "request.json", folder / "result.json"
        req.write_text(json.dumps(request), "utf-8")
        res = run_limited([*head, str(req), str(answer)], root, limits, env=env, stop=stop)
        return _answer(res, answer, stop)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _answer(res: RunResult, answer: Path, stop: Callable[[], bool] | None) -> dict[str, Any]:
    """The run's answer from its file, with its output; or why there is none."""
    out: dict[str, Any] = {
        "stdout": _text(res.stdout),
        "stderr": _text(res.stderr),
        "duration_ms": round(res.duration_s * 1000),
        "exit_code": res.returncode,
    }
    if res.killed_for_memory:
        return {"status": "memory", **out}
    if res.timed_out:
        return {"status": "stopped" if stop is not None and stop() else "timeout", **out}
    try:
        if answer.stat().st_size > MAX_ANSWER:  # never load what no harness writes (#241 review)
            return {"status": "crashed", **out}
        got = json.loads(answer.read_text("utf-8"))
    except (OSError, ValueError):
        return {"status": "crashed", **out}
    for key in ("stdout", "stderr"):  # the block's own, from a scratch test (ADR-64), not the runner's
        if isinstance(got.get(key), str):
            out[key] = _text(got.pop(key).encode("utf-8"))
    return {**got, **out}
