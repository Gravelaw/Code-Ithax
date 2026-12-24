import { describe, expect, it } from "vitest";
import { HEAD } from "../explorer/focus/edges.tsx";
import { SIZE } from "../explorer/focus/layout.ts";
import { BREAK, type ErrorGraph, layoutPath, stepLine } from "./pathLayout.ts";

const node = (id: string, role: string, step: number | null = null): ErrorGraph["nodes"][number] => ({
  id,
  name: id,
  kind: "function",
  path: "a.py",
  parent: null,
  role,
  step,
  line: null,
});
const edge = (src: string, dst: string, kind = "calls"): ErrorGraph["edges"][number] => ({
  src,
  dst,
  kind,
  confidence: "medium",
  resolver: "naming",
  line: null,
  disputed: false,
  on_path: false,
  indexed: true,
});

describe("error path layout", () => {
  it("puts one band per step, top down, with callers left and data and tests right of their first step", () => {
    const g: ErrorGraph = {
      error_id: "e1",
      path: ["main", "run", "area"],
      gaps: [],
      truncated: false,
      nodes: [
        node("main", "path", 0),
        node("run", "path", 1),
        node("area", "path", 2),
        node("cli", "caller"),
        node("t_zero", "test"),
        node("t_flat", "test"),
        node("w", "data"),
        // Calls run and area: it sits beside run, the first of them.
        node("helper", "caller"),
      ],
      edges: [
        edge("main", "run"),
        edge("run", "area"),
        edge("cli", "run"),
        edge("helper", "area"),
        edge("helper", "run"),
        edge("t_zero", "area", "tests"),
        edge("t_flat", "area", "covers"),
        edge("area", "w", "reads"),
      ],
    };
    const { placed, width, height } = layoutPath(g);
    const at = Object.fromEntries(placed.map((n) => [n.id, { column: n.column, y: n.y }]));
    const row = SIZE.row;
    const gap = SIZE.boxGap;
    expect(at).toEqual({
      main: { column: 1, y: 0 },
      // run's band holds two callers, so it is two rows tall.
      run: { column: 1, y: row + gap },
      cli: { column: 0, y: row + gap },
      helper: { column: 0, y: 2 * row + gap },
      area: { column: 1, y: 3 * row + 2 * gap },
      // Data before tests, then by name.
      w: { column: 2, y: 3 * row + 2 * gap },
      t_flat: { column: 2, y: 4 * row + 2 * gap },
      t_zero: { column: 2, y: 5 * row + 2 * gap },
    });
    expect(height).toBe(6 * row + 2 * gap);
    expect(width).toBe(3 * SIZE.colW + 2 * SIZE.colGap);
  });

  it("leaves out an empty side, so the path alone starts at the left edge", () => {
    const path = (nodes: ErrorGraph["nodes"], edges: ErrorGraph["edges"]): ErrorGraph => ({
      error_id: "e1",
      path: ["main", "area"],
      gaps: [],
      truncated: false,
      nodes: [node("main", "path", 0), node("area", "path", 1), ...nodes],
      edges: [edge("main", "area"), ...edges],
    });
    const step = SIZE.colW + SIZE.colGap;
    const xs = (g: ErrorGraph) => Object.fromEntries(layoutPath(g).placed.map((n) => [n.id, [n.column, n.x]]));
    const alone = path([], []);
    expect(xs(alone)).toEqual({ main: [1, 0], area: [1, 0] });
    expect(layoutPath(alone).width).toBe(SIZE.colW);
    const tested = path([node("t", "test")], [edge("t", "area", "tests")]);
    expect(xs(tested)).toEqual({ main: [1, 0], area: [1, 0], t: [2, step] });
    expect(layoutPath(tested).width).toBe(step + SIZE.colW);
    const called = path([node("cli", "caller")], [edge("cli", "main")]);
    expect(xs(called)).toEqual({ main: [1, step], area: [1, step], cli: [0, 0] });
    expect(layoutPath(called).width).toBe(step + SIZE.colW);
    expect([layoutPath(alone).pathX, layoutPath(called).pathX]).toEqual([0, step]);
  });

  it("draws nothing for an error with no mapped step, and a straight line between steps", () => {
    expect(
      layoutPath({ error_id: "e1", path: [], gaps: [], nodes: [node("x", "caller")], edges: [], truncated: false }),
    ).toEqual({
      placed: [],
      breaks: [],
      pathX: 0,
      width: SIZE.colW,
      height: 0,
    });
    const a = { x: 10, y: 0, w: 100, column: 1 };
    const b = { x: 10, y: 50, w: 100, column: 1 };
    expect(stepLine(a, b)).toBe(`M60 ${SIZE.row - 4} L60 ${50 - HEAD}`);
  });

  it("places each symbol of a recursive path once, at the step it first appears at (ADR-53)", () => {
    const g: ErrorGraph = {
      error_id: "e1",
      path: ["a", "b", "a", "c"],
      gaps: [],
      truncated: false,
      nodes: [node("a", "path", 0), node("b", "path", 1), node("c", "path", 3), node("t", "test")],
      edges: [edge("a", "b"), edge("b", "a"), edge("a", "c"), edge("t", "c", "tests")],
    };
    const { placed } = layoutPath(g);
    expect(placed.map((n) => [n.id, n.column, n.y])).toEqual([
      ["a", 1, 0],
      ["b", 1, SIZE.row + SIZE.boxGap],
      ["c", 1, 2 * (SIZE.row + SIZE.boxGap)],
      ["t", 2, 2 * (SIZE.row + SIZE.boxGap)],
    ]);
  });

  it("breaks the path above a step that follows frames left out, once, where the step first appears", () => {
    const g: ErrorGraph = {
      error_id: "e1",
      path: ["a", "b", "a", "c"],
      // b follows a library frame; a again follows one too, but a already has its band; c follows a directly.
      gaps: [1, 2],
      truncated: false,
      nodes: [node("a", "path", 0), node("b", "path", 1), node("c", "path", 3)],
      edges: [edge("a", "c")],
    };
    const { placed, breaks, height } = layoutPath(g);
    const band = SIZE.row + SIZE.boxGap;
    expect(breaks).toEqual([
      { at: 1, y: band + (BREAK - SIZE.boxGap) / 2, from: "a", to: "b" },
      // Back into a, which has its band already: named, not drawn.
      { at: 2, y: null, from: "b", to: "a" },
    ]);
    expect(placed.map((n) => [n.id, n.y])).toEqual([
      ["a", 0],
      ["b", band + BREAK],
      ["c", 2 * band + BREAK],
    ]);
    expect(height).toBe(3 * SIZE.row + 2 * SIZE.boxGap + BREAK);
  });
});
