const assert = require("node:assert");
const { area, perimeter } = require("../src/geometry");

describe("geometry", function () {
  it("computes area", function () {
    assert.strictEqual(area(2, 3), 6);
  });
  describe("perimeter", function () {
    it("of a square", function () {
      assert.strictEqual(perimeter(2, 2), 8);
    });
    it.skip("skipped one", function () {});
    it("fails", function () {
      assert.strictEqual(perimeter(1, 1), 5);
    });
  });
});
