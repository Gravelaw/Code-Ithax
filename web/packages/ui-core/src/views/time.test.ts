import { describe, expect, it } from "vitest";
import { folderOf } from "./folderHint.ts";
import { ago } from "./time.tsx";

describe("times and folder hints", () => {
  it("says how long ago, in the mockups' words", () => {
    const now = Date.parse("2026-12-12T12:00:00Z");
    expect(
      [
        "2026-12-12T11:59:58Z",
        "2026-12-12T11:56:00Z",
        "2026-12-12T09:00:00Z",
        "2026-12-11T11:00:00Z",
        "2026-12-09T12:00:00Z",
      ].map((t) => ago(t, now)),
    ).toEqual(["2 s ago", "4 min ago", "3 h ago", "1 day ago", "3 days ago"]);
    expect(ago("not a time", now)).toBe("not a time");
  });

  it("takes the folder that holds most of the files as the example", () => {
    expect(folderOf(["README.md", "src/a.py", "tests/t.py", "src/b/c.py"])).toBe("src");
    expect(folderOf(["setup.py", "README.md"])).toBeUndefined();
  });
});
