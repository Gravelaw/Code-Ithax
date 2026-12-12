import { describe, expect, it } from "vitest";
import { means } from "./Evidence.tsx";

describe("what an edge's confidence means", () => {
  it("calls a parse-tree high edge structure, not a confirmed guess", () => {
    expect(means("high", "treesitter")).toBe("High confidence: read from the structure of the parse tree.");
    expect(means("high", "jedi")).toBe("High confidence: a precise tool or a test run confirmed the target.");
  });

  it("says medium covers scopes, self. and imports", () => {
    expect(means("medium", "treesitter")).toMatch(/scopes, self\. and imports/);
  });
});
