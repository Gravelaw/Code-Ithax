import { describe, expect, it } from "vitest";
import { ALL_KINDS, kindsParam } from "./FocusFilters.tsx";

describe("focus filter kinds", () => {
  it("sends nothing when every kind is picked, and the server kinds each pick stands for", () => {
    expect(kindsParam(ALL_KINDS)).toBeUndefined();
    expect(kindsParam(["calls", "tests"])).toBe("calls,tests,covers");
    expect(kindsParam(["inherits"])).toBe("inherits,overrides");
  });
});
