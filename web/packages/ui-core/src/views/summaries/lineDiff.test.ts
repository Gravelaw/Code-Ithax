import { describe, expect, it } from "vitest";
import { lineDiff, linesOf, MAX_CELLS } from "./lineDiff.ts";

const show = (d: ReturnType<typeof lineDiff>) => d.map((l) => `${{ same: " ", add: "+", del: "-" }[l.kind]}${l.text}`);

describe("lineDiff", () => {
  it("keeps common lines and marks what was removed and added, in order", () => {
    expect(show(lineDiff(["# A", "old", "keep", "end"], ["# A", "new", "keep", "more", "end"]))).toEqual([
      " # A",
      "-old",
      "+new",
      " keep",
      "+more",
      " end",
    ]);
  });

  it("adds every line when there was no README, and removes every line when the draft is empty", () => {
    expect(show(lineDiff([], ["a", "b"]))).toEqual(["+a", "+b"]);
    expect(show(lineDiff(["a"], []))).toEqual(["-a"]);
    expect(lineDiff(["same"], ["same"])).toEqual([{ kind: "same", text: "same" }]);
  });

  it("gives the old text removed and the new added when the texts are too large to match", () => {
    const side = Math.ceil(Math.sqrt(MAX_CELLS)) + 1;
    const a = Array.from({ length: side }, (_, k) => `a${k}`);
    const b = Array.from({ length: side }, (_, k) => `b${k}`);
    const d = lineDiff(["top", ...a], ["top", ...b]);
    expect(d[0]).toEqual({ kind: "same", text: "top" });
    expect(d.filter((l) => l.kind === "del")).toHaveLength(side);
    expect(d.filter((l) => l.kind === "add")).toHaveLength(side);
    expect(d[1]?.kind).toBe("del");
    expect(d.at(-1)?.kind).toBe("add");
  });
});

describe("linesOf", () => {
  it("splits on any newline and drops the empty line after a final newline", () => {
    expect(linesOf("a\r\nb\n")).toEqual(["a", "b"]);
    expect(linesOf("")).toEqual([]);
    expect(linesOf(null)).toEqual([]);
    expect(linesOf("a\n\n")).toEqual(["a", ""]);
  });
});
