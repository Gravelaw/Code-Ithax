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

/** Whether a view on screen says how this job ended, so that the `Announcer` does not say it a second time. */
export const isTold = (job: string, end: End): boolean => shown.get(job)?.(end) ?? false;
