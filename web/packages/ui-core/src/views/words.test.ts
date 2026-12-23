import { describe, expect, it } from "vitest";
import { msText, pct } from "./words.ts";

describe("numbers in words", () => {
  it("never calls a little none", () => {
    expect([0, 0.0001, 0.0049, 0.005, 0.5, 1].map(pct)).toEqual(["0%", "<1%", "<1%", "1%", "50%", "100%"]);
    expect([0, 1, 999, 1000, 1540].map(msText)).toEqual(["<1 ms", "1 ms", "999 ms", "1.0 s", "1.5 s"]);
  });
});
