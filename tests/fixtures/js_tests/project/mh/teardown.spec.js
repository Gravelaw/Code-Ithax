describe("h", function () {
  afterEach(function () {
    if (this.currentTest.title === "t") throw new Error("teardown broke");
  });
  it("t", function () {});
  it("u", function () {});
});
describe("k", function () {
  after(function () { throw new Error("after all broke"); });
  it("v", function () {});
  it("w", function () {});
});
