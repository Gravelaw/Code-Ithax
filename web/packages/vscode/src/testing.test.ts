import { describe, expect, it } from "vitest";
import { outcome, type Test, testCovers, testLabel, testsByFile } from "./testing.ts";

const t = (
  id: string,
  file: string | null,
  line: number | null,
  last: Test["last_status"] = null,
  broken: string | null = null,
): Test => ({
  id,
  framework: "pytest",
  file,
  line,
  state: broken ? "broken" : "runnable",
  last_status: last,
  last_message: null,
  last_run_at: null,
  last_duration_ms: null,
  collect_error: broken,
  params: {},
  symbol_id: null,
});

describe("the Testing view's tree", () => {
  it("groups tests by file in line order and names them after the file", () => {
    const tests = [
      t("b.py::test_y", "b.py", 9),
      t("a.py::C::test_x", "a.py", 4),
      t("b.py::test_w", "b.py", 2),
      t("ctest::all", null, null),
    ];
    expect(testsByFile(tests).map(([f, list]) => [f, list.map(testLabel)])).toEqual([
      ["", ["ctest::all"].map((id) => id.slice(7))],
      ["a.py", ["C::test_x"]],
      ["b.py", ["test_w", "test_y"]],
    ]);
  });

  it("maps last results and broken files to VS Code's outcomes", () => {
    expect(outcome(t("a", "a", 1, "passed"))).toBe("passed");
    expect(outcome(t("a", "a", 1, "failed"))).toBe("failed");
    expect(outcome(t("a", "a", 1, "skipped"))).toBe("skipped");
    expect(outcome(t("a", "a", 1, "error"))).toBe("errored");
    expect(outcome(t("a", "a", 1, null))).toBeNull();
    expect(outcome(t("a", "a", 1, "passed", "ImportError"))).toBe("errored");
  });

  it("describes a test by the code it is linked to", () => {
    const covers = (count: number, names: string[]) =>
      ({ covers: { count, first: names.map((n) => ({ id: n, name: n })) } }) as unknown as Test;
    expect(testCovers(covers(2, ["a", "b"]))).toBe("tests a, b");
    expect(testCovers(covers(5, ["a", "b"]))).toBe("tests a, b +3 more");
    expect(testCovers(covers(0, []))).toBeUndefined();
    expect(testCovers({ covers: null } as unknown as Test)).toBeUndefined();
  });
});
