import { useMemo } from "react";
import { useNotes } from "./NoteParts.tsx";

/** Open notes on one symbol, or on the symbols of a file or folder; how many of them need review. */
export type Mark = { open: number; review: number };
export type Marks = {
  /** By symbol id. */
  symbols: Map<string, Mark>;
  /** By file path, and by each folder above it ("" is the project root). */
  paths: Map<string, Mark>;
};

const NO_LANGS: readonly string[] = [];
const NONE: Marks = { symbols: new Map(), paths: new Map() };

/** The file path in a symbol id (`<lang>:<path>:<qualified name>`, the path's `%`, `:` and `#`
 * percent-encoded), or undefined for an id that does not parse. */
export function pathOf(id: string): string | undefined {
  const parts = id.split(":");
  if (parts.length < 3 || !parts[1]) return undefined;
  try {
    return decodeURIComponent(parts[1]);
  } catch {
    return undefined;
  }
}

function add(map: Map<string, Mark>, key: string, review: boolean) {
  const m = map.get(key) ?? { open: 0, review: 0 };
  map.set(key, { open: m.open + 1, review: m.review + (review ? 1 : 0) });
}

/** Counts open notes by symbol and by path, from the same list the Notes screen shows first. */
export function countMarks(
  notes: { anchor_symbol?: string | null; anchor_state: string; status: string }[],
  hideLangs: readonly string[] = [],
): Marks {
  const out: Marks = { symbols: new Map(), paths: new Map() };
  for (const n of notes) {
    if (n.status !== "open" || !n.anchor_symbol) continue;
    // A language the tree hides counts on no file or folder row (an id starts with its language).
    if (hideLangs.includes(n.anchor_symbol.split(":", 1)[0] ?? "")) continue;
    const review = n.anchor_state === "needs_review";
    add(out.symbols, n.anchor_symbol, review);
    const path = pathOf(n.anchor_symbol);
    if (path === undefined) continue;
    add(out.paths, path, review);
    const parts = path.split("/");
    for (let i = parts.length - 1; i >= 0; i--) add(out.paths, parts.slice(0, i).join("/"), review);
  }
  return out;
}

/** Open notes by symbol and path for note markers (NOTE-05). Read with the Notes screen's first
 * filter, so both share one request; note events and index passes read it again. */
export function useNoteMarks(ws: string, hideLangs: readonly string[] = NO_LANGS): Marks {
  const notes = useNotes(ws, { status: "open" });
  // A list that failed or is not in the expected shape draws no markers.
  const items = Array.isArray(notes.data?.items) ? notes.data.items : undefined;
  return useMemo(() => (items ? countMarks(items, hideLangs) : NONE), [items, hideLangs]);
}

/** Words for a marker, for its label and tooltip. */
export function markWords(m: Mark): string {
  const n = `${m.open} open ${m.open === 1 ? "note" : "notes"}`;
  return m.review ? `${n}, ${m.review} needing review` : n;
}

/** A small note marker: the count of open notes, flagged when some need review. */
export function NoteMark({ mark }: { mark?: Mark }) {
  if (!mark || mark.open === 0) return null;
  const words = markWords(mark);
  return (
    <span
      className={mark.review ? "cx-note-mark cx-note-mark-review" : "cx-note-mark"}
      role="img"
      aria-label={words}
      title={words}
    >
      ✎{mark.open}
    </span>
  );
}
