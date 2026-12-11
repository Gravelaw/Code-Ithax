import { describe, expect, it } from "vitest";
import { snippetWindows } from "./CodeSnippets.tsx";

const site = (path: string, line: number | null, user = "u", kind = "calls") => ({
  user_id: `py:${path}:${user}`,
  user_name: user,
  path,
  line,
  kind,
  confidence: "high" as const,
  resolver: "jedi",
  user_kind: "function",
  lang: "py",
  disputed: false,
});

describe("snippetWindows", () => {
  it("gives each use two lines either side, clamped at line 1", () => {
    expect(snippetWindows([site("a.py", 2), site("a.py", 30)]).map((s) => [s.start, s.end])).toEqual([
      [1, 4],
      [28, 32],
    ]);
  });

  it("joins uses in one file whose lines touch, but not uses in other files", () => {
    const out = snippetWindows([site("a.py", 10), site("b.py", 12), site("a.py", 15, "v")]);
    expect(out.map((s) => [s.path, s.start, s.end, s.sites.length])).toEqual([
      ["a.py", 8, 17, 2],
      ["b.py", 10, 14, 1],
    ]);
  });

  it("joins snippets that a later use bridges", () => {
    const out = snippetWindows([site("a.py", 10), site("a.py", 20), site("a.py", 15)]);
    expect(out.map((s) => [s.start, s.end, s.sites.map((x) => x.line)])).toEqual([[8, 22, [10, 15, 20]]]);
  });

  it("leaves out uses with no line, and lists a repeated use once", () => {
    const out = snippetWindows([site("a.py", null), site("a.py", 5), site("a.py", 5)]);
    expect(out).toHaveLength(1);
    expect(out[0]?.sites).toHaveLength(1);
  });
});
