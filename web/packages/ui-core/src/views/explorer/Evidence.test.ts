import { describe, expect, it } from "vitest";
import { FOUND_BY, means, RESOLVER_WORDS } from "./Evidence.tsx";

describe("what an edge's confidence means", () => {
  it("calls a parse-tree high edge structure, not a confirmed guess", () => {
    expect(means("high", "treesitter")).toBe("High confidence: the code says so directly.");
    expect(means("high", "jedi")).toBe("High confidence: a closer check, a test run or a stack trace confirmed it.");
  });

  it("explains every tool it names", () => {
    expect(Object.keys(RESOLVER_WORDS).filter((r) => !FOUND_BY[r])).toEqual([]);
    expect(FOUND_BY.jedi).toBe("Jedi, a tool that works out what each Python name refers to");
    // A runtime edge is a call seen while tests ran (ADR-35) or in a pasted trace (TRACE-08); it does not say which.
    expect([RESOLVER_WORDS.runtime, FOUND_BY.runtime]).toEqual([
      "seen running",
      "a test run or a stack trace that shows this very call",
    ]);
  });

  it("does not call a followed test link the code's own words", () => {
    expect(means("high", "static")).toMatch(/confirmed it/);
    expect(FOUND_BY.static).toBe("following the calls and uses the test makes");
  });

  it("says a request was matched by its web address, not by a name", () => {
    expect(means("medium", "route")).toMatch(/web address this call asks for fits this route/);
    expect(FOUND_BY.route).toMatch(/a route of the server/);
  });

  it("says medium follows the name but confirms nothing", () => {
    expect(means("medium", "treesitter")).toMatch(
      /through this file and its imports leads here, but nothing confirmed it/,
    );
  });
});
