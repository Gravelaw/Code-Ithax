import { describe, expect, it } from "vitest";
import { type Flow, storyOf, wayTo } from "./story.ts";

type Edge = Flow["edges"][number];
const edge = (src: string, dst: string, line: number | null, passed = false): Edge => ({
  src,
  dst,
  line,
  passed,
  confidence: "high",
  resolver: "names",
  disputed: false,
  observed: false,
});
const flow = (ids: string, edges: Edge[]): Flow =>
  ({
    entry: { id: ids[0], name: ids[0], kind: "main" },
    steps: [...ids].map((id) => ({ id, name: id, path: "a.py", kind: "function", depth: 0, covered: false })),
    edges,
  }) as unknown as Flow;
const order = (f: Flow) => storyOf(f).scenes.map((s) => `${"  ".repeat(s.depth)}${s.step.id}`);

describe("storyOf (ADPT-02)", () => {
  it("goes into each call where it is written, to its end, then on from the line after", () => {
    // The server's order is by depth (a, b, c, d); its edges come in no order.
    const f = flow("abcd", [edge("a", "c", 9), edge("b", "d", 20), edge("a", "b", 3)]);
    expect(order(f)).toEqual(["a", "  b", "    d", "  c"]);
  });

  it("tells a function once, where it is first reached, and names that scene at every line that leads to it", () => {
    const f = flow("abc", [
      edge("a", "b", 3),
      edge("a", "c", 5),
      edge("b", "c", 8),
      edge("c", "a", 30),
      edge("a", "b", 7),
    ]);
    const story = storyOf(f);
    expect(order(f)).toEqual(["a", "  b", "    c"]);
    expect(story.scenes[2]?.from).toEqual({ scene: 1, line: 8, passed: false });
    expect(story.leadsTo.map((l) => l.map((x) => `${x.line}:${x.scene}`))).toEqual([
      ["3:1", "5:2", "7:1"],
      ["8:2"],
      ["30:0"],
    ]);
  });

  it("puts a call with no known line last, says what is handed on by name, and keeps a step nothing leads to", () => {
    const f = flow("abcd", [edge("a", "b", null), edge("a", "c", 4, true)]);
    expect(order(f)).toEqual(["a", "  c", "  b", "d"]);
    expect(storyOf(f).scenes.map((s) => s.from?.passed)).toEqual([undefined, true, false, undefined]);
  });

  it("follows a chain of 2,000 calls", () => {
    const ids = Array.from({ length: 2000 }, (_, i) => String.fromCodePoint(0x4e00 + i));
    const f = flow(
      ids.join(""),
      ids.slice(1).map((id, i) => edge(ids[i] ?? "", id, 1)),
    );
    expect(storyOf(f).scenes).toHaveLength(2000);
  });

  it("wayTo names the callers from the start", () => {
    const f = flow("abcd", [edge("a", "b", 3), edge("b", "c", 8), edge("a", "d", 5)]);
    expect(wayTo(storyOf(f).scenes, 2)).toEqual([0, 1, 2]);
    expect(wayTo(storyOf(f).scenes, 3)).toEqual([0, 3]);
  });
});
