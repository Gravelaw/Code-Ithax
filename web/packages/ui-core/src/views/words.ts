/** Counts and names in the words every screen uses (Screens.md "Numbers and languages in words"). */
const en = new Intl.NumberFormat("en");

/** A count as it is read: 1,420, never 1420. */
export const num = (n: number): string => en.format(n);

/** A share as a whole percentage; "<1%" for a little, which 0% would call none. */
export const pct = (share: number): string => (share > 0 && share < 0.005 ? "<1%" : `${Math.round(share * 100)}%`);

/** How long something took, from whole milliseconds: 0 is "less than one", never no time. */
export const msText = (ms: number): string =>
  ms < 1 ? "<1 ms" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;

/** A count with its noun: "1 file", "1,420 files"; `many` when the plural is not the noun with an s. */
export const plural = (n: number, one: string, many = `${one}s`): string => `${num(n)} ${n === 1 ? one : many}`;

/** Whether a symbol is a file's own code (its module), not a name in it. */
export const isFile = (id: string): boolean => id.endsWith(":<module>");

/** A symbol's name for a person: a file's own code, `<module>` in the index, goes by the file's name. */
export const nameOf = (s: { id: string; qualname: string; path: string }): string =>
  isFile(s.id) ? (s.path.split("/").at(-1) ?? s.path) : s.qualname;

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

/** The version typed in a compare form, empty for the last commit (git's HEAD); and a version in words. */
export const revOf = (typed: string): string => typed.trim() || "HEAD";
export const sayRev = (rev: string): string => (rev === "HEAD" ? "the last commit" : rev);
