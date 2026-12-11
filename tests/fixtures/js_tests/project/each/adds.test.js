test.each([1, 2])("adds %i", (n) => { expect(n + 0).toBe(n); });
test("adds negative numbers", () => { expect(-1 + -1).toBe(-3); });
