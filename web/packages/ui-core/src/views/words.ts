/** Counts and names in the words every screen uses (Screens.md "Numbers and languages in words"). */
const en = new Intl.NumberFormat("en");

/** A count as it is read: 1,420, never 1420. */
export const num = (n: number): string => en.format(n);

/** A share as a whole percentage. */
export const pct = (share: number): string => `${Math.round(share * 100)}%`;

/** A count with its noun: "1 file", "1,420 files"; `many` when the plural is not the noun with an s. */
export const plural = (n: number, one: string, many = `${one}s`): string => `${num(n)} ${n === 1 ? one : many}`;

/** The codes of the index (`py`, `ts`) and the longer ones of tests and errors (`python`). */
const LANG: Record<string, string> = {
  py: "Python",
  python: "Python",
  js: "JavaScript",
  javascript: "JavaScript",
  ts: "TypeScript",
  typescript: "TypeScript",
  cpp: "C++",
  c: "C",
  ipynb: "Notebooks",
};

/** A language in words. */
export const langName = (lang: string): string => LANG[lang] ?? lang;
