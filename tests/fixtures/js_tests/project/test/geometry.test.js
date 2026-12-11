const { area, perimeter } = require("../src/geometry");

describe("geometry", () => {
  it("computes area", () => {
    expect(area(2, 3)).toBe(6);
  });

  describe("perimeter", () => {
    it("of a square", () => {
      expect(perimeter(2, 2)).toBe(8);
    });
    it.skip("skipped one", () => {});
    it("fails", () => {
      expect(perimeter(1, 1)).toBe(5);
    });
  });
});

test.each([[1, 1, 1], [2, 3, 6]])("area(%i, %i) = %i", (a, b, c) => {
  expect(area(a, b)).toBe(c);
});
