import { describe, expect, it } from "vitest";
import {
  ALL_KINDS,
  ALL_SYMBOLS,
  isNarrowed,
  kindsParam,
  listNarrowed,
  NO_FILTERS,
  passes,
  referenceKindsParam,
  showsSymbol,
} from "./FocusFilters.tsx";

describe("focus filter kinds", () => {
  it("sends nothing when every kind is picked, and the server kinds each pick stands for", () => {
    expect(kindsParam(ALL_KINDS)).toBeUndefined();
    expect(kindsParam(["inherits"])).toBe("inherits,overrides");
  });

  it("never sends covers, which the unfiltered walk leaves out, so a filter only ever narrows", () => {
    expect(kindsParam(["calls", "tests"])).toBe("calls,tests");
    const allButImports = kindsParam(ALL_KINDS.filter((k) => k !== "imports"))?.split(",") ?? [];
    expect(allButImports).not.toContain("covers");
    expect(allButImports).not.toContain("contains");
  });

  it("asks References for coverage too, since a use can be a covering test", () => {
    expect(referenceKindsParam(ALL_KINDS)).toBeUndefined();
    expect(referenceKindsParam(["tests"])).toBe("tests,covers");
  });

  it("compares filters by value, so re-checking every kind is no filter", () => {
    expect(isNarrowed({ ...NO_FILTERS, kinds: [...ALL_KINDS] })).toBe(false);
    expect(isNarrowed(NO_FILTERS)).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, minConfidence: "medium" })).toBe(true);
  });

  it("lets through uses at the floor or above, of picked kinds, and kinds no filter names", () => {
    const f = { ...NO_FILTERS, kinds: ["calls", "tests"], minConfidence: "medium" as const };
    expect(passes(f, "calls", "high")).toBe(true);
    expect(passes(f, "calls", "low")).toBe(false);
    expect(passes(f, "covers", "medium")).toBe(true);
    expect(passes(f, "reads", "high")).toBe(false);
    expect(passes(f, "contains", "high")).toBe(true);
  });

  it("shows a symbol by kind group and by the language in its id; kinds in no group always show", () => {
    const f = { ...NO_FILTERS, symbols: ["class"], hideLangs: ["js"] };
    expect(showsSymbol(f, "struct", "py:a.py:Point")).toBe(true);
    expect(showsSymbol(f, "function", "py:a.py:run")).toBe(false);
    expect(showsSymbol(f, "class", "js:a.js:Point")).toBe(false);
    expect(showsSymbol(f, "module", "py:a.py")).toBe(true);
    expect(isNarrowed({ ...NO_FILTERS, symbols: [...ALL_SYMBOLS] })).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, hideLangs: ["js"] })).toBe(true);
    // Only Edges and Confidence narrow the inspector lists, so only they may explain an empty list.
    expect(listNarrowed({ ...NO_FILTERS, hideLangs: ["js"], symbols: ["class"] })).toBe(false);
    expect(listNarrowed({ ...NO_FILTERS, minConfidence: "high" })).toBe(true);
  });
});
