import { describe, expect, it } from "vitest";
import { BEND, BOX, layout, mergeEdges } from "./layout.ts";
import { linkMiddle, linkPath } from "./links.tsx";

const node = (id: string) => ({ id, files: 1, symbols: 1, external_in: 0, external_out: 0 });

type Box = { x: number; y: number };

describe("module graph layout", () => {
  it("puts each node one column after the longest chain that reaches it", () => {
    const { placed } = layout(
      [node("api"), node("services"), node("store"), node("core")],
      [
        { src: "api", dst: "services", kind: "calls", count: 3 },
        { src: "services", dst: "store", kind: "calls", count: 2 },
        { src: "api", dst: "store", kind: "imports", count: 1 },
        { src: "services", dst: "core", kind: "imports", count: 1 },
      ],
    );
    const rank = Object.fromEntries(placed.map((p) => [p.id, p.rank]));
    expect(rank).toEqual({ api: 0, services: 1, store: 2, core: 2 });
  });

  it("ranks a long chain whose edges arrive in reverse order", () => {
    const ids = Array.from({ length: 40 }, (_, i) => `m${String(i).padStart(2, "0")}`);
    const edges = ids.slice(1).map((dst, i) => ({ src: ids[i] as string, dst, kind: "imports", count: 1 }));
    const { placed } = layout(ids.map(node), edges.reverse());
    expect(placed.find((p) => p.id === "m39")?.rank).toBe(39);
  });

  it("breaks a cycle at the edge that closes it and draws that edge backwards", () => {
    const { links, placed } = layout(
      [node("a"), node("b")],
      [
        { src: "a", dst: "b", kind: "calls", count: 1 },
        { src: "b", dst: "a", kind: "calls", count: 1 },
      ],
    );
    expect(links.filter((l) => l.back).map((l) => `${l.src}>${l.dst}`)).toEqual(["b>a"]);
    expect(placed.find((p) => p.id === "b")?.rank).toBe(1);
  });

  it("lays out tests and fixtures under the code, which starts in the first column", () => {
    const uses = (src: string, dst: string) => ({ src, dst, kind: "calls", count: 1 });
    const drawn = layout(
      [{ ...node("a_tests"), aside: true }, node("api"), { ...node("fixtures"), aside: true }, node("store")],
      [uses("a_tests", "api"), uses("a_tests", "fixtures"), uses("api", "store"), uses("a_tests", "gone")],
    );
    const at = Object.fromEntries(drawn.placed.map((p) => [p.id, [p.rank, p.y]]));
    const under = drawn.asideAt as number;
    expect(under).toBe(BOX.h + BOX.bandGap);
    expect(at).toEqual({ api: [0, 0], store: [1, 0], a_tests: [0, under], fixtures: [1, under] });
    expect(drawn.links.map((l) => `${l.src}>${l.dst}`).sort()).toEqual([
      "a_tests>api",
      "a_tests>fixtures",
      "api>store",
    ]);
    expect(drawn.height).toBe(under + BOX.h);
    // Only tests (a tests folder opened): nothing to put them under.
    expect(layout([{ ...node("t"), aside: true }], []).asideAt).toBeUndefined();
  });

  it("draws a line to a box of the other band beside the column, or right edge to left when it leads back", () => {
    const uses = (src: string, dst: string) => ({ src, dst, kind: "calls", count: 1 });
    const drawn = layout(
      [node("app"), node("api"), { ...node("gen"), aside: true }, { ...node("tests"), aside: true }],
      [uses("app", "api"), uses("tests", "app"), uses("api", "gen")],
    );
    const box = (id: string) => drawn.placed.find((p) => p.id === id) as (typeof drawn.placed)[number];
    const [app, api, gen, tests] = ["app", "api", "gen", "tests"].map(box) as unknown as [Box, Box, Box, Box];
    expect([app.x, tests.x, gen.x]).toEqual([0, 0, 0]);
    const [top, row] = [app.y + BOX.h / 2, tests.y + BOX.h / 2];
    // One column: out of the right edge, down the gap, into the right edge.
    expect(linkPath(tests, app, false)).toBe(`M200 ${row} C260 ${row}, 260 ${top}, 200 ${top}`);
    expect(linkMiddle(tests, app, false).x).toBe(245); // on the curve, not behind a box
    // To an earlier column: from the left edge to the right edge.
    expect(linkPath(api, gen, false)).toBe(
      `M296 ${api.y + 24} C236 ${api.y + 24}, 260 ${gen.y + 24}, 200 ${gen.y + 24}`,
    );
    expect(linkPath(app, api, false)).toBe("M200 24 C260 24, 236 24, 296 24");
    expect(linkMiddle(app, api, false)).toEqual({ x: 248, y: 24 });
    // Room for the curve beside the last column.
    const narrow = layout([node("app"), { ...node("tests"), aside: true }], [uses("tests", "app")]);
    expect(narrow.width).toBe(BOX.w + BEND);
  });

  it("merges kinds between the same pair and drops self-links", () => {
    expect(
      mergeEdges([
        { src: "a", dst: "b", kind: "calls", count: 2 },
        { src: "a", dst: "b", kind: "imports", count: 1 },
        { src: "a", dst: "a", kind: "calls", count: 9 },
      ]),
    ).toEqual([{ src: "a", dst: "b", count: 3, kinds: ["calls", "imports"] }]);
  });
});
