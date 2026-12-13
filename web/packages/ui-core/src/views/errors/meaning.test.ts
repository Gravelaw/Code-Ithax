import { describe, expect, it } from "vitest";
import { distanceText, noTestsText } from "../testsFound.ts";
import { errorMeaning } from "./meaning.ts";

describe("plain words for a learner", () => {
  it("says what a common Python error means, by its last dotted part, and nothing for other languages", () => {
    expect(errorMeaning("KeyError", "python")).toBe("A dictionary was read with a key it does not hold.");
    expect(errorMeaning("builtins.AssertionError", null)).toBe("An assert statement found its condition false.");
    expect(errorMeaning("mypkg.CustomError", "python")).toBeUndefined();
    expect(errorMeaning("TypeError", "javascript")).toBeUndefined();
    expect(errorMeaning(null, "python")).toBeUndefined();
  });

  it("names a caller's distance and why a test list is empty", () => {
    expect(distanceText(1, "area")).toBe("calls area directly");
    expect(distanceText(3, "area")).toBe("3 calls away from area");
    expect(noTestsText(true, 0, "none")).toBe("It is a test itself.");
    expect(noTestsText(false, 0, "none")).toMatch(/^No tests found in this folder yet/);
    expect(noTestsText(false, 5, "none")).toBe("none");
    expect(noTestsText(false, undefined, "none")).toBe("none");
  });
});
