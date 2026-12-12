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

_PICK = (
    "const pick = (m, n) =>\n"
    '  Object.hasOwn(m, n) && n !== "default" ? m[n] : m.default?.name === n ? m.default : m.default[n];'
)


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
    lines.append(f"const mod = require({spec});" if cjs else f"import * as mod from {spec};")
    lines += [_PICK, ""]
    owner = f"pick(mod, {json.dumps(top)})"
    for part in rest[:-1]:
        owner += f"[{json.dumps(part)}]"
    if not rest:
        call = f"{owner}({args})"
    else:
        last = json.dumps(rest[-1])
        lines += [f"const Owner = {owner};"]
        on = f"Object.hasOwn(Owner, {last}) ? Owner : new Owner({init})" if method else "Owner"
        lines += [
            "const member = () => {",
            f"  const on = {on};",
            f'  return typeof on[{last}] === "function" ? on[{last}]({args}) : on[{last}];',
            "};",
            "",
        ]
        call = "member()"
    lines.append(f"test({json.dumps(case_name)}, async () => {{")
    if "raises" in expect:
        lines += [
            "  let raised;",
            "  try {",
            f"    await {call};",
            "  } catch (e) {",
            "    raised = e;",
            "  }",
            f"  expect(raised?.name ?? typeof raised).toBe({json.dumps(expect['raises'])});",
        ]
    elif "returns" in expect:
        lines.append(f"  expect(await {call}).toEqual({json.dumps(expect['returns'])});")
    else:
        lines.append(f"  await {call};")
    lines += ["});", ""]
    return "\n".join(lines)
