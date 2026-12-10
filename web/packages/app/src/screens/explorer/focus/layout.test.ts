import { describe, expect, it } from "vitest";
import { fitPath, foldLines } from "../FocusGraph.tsx";
import { collapse, columns, type FocusEdge, type FocusNode, layout, SIZE } from "./layout.ts";

const e = (src: string, dst: string): FocusEdge => ({
  src,
  dst,
  kind: "calls",
  confidence: "medium",
  resolver: "treesitter",
});
const n = (id: string, path: string, hop: number): FocusNode => ({ id, name: id, kind: "function", path, hop });

describe("focus graph layout", () => {
  it("puts callers to the left and callees to the right, by distance", () => {
    const col = columns("f", [e("a", "f"), e("b", "a"), e("f", "c"), e("c", "d")]);
    expect(Object.fromEntries(col)).toEqual({ f: 0, a: -1, b: -2, c: 1, d: 2 });
  });

  it("puts a symbol on both sides on the nearer one, the callee side on a tie", () => {
    // x calls f and f calls x: a tie at 1, so callee side. y reaches f in 1 and f reaches y in 2.
    const col = columns("f", [e("x", "f"), e("f", "x"), e("y", "f"), e("f", "z"), e("z", "y")]);
    expect([col.get("x"), col.get("y")]).toEqual([1, -1]);
  });

  it("places symbols the server reaches both ways: a co-caller and a sibling callee", () => {
    // At 2 steps the server also sends x (another caller of the callee c) and y (another callee of
    // the caller a). Neither has a directed path to or from f, and both must still be drawn.
    const col = columns("f", [e("f", "c"), e("x", "c"), e("a", "f"), e("a", "y")]);
    expect(Object.fromEntries(col)).toEqual({ f: 0, c: 1, a: -1, x: 0, y: 0 });
  });

  it("groups each column's symbols in file boxes, sorted, and leaves unreached nodes out", () => {
    const { boxes, placed, width } = layout(
      "f",
      [n("f", "b.py", 0), n("a2", "z.py", 1), n("a1", "a.py", 1), n("a0", "a.py", 1), n("lost", "q.py", 1)],
      [e("a2", "f"), e("a1", "f"), e("a0", "f")],
    );
    expect(boxes.map((b) => [b.column, b.path, b.nodes])).toEqual([
      [-1, "a.py", ["a0", "a1"]],
      [-1, "z.py", ["a2"]],
      [0, "b.py", ["f"]],
    ]);
    expect(placed.map((p) => p.id)).not.toContain("lost");
    expect(placed.find((p) => p.id === "f")?.x).toBeGreaterThan(placed.find((p) => p.id === "a0")?.x ?? 0);
    expect(width).toBeGreaterThan(0);
  });

  it("shortens a long file path from the front so its name stays visible", () => {
    expect(fitPath("codeithax/services/workspaces.py")).toBe("…hax/services/workspaces.py");
    expect(fitPath("a/b.py")).toBe("a/b.py");
  });
});

describe("folding file boxes", () => {
  // f calls a and b in one file and c in another; a calls b inside that file.
  const nodes = [n("f", "m.py", 0), n("a", "x.py", 1), n("b", "x.py", 1), n("c", "y.py", 1)];
  const edges = [e("f", "a"), e("f", "b"), e("f", "c"), e("a", "b")];
  it("folds a box to its header, moves the boxes below it up, and anchors its symbols there", () => {
    const drawn = layout("f", nodes, edges);
    const open = collapse("f", drawn, new Set());
    expect(open.placed.map((p) => p.id).sort()).toEqual(["a", "b", "c", "f"]);
    const shut = collapse("f", drawn, new Set(["1:x.py"]));
    const x = shut.boxes.find((b) => b.path === "x.py");
    const y = shut.boxes.find((b) => b.path === "y.py");
    expect(x?.folded).toBe(true);
    expect(x?.h).toBe(SIZE.head + SIZE.pad);
    expect(y?.y).toBe((x?.y ?? 0) + (x?.h ?? 0) + SIZE.boxGap);
    expect(shut.placed.map((p) => p.id).sort()).toEqual(["c", "f"]);
    expect(shut.anchors.get("a")?.box).toBe("1:x.py");
    expect(shut.anchors.get("c")?.box).toBeUndefined();
    expect(shut.height).toBeLessThan(open.height);
  });
  it("never folds the box that holds the focus", () => {
    const shut = collapse("f", layout("f", nodes, edges), new Set(["0:m.py"]));
    expect(shut.boxes.find((b) => b.path === "m.py")?.folded).toBe(false);
    expect(shut.placed.some((p) => p.id === "f")).toBe(true);
  });
  it("draws one counted line per pair of ends and kind, keeps the weakest confidence, and drops lines inside a folded box", () => {
    const shut = collapse("f", layout("f", nodes, edges), new Set(["1:x.py"]));
    const drawnEdge = (src: string, dst: string, confidence: "low" | "medium" | "high") => ({
      ...e(src, dst),
      confidence,
      line: null,
    });
    const lines = foldLines(
      [drawnEdge("f", "a", "medium"), drawnEdge("f", "b", "low"), drawnEdge("a", "b", "medium")],
      shut.anchors,
    );
    expect(lines).toHaveLength(1);
    expect(lines[0]?.count).toBe(2);
    expect(lines[0]?.edge.confidence).toBe("low");
  });
});
