describe("O", function () {
  afterEach(function () { if (this.currentTest.title === "z") throw new Error("each broke"); });
  it("y", function () {});
  describe("C", function () { it("z", function () {}); });
});
describe("k", function () {
  after(function () { throw new Error("all broke"); });
  it("v", function () {});
  it("w", function () {});
});
