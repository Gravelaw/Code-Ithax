"""A JavaScript or TypeScript block case as a Vitest or Jest test file (RUN-02, ADR-64 addendum).

The test calls the block as the harness does (ADR-59): the top-level name from the file's exports, its
default export or ``module.exports``; a method on ``new Class(...init_args)`` unless the class has it as
its own (static) property; a getter or a field read when it is not a function. A promise is awaited.
It checks the JSON value of a run that returned, or the ``name`` of what a run raised in the call.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any

#: The test's suffix for a block's file, in the same dialect (Jest never takes `.test.mjs`, and a
#: block in such a file runs in Node there, so it has no export: see ``services.blocks``).
TEST_SUFFIX = {
    ".tsx": ".tsx", ".jsx": ".jsx", ".ts": ".ts", ".mts": ".mts", ".cts": ".ts",
    ".js": ".js", ".mjs": ".mjs", ".cjs": ".js",
}  # fmt: skip
JS_TEST_NAME = re.compile(r".+\.(test|spec)\.(c|m)?[jt]sx?$")

# The harness's `exported` (ADR-59): a named export, the default export by its function's name, or a
# property of the default export (module.exports); else the harness's ReferenceError (#241 review).
_EXPORTED = """const exported = (ns, name) => {
  if (Object.hasOwn(ns, name) && name !== "default") return ns[name];
  const d = ns.default;
  if (typeof d === "function" && d.name === name) return d;
  if (d !== null && (typeof d === "object" || typeof d === "function") && Object.hasOwn(d, name)) return d[name];
  throw new ReferenceError(`${name} is not exported by this file, so it cannot be reached to run`);
};"""
# What the harness calls a raised value's type (#241 review): an Error's name, else its constructor's.
_TYPE = (
    "const typeOf = (v) =>\n"
    '  v instanceof Error && v.name ? v.name : v === null ? "null" : typeof v !== "object" && typeof v !== "function"\n'
    '    ? typeof v : v.constructor?.name || (typeof v === "function" ? "Function" : "Object");'
)
# How the harness reaches a member, before the call (its import and init phases): a static member on the
# class; on an instance, a getter is read, a method called, an own field called only when it is a function.
# `prepare` builds the instance; `run` is the call phase, the only part a raise test checks (#241 review).
_MEMBER = """const prepare = (Owner, name, init, method) => {
  if (!method || typeof Owner !== "function" || Object.hasOwn(Owner, name)) return { on: Owner, how: "own" };
  let how = "field";
  for (let p = Owner.prototype; p && p !== Object.prototype; p = Object.getPrototypeOf(p)) {
    const d = Object.getOwnPropertyDescriptor(p, name);
    if (!d) continue;
    how = typeof d.get === "function" ? "get" : typeof d.value === "function" ? "call" : "none";
    break;
  }
  if (how === "none") throw new ReferenceError(`${name} is no method or getter of ${Owner.name}, so it cannot be run`);
  return { on: new Owner(...init), how };
};
const run = ({ on, how }, name, args) => {
  if (how === "get") return on[name];
  if (how === "field" && typeof on[name] !== "function") {
    throw new ReferenceError(`${name} is no method or getter of ${on.constructor.name}, so it cannot be run`);
  }
  return typeof on[name] === "function" ? on[name](...args) : on[name];
};"""


def default_path(block_rel: str, name: str, slug: str) -> str:
    """`src/cart.greet-two_items.test.ts` beside `src/cart.ts`: where the runner's default patterns find it
    and the block's file is a sibling."""
    p = PurePosixPath(block_rel)
    stem = p.name.rsplit(".", 1)[0]
    return str(p.with_name(f"{stem}.{name}-{slug.replace('_', '-')}.test{TEST_SUFFIX[p.suffix]}"))


def test_text(
    framework: str,
    block_rel: str,
    test_rel: str,
    qualname: str,
    method: bool,
    given: dict[str, Any],
    expect: dict[str, Any],
    case_name: str,
    symbol_id: str,
) -> str:
    """The test file's text. The block's file is imported by its path relative to the test, with its
    suffix. Jest gets ``require`` for a plain `.js` file, which a Jest project with no transform reads
    as CommonJS; everything else is an ES module ``import``."""
    rel = os.path.relpath(Path(block_rel), Path(test_rel).parent).replace(os.sep, "/")
    spec = json.dumps(rel if rel.startswith(".") else f"./{rel}")
    top, *rest = qualname.split(".")
    args = ", ".join(json.dumps(a) for a in given.get("args", []))
    init = ", ".join(json.dumps(a) for a in given.get("init_args", []))
    cjs = framework == "jest" and block_rel.endswith(".js")
    # JSON strings escape line breaks (U+2028 too), so the name never ends the comment line.
    lines = [
        "// @ts-nocheck",
        f"// Made by Code-Ithax from the block case {json.dumps(case_name)} of {json.dumps(symbol_id)}.",
    ]
    if framework == "vitest":
        lines.append('import { expect, test } from "vitest";')
    # A required CommonJS file is its module.exports, which an import() would give as the default export;
    # a Babel-transformed ES module, marked `__esModule`, is its namespace already (#241 review).
    if cjs:
        lines += [f"const m = require({spec});", "const ns = m && m.__esModule ? m : { default: m };"]
    else:
        lines.append(f"import * as ns from {spec};")
    lines += [_EXPORTED, *([_TYPE] if "raises" in expect else []), *([_MEMBER] if rest else []), ""]
    reach = [f"  const top = exported(ns, {json.dumps(top)});"]
    if not rest:
        call = f"top({args})"
    else:
        owner = "top" + "".join(f"[{json.dumps(part)}]" for part in rest[:-1])
        reach.append(f"  const at = prepare({owner}, {json.dumps(rest[-1])}, [{init}], {json.dumps(method)});")
        call = f"run(at, {json.dumps(rest[-1])}, [{args}])"
    lines.append(f"test({json.dumps(case_name)}, async () => {{")
    lines += reach
    if "raises" in expect:
        lines += [
            "  let raised;",
            "  try {",
            f"    await {call};",
            "  } catch (e) {",
            "    raised = e;",
            "  }",
            f"  expect(typeOf(raised)).toBe({json.dumps(expect['raises'])});",
        ]
    elif "returns" in expect:
        lines.append(f"  expect(await {call}).toEqual({json.dumps(expect['returns'])});")
    else:
        lines.append(f"  await {call};")
    lines += ["});", ""]
    return "\n".join(lines)
