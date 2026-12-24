import type { components } from "@codeithax/api-client";
import { HEAD } from "../explorer/focus/edges.tsx";
import type { Anchor } from "../explorer/focus/layout.ts";
import { SIZE } from "../explorer/focus/layout.ts";

export type ErrorGraph = components["schemas"]["ErrorGraphOut"];
export type PathNode = ErrorGraph["nodes"][number];
export type PlacedPathNode = PathNode & Anchor;

/** Where the columns sit: callers on the left, the path in the middle, data and tests on the right. */
const COLUMN: Record<string, number> = { caller: 0, path: 1, data: 2, test: 2 };
// Data before tests on the right, each group by name.
const ORDER: Record<string, number> = { data: 0, test: 1 };
// Room for the line from one step to the next and its head.
const GAP = SIZE.boxGap;
/** Extra room above a step that follows frames left out of the path, for the break drawn there. */
export const BREAK = 20;

/** Frames left out between two steps (library or unmapped frames, or a symbol no longer indexed): the
 * trace reached `to`, at position `at` of the path, from `from` through them. Drawn as a break centred at `y`, above `to`; `y` is null
 * when `to` was reached before (a recursion), which has no band of its own to break: the table and the
 * caption still name it. */
export type PathBreak = { at: number; y: number | null; from: string; to: string };

/** The path's symbols, each once, in the order the error first reached them: a recursive symbol keeps the
 * step it first appears at (ADR-53), and the server merges only repeats in a row, so a mutual recursion
 * (a, b, a, c) still repeats one. */
export function pathSteps(g: ErrorGraph): string[] {
  return [...new Set(g.path)];
}

/** Lays out an error's path (TRACE-04, ADR-53): one band per path step, top to bottom from where the trace
 * enters the project to the symbol that raised it. Each neighbour sits in the band of the first step it
 * links to, callers to the left and data and tests to the right, so its lines stay short. A band is as
 * tall as its longest side. A side with no symbol is left out of the width. */
export function layoutPath(g: ErrorGraph): {
  placed: PlacedPathNode[];
  breaks: PathBreak[];
  /** Where the path's column starts. */
  pathX: number;
  width: number;
  height: number;
} {
  const steps = pathSteps(g);
  const step = new Map(steps.map((id, i) => [id, i]));
  const byId = new Map(g.nodes.map((n) => [n.id, n]));
  // The first path step each neighbour links to, either way round.
  const home = new Map<string, number>();
  for (const e of g.edges) {
    for (const [near, far] of [
      [e.src, e.dst],
      [e.dst, e.src],
    ] as const) {
      const at = step.get(far);
      if (at === undefined || step.has(near) || !byId.has(near)) continue;
      home.set(near, Math.min(home.get(near) ?? at, at));
    }
  }
  const left: PathNode[][] = steps.map(() => []);
  const right: PathNode[][] = steps.map(() => []);
  for (const n of g.nodes) {
    if (step.has(n.id)) continue;
    // A neighbour with no line to the path (not sent by the server) goes beside the raising step.
    const at = home.get(n.id) ?? steps.length - 1;
    if (at < 0) continue;
    ((COLUMN[n.role] ?? 2) === 0 ? left : right)[at]?.push(n);
  }
  const byName = (a: PathNode, b: PathNode) =>
    (ORDER[a.role] ?? 0) - (ORDER[b.role] ?? 0) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
  // A gap is a position in the path whose step follows left-out frames, in path order. It breaks the band
  // where that step first appears; before a step seen already it is kept with no place in the drawing.
  const breaks: PathBreak[] = [];
  const broken = new Map<number, PathBreak>();
  for (const i of [...g.gaps].sort((a, b) => a - b)) {
    const to = g.path[i];
    const from = g.path[i - 1];
    if (to === undefined || from === undefined) continue;
    const gap: PathBreak = { at: i, y: null, from, to };
    breaks.push(gap);
    const band = step.get(to);
    if (g.path.indexOf(to) === i && band !== undefined && band > 0) broken.set(band, gap);
  }
  const placed: PlacedPathNode[] = [];
  // A side with nobody on it takes no room (tutorial run: the path alone sat right of an empty callers
  // column, out of sight in the narrow middle pane). Columns keep their numbers; only x moves.
  const first = left.some((s) => s.length > 0) ? 0 : 1;
  const last = right.some((s) => s.length > 0) ? 2 : 1;
  const x = (column: number) => (column - first) * (SIZE.colW + SIZE.colGap);
  let y = 0;
  steps.forEach((id, i) => {
    const gap = broken.get(i);
    if (gap) {
      gap.y = y + (BREAK - GAP) / 2;
      y += BREAK;
    }
    const sides = [left[i] ?? [], right[i] ?? []];
    const rows = Math.max(1, ...sides.map((s) => s.length));
    const n = byId.get(id);
    if (n) placed.push({ ...n, x: x(1), y, w: SIZE.colW, column: 1 });
    for (const [column, side] of [
      [0, sides[0] ?? []],
      [2, sides[1] ?? []],
    ] as const)
      [...side].sort(byName).forEach((m, r) => {
        placed.push({ ...m, x: x(column), y: y + r * SIZE.row, w: SIZE.colW, column });
      });
    y += rows * SIZE.row + GAP;
  });
  return { placed, breaks, pathX: x(1), width: x(last) + SIZE.colW, height: Math.max(0, y - GAP) };
}

/** The line between two steps of the path, one under the other: straight down the middle column, to where its
 * head begins. */
export function stepLine(a: Anchor, b: Anchor): string {
  const cx = a.x + a.w / 2;
  return `M${cx} ${a.y + SIZE.row - 4} L${cx} ${b.y - HEAD}`;
}
