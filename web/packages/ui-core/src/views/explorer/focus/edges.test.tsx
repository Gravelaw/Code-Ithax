import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { EdgeHeads, EdgeKey, family, HEAD, spread } from "./edges.tsx";

const line = (from: string, to: string, sureness: "sure" | "likely" | "guess", back = false) => ({
  from,
  to,
  sureness,
  out: back ? ("left" as const) : ("right" as const),
  into: back ? ("right" as const) : ("left" as const),
});

describe("where the lines of a graph start and end", () => {
  it("keeps a line on its own in the middle of its boxes", () => {
    expect(spread([line("a", "b", "guess")])).toEqual([{ start: 0, end: 0 }]);
    expect(spread([line("a", "b", "guess"), line("a", "c", "sure")]).map((o) => o.start)).toEqual([0, 0]);
  });

  it("lets equally sure heads share a point and sets the others apart, the surest on top", () => {
    const ends = spread([line("a", "x", "guess"), line("b", "x", "sure"), line("c", "x", "sure")]).map((o) => o.end);
    expect(ends).toEqual([4.5, -4.5, -4.5]);
    // On the other side of the box they do not meet.
    expect(spread([line("a", "x", "guess"), line("b", "x", "sure", true)]).map((o) => o.end)).toEqual([0, 0]);
  });

  it("starts the lines between the same two boxes apart, within the row", () => {
    expect(spread([line("a", "b", "sure"), line("a", "b", "sure")]).map((o) => o.start)).toEqual([-4.5, 4.5]);
    const many = spread(Array.from({ length: 7 }, () => line("a", "b", "sure"))).map((o) => o.start);
    expect([Math.min(...many), Math.max(...many), new Set(many).size]).toEqual([-9, 9, 7]);
  });

  it("runs lines that go opposite ways between two boxes side by side", () => {
    expect(spread([line("a", "b", "sure"), line("b", "a", "guess", true)])).toEqual([
      { start: -4.5, end: -4.5 },
      { start: 4.5, end: 4.5 },
    ]);
  });

  it("starts no line under a head, also one to a third box", () => {
    const [there, back, third] = spread([line("f", "x", "sure"), line("x", "f", "sure", true), line("f", "y", "sure")]);
    expect([there?.start, third?.start, back?.end]).toEqual([-4.5, -4.5, 4.5]);
    // Three levels of heads and a line out share the side.
    const all = spread([
      line("x", "f", "sure", true),
      line("y", "f", "likely", true),
      line("z", "f", "guess", true),
      line("f", "x", "sure"),
    ]);
    expect([all[3]?.start, ...all.slice(0, 3).map((o) => o.end)]).toEqual([-9, -3, 3, 9]);
  });
});

it("draws an unknown kind as a use", () => {
  expect(["calls", "covers", "writes", "something new"].map(family)).toEqual(["runs", "tests", "uses", "uses"]);
});

describe("the key under a drawing", () => {
  const words = (lines: Parameters<typeof EdgeKey>[0]["lines"]) =>
    [...renderToStaticMarkup(createElement(EdgeKey, { lines })).matchAll(/<li>.*?<\/li>/g)].map((m) =>
      m[0].replace(/<[^>]*>/g, ""),
    );

  it("names only the arrows that are drawn", () => {
    expect(words([{ kind: "calls", sureness: "likely" }])).toEqual([
      "Likely: the name leads here through this file and its imports",
    ]);
    expect(words([])).toEqual([]);
  });

  it("says what a dotted line is, also when every line is dotted", () => {
    expect(words([{ kind: "reads", sureness: "guess", disputed: true }])).toEqual([
      "A guess: only the name matches",
      "Not confirmed: a closer check of the call could not confirm it",
      "reads, writes or names it",
    ]);
  });
});

it("draws every head in one size, the guess's hollow", () => {
  const svg = renderToStaticMarkup(createElement(EdgeHeads, { id: "h" }));
  const markers = [...svg.matchAll(/<marker (.*?)>(.*?)<\/marker>/g)].map((m) => [m[1] ?? "", m[2] ?? ""]);
  expect(markers.map(([, d]) => /class="([^"]*)"/.exec(d ?? "")?.[1])).toEqual([
    "cx-head-sure",
    "cx-head-likely",
    "cx-head-guess",
  ]);
  for (const [head] of markers) {
    expect(head).toContain(`markerWidth="${HEAD}"`);
    expect(head).toContain('markerUnits="userSpaceOnUse"'); // not wider on a wider line
  }
});
