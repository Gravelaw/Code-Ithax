import { describe, expect, it } from "vitest";
import { add, sub } from "../src/calc.js";

describe("calc", () => {
  it("adds", () => {
    expect(add(1, 2)).toBe(3);
  });

  it("subs", () => {
    expect(sub(2, 1)).toBe(2);
  });

  it.skip("later", () => {
    expect(add(0, 0)).toBe(0);
  });
});
