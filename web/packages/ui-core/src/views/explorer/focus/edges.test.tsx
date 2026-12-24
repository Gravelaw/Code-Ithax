import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { EdgeHeads, EdgeKey, family, HEAD, spread } from "./edges.tsx";

const line = (from: string, to: string, sureness: "sure" | "likely" | "guess", side = "left") => ({
  from,
  to,
  side,
  sureness,
});

describe("where the lines of a graph start and end", () => {
  it("keeps a line on its own in the middle of its boxes", () => {
    expect(spread([line("a", "b", "guess")])).toEqual([{ start: 0, end: 0 }]);
  });

  it("lets equally sure heads share a point and sets the others apart, the surest on top", () => {
    const ends = spread([line("a", "x", "guess"), line("b", "x", "sure"), line("c", "x", "sure")]).map((o) => o.end);
    expect(ends).toEqual([4.5, -4.5, -4.5]);
    // On the other side of the box they do not meet.
    expect(spread([line("a", "x", "guess"), line("b", "x", "sure", "right")]).map((o) => o.end)).toEqual([0, 0]);
  });

  it("starts the lines between the same two boxes apart, within the row", () => {
    expect(spread([line("a", "b", "sure"), line("a", "b", "sure")]).map((o) => o.start)).toEqual([-4.5, 4.5]);
    const many = spread(Array.from({ length: 7 }, () => line("a", "b", "sure"))).map((o) => o.start);
    expect([Math.min(...many), Math.max(...many), new Set(many).size]).toEqual([-9, 9, 7]);
  });

  it("parts lines that go opposite ways between two boxes, clear of each other's heads", () => {
    const [there, back] = spread([line("a", "b", "sure"), line("b", "a", "guess", "right")]);
    expect([there, back]).toEqual([
      { start: -9, end: 0 },
      { start: 9, end: 0 },
    ]);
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
      "Guess: only the name matches",
      "Disputed: a closer check of the call could not confirm it",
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
