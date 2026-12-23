import { create } from "zustand";
import { persist } from "zustand/middleware";

export type ThemeChoice = "system" | "paper" | "ink";

/** Paper or Ink, or follow the OS (tokens.css handles prefers-color-scheme when no data-theme is set). */
export function applyTheme(choice: ThemeChoice, root: HTMLElement = document.documentElement): void {
  if (choice === "system") delete root.dataset.theme;
  else root.dataset.theme = choice;
}

type ThemeState = { choice: ThemeChoice; setChoice: (choice: ThemeChoice) => void };

export const useTheme = create<ThemeState>()(
  persist(
    (set) => ({
      choice: "system",
      setChoice: (choice) => {
        applyTheme(choice);
        set({ choice });
      },
    }),
    { name: "codeithax.theme", onRehydrateStorage: () => (state) => state && applyTheme(state.choice) },
  ),
);

/** Where the screens are listed: a rail on the left, or a menu bar under the top bar (as VS Code's). */
export type NavPlace = "side" | "top";

type LayoutState = { nav: NavPlace; setNav: (nav: NavPlace) => void };

export const useLayout = create<LayoutState>()(
  persist((set) => ({ nav: "side", setNav: (nav) => set({ nav }) }), { name: "codeithax.layout" }),
);

type MotionState = { reduced: boolean; setReduced: (reduced: boolean) => void };

/** Settings' Reduce motion: marks the page, and base.css then sets every duration to 0. */
export function applyMotion(reduced: boolean, root: HTMLElement = document.documentElement): void {
  if (reduced) root.dataset.motion = "off";
  else delete root.dataset.motion;
}

export const useMotion = create<MotionState>()(
  persist(
    (set) => ({
      reduced: false,
      setReduced: (reduced) => {
        applyMotion(reduced);
        set({ reduced });
      },
    }),
    { name: "codeithax.motion", onRehydrateStorage: () => (state) => state && applyMotion(state.reduced) },
  ),
);
