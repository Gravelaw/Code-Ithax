import { describe, expect, it } from "vitest";
import { FOUND_BY, means, unsure } from "./Evidence.tsx";

describe("what an edge's confidence means", () => {
  it("calls a parse-tree high edge structure, not a confirmed guess", () => {
    expect(means("high", "treesitter")).toBe("Sure: the code says so directly.");
    expect(means("high", "jedi")).toBe("Sure: a closer check, a test run or a stack trace confirmed it.");
  });

  it("labels only the links that are not sure", () => {
    expect(unsure({ confidence: "high" })).toBe("");
    expect(unsure({ confidence: "medium", disputed: false })).toBe("likely");
    expect(unsure({ confidence: "low" })).toBe("a guess");
    expect(unsure({ confidence: "low", disputed: true })).toBe("a guess · not confirmed");
    expect(unsure({ confidence: "high", disputed: true })).toBe("not confirmed");
  });

  it("says what found a link without naming a tool", () => {
    expect(FOUND_BY.jedi).toBe("a closer check of what each Python name refers to");
    expect(Object.values(FOUND_BY).join(" ")).not.toMatch(/jedi|scip|pyright/i);
    // A runtime edge is a call seen while tests ran (ADR-35) or in a pasted trace (TRACE-08); it does not say which.
    expect(FOUND_BY.runtime).toBe("a test run or a stack trace that shows this very call");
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
