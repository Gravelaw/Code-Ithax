"""Run a JavaScript or TypeScript block in the project's own Vitest or Jest, through a scratch test
written beside its file (RUN-01, RUN-03, ADR-64).

These tests use small stand-ins for the two runners, Node scripts installed where the real ones would
be, that load the scratch test and run its one test as the runner would; `tests/e2e/test_blocks_in_runners.py`
runs real Vitest and Jest on `.tsx` files with jsdom.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.index.ignore import BLOCK_SCRATCH, IgnoreRules
from codeithax.runner import blocks as runner_blocks
from codeithax.runner.blocks import PyBlock, scratch_test
from codeithax.services import js_export
from codeithax.services.core import Services

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

# A stand-in runner: finds the scratch test in its arguments as Vitest (`run <relative path>`) or Jest
# (`--runTestsByPath <path>`) take it, gives it a `test` (a global, and the `vitest` module's export) and
# runs the test it registered. Vitest's stand-in imports it as an ES module; Jest's requires it as
# CommonJS and, like Jest with no transform, cannot parse an `import` or `export` statement. With
# NO_MATCH set it runs nothing, as a runner whose file patterns leave the name out.
FAKE_RUNNER = """import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
const args = process.argv.slice(2);
writeFileSync(process.env.SEEN_ARGS, JSON.stringify({ args, path: process.env.PATH }));
if (process.env.HANG) await new Promise((r) => setTimeout(r, 60_000));
if (process.env.NO_MATCH) { console.error("No test files found, exiting with code 1"); process.exit(1); }
const at = args.indexOf("--runTestsByPath");
const file = at >= 0 ? args[at + 1] : resolve(args[1]);
const tests = [];
globalThis.test = (name, fn) => tests.push(fn);
globalThis.expect = (got) => ({
  toEqual: (want) => { if (JSON.stringify(got) !== JSON.stringify(want)) throw new Error(`${got} != ${want}`); },
  toBe: (want) => { if (got !== want) throw new Error(`${got} !== ${want}`); },
});
if (at >= 0) {
  if (/^\\s*(import|export)\\s/m.test(readFileSync(file, "utf-8"))) {
    console.error("Jest encountered an unexpected token");
    process.exit(1);
  }
  createRequire(import.meta.url)(file);
} else {
  await import(pathToFileURL(file).href);
}
for (const fn of tests) await fn();
console.log("1 passed");
process.exit(0);
"""

CALC = """export function add(a, b) {
  return a + b;
}

export async function chat(n) {
  console.log("n is", n);
  process.stdout.write(Buffer.from("buf\\n"));
  await new Promise((done) => process.stdout.write("", done));  // #241 review: the callback is called
  process.stderr.write("raw\\n");
  console.trace("here");
  return n;
}

export function loud() {
  for (let i = 0; i < 20000; i++) console.log("line", i);
  return 1;
}

export const tools = {
  inc(n) {
    return n + 1;
  },
};

export function odd() {
  throw { code: 7 };
}

export function fail() {
  return inner();
}

function inner() {
  throw new RangeError("too far");
}

export class Box {
  constructor(n) {
    this.n = n;
  }
  twice() {
    return this.n * 2;
  }
  get half() {
    return this.n / 2;
  }
  static make(n) {
    return n * 10;
  }
  plus = (k) => this.n + k;
}
"""
# The same in CommonJS, as a Jest project with no transform has it.
CALC_CJS = (
    CALC.replace("export async function", "async function")
    .replace("export function", "function")
    .replace("export class", "class")
    .replace("export const", "const")
)
CALC_CJS += "\nmodule.exports = { add, chat, loud, tools, odd, fail, Box };\n"


SOLO = (
    "class Solo {\n  constructor(n) {\n    this.n = n;\n  }\n  twice() {\n    return this.n * 2;\n  }\n}\n"
    "module.exports = Solo;\n"
)
# what Babel makes of `export default function App(n) { return n + 1; }`
BABEL_APP = (
    '"use strict";\nObject.defineProperty(exports, "__esModule", { value: true });\n'
    "exports.default = App;\nfunction App(n) {\n  return n + 1;\n}\n"
)


def _install(root: Path, package: str) -> None:
    """A stand-in for `package` in root/node_modules: its bin, and for Vitest the `test` export."""
    pkg = root / "node_modules" / package
    (pkg / "bin").mkdir(parents=True)
    (pkg / "bin" / "run.mjs").write_text(FAKE_RUNNER)
    meta: dict[str, Any] = {"name": package, "version": "0.0.0", "type": "module", "bin": {package: "bin/run.mjs"}}
    if package == "vitest":
        (pkg / "index.mjs").write_text(
            "export const test = (...a) => globalThis.test(...a);\nexport const expect = (v) => globalThis.expect(v);\n"
        )
        meta["exports"] = {".": "./index.mjs"}
    (pkg / "package.json").write_text(json.dumps(meta))


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


def _project(tmp_path: Path, package: str) -> Path:
    root = tmp_path / "proj"
    (root / "web" / "src").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"name": "top", "private": True}))
    kind = {"type": "module"} if package == "vitest" else {}  # Jest with no transform: CommonJS
    (root / "web" / "package.json").write_text(json.dumps({"name": "web", **kind, "devDependencies": {package: "*"}}))
    _install(root, package)  # hoisted to the workspace root, as npm and pnpm workspaces put it
    (root / "node_modules" / ".bin").mkdir()
    (root / "web" / "node_modules" / ".bin").mkdir(parents=True)
    (root / "web" / "src" / "calc.js").write_text(CALC if package == "vitest" else CALC_CJS)
    (root / "web" / "src" / "esm.mjs").write_text("export function mul(a, b) {\n  return a * b;\n}\n")
    view = "function View() {\n  return 1;\n}\n"
    view = "export " + view if package == "vitest" else view + "module.exports = { View };\n"
    (root / "web" / "src" / "view.jsx").write_text(view)
    set_trusted(root, True)
    return root


def _open(services: Services, root: Path) -> str:
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _run(services: Services, wid: str, symbol: str, **kw: Any) -> dict[str, Any]:
    job = services.start_block_run(wid, symbol, **kw)["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "done", got
    return dict(got["result"])


@pytest.mark.parametrize("package", ["vitest", "jest"])
def test_blocks_run_in_the_projects_runner(
    package: str, tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, package)
    seen = tmp_path / "args.json"
    monkeypatch.setenv("SEEN_ARGS", str(seen))  # run_limited's filtered environment drops it otherwise
    monkeypatch.setattr(runner_blocks, "run_limited", _passing(runner_blocks.run_limited, {"SEEN_ARGS": str(seen)}))
    if package == "jest":  # #241 review: require() as import() has it (module.exports, a Babel ES module)
        (root / "web" / "src" / "solo.js").write_text(SOLO)
        (root / "web" / "src" / "app.js").write_text(BABEL_APP)
    wid = _open(services, root)
    if package == "jest":
        solo = _run(services, wid, "js:web/src/solo.js:Solo.twice", inputs={"init_args": [4]})
        assert solo["status"] == "returned" and solo["value"]["json"] == 8, solo
        app = _run(services, wid, "js:web/src/app.js:App", inputs={"args": [2]})
        assert app["status"] == "returned" and app["value"]["json"] == 3, app
        for name in ("solo.js", "app.js"):
            (root / "web" / "src" / name).unlink()

    got = _run(services, wid, "js:web/src/calc.js:add", inputs={"args": [2, 3]})
    assert got["status"] == "returned" and got["value"]["json"] == 5, json.dumps(got)
    assert got["runner"] == package and got["stdout"] == ""  # #239 review: the runner's report is not the block's
    seen_run = json.loads(seen.read_text())
    args = seen_run["args"]
    bins = [p for p in seen_run["path"].split(os.pathsep) if p.endswith(".bin")]  # nearest first (TEST-08)
    assert bins == [str(root / "web" / "node_modules" / ".bin"), str(root / "node_modules" / ".bin")], bins
    chat = _run(services, wid, "js:web/src/calc.js:chat", inputs={"args": [7]})
    assert (chat["stdout"], chat["value"]["json"]) == ("n is 7\nbuf\n", 7), chat
    assert chat["stderr"].startswith("raw\nTrace: here\n    at "), chat  # #241 review: as Node's console has it
    loud = _run(services, wid, "js:web/src/calc.js:loud")  # #241 review: the block's output is capped
    lines = "".join(f"line {i}\n" for i in range(20000))  # the first lines, whole up to the cap (#241 review)
    assert loud["value"]["json"] == 1 and loud["stdout"] == lines[: runner_blocks.MAX_OUTPUT], len(loud["stdout"])
    if package == "vitest":  # run from web/, the folder whose package.json names the runner
        assert args[0] == "run" and args[1].startswith("src/calc.codeithax-block-") and args[1].endswith(".test.js")
        assert "--coverage.enabled=false" in args
    else:
        assert args[0] == "--runTestsByPath" and Path(args[1]).parent == root / "web" / "src"
        assert {"--ci", "--forceExit", "--coverage=false"} <= set(args)
    assert "--testTimeout=10000" in args  # the run's time limit, not the runner's 5 s default
    assert sorted(p.name for p in (root / "web" / "src").iterdir()) == ["calc.js", "esm.mjs", "view.jsx"]  # removed

    box = _run(services, wid, "js:web/src/calc.js:Box.twice", inputs={"init_args": [4]})
    assert box["value"]["json"] == 8, box
    jsx = _run(services, wid, "js:web/src/view.jsx:View")  # taken once a runner is there; Node cannot import
    want = "crashed" if package == "vitest" else "returned"  # a .test.jsx, but can require one (e2e: real JSX)
    assert jsx["runner"] == package and jsx["status"] == want, jsx
    assert sorted(p.name for p in (root / "web" / "src").iterdir()) == ["calc.js", "esm.mjs", "view.jsx"]

    # #239 review: an .mjs block in a Jest project runs in Node (Jest's patterns never take a .test.mjs)
    mjs = _run(services, wid, "js:web/src/esm.mjs:mul", inputs={"args": [2, 4]})
    assert mjs["value"]["json"] == 8 and mjs["runner"] == ("vitest" if package == "vitest" else "node"), mjs

    raised = _run(services, wid, "js:web/src/calc.js:fail")
    err = raised["error"]
    assert raised["status"] == "raised" and err["phase"] == "call" and err["type"] == "RangeError", raised
    assert "calc.js" in err["traceback"] and BLOCK_SCRATCH not in err["traceback"]  # the scratch test's frames left out
    assert err.get("error_id")  # traced to Errors like any block's raise


def _passing(real: Any, extra: dict[str, str]) -> Any:
    def run(cmd: list[str], cwd: Path, limits: Any = None, env: dict[str, str] | None = None, stop: Any = None) -> Any:
        return real(cmd, cwd, limits, {**(env or {}), **extra}, stop)

    return run


def test_a_runner_that_never_runs_the_test_and_one_not_installed(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path, "vitest")
    extra = {"SEEN_ARGS": str(tmp_path / "args.json"), "NO_MATCH": "1"}
    monkeypatch.setattr(runner_blocks, "run_limited", _passing(runner_blocks.run_limited, extra))
    wid = _open(services, root)
    got = _run(services, wid, "js:web/src/calc.js:add", inputs={"args": [1, 1]})
    assert got["status"] == "crashed" and "No test files found" in got["stderr"], got  # its output says why
    assert sorted(p.name for p in (root / "web" / "src").iterdir()) == ["calc.js", "esm.mjs", "view.jsx"]

    shutil.rmtree(root / "node_modules")  # named in package.json, never installed
    job = services.start_block_run(wid, "js:web/src/calc.js:add", inputs={"args": [1, 1]})["job_id"]
    services.jobs.wait(job, timeout=60)
    failed = services.job_status(wid, job)
    assert failed["state"] == "failed" and "vitest is not installed" in json.dumps(failed), failed


def test_without_a_runner_js_runs_in_node_and_jsx_is_refused(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "plain"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"name": "plain", "type": "module"}))
    (root / "src" / "calc.js").write_text(CALC)
    (root / "src" / "view.tsx").write_text("export function View(): number {\n  return 1;\n}\n")
    (root / "src" / "gen.js").write_text(
        "export function* each(xs) {\n  yield* xs;\n}\n"
        "class Generator {}\nexport function made() {\n  return new Generator();\n}\n"
    )
    set_trusted(root, True)
    wid = _open(services, root)
    got = _run(services, wid, "js:src/calc.js:add", inputs={"args": [1, 2]})
    assert got["value"]["json"] == 3 and got["runner"] == "node", got
    got = _run(services, wid, "js:src/gen.js:each", inputs={"args": [[1]]})
    assert got["value"]["type"] == "Generator" and got["value"]["lazy"], got  # not run yet (ADR-77)
    got = _run(services, wid, "js:src/gen.js:made")
    assert got["value"]["type"] == "Generator" and "lazy" not in got["value"], got  # a class of that name
    with pytest.raises(CodeIthaxError, match="Vitest or Jest, and this project has neither"):
        services.start_block_run(wid, "ts:src/view.tsx:View")


def test_the_nearest_package_names_the_runner(tmp_path: Path) -> None:
    from codeithax.services.blocks import js_runner

    class Ws:
        root = tmp_path / "ws"

    ws: Any = Ws()
    (ws.root / "a" / "b").mkdir(parents=True)
    (ws.root / "c").mkdir()
    (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"jest": "*"}}))  # above the workspace
    assert js_runner(ws, ws.root / "a" / "b" / "x.ts") is None
    (ws.root / "jest.config.js").write_text("module.exports = {};\n")
    assert js_runner(ws, ws.root / "a" / "b" / "x.ts") == ("jest", ws.root)
    (ws.root / "a" / "package.json").write_text(json.dumps({"devDependencies": {"vitest": "*"}}))
    assert js_runner(ws, ws.root / "a" / "b" / "x.ts") == ("vitest", ws.root / "a")
    assert js_runner(ws, ws.root / "c" / "y.ts") == ("jest", ws.root)
    (ws.root / "a" / "b" / "package.json").write_text(json.dumps({"name": "b"}))  # names neither: look further up
    assert js_runner(ws, ws.root / "a" / "b" / "x.ts") == ("vitest", ws.root / "a")


def test_scratch_test_text(tmp_path: Path) -> None:
    result = tmp_path / "r.json"
    tsx = scratch_test("vitest", PyBlock(tmp_path / "view.tsx", "View", False, args=[1]), result, 5000)
    assert tsx.startswith("// @ts-nocheck") and 'import { test } from "vitest";' in tsx
    assert (
        'load("./view.tsx")' in tsx
        and "(m) => import(m)" in tsx
        and f"{json.dumps(str(result))}" in tsx
        and "}, 5000);" in tsx
    )
    assert "function plain(" in tsx and "SHARED END" not in tsx and "import.meta" not in tsx
    mjs = scratch_test("jest", PyBlock(tmp_path / "lib.mjs", "Cart.greet", True, init_args=["a"]), result, 5000)
    assert "import " not in mjs.replace("import(", "") and "export " not in mjs  # #239: CommonJS Jest parses it
    assert 'load("./lib.mjs")' in mjs and 'typeof require === "function"' in mjs
    assert '"qualname": "Cart.greet", "method": true' in mjs and '"init_args": ["a"]' in mjs


def test_scratch_tests_are_never_indexed(tmp_path: Path) -> None:
    assert BLOCK_SCRATCH == runner_blocks.SCRATCH_MARK
    rules = IgnoreRules(tmp_path)
    assert rules.ignored("web/src/view.codeithax-block-0123456789ab.test.tsx")
    assert not rules.ignored("web/src/view.test.tsx")


def test_a_run_past_its_limit_leaves_no_scratch_test(
    tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#239 review: the scratch test goes however the run ends, a timeout and a stop included."""
    root = _project(tmp_path, "jest")
    extra = {"SEEN_ARGS": str(tmp_path / "args.json"), "HANG": "1"}
    monkeypatch.setattr(runner_blocks, "run_limited", _passing(runner_blocks.run_limited, extra))
    wid = _open(services, root)
    got = _run(services, wid, "js:web/src/calc.js:add", inputs={"args": [1, 1]}, timeout_s=1)
    assert got["status"] == "timeout", got
    job = services.start_block_run(wid, "js:web/src/calc.js:add", inputs={"args": [1, 1]}, timeout_s=60)["job_id"]
    for _ in range(100):  # cancel once the runner has started
        if list((root / "web" / "src").glob("*codeithax-block*")):
            break
        time.sleep(0.05)
    services.cancel_job(wid, job)
    services.jobs.wait(job, timeout=60)
    assert services.job_status(wid, job)["state"] == "cancelled"
    assert sorted(p.name for p in (root / "web" / "src").iterdir()) == ["calc.js", "esm.mjs", "view.jsx"]


def test_an_es_module_jest_project_runs_js_in_node(tmp_path: Path, services: Services) -> None:
    """#239 review: Jest runs ES modules only behind a Node flag, so in a `"type": "module"` package a
    `.js` or `.ts` block runs in Node; `.jsx` and `.tsx` still go to Jest."""
    from codeithax.services.blocks import _jest_in_node

    root = _project(tmp_path, "jest")
    web = root / "web"
    (web / "package.json").write_text(json.dumps({"type": "module", "devDependencies": {"jest": "*"}}))
    (web / "src" / "calc.js").write_text(CALC)
    wid = _open(services, root)
    got = _run(services, wid, "js:web/src/calc.js:add", inputs={"args": [2, 2]})
    assert got["value"]["json"] == 4 and got["runner"] == "node", got
    # #241 review: Jest reads "type" for .js only; .ts, .tsx and .jsx stay in Jest
    assert not any(_jest_in_node(web / "src" / f, web) for f in ("a.ts", "v.tsx", "v.jsx"))
    case = services.add_block_case(wid, "js:web/src/calc.js:add", "x", {"args": [1, 2]})
    with pytest.raises(CodeIthaxError, match="runs in Node"):  # a Jest project's Node block: no test
        services.export_block_case(wid, case["id"])
    mjs = services.add_block_case(wid, "js:web/src/esm.mjs:mul", "y", {"args": [1, 2]})
    with pytest.raises(CodeIthaxError, match="runs in Node"):
        services.export_block_case(wid, mjs["id"])
    (web / "src" / "package.json").write_text("{}")  # a nearer package.json without "type" is CommonJS
    assert not _jest_in_node(web / "src" / "a.js", web) and _jest_in_node(web / "src" / "a.cjs", web)


@pytest.mark.parametrize("package", ["vitest", "jest"])
def test_cases_export_as_tests_for_the_runner(
    package: str, tmp_path: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RUN-02 (ADR-64 addendum): a JavaScript case turns into a test beside its block, for the runner the
    block runs in, checking the run's JSON value or the name of what it raised; the stand-in runner
    passes each. Jest gets `require` for a plain .js file (CommonJS with no transform), Vitest `import`."""
    root = _project(tmp_path, package)
    extra = {"SEEN_ARGS": str(tmp_path / "seen.json")}
    monkeypatch.setattr(runner_blocks, "run_limited", _passing(runner_blocks.run_limited, extra))
    wid = _open(services, root)
    paths: list[str] = []
    case_ids: list[str] = []
    jobs: list[str] = []
    for symbol, inputs, name in [
        ("js:web/src/calc.js:add", {"args": [2, 3]}, "Two and three"),
        ("js:web/src/calc.js:fail", {}, "fails"),
        ("js:web/src/calc.js:Box.twice", {"init_args": [4]}, "twice"),
        ("js:web/src/calc.js:odd", {}, "odd"),  # #241 review: a thrown non-Error is "Object", as the run says
        ("js:web/src/calc.js:Box.half", {"init_args": [4]}, "half"),  # a getter is read
        ("js:web/src/calc.js:Box.make", {"args": [3]}, "make"),  # #241 review: a static method on the class
        ("js:web/src/calc.js:Box.plus", {"init_args": [4], "args": [1]}, "plus"),  # an own arrow field
    ]:
        case = services.add_block_case(wid, symbol, name, inputs)
        job = services.start_block_run(wid, symbol, case_id=case["id"])["job_id"]
        services.jobs.wait(job, timeout=60)
        out = services.export_block_case(wid, case["id"], job_id=job, write=True)
        assert out["written"] and out["runner"] == package, out
        case_ids.append(case["id"])
        jobs.append(job)
        paths.append(out["path"])
        no_run = services.export_block_case(wid, case["id"])  # without a run: only that the call returns
        assert "expect(" not in no_run["text"] and no_run["path"] == out["path"]
    assert paths[0] == "web/src/calc.add-two-and-three.test.js"
    text = (root / paths[0]).read_text()
    assert ('require("./calc.js")' in text) == (package == "jest") and "toEqual(5)" in text
    assert 'toBe("RangeError")' in (root / paths[1]).read_text()
    assert 'toBe("Object")' in (root / paths[3]).read_text()
    assert "toEqual(30)" in (root / paths[5]).read_text() and "toEqual(5)" in (root / paths[6]).read_text()
    # a function reached through an object (a TypeScript namespace's, say): the index has no such symbol
    # in plain JavaScript, so the text is made directly and run like the others
    nested = js_export.test_text(
        package,
        "web/src/calc.js",
        "web/src/tools.test.js",
        "tools.inc",
        False,
        {"args": [1]},
        {"returns": 2},
        "inc",
        "x",
    )
    (root / "web" / "src" / "tools.test.js").write_text(nested)
    paths.append("web/src/tools.test.js")
    # a test in another folder imports the block by its relative path
    custom = services.export_block_case(wid, case_ids[0], job_id=jobs[0], path="web/test/sum.test.js", write=True)
    assert ('"../src/calc.js"' in custom["text"]) and custom["written"]
    paths.append(custom["path"])
    if package == "jest":  # #241 review: module.exports that is the class or the function itself
        (root / "web" / "src" / "solo.js").write_text(SOLO)
        (root / "web" / "src" / "app.js").write_text(BABEL_APP)  # a Babel ES module's default export
        (root / "web" / "src" / "one.js").write_text("module.exports = function one(n) {\n  return n + 1;\n};\n")
        for rel, qualname, method, given, want in [
            ("web/src/solo.js", "Solo.twice", True, {"init_args": [4]}, 8),
            ("web/src/one.js", "one", False, {"args": [1]}, 2),
            ("web/src/app.js", "App", False, {"args": [2]}, 3),
        ]:
            text = js_export.test_text(
                package, rel, rel[:-3] + ".x.test.js", qualname, method, given, {"returns": want}, "c", "x"
            )
            (root / (rel[:-3] + ".x.test.js")).write_text(text)
            paths.append(rel[:-3] + ".x.test.js")
    entry = root / "node_modules" / package / "bin" / "run.mjs"
    # #241 review: a raise test fails when the block is gone, though the lookup would raise the same type
    gone = js_export.test_text(
        package, "web/src/calc.js", "web/src/gone.test.js", "gone", False, {}, {"raises": "TypeError"}, "g", "x"
    )
    (root / "web" / "src" / "gone.test.js").write_text(gone)
    argv = (
        ["run", "src/gone.test.js"] if package == "vitest" else ["--runTestsByPath", str(root / "web/src/gone.test.js")]
    )
    env = {**os.environ, "SEEN_ARGS": str(tmp_path / "seen.json")}
    res = subprocess.run([NODE or "node", str(entry), *argv], cwd=root / "web", env=env, capture_output=True, text=True)
    assert res.returncode != 0 and "gone is not exported" in res.stderr, res.stdout + res.stderr
    for rel in paths:
        argv = ["run", rel[len("web/") :]] if package == "vitest" else ["--runTestsByPath", str(root / rel)]
        env = {**os.environ, "SEEN_ARGS": str(tmp_path / "seen.json")}
        res = subprocess.run(
            [NODE or "node", str(entry), *argv], cwd=root / "web", env=env, capture_output=True, text=True
        )
        assert res.returncode == 0, res.stdout + res.stderr
    with pytest.raises(CodeIthaxError, match="exists"):
        services.export_block_case(wid, case_ids[0], path=paths[2], write=True)
    with pytest.raises(CodeIthaxError, match="test"):
        services.export_block_case(wid, case_ids[0], path="web/src/notatest.js", write=True)
    # #241 review: the test is in the block's own dialect, one the runner takes (.test.js for a .js block)
    for bad in ("web/src/x.test.mjs", "web/src/x.test.ts", "web/src/x.spec.cjs", "web/src/x.test.jsx"):
        with pytest.raises(CodeIthaxError, match=r"\*\.test\.js or \*\.spec\.js"):
            services.export_block_case(wid, case_ids[0], path=bad)
    jsx = services.add_block_case(wid, "js:web/src/view.jsx:View", "v", {})
    with pytest.raises(CodeIthaxError, match=r"\*\.test\.jsx"):
        services.export_block_case(wid, jsx["id"], path="web/src/view.test.js")
    assert services.export_block_case(wid, jsx["id"], path="web/src/view.spec.jsx")["path"].endswith(".spec.jsx")
    # #241 review: the REST answer names the runner
    from fastapi.testclient import TestClient

    from codeithax.api.app import create_app

    port, token = 47126, "t" * 40
    with TestClient(create_app(services, token, port), base_url=f"http://127.0.0.1:{port}") as c:
        c.headers["Authorization"] = f"Bearer {token}"
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases/{case_ids[0]}/export")
        assert r.status_code == 200 and r.json()["runner"] == package and not r.json()["written"], r.json()
        r = c.post(f"/api/v1/ws/{wid}/blocks/cases/{case_ids[0]}/export", json={"path": "web/src/x.test.mjs"})
        assert r.status_code == 400 and r.json()["code"] == "bad_request", r.json()


def test_a_case_of_a_block_that_runs_in_node_has_no_test_to_export(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "plain"
    (root / "src").mkdir(parents=True)
    (root / "src" / "calc.js").write_text(CALC)
    set_trusted(root, True)
    wid = _open(services, root)
    case = services.add_block_case(wid, "js:src/calc.js:add", "x", {"args": [1, 2]})
    with pytest.raises(CodeIthaxError, match="runs in Node"):
        services.export_block_case(wid, case["id"])


def test_default_test_paths_and_a_jest_config_without_a_package(tmp_path: Path) -> None:
    from codeithax.services.blocks import _jest_in_node
    from codeithax.services.js_export import default_path

    assert default_path("src/a.cts", "f", "x_y") == "src/a.f-x-y.test.ts"
    assert default_path("src/a.cjs", "f", "x") == "src/a.f-x.test.js"
    assert default_path("src/a.mts", "f", "x") == "src/a.f-x.test.mts"
    assert default_path("src/a.tsx", "View", "x") == "src/a.View-x.test.tsx"
    # #241 review: the folder naming Jest by a jest.config has no package.json; the one above decides
    (tmp_path / "pkg" / "app" / "src").mkdir(parents=True)
    (tmp_path / "pkg" / "package.json").write_text(json.dumps({"type": "module"}))
    (tmp_path / "pkg" / "app" / "jest.config.js").write_text("export default {};\n")
    assert _jest_in_node(tmp_path / "pkg" / "app" / "src" / "a.js", tmp_path)
    assert not _jest_in_node(tmp_path / "pkg" / "app" / "src" / "a.js", tmp_path / "pkg" / "app")
