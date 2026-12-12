import type { components } from "@codeithax/api-client";

type Outline = components["schemas"]["OutlineItemOut"];
type Note = components["schemas"]["NoteOut"];

/** Every symbol of a file's outline, nested ones included. */
export function flatten(items: Outline[]): Outline[] {
  return items.flatMap((i) => [i, ...flatten(i.children ?? [])]);
}

/**
 * Where a note's thread goes (VSC-05): the first line of its inner block when it has one, else its
 * symbol's first line; null when its symbol is not in this file (the note is shown elsewhere, or is lost).
 */
export function noteLine(note: Note, symbols: Outline[]): number | null {
  const at = symbols.find((s) => s.id === note.anchor_symbol);
  if (!at) return null;
  return note.block_lines?.[0] ?? at.start_line;
}

/** The innermost symbol whose lines hold `line` (1-based): a new note is anchored to it. */
export function symbolAt(symbols: Outline[], line: number): Outline | null {
  let best: Outline | null = null;
  for (const s of symbols) {
    if (
      s.start_line <= line &&
      line <= s.end_line &&
      (!best || s.end_line - s.start_line < best.end_line - best.start_line)
    )
      best = s;
  }
  return best;
}

/** Who wrote a note, as a comment shows it. */
export function noteAuthor(note: Note): string {
  const who = note.author || "you";
  return note.author_kind === "agent" ? `${who} (agent)` : who;
}

/** The thread's label: the note's tags, and a word when its anchor moved or was lost. */
export function noteLabel(note: Note): string {
  const parts = note.tags.map((t) => `#${t}`);
  if (note.anchor_state === "moved") parts.push("(moved)");
  else if (note.anchor_state === "needs_review") parts.push("(needs review)");
  return parts.join(" ");
}

/** Events that change notes, marks or lenses: each asks the extension to read them again. */
export const LIVE_EVENTS = new Set([
  "note.updated",
  "note.deleted",
  "note.anchor_changed",
  "index.updated",
  "tests.result",
]);
