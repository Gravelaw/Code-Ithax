import { create } from "zustand";

/** The last thing said aloud, and how many there were (`Announcer`). */
type Line = { words: string; count: number; say: (words: string) => void };

export const useSaid = create<Line>((set) => ({
  words: "",
  count: 0,
  say: (words) => set((s) => ({ words, count: s.count + 1 })),
}));
