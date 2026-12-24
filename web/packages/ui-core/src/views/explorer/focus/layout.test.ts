import { describe, expect, it } from "vitest";
import { edgePath, fitPath, foldLines } from "../FocusGraph.tsx";
import { HEAD } from "./edges.tsx";
import {
  collapse,
  columns,
  distinctLabels,
  type FocusEdge,
  type FocusNode,
  layout,
  parentLabel,
  SIZE,
} from "./layout.ts";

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

  it("boxes the members of a class, not what stands in the file itself", () => {
    const { classes, placed } = layout(
      "f",
      [
        { ...n("f", "b.py", 0), parent: "py:b.py:<module>" },
        { ...n("m", "b.py", 1), parent: "py:b.py:Cart" },
      ],
      [e("m", "f")],
    );
    expect(classes.map((c) => [c.label, c.nodes])).toEqual([["Cart", ["m"]]]);
    expect(placed.map((p) => p.id).sort()).toEqual(["f", "m"]);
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
      disputed: false,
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

describe("class boxes", () => {
  // In x.py, top-level t and class K's members k1 and k2; then y.py below in the same column. f is the
  // focus in m.py; k1 calls k2 inside K.
  const K = "py:x.py:K";
  const m = (id: string, parent: string | null): FocusNode => ({ ...n(id, "x.py", 1), parent });
  const nodes = [n("f", "m.py", 0), m("t", null), m("k2", K), m("k1", K), n("c", "y.py", 1)];
  const edges = [e("f", "t"), e("f", "k1"), e("f", "k2"), e("f", "c"), e("k1", "k2")];

  it("puts a parent's members in a box under its name, after the file's top-level symbols", () => {
    const drawn = layout("f", nodes, edges);
    expect(drawn.classes).toHaveLength(1);
    const k = drawn.classes[0];
    expect([k?.label, k?.path, k?.column, k?.nodes]).toEqual(["K", "x.py", 1, ["k1", "k2"]]);
    const at = (id: string) => drawn.placed.find((p) => p.id === id);
    expect(at("t")?.y).toBeLessThan(k?.y ?? 0);
    expect(at("k1")?.y).toBe((k?.y ?? 0) + SIZE.sub);
    expect(at("k2")?.y).toBe((k?.y ?? 0) + SIZE.sub + SIZE.row);
    expect(at("k1")?.x).toBeGreaterThan(at("t")?.x ?? 0); // indented inside the class box
    expect(at("k1")?.w).toBeLessThan(at("t")?.w ?? 0);
    const box = drawn.boxes.find((b) => b.path === "x.py");
    expect((k?.y ?? 0) + (k?.h ?? 0)).toBeLessThanOrEqual((box?.y ?? 0) + (box?.h ?? 0));
  });

  it("folds a class box to its name, moving what is below up, and anchors its members there", () => {
    const drawn = layout("f", nodes, edges);
    const open = collapse("f", drawn, new Set());
    const shut = collapse("f", drawn, new Set(["1:x.py#py:x.py:K"]));
    const k = shut.classes[0];
    expect(k?.folded).toBe(true);
    expect(k?.h).toBe(SIZE.sub);
    const gone = (open.classes[0]?.h ?? 0) - SIZE.sub;
    const file = (r: typeof open, path: string) => r.boxes.find((b) => b.path === path);
    expect(file(shut, "x.py")?.h).toBe((file(open, "x.py")?.h ?? 0) - gone);
    expect(file(shut, "y.py")?.y).toBe((file(open, "y.py")?.y ?? 0) - gone);
    expect(shut.placed.map((p) => p.id).sort()).toEqual(["c", "f", "t"]);
    expect(shut.anchors.get("k1")?.box).toBe("1:x.py#py:x.py:K");
    expect(shut.anchors.get("t")?.box).toBeUndefined();
    // k1 -> k2 is inside the folded class, f -> k1 and f -> k2 become one line.
    const lines = foldLines(
      edges.map((x) => ({ ...x, confidence: "medium" as const, line: null, disputed: false })),
      shut.anchors,
    );
    expect(lines.map((l) => [l.edge.dst, l.count]).sort()).toEqual([
      ["c", 1],
      ["k1", 2],
      ["t", 1],
    ]);
  });

  it("folds class members with their file, and never folds a class that holds the focus", () => {
    const drawn = layout("f", nodes, edges);
    const file = collapse("f", drawn, new Set(["1:x.py"]));
    expect(file.anchors.get("k2")?.box).toBe("1:x.py");
    expect(file.placed.some((p) => p.id === "k1")).toBe(false);
    const own = layout("k1", nodes, edges);
    const kept = collapse("k1", own, new Set([`${own.classes[0]?.column}:x.py#py:x.py:K`]));
    expect(kept.classes[0]?.folded).toBe(false);
    expect(kept.placed.some((p) => p.id === "k1")).toBe(true);
  });

  it("ends lines at each row's own edge and loops a line between rows of one column out to the side", () => {
    const drawn = layout("f", nodes, edges);
    const open = collapse("f", drawn, new Set());
    const t = open.anchors.get("t");
    const k1 = open.anchors.get("k1");
    const f = open.anchors.get("f");
    if (!t || !k1 || !f) throw new Error("missing anchors");
    expect(k1.x).toBeGreaterThan(t.x); // the member row is indented
    expect(k1.x + k1.w).toBe(t.x + t.w - SIZE.pad); // and narrower on the right too
    // f -> k1 crosses columns: it ends a head's length short of k1's left edge, so the head stands outside.
    expect(edgePath(f, k1).endsWith(`${k1.x - HEAD} ${k1.y + SIZE.row / 2 - 2}`)).toBe(true);
    // t -> k1 stays in one column: it leaves t's right edge, loops right of both, and ends at k1's right edge.
    const loop = edgePath(t, k1);
    const right = t.x + t.w;
    expect(loop.startsWith(`M${right} `)).toBe(true);
    expect(loop).toContain(`C${right + 40} `);
    expect(loop.endsWith(`${k1.x + k1.w + HEAD} ${k1.y + SIZE.row / 2 - 2}`)).toBe(true);
    // A folded class's header anchors at its own indent and width.
    const shut = collapse("f", drawn, new Set(["1:x.py#py:x.py:K"])).anchors.get("k2");
    expect([shut?.x, shut?.w, shut?.column]).toEqual([k1.x, k1.w, 1]);
  });

  it("counts the disputed calls of a merged line and dashes it only when all are disputed", () => {
    const shut = collapse("f", layout("f", nodes, edges), new Set(["1:x.py#py:x.py:K"]));
    const call = (dst: string, disputed: boolean) => ({
      ...e("f", dst),
      confidence: "low" as const,
      line: null,
      disputed,
    });
    const some = foldLines([call("k1", true), call("k2", false)], shut.anchors);
    expect([some[0]?.count, some[0]?.disputed]).toEqual([2, 1]);
    const all = foldLines([call("k1", true), call("k2", true)], shut.anchors);
    expect([all[0]?.count, all[0]?.disputed]).toEqual([2, 2]);
  });

  it("tells parents with one name apart by their overload tag", () => {
    expect(distinctLabels(["cpp:a.cpp:ns::f#a1f3", "cpp:a.cpp:ns::f#07c2", "cpp:a.cpp:K"])).toEqual([
      { parent: "cpp:a.cpp:ns::f#a1f3", label: "ns::f · a1f3" },
      { parent: "cpp:a.cpp:ns::f#07c2", label: "ns::f · 07c2" },
      { parent: "cpp:a.cpp:K", label: "K" },
    ]);
    expect(distinctLabels(["cpp:a.cpp:ns::f#a1f3"])).toEqual([{ parent: "cpp:a.cpp:ns::f#a1f3", label: "ns::f" }]);
  });

  it("names a parent by its id without the language and file", () => {
    expect(parentLabel("py:app/area.py:Shape.Inner")).toBe("Shape.Inner");
    expect(parentLabel("cpp:src/a.cpp:ns::Widget")).toBe("ns::Widget");
    expect(parentLabel("py:a%3Ab%23c.py:K")).toBe("K"); // an escaped path
    expect(parentLabel("py:a.py:x%2Fy%23z")).toBe("x/y#z"); // an escaped qualified name
    expect(parentLabel("cpp:a.cpp:ns::f#int,char/if[0]")).toBe("ns::f"); // overload tag and blocks
    expect(parentLabel("odd")).toBe("odd");
  });
});
