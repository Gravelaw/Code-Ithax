"""Run one JavaScript or TypeScript function or method with JSON inputs, in Node (RUN-01, RUN-03, ADR-59)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.core.trust import set_trusted
from codeithax.runner import blocks as runner_blocks
from codeithax.services.core import Services

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

CART = """import { rate } from "./money.mjs";

export function total(prices) {
  console.log("adding", prices.length);
  return prices.reduce((a, b) => a + b, 0) * (1 + rate());
}

export const twice = (n) => n * 2;

export class Cart {
  constructor(owner) {
    this.owner = owner;
  }
  greet(word) {
    return `${word}, ${this.owner}`;
  }
  static zero() {
    return 0;
  }
  get size() {
    return 3;
  }
  async later() {
    return [1, 2];
  }
  boom() {
    return helper(this.owner);
  }
}

function helper(x) {
  throw new TypeError(`bad ${x}`);
}

function hidden() {
  return 1;
}

export default function main() {
  return "main";
}

export function linger() {
  setTimeout(() => {}, 60_000);
  return 1;
}

export function odd() {
  return { gone: undefined, map: new Map([[1, 2]]), neg: -0 };
}

export function slow() {
  for (;;) {}
}

export function quit() {
  process.exit(3);
}

export class Locked {
  #secret() {
    return 1;
  }
  set only(v) {
    this.v = v;
  }
  go = (n) => n + 1;
}

export class Picky {
  constructor(n) {
    if (!n) throw new RangeError("need n");
    this.n = n;
  }
  get double() {
    return this.n * 2;
  }
}

export function leaky() {
  console.log("key sk-abcdefghijklmnopqrstuvwx");
  return { password: "hunter2xyz" };
}
"""


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=2)
    yield s
    s.close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "money.mjs").write_text("export function rate() {\n  return 0.5;\n}\n")
    (root / "src" / "cart.mjs").write_text(CART)
    (root / "src" / "old.cjs").write_text("function sub(a, b) {\n  return a - b;\n}\nmodule.exports = { sub };\n")
    (root / "src" / "typed.ts").write_text(
        "export function scale(n: number, by: number = 3): number {\n  return n * by;\n}\n"
    )
    (root / "src" / "view.tsx").write_text("export function View(): number {\n  return 1;\n}\n")
    set_trusted(root, True)
    return root


def _open(services: Services, project: Path) -> str:
    wid = str(services.open_workspace(project)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=60)
    return wid


def _run(services: Services, wid: str, symbol: str, **kw: Any) -> dict[str, Any]:
    job = services.start_block_run(wid, symbol, **kw)["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "done", got
    return dict(got["result"])


def test_js_functions_and_methods_run_in_node(project: Path, services: Services) -> None:
    wid = _open(services, project)
    cart = "js:src/cart.mjs"
    total = _run(services, wid, f"{cart}:total", inputs={"args": [[1, 3]]})
    assert total["status"] == "returned" and total["value"] == {"type": "number", "repr": "6", "json": 6}
    assert total["stdout"] == "adding 2\n" and total["node"]
    assert _run(services, wid, f"{cart}:twice", inputs={"args": [4]})["value"]["json"] == 8
    greet = _run(services, wid, f"{cart}:Cart.greet", inputs={"args": ["hi"], "init_args": ["ann"]})
    assert greet["value"]["json"] == "hi, ann"
    assert _run(services, wid, f"{cart}:Cart.zero")["value"]["json"] == 0  # static: on the class
    assert _run(services, wid, f"{cart}:Cart.size", inputs={"init_args": [1]})["value"]["json"] == 3  # read
    assert _run(services, wid, f"{cart}:Cart.later", inputs={"init_args": [1]})["value"]["json"] == [1, 2]
    assert _run(services, wid, f"{cart}:main")["value"]["json"] == "main"  # the default export
    assert _run(services, wid, "js:src/old.cjs:sub", inputs={"args": [4, 1]})["value"]["json"] == 3  # CommonJS
    linger = _run(services, wid, f"{cart}:linger")  # a timer left open never holds the run
    assert linger["status"] == "returned" and linger["duration_ms"] < 10_000
    odd = _run(services, wid, f"{cart}:odd")
    assert "json" not in odd["value"] and "Map(1)" in odd["value"]["repr"]  # would not read back from JSON


def test_js_errors_limits_and_refusals(project: Path, services: Services) -> None:
    wid = _open(services, project)
    cart = "js:src/cart.mjs"
    boom = _run(services, wid, f"{cart}:Cart.boom", inputs={"init_args": ["x"]})
    error = boom["error"]
    assert boom["status"] == "raised" and error["phase"] == "call" and error["type"] == "TypeError"
    assert error["message"] == "bad x" and "codeithax_block" not in error["traceback"]
    traced = services.get_error(wid, error["error_id"])
    assert sorted(f["symbol_id"] for f in traced["frames"] if f.get("symbol_id")) == [
        f"{cart}:Cart.boom",
        f"{cart}:helper",
    ]
    hidden = _run(services, wid, f"{cart}:hidden")
    assert hidden["error"]["phase"] == "import" and "not exported" in hidden["error"]["message"]
    assert _run(services, wid, f"{cart}:slow", timeout_s=1)["status"] == "timeout"
    assert _run(services, wid, f"{cart}:quit")["status"] == "crashed"
    leaky = _run(services, wid, f"{cart}:leaky")
    assert "sk-abcdefghijklmnop" not in json.dumps(leaky) and "hunter2xyz" not in json.dumps(leaky)

    with pytest.raises(CodeIthaxError, match="only Python takes kwargs"):
        services.start_block_run(wid, f"{cart}:total", inputs={"kwargs": {"prices": []}})
    with pytest.raises(CodeIthaxError, match="only Python takes kwargs"):
        services.add_block_case(wid, f"{cart}:Cart.greet", "k", {"init_kwargs": {"owner": "a"}})
    setter = _run(services, wid, f"{cart}:Locked.only")  # #223 review: a setter alone cannot run
    assert setter["error"]["phase"] == "import" and "no method or getter" in setter["error"]["message"]
    field = _run(services, wid, f"{cart}:Locked.go", inputs={"args": [1]})  # #225 review: a class-field method
    assert field["status"] == "returned" and field["value"]["json"] == 2, field
    private = [r["id"] for r in services.search_symbols(wid, "secret")["items"] if r["name"] == "#secret"]
    assert private, services.search_symbols(wid, "secret")
    with pytest.raises(CodeIthaxError, match="private"):
        services.start_block_run(wid, private[0])
    with pytest.raises(CodeIthaxError, match="Vitest or Jest, and this project has neither"):
        services.start_block_run(wid, "ts:src/view.tsx:View")
    case = services.add_block_case(wid, f"{cart}:twice", "two", {"args": [2]})
    with pytest.raises(CodeIthaxError, match="this block runs in Node"):
        services.export_block_case(wid, case["id"])
    with pytest.raises(CodeIthaxError, match="function or method can run as a block"):
        services.start_block_run(wid, f"{cart}:Cart")


@pytest.mark.skipif(
    NODE is None or runner_blocks.node_version(NODE) < (22, 6), reason="Node 22.6 or later strips types"
)
def test_typescript_runs_with_node_type_stripping(project: Path, services: Services) -> None:
    wid = _open(services, project)
    got = _run(services, wid, "ts:src/typed.ts:scale", inputs={"args": [2]})
    assert got["status"] == "returned" and got["value"]["json"] == 6


def test_node_flags_follow_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Type stripping is behind a flag from 22.6 to 22.17 and 23.0 to 23.5, on by default after; older
    Nodes cannot run TypeScript and .tsx needs a build."""
    versions = {"a": (22, 6, 0), "b": (22, 18, 0), "c": (23, 1, 0), "d": (24, 0, 0), "e": (20, 11, 1), "f": ()}
    monkeypatch.setattr(runner_blocks, "node_version", lambda node: versions[node])
    ts = Path("x.ts")
    assert runner_blocks.node_flags("a", ts) == ["--experimental-strip-types"]
    assert runner_blocks.node_flags("b", ts) == []
    assert runner_blocks.node_flags("c", ts) == ["--experimental-strip-types"]
    assert runner_blocks.node_flags("d", Path("x.mts")) == []
    assert runner_blocks.node_flags("e", Path("x.js")) == []
    for old in ("e", "f"):
        with pytest.raises(ValueError, match=r"Node 22\.6 or later"):
            runner_blocks.node_flags(old, ts)
    with pytest.raises(ValueError, match="needs a build"):
        runner_blocks.node_flags("d", Path("x.tsx"))


def test_typescript_on_an_old_node_fails_the_job_with_the_reason(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_blocks, "node_version", lambda node: (20, 0, 0))
    wid = _open(services, project)
    job = services.start_block_run(wid, "ts:src/typed.ts:scale", inputs={"args": [2]})["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "failed" and "Node 22.6 or later" in json.dumps(got)


def test_no_node_and_a_failed_constructor(
    project: Path, services: Services, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#223 review: a constructor that throws is phase init; no Node on PATH fails the job with the
    reason; a failed version read is never kept, a good one is kept per file time."""
    from codeithax.services import blocks as service_blocks

    wid = _open(services, project)
    picky = _run(services, wid, "js:src/cart.mjs:Picky.double", inputs={"init_args": [0]})
    assert picky["error"]["phase"] == "init" and picky["error"]["type"] == "RangeError"
    assert _run(services, wid, "js:src/cart.mjs:Picky.double", inputs={"init_args": [2]})["value"]["json"] == 4

    fake = tmp_path / "node"
    fake.write_text("")
    assert runner_blocks.node_version(str(fake)) == ()  # not a program: read fails, nothing kept
    assert not [k for k in runner_blocks._versions if k[0] == str(fake)]
    assert NODE is not None and runner_blocks.node_version(NODE) == runner_blocks.node_version(NODE) != ()
    assert [k for k in runner_blocks._versions if k[0] == NODE]

    monkeypatch.setattr(service_blocks.shutil, "which", lambda *a, **k: None)
    job = services.start_block_run(wid, "js:src/cart.mjs:twice", inputs={"args": [1]})["job_id"]
    services.jobs.wait(job, timeout=60)
    got = services.job_status(wid, job)
    assert got["state"] == "failed" and "no Node.js found" in json.dumps(got)
