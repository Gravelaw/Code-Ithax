import { describe, expect, it } from "vitest";
import { countMarks, markWords, pathOf } from "./marks.tsx";

const n = (anchor_symbol: string | null, over: Partial<{ status: string; anchor_state: string }> = {}) => ({
  anchor_symbol,
  status: "open",
  anchor_state: "attached",
  ...over,
});

describe("note marks", () => {
  it("reads the path out of a symbol id, with its reserved characters decoded", () => {
    expect(pathOf("py:src/shop/orders.py:OrderService.submit")).toBe("src/shop/orders.py");
    expect(pathOf("cpp:lib/a%3Ab%23c%25.hpp:geo::Vec3::dot#a1f3")).toBe("lib/a:b#c%.hpp");
    expect(pathOf("py:setup.py:main")).toBe("setup.py");
    expect(pathOf("nonsense")).toBeUndefined();
    expect(pathOf("py:bad%E0.py:f")).toBeUndefined();
  });

  it("counts open notes by symbol, file and every folder above it, and those needing review", () => {
    const m = countMarks([
      n("py:a/b/c.py:f"),
      n("py:a/b/c.py:f", { anchor_state: "needs_review" }),
      n("py:a/d.py:g"),
      n("py:top.py:h"),
      n("py:a/b/c.py:f", { status: "resolved" }),
      n(null),
    ]);
    expect(m.symbols.get("py:a/b/c.py:f")).toEqual({ open: 2, review: 1 });
    expect(m.paths.get("a/b/c.py")).toEqual({ open: 2, review: 1 });
    expect(m.paths.get("a/b")).toEqual({ open: 2, review: 1 });
    expect(m.paths.get("a")).toEqual({ open: 3, review: 1 });
    expect(m.paths.get("top.py")).toEqual({ open: 1, review: 0 });
    expect(m.paths.get("")).toEqual({ open: 4, review: 1 });
    expect(m.paths.has("a/b/c.py:f")).toBe(false);
  });

  it("puts a note on an inner block at the block's first line, apart from the symbol's own notes", () => {
    const m = countMarks([
      n("py:a.py:f"),
      { ...n("py:a.py:f", { anchor_state: "needs_review" }), block_lines: [7, 9] },
      { ...n("py:a.py:f"), block_lines: [7, 8] },
    ]);
    expect(m.symbols.get("py:a.py:f")).toEqual({ open: 3, review: 1 });
    expect(m.heads.get("py:a.py:f")).toEqual({ open: 1, review: 0 });
    expect(m.blockLines.get("a.py")?.get(7)).toEqual({ open: 2, review: 1 });
    expect(m.paths.get("a.py")).toEqual({ open: 3, review: 1 });
  });

  it("words a marker", () => {
    expect(markWords({ open: 1, review: 0 })).toBe("1 open note");
    expect(markWords({ open: 1420, review: 1001 })).toBe("1,420 open notes, 1,001 needing review");
    expect(markWords({ open: 3, review: 2 })).toBe("3 open notes, 2 needing review");
  });
});
