describe("B", function () {
  after(function () { throw new Error("after all broke"); });
  it("y", function () {});
  describe("C", function () {
    it("z", function () {});
  });
});
describe("A", function () {
  afterEach(function () { throw new Error("teardown broke"); });
  it("x", function () { throw new Error("own failure"); });
});
