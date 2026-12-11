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
describe("R", function () {
  afterEach(function () { if (this.currentTest.title === "b") throw new Error("r broke"); });
  it("a", function () {});
  it("b", function () { this.skip(); });
});
