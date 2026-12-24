import type { components } from "@codeithax/api-client";
import { describe, expect, it } from "vitest";
import { hoverMarkdown } from "./hover.ts";

type Def = components["schemas"]["DefinitionOut"];
type Detail = components["schemas"]["SymbolDetailOut"];

const symbol = {
  id: "py:pkg/m.py:f",
  kind: "function",
  name: "f",
  qualname: "pkg.m.f`x",
  path: "pkg/m.py",
  lang: "py",
  start_line: 5,
  end_line: 6,
  signature: null,
  docstring: null,
  parent_id: null,
  is_test: false,
};
const detail: Detail = {
  ...symbol,
  callers: [],
  callees: [],
  children: [],
  getter: false,
  unfollowed: { calls_in: 0, calls_out: 0 },
  disputed: { calls_in: 0, calls_out: 0 },
};
const def = (match: Def["match"], extra: Partial<Def> = {}): Def => ({
  path: "pkg/a.py",
  line: 3,
  column: 5,
  name: "f",
  match,
  symbol,
  ...extra,
});

describe("hoverMarkdown", () => {
  it("names what a use stands for, with its calls and tests, and says how sure that is only when it is not", () => {
    expect(hoverMarkdown(def("reference", { confidence: "medium", how: "import" }), detail, [])).toBe(
      "**Code-Ithax** function `pkg.m.f'x`\n\nLikely this one, but nothing confirmed it.\n\n0 callers, 0 callees, no tests.",
    );
    expect(hoverMarkdown(def("reference", { confidence: "low", how: "name" }), detail, [])).toBe(
      "**Code-Ithax** function `pkg.m.f'x`\n\nA guess: only the name matches.\n\n0 callers, 0 callees, no tests.",
    );
    expect(hoverMarkdown(def("reference", { confidence: "high", how: "import" }), detail, [])).toBe(
      "**Code-Ithax** function `pkg.m.f'x`\n\n0 callers, 0 callees, no tests.",
    );
  });

  it("counts only call edges", () => {
    const e = {
      other_id: "g",
      other_name: "g",
      other_path: "pkg/a.py",
      other_kind: "function",
      other_parent: null,
      kind: "calls",
      confidence: "high",
      resolver: "import",
      line: 3,
      args: null,
      disputed: false,
    } satisfies Detail["callers"][number];
    const mixed = {
      ...detail,
      callers: [e, { ...e, kind: "imports" }, { ...e, kind: "tests" }],
      callees: [{ ...e, kind: "reads" }],
    };
    expect(hoverMarkdown(def("definition"), mixed, [])).toBe(
      "**Code-Ithax** function `pkg.m.f'x`\n\n1 caller, 0 callees, no tests.",
    );
  });

  it("says how many callers and callees are not confirmed", () => {
    const doubted = { ...detail, disputed: { calls_in: 9, calls_out: 2 } };
    expect(hoverMarkdown(def("definition"), doubted, [])).toContain(
      "0 callers (9 more not confirmed), 0 callees (2 more not confirmed), no tests.",
    );
  });

  it("leaves the resolution out on a definition, and callees out for a class", () => {
    const cls = { ...detail, kind: "class" };
    expect(hoverMarkdown(def("definition", { symbol: { ...symbol, kind: "class" } }), cls, [])).toBe(
      "**Code-Ithax** class `pkg.m.f'x`\n\n0 callers, no tests.",
    );
  });

  it("shows nothing for a library name, an enclosing symbol or no symbol", () => {
    expect(hoverMarkdown(def("reference", { symbol: null }), detail, [])).toBeNull();
    expect(hoverMarkdown(def("enclosing"), detail, [])).toBeNull();
    expect(hoverMarkdown(def("none"), detail, [])).toBeNull();
    expect(hoverMarkdown(def("definition"), null, [])).toBeNull();
  });
});
