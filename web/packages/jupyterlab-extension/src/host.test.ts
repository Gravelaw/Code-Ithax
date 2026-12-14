import { describe, expect, it } from "vitest";
import { cellSymbol, graphOf, notesLabel, notesPerCell, panelUrl } from "./host.ts";

describe("the page's address", () => {
  it("is under Jupyter's base URL, with the screen as ?to=", () => {
    expect(panelUrl("/", "/explorer?view=split")).toBe("/codeithax/panel?to=%2Fexplorer%3Fview%3Dsplit");
    expect(panelUrl("/user/a@b", graphOf("py:n.ipynb:cell[x]"))).toBe(
      `/user/a@b/codeithax/panel?to=${encodeURIComponent("/explorer?symbol=py%3An.ipynb%3Acell%5Bx%5D&view=split")}`,
    );
  });
});

describe("a cell's symbol", () => {
  const outline = [
    { id: "py:n.ipynb:cell[a1]", qualname: "cell[a1]" },
    { id: "py:n.ipynb:cell[a1].load", qualname: "cell[a1].load" },
    { id: "py:n.ipynb:cell[b2]", qualname: "cell[b2]" },
  ];

  it("is the outline's cell named by the cell's ID", () => {
    expect(cellSymbol(outline, "b2", 0)).toBe("py:n.ipynb:cell[b2]");
  });

  it("is the code cell at its place when no cell has its ID, skipping definitions", () => {
    expect(cellSymbol(outline, "new", 1)).toBe("py:n.ipynb:cell[b2]");
    expect(cellSymbol(outline, "new", 2)).toBeUndefined();
  });
});

describe("note markers", () => {
  it("count a cell's open notes, with those on its definitions and blocks", () => {
    const per = notesPerCell([
      { anchor_symbol: "py:n.ipynb:cell[a1]" },
      { anchor_symbol: "py:n.ipynb:cell[a1].load/for[1]" },
      { anchor_symbol: "py:n.ipynb:cell[b2].f" },
      { anchor_symbol: "py:other.py:f" },
      { anchor_symbol: null },
    ]);
    expect([...per]).toEqual([
      ["py:n.ipynb:cell[a1]", 2],
      ["py:n.ipynb:cell[b2]", 1],
    ]);
    expect(notesLabel(1)).toBe("1 open note");
    expect(notesLabel(3)).toBe("3 open notes");
  });
});
