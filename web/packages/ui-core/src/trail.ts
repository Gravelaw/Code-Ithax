import { create } from "zustand";
import { persist } from "zustand/middleware";

/** A symbol the person opened on the Explorer, as the shell shows it without asking the server. */
export type Visit = { id: string; name: string; path: string };

/** Visits kept per workspace: the trail is the order they were opened in, repeats included. */
export const TRAIL_KEPT = 50;

type TrailState = {
  trails: Record<string, Visit[]>;
  /** The symbol the Explorer's inspector has loaded now, per workspace (none while loading or gone). */
  shown: Record<string, string | undefined>;
  visit: (ws: string, v: Visit) => void;
  show: (ws: string, id: string | undefined) => void;
};

/** The symbols opened on the Explorer, per workspace, kept in the browser between visits. */
export const useTrail = create<TrailState>()(
  persist(
    (set) => ({
      trails: {},
      shown: {},
      show: (ws, id) => set((s) => (s.shown[ws] === id ? s : { shown: { ...s.shown, [ws]: id } })),
      visit: (ws, v) =>
        set((s) => {
          const trail = s.trails[ws] ?? [];
          const last = trail.at(-1);
          // Opening the symbol already shown (a tab change, a reload) is not a new step.
          if (last && last.id === v.id && last.name === v.name && last.path === v.path) return s;
          return { trails: { ...s.trails, [ws]: [...trail, v].slice(-TRAIL_KEPT) } };
        }),
    }),
    // What is shown now is not kept between visits.
    { name: "codeithax.trail", partialize: (s) => ({ trails: s.trails }) },
  ),
);

/** The latest visits, newest first, each symbol once. */
export function recentOf(trail: Visit[], n: number): Visit[] {
  const seen = new Set<string>();
  const out: Visit[] = [];
  for (let i = trail.length - 1; i >= 0 && out.length < n; i--) {
    const v = trail[i];
    if (v && !seen.has(v.id)) {
      seen.add(v.id);
      out.push(v);
    }
  }
  return out;
}

/** The last steps of the trail, oldest first, for the status line ("a › b › c"). */
export function tailOf(trail: Visit[], n: number): Visit[] {
  return trail.slice(-n);
}
