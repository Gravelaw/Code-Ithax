import { describe, expect, it } from "vitest";
import { ALL_KINDS, isNarrowed, kindsParam, NO_FILTERS, passes, referenceKindsParam } from "./FocusFilters.tsx";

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
    expect(isNarrowed({ kinds: [...ALL_KINDS], minConfidence: "low" })).toBe(false);
    expect(isNarrowed(NO_FILTERS)).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, minConfidence: "medium" })).toBe(true);
  });

  it("lets through uses at the floor or above, of picked kinds, and kinds no filter names", () => {
    const f = { kinds: ["calls", "tests"], minConfidence: "medium" as const };
    expect(passes(f, "calls", "high")).toBe(true);
    expect(passes(f, "calls", "low")).toBe(false);
    expect(passes(f, "covers", "medium")).toBe(true);
    expect(passes(f, "reads", "high")).toBe(false);
    expect(passes(f, "contains", "high")).toBe(true);
  });
});
