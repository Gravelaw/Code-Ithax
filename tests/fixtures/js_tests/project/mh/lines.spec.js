describe("S", function () {
  afterEach(function () { if (this.currentTest.title === "a\nb") throw new Error("s broke"); });
  it("a\nb", function () {});
  it("c", function () {});
});
