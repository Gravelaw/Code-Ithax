import { describe, expect, it } from "vitest";
import { NO_FILTERS } from "./FocusFilters.tsx";
import { filterFocus, jediCanHelp } from "./FocusGraph.tsx";

const node = (id: string, kind: string, hop: number) => ({ id, name: id, kind, path: "a.py", parent: null, hop });
const edge = (src: string, dst: string) => ({
  src,
  dst,
  kind: "calls",
  confidence: "high" as const,
  resolver: "jedi",
  line: 1,
  disputed: false,
});

describe("focus graph filters", () => {
  // f calls m (a method, 1 step) and m calls c (2 steps): c is linked to the focus only through m.
  const graph = {
    root: "py:a.py:f",
    hops: 2,
    nodes: [node("py:a.py:f", "function", 0), node("py:a.py:m", "method", 1), node("py:a.py:c", "function", 2)],
    edges: [edge("py:a.py:f", "py:a.py:m"), edge("py:a.py:m", "py:a.py:c")],
    truncated: false,
  };

  it("draws everything with no filter", () => {
    const shown = filterFocus(graph, NO_FILTERS);
    expect(shown.drawn.placed.map((p) => p.id).sort()).toEqual(["py:a.py:c", "py:a.py:f", "py:a.py:m"]);
    expect(shown.hidden).toBe(0);
  });

  it("counts a symbol whose only link ran through a hidden one as hidden too", () => {
    const shown = filterFocus(graph, { ...NO_FILTERS, symbols: NO_FILTERS.symbols.filter((s) => s !== "method") });
    expect(shown.drawn.placed.map((p) => p.id)).toEqual(["py:a.py:f"]);
    expect(shown.hidden).toBe(2);
  });
});

it("points to the Jedi check only for an unconfirmed Python link", () => {
  expect(jediCanHelp([{ src: "py:a.py:f", confidence: "low" }])).toBe(true);
  expect(jediCanHelp([{ src: "py:a.py:f", confidence: "high" }])).toBe(false);
  expect(jediCanHelp([{ src: "ts:a.ts:f", confidence: "low" }])).toBe(false);
});
