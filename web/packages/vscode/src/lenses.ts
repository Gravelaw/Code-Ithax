import type { components } from "@codeithax/api-client";

type OutlineItem = components["schemas"]["OutlineItemOut"];
type SymbolDetail = components["schemas"]["SymbolDetailOut"];
type LinkedTest = components["schemas"]["LinkedTestOut"];

/** The VS Code languages the extension serves; `activationEvents` in package.json names the same. */
export const LANGUAGES = ["python", "javascript", "javascriptreact", "typescript", "typescriptreact", "cpp", "c"];

/** Symbol kinds that get CodeLens (VSC-02). */
const LENS_KINDS = new Set(["function", "method", "class", "struct", "test"]);

/** A place in the workspace: a path relative to its root (as the server gives it) and a 1-based line. */
export type Place = { path: string; line: number };

/** A lens to draw above a symbol: its text, and where a click goes (none: the lens only tells). */
export type LensInfo = { title: string; places: Place[] | null };

/** The outline's symbols that get lenses, depth first, each with its 1-based first line. */
export function lensSymbols(items: readonly OutlineItem[]): { id: string; line: number }[] {
  const out: { id: string; line: number }[] = [];
  const walk = (list: readonly OutlineItem[]) => {
    for (const item of list) {
      if (LENS_KINDS.has(item.kind)) out.push({ id: item.id, line: item.start_line });
      walk(item.children);
    }
  };
  walk(items);
  return out;
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/**
 * A symbol's call edges both ways. `/symbol` returns edges of every kind (imports, reads, tests, ...),
 * so the counts of callers and callees take only the `calls` ones.
 */
export function callsOf(detail: SymbolDetail): Pick<SymbolDetail, "callers" | "callees"> {
  const calls = (e: SymbolDetail["callers"][number]) => e.kind === "calls";
  return { callers: detail.callers.filter(calls), callees: detail.callees.filter(calls) };
}

/** "2 callers", and how many more are known only by a call a precise indexer could not confirm (left out of
 * the count), so that "0 callers" never stands for hidden ones. An older server counts none. */
export function callsText(n: number, one: string, disputed: number | undefined): string {
  return `${plural(n, one)}${disputed ? ` (${disputed} more not confirmed)` : ""}`;
}

/** The words for a set of linked tests' last results: "2 tests, 1 failing". */
export function testsSummary(tests: readonly LinkedTest[]): string {
  if (tests.length === 0) return "no tests";
  const failing = tests.filter((t) => t.last_status === "failed" || t.last_status === "error").length;
  const notRun = tests.filter((t) => t.last_status === null || t.last_status === undefined).length;
  const parts = [plural(tests.length, "test")];
  if (failing) parts.push(`${failing} failing`);
  else if (notRun === tests.length) parts.push("not run");
  else if (notRun) parts.push(`${notRun} not run`);
  return parts.join(", ");
}

/**
 * The lenses above one symbol: callers (each call site), callees (the calls it makes), linked tests
 * (each test's own line) and, when it has any, its open notes.
 */
export function symbolLenses(detail: SymbolDetail, tests: readonly LinkedTest[], openNotes: number): LensInfo[] {
  // A call seen only at run time has no line: a caller's then opens its file, a callee's this symbol.
  const site = (e: SymbolDetail["callers"][number], self: boolean): Place =>
    self ? { path: detail.path, line: e.line ?? detail.start_line } : { path: e.other_path, line: e.line ?? 1 };
  const { callers, callees } = callsOf(detail);
  const lenses: LensInfo[] = [
    {
      title: callsText(callers.length, "caller", detail.disputed?.calls_in),
      places: callers.map((e) => site(e, false)),
    },
    {
      title: callsText(callees.length, "callee", detail.disputed?.calls_out),
      places: callees.map((e) => site(e, true)),
    },
    {
      title: testsSummary(tests),
      places: tests.flatMap((t) => (t.file ? [{ path: t.file, line: t.line ?? 1 }] : [])),
    },
  ];
  if (openNotes > 0) lenses.push({ title: plural(openNotes, "note"), places: null });
  return lenses;
}
