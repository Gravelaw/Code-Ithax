"""Run a JavaScript or TypeScript block in the project's own Vitest or Jest, through a scratch test
written beside its file (RUN-01, RUN-03, ADR-64).

These tests use small stand-ins for the two runners, Node scripts installed where the real ones would
be, that load the scratch test and run its one test as the runner would; `tests/e2e/test_blocks_in_runners.py`
runs real Vitest and Jest on `.tsx` files with jsdom.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.index.ignore import BLOCK_SCRATCH, IgnoreRules
from codeithax.runner import blocks as runner_blocks
from codeithax.runner.blocks import PyBlock, scratch_test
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
writeFileSync(process.env.SEEN_ARGS, JSON.stringify(args));
if (process.env.NO_MATCH) { console.error("No test files found, exiting with code 1"); process.exit(1); }
const at = args.indexOf("--runTestsByPath");
const file = at >= 0 ? args[at + 1] : resolve(args[1]);
const tests = [];
globalThis.test = (name, fn) => tests.push(fn);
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
}
"""
# The same in CommonJS, as a Jest project with no transform has it.
CALC_CJS = CALC.replace("export function", "function").replace("export class", "class")
CALC_CJS += "\nmodule.exports = { add, fail, Box };\n"


def _install(root: Path, package: str) -> None:
    """A stand-in for `package` in root/node_modules: its bin, and for Vitest the `test` export."""
    pkg = root / "node_modules" / package
    (pkg / "bin").mkdir(parents=True)
    (pkg / "bin" / "run.mjs").write_text(FAKE_RUNNER)
    meta: dict[str, Any] = {"name": package, "version": "0.0.0", "type": "module", "bin": {package: "bin/run.mjs"}}
    if package == "vitest":
        (pkg / "index.mjs").write_text("export const test = (...a) => globalThis.test(...a);\n")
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
    wid = _open(services, root)

    got = _run(services, wid, "js:web/src/calc.js:add", inputs={"args": [2, 3]})
    assert got["status"] == "returned" and got["value"]["json"] == 5, json.dumps(got)
    assert got["runner"] == package and "1 passed" in got["stdout"]
    args = json.loads(seen.read_text())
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
    set_trusted(root, True)
    wid = _open(services, root)
    got = _run(services, wid, "js:src/calc.js:add", inputs={"args": [1, 2]})
    assert got["value"]["json"] == 3 and got["runner"] == "node", got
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
    assert 'import("./view.tsx")' in tsx and f"{json.dumps(str(result))}" in tsx and "}, 5000);" in tsx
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
