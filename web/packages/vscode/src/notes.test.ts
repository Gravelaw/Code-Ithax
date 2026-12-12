import type { components } from "@codeithax/api-client";
import { describe, expect, it } from "vitest";
import { flatten, noteAuthor, noteLabel, noteLine, symbolAt } from "./notes.ts";

type Outline = components["schemas"]["OutlineItemOut"];
type Note = components["schemas"]["NoteOut"];
const sym = (id: string, start: number, end: number, children: Outline[] = []) =>
  ({ id, start_line: start, end_line: end, children }) as unknown as Outline;
const note = (fields: Partial<Note>) =>
  ({ tags: [], author: null, author_kind: "human", anchor_state: "attached", block_lines: null, ...fields }) as Note;

describe("notes as comment threads", () => {
  const symbols = flatten([sym("m", 1, 40, [sym("C", 10, 30, [sym("C.f", 12, 20)]), sym("g", 32, 40)])]);

  it("flattens the outline to every symbol", () => {
    expect(symbols.map((s) => s.id)).toEqual(["m", "C", "C.f", "g"]);
  });

  it("puts a note on its block's first line, else its symbol's, and nowhere when the symbol is elsewhere", () => {
    expect(noteLine(note({ anchor_symbol: "C.f" }), symbols)).toBe(12);
    expect(noteLine(note({ anchor_symbol: "C.f", block_lines: [15, 18] }), symbols)).toBe(15);
    expect(noteLine(note({ anchor_symbol: "other.py::h" }), symbols)).toBeNull();
    expect(noteLine(note({ anchor_symbol: null }), symbols)).toBeNull();
  });

  it("anchors a new note to the innermost symbol holding the line", () => {
    expect(symbolAt(symbols, 14)?.id).toBe("C.f");
    expect(symbolAt(symbols, 25)?.id).toBe("C");
    expect(symbolAt(symbols, 2)?.id).toBe("m");
    expect(symbolAt(symbols, 41)).toBeNull();
  });

  it("names the author and labels tags and a moved anchor", () => {
    expect(noteAuthor(note({ author: "ana" }))).toBe("ana");
    expect(noteAuthor(note({ author: "helper", author_kind: "agent" }))).toBe("helper (agent)");
    expect(noteAuthor(note({}))).toBe("you");
    expect(noteLabel(note({ tags: ["perf", "todo"], anchor_state: "needs_review" }))).toBe(
      "#perf #todo (needs review)",
    );
    expect(noteLabel(note({ anchor_state: "moved" }))).toBe("(moved)");
    expect(noteLabel(note({}))).toBe("");
  });
});
