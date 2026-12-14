import type { components } from "@codeithax/api-client";
import { describe, expect, it } from "vitest";
import { dotIcon, gutterMarks, symbolPage } from "./gutter.ts";

type Outline = components["schemas"]["OutlineItemOut"];
const sym = (id: string, kind: string, line: number, children: Outline[] = []): Outline => ({
  id,
  kind,
  name: id,
  qualname: id,
  path: "m.py",
  lang: "py",
  start_line: line,
  end_line: line,
  signature: null,
  docstring: null,
  parent_id: null,
  is_test: false,
  children,
});

describe("gutterMarks", () => {
  it("marks test status at each function's line, open notes on any symbol, and unreached lines", () => {
    const outline = [
      sym("m", "module", 1, [
        sym("f", "function", 3),
        sym("g", "function", 7),
        sym("C", "class", 10, [sym("C.a", "method", 11), sym("C.b", "method", 14)]),
        sym("X", "constant", 20),
      ]),
    ];
    const status = { f: "failing", "C.a": "passing", "C.b": "not_run", X: "failing", elsewhere: "failing" };
    const notes = new Map([
      ["m", 1],
      ["C.b", 2],
    ]);
    expect(gutterMarks(outline, status, notes, [8, 9])).toEqual({
      failing: [3],
      passing: [11],
      notRun: [14],
      notes: [
        [1, 1],
        [14, 2],
      ],
      unreached: [8, 9],
    });
  });
});

describe("dotIcon and symbolPage", () => {
  it("draws a coloured dot and names the app's pages", () => {
    const svg = Buffer.from(dotIcon("#e5484d").split(",")[1] ?? "", "base64").toString();
    expect(svg).toContain('fill="#e5484d"');
    expect(symbolPage("graph", "py:a/b.py:f")).toBe("/explorer?symbol=py%3Aa%2Fb.py%3Af&view=split");
    expect(symbolPage("changes", "s")).toBe("/changes?symbol=s");
    expect(symbolPage("history", "py:a.py:f")).toBe("/explorer?symbol=py%3Aa.py%3Af&tab=history");
    expect(symbolPage("impact", "s")).toBe("/impact?symbol=s");
    expect(symbolPage("run", "py:a.py:f")).toBe("/explorer?symbol=py%3Aa.py%3Af&tab=run");
  });
});
