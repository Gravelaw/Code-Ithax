import { create } from "zustand";

/** The last thing said aloud, and how many there were (`Announcer`). */
type Line = { words: string; count: number; say: (words: string) => void };

export const useSaid = create<Line>((set) => ({
  words: "",
  count: 0,
  say: (words) => set((s) => ({ words, count: s.count + 1 })),
}));

/** How a job ended, for the view that started it. */
export type End = { state: string; result?: Record<string, unknown> | null };

// The jobs whose end a view on screen shows and says itself, by job id.
const shown = new Map<string, (end: End) => boolean>();

/** A view says itself how this job ends, when `tells` holds; undone when the view goes. */
export function tell(job: string, tells: (end: End) => boolean): () => void {
  shown.set(job, tells);
  return () => {
    if (shown.get(job) === tells) shown.delete(job);
  };
}

// Starts not answered yet, and the ends that came meanwhile: a job can end before its view knows its id.
let starts = 0;
let held: (() => void)[] = [];

/** A view starts a job: ends are held until the returned function is called, once the view told its job's id. */
export function starting(): () => void {
  starts += 1;
  return () => {
    starts -= 1;
    if (starts > 0) return;
    const now = held;
    held = [];
    for (const say of now) say();
  };
}

/** Says how a job ended, unless a view on screen says it. */
export function sayEnd(job: string, end: End, words: string): void {
  const say = () => {
    if (!shown.get(job)?.(end)) useSaid.getState().say(words);
  };
  if (starts > 0) held.push(say);
  else say();
}
