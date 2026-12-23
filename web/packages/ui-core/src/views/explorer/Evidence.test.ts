import { describe, expect, it } from "vitest";
import { FOUND_BY, means, RESOLVER_WORDS } from "./Evidence.tsx";

describe("what an edge's confidence means", () => {
  it("calls a parse-tree high edge structure, not a confirmed guess", () => {
    expect(means("high", "treesitter")).toBe("High confidence: the code says so directly.");
    expect(means("high", "jedi")).toBe("High confidence: a closer check or a test run confirmed it.");
  });

  it("explains every tool it names", () => {
    expect(Object.keys(RESOLVER_WORDS).filter((r) => !FOUND_BY[r])).toEqual([]);
    expect(FOUND_BY.jedi).toBe("Jedi, a tool that works out what each Python name refers to");
    // Runtime evidence is a call seen while tests ran (ADR-35), never a pasted trace.
    expect([RESOLVER_WORDS.runtime, FOUND_BY.runtime]).toEqual(["test run", "a test run that made this very call"]);
  });

  it("says medium follows the name but confirms nothing", () => {
    expect(means("medium", "treesitter")).toMatch(
      /through this file and its imports leads here, but nothing confirmed it/,
    );
  });
});
