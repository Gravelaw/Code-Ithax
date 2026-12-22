import type { components } from "@codeithax/api-client";
import { describe, expect, it } from "vitest";
import manifest from "../package.json" with { type: "json" };
import { LANGUAGES, lensSymbols, symbolLenses, testsSummary } from "./lenses.ts";

type Outline = components["schemas"]["OutlineItemOut"];
type Detail = components["schemas"]["SymbolDetailOut"];
type Test = components["schemas"]["LinkedTestOut"];
type Edge = components["schemas"]["EdgeOut"];

const sym = (id: string, kind: string, line: number, children: Outline[] = []): Outline => ({
  id,
  kind,
  name: id,
  qualname: id,
  path: "pkg/m.py",
  lang: "py",
  start_line: line,
  end_line: line + 1,
  signature: null,
  docstring: null,
  parent_id: null,
  is_test: kind === "test",
  children,
});

const edge = (other: string, path: string, line: number | null): Edge => ({
  other_id: other,
  other_name: other,
  other_path: path,
  other_kind: "function",
  other_parent: null,
  kind: "calls",
  confidence: "high",
  resolver: "import",
  line,
  args: null,
  disputed: false,
});

const test = (
  id: string,
  last: Test["last_status"],
  file: string | null = "tests/test_m.py",
  line: number | null = 4,
): Test => ({
  id,
  framework: "pytest",
  file,
  line,
  state: "runnable",
  last_status: last,
  last_message: null,
  last_run_at: null,
  last_duration_ms: null,
  collect_error: null,
  params: {},
  symbol_id: id,
  link_confidence: "high",
  link_types: ["static"],
});

describe("lensSymbols", () => {
  it("finds functions, classes and methods at any depth, not modules or variables", () => {
    const outline = [
      sym("m", "module", 1, [
        sym("PI", "constant", 3),
        sym("f", "function", 5),
        sym("C", "class", 9, [sym("C.area", "method", 12), sym("C.r", "attribute", 13)]),
      ]),
    ];
    expect(lensSymbols(outline)).toEqual([
      { id: "f", line: 5 },
      { id: "C", line: 9 },
      { id: "C.area", line: 12 },
    ]);
  });
});

describe("symbolLenses", () => {
  const detail = (callers: Edge[], callees: Edge[]): Detail => ({
    ...sym("f", "function", 5),
    getter: false,
    callers,
    callees,
    children: [],
    unfollowed: { calls_in: 0, calls_out: 0 },
    disputed: { calls_in: 0, calls_out: 0 },
  });

  it("goes to each caller's call site and each call this symbol makes", () => {
    const lenses = symbolLenses(
      detail([edge("g", "pkg/a.py", 20)], [edge("h", "pkg/b.py", 6), edge("k", "pkg/b.py", null)]),
      [],
      0,
    );
    expect(lenses).toEqual([
      { title: "1 caller", places: [{ path: "pkg/a.py", line: 20 }] },
      {
        title: "2 callees",
        places: [
          { path: "pkg/m.py", line: 6 },
          { path: "pkg/m.py", line: 5 },
        ],
      },
      { title: "no tests", places: [] },
    ]);
  });

  it("counts only calls, not the imports, reads or tests that /symbol also returns", () => {
    const other = (kind: string, e: Edge): Edge => ({ ...e, kind });
    const lenses = symbolLenses(
      detail(
        [edge("g", "pkg/a.py", 20), other("imports", edge("a", "pkg/a.py", 1)), other("tests", edge("t", "t.py", 4))],
        [edge("h", "pkg/b.py", 6), other("reads", edge("X", "pkg/b.py", 2))],
      ),
      [],
      0,
    );
    expect(lenses.slice(0, 2)).toEqual([
      { title: "1 caller", places: [{ path: "pkg/a.py", line: 20 }] },
      { title: "1 callee", places: [{ path: "pkg/m.py", line: 6 }] },
    ]);
  });

  it("says how many callers and callees are not confirmed instead of a bare 0", () => {
    const lenses = symbolLenses({ ...detail([], []), disputed: { calls_in: 9, calls_out: 1 } }, [], 0);
    expect(lenses.slice(0, 2).map((l) => l.title)).toEqual([
      "0 callers (9 more not confirmed)",
      "0 callees (1 more not confirmed)",
    ]);
  });

  it("opens a caller's file at its top when only a run saw the call", () => {
    const lenses = symbolLenses(detail([edge("g", "pkg/a.py", null)], []), [], 0);
    expect(lenses[0]).toEqual({ title: "1 caller", places: [{ path: "pkg/a.py", line: 1 }] });
  });

  it("lists tests at their own lines and adds open notes only when there are some", () => {
    const tests = [test("t1", "passed"), test("t2", "failed", "tests/test_x.py", null), test("t3", null, null)];
    const lenses = symbolLenses(detail([], []), tests, 2);
    expect(lenses[2]).toEqual({
      title: "3 tests, 1 failing",
      places: [
        { path: "tests/test_m.py", line: 4 },
        { path: "tests/test_x.py", line: 1 },
      ],
    });
    expect(lenses[3]).toEqual({ title: "2 notes", places: null });
  });
});

describe("testsSummary", () => {
  it("names failing first, then tests that never ran", () => {
    expect(testsSummary([])).toBe("no tests");
    expect(testsSummary([test("a", "passed")])).toBe("1 test");
    expect(testsSummary([test("a", "error"), test("b", null)])).toBe("2 tests, 1 failing");
    expect(testsSummary([test("a", null), test("b", null)])).toBe("2 tests, not run");
    expect(testsSummary([test("a", "passed"), test("b", null)])).toBe("2 tests, 1 not run");
  });
});

describe("the manifest", () => {
  it("activates on every language the providers serve", () => {
    expect(manifest.activationEvents).toEqual(LANGUAGES.map((l) => `onLanguage:${l}`));
  });
});
