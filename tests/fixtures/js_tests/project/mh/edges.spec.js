describe("P", function () {
  after(function () { throw new Error("p broke"); });
  it("a", function () {});
  it.skip("b", function () {});
});
describe("S", function () {
  after(function () { throw new Error("s broke"); });
  it("x", function () {});
});
describe("S b", function () {
  it("q", function () {});
});
