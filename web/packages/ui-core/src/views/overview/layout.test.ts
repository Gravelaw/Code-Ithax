import { describe, expect, it } from "vitest";
import { layout, mergeEdges } from "./layout.ts";

const node = (id: string) => ({ id, files: 1, symbols: 1, external_in: 0, external_out: 0 });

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
