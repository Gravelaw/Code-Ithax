import type { LinkProps } from "@tanstack/react-router";
import { create } from "zustand";
import { persist } from "zustand/middleware";

/** What the person is looking at, which is how the tutorial sees that a step is done. */
export type Here = {
  path: string;
  symbol: string | undefined;
  entry: string | undefined;
  /** Open notes in the sample, and how many there were when the step began. */
  notes: number | undefined;
  notesBefore: number | undefined;
};

export type Step = {
  title: string;
  /** What to do, before it is done. */
  ask: string;
  /** What the person now sees, once it is. */
  seen: string;
  done: (here: Here) => boolean;
  /** Where "Take me there" goes. */
  show: Pick<LinkProps, "to" | "search">;
};

const TOTAL = "py:tinyshop/cart.py:Cart.total";
const RECEIPT = "py:tinyshop/receipt.py:format_receipt";
const START = "py:tinyshop/__main__.py:<module>";
const on = (symbol: string) => (h: Here) => h.path === "/explorer" && h.symbol === symbol;
const open = (symbol: string) => ({ to: "/explorer", search: { symbol } }) as Step["show"];

/** The five steps, on the sample project (examples/tinyshop; tests/unit/test_tutorial_example.py holds the IDs). */
export const STEPS: readonly Step[] = [
  {
    title: "See the map",
    ask: "This is tinyshop, a small program that prints a shop receipt. Click Overview in the list of screens.",
    seen: "Each box is a folder, and an arrow means “uses”: the tests use the shop. Start here lists the files to read first. In a project you don’t know, begin on this screen.",
    done: (h) => h.path === "/overview",
    show: { to: "/overview" },
  },
  {
    title: "Open a function",
    ask: "Find the function that adds up the price: click the search box at the top, type total and pick Cart.total.",
    seen: "Its code is in the middle. On the right, Called by lists what uses it, and Calls lists what it uses. That is how you see what a function is for without reading everything.",
    done: on(TOTAL),
    show: open(TOTAL),
  },
  {
    title: "Go to what uses it",
    ask: "Under Called by, click format_receipt.",
    seen: "Now you are reading format_receipt: it prints the receipt, so it needs the total. You can walk through any program like this, and the ← at the top takes you back.",
    done: on(RECEIPT),
    show: open(RECEIPT),
  },
  {
    title: "Follow the program from its start",
    ask: "Click Flows in the list of screens, then __main__, where this program starts.",
    seen: "This is the first step of the program. Next, above the code, goes into each call as you read: main makes a Cart, adds the items and then prints the receipt. The list of steps shows where you are.",
    done: (h) => h.path === "/flows" && h.entry === START,
    show: { to: "/flows", search: { entry: START } } as Step["show"],
  },
  {
    title: "Write down what you learned",
    ask: "Go back to Cart.total, click Notes beside Code, write a sentence and click Add note.",
    seen: "The note stays with the function, even when its code changes or moves. Notes, under Keep in the list of screens, has them all.",
    done: (h) => h.notes !== undefined && h.notesBefore !== undefined && h.notes > h.notesBefore,
    show: { to: "/explorer", search: { symbol: TOTAL, tab: "notes" } } as Step["show"],
  },
];

type Tutorial = {
  /** New: not offered an answer yet. Off: declined, ended or finished; Help starts it again. */
  state: "new" | "on" | "off";
  /** The step shown; STEPS.length is the last word. */
  step: number;
  /** The step was done, so what was seen stays while the person looks around. */
  done: boolean;
  /** The sample's workspace. */
  ws: string | undefined;
  notesBefore: number | undefined;
  start: (ws: string) => void;
  next: () => void;
  finish: () => void;
  end: () => void;
  count: (notes: number) => void;
};

/** How far the person is, kept in the browser, so a reload goes on where they were. */
export const useTutorial = create<Tutorial>()(
  persist(
    (set) => ({
      state: "new",
      step: 0,
      done: false,
      ws: undefined,
      notesBefore: undefined,
      start: (ws) => set({ state: "on", step: 0, done: false, ws, notesBefore: undefined }),
      next: () => set((s) => ({ step: s.step + 1, done: false, notesBefore: undefined })),
      finish: () => set({ done: true }),
      end: () => set({ state: "off" }),
      count: (notesBefore) => set({ notesBefore }),
    }),
    { name: "codeithax.tutorial" },
  ),
);
