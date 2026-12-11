import assert from "node:assert/strict";
import { add, sub } from "../src/calc.js";

describe("calc", () => {
  it("adds", () => {
    assert.equal(add(1, 2), 3);
  });

  it("subs", () => {
    assert.equal(sub(2, 1), 2);
  });

  it.skip("later", () => {
    assert.equal(add(0, 0), 0);
  });
});
