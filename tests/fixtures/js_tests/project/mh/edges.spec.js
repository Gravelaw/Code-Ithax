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
describe("R x", function () {
  it("b", function () {});
});
describe("Q", function () {
  beforeEach(function () { if (this.currentTest.title === "b") this.skip(); });
  afterEach(function () { if (this.currentTest.title === "b") throw new Error("q broke"); });
  it("a", function () {});
  it("b", function () {});
});
describe("N", function () {
  beforeEach(function () { if (this.currentTest.title === "b") this.skip(); });
  afterEach(function cleanup() { if (this.currentTest.title === "b") throw new Error("n broke"); });
  it("a", function () {});
  it("b", function () {});
});
describe("A", function () {
  before(function () { this.skip(); });
  after(function () { throw new Error("a broke"); });
  it("x", function () {});
});
describe("B", function () {
  after(function () { throw new Error("b broke"); });
  it.skip("y", function () {});
});
describe("C", function () {
  beforeEach(function () { this.skip(); });
  after(function () { throw new Error("c broke"); });
  it("z", function () {});
});
