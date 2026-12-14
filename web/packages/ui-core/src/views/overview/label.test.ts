import { describe, expect, it } from "vitest";
import { fitLabel } from "./label.ts";

describe("fitLabel", () => {
  it("keeps a name that fits", () => {
    expect(fitLabel("src/codeithax/api")).toBe("src/codeithax/api");
    expect(fitLabel("a".repeat(22))).toBe("a".repeat(22));
  });
  it("cuts long paths at a folder boundary, from the start, so every one begins with …/", () => {
    expect(fitLabel("web/packages/ui-core/src/views/explorer")).toBe("…/src/views/explorer");
    expect(fitLabel("design/system/components")).toBe("…/system/components");
    for (const l of ["tests/fixtures/cpp_small/include/geo", "src/codeithax/runner/cpp_block"]) {
      expect(fitLabel(l).startsWith("…/")).toBe(true);
      expect(fitLabel(l).length).toBeLessThanOrEqual(22);
    }
  });
  it("keeps the end of a last name too long on its own", () => {
    expect(fitLabel(`src/${"x".repeat(30)}_tail.py`)).toBe(`…${"x".repeat(13)}_tail.py`);
    expect(fitLabel("x".repeat(40)).length).toBe(22);
  });
});
