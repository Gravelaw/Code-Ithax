import type { components } from "@codeithax/api-client";
import { lensSymbols } from "./lenses.ts";

type OutlineItem = components["schemas"]["OutlineItemOut"];

/** 1-based lines to mark in the gutter of one file (VSC-03). */
export type GutterMarks = {
  failing: number[];
  passing: number[];
  notRun: number[];
  /** A symbol's first line and how many open notes it has. */
  notes: [number, number][];
  /** Statement lines no test reaches (TEST-07), from the last coverage run. */
  unreached: number[];
};

/**
 * Where a file's marks go: each function, method and class with linked tests gets its test status
 * (`/tests/status`: failing, passing, not_run) at its first line; any symbol with open notes, the
 * module included, gets its count there; unreached lines are marked as the server lists them.
 */
export function gutterMarks(
  items: readonly OutlineItem[],
  status: Readonly<Record<string, string>>,
  openNotes: ReadonlyMap<string, number>,
  unreached: readonly number[],
): GutterMarks {
  const marks: GutterMarks = { failing: [], passing: [], notRun: [], notes: [], unreached: [...unreached] };
  for (const { id, line } of lensSymbols(items)) {
    const s = status[id];
    if (s === "failing") marks.failing.push(line);
    else if (s === "passing") marks.passing.push(line);
    else if (s === "not_run") marks.notRun.push(line);
  }
  const walk = (list: readonly OutlineItem[]) => {
    for (const item of list) {
      const n = openNotes.get(item.id);
      if (n) marks.notes.push([item.start_line, n]);
      walk(item.children);
    }
  };
  walk(items);
  return marks;
}

/** A round gutter icon of one colour, as a data URI VS Code can draw. */
export function dotIcon(color: string): string {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="4" fill="${color}"/></svg>`;
  return `data:image/svg+xml;base64,${Buffer.from(svg).toString("base64")}`;
}

export type Page = "graph" | "history" | "changes" | "impact" | "run";

/** The app page a command opens for a symbol: its graph, its history (the Explorer's History tab),
 * its changes since the last commit, or its impact. */
export function symbolPage(view: Page, symbolId: string): string {
  const path = { graph: "/explorer", history: "/explorer", changes: "/changes", impact: "/impact", run: "/explorer" }[
    view
  ];
  // The panel's graph opens beside the code of each use (Split, ADPT-06); a tab opens on its own.
  const tab = view === "history" || view === "run" ? `&tab=${view}` : view === "graph" ? "&view=split" : "";
  return `${path}?symbol=${encodeURIComponent(symbolId)}${tab}`;
}
