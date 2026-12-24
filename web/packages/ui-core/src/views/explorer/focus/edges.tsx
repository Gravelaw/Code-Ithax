import type { ReactNode } from "react";
import type { Edge } from "../../../model.ts";
import type { Anchor } from "./layout.ts";

// How the Focus graph and the error path draw a link (design/system/components/GraphEdge/README.md): the
// colour, weight and head say how sure it is, the line style what sort of link it is. Every head has one
// shape and size, and stands outside the box it points to.

type Confidence = Edge["confidence"];
export type Sureness = "sure" | "likely" | "guess";
export const SURENESS: Record<Confidence, Sureness> = { high: "sure", medium: "likely", low: "guess" };

/** The room a head takes between the end of its line and the box it points to. */
export const HEAD = 9;

export type Family = "runs" | "uses" | "tests";
const FAMILY: Record<string, Family> = {
  calls: "runs",
  inherits: "runs",
  overrides: "runs",
  imports: "runs",
  tests: "tests",
  covers: "tests",
};
/** The line style of a kind: solid for what runs or builds on the other, dotted for a use of its name or
 * value, dashed for tests. The exact kind is in the line's title and in the table. */
export const family = (kind: string): Family => FAMILY[kind] ?? "uses";

/** The heads of one drawing, one per level of sureness; `id` keeps two drawings on a page apart. */
export function EdgeHeads({ id }: { id: string }) {
  return (
    <defs>
      {Object.values(SURENESS).map((s) => (
        <marker
          key={s}
          id={`${id}-${s}`}
          viewBox="0 0 9 10"
          refX="0"
          refY="5"
          markerUnits="userSpaceOnUse"
          markerWidth={HEAD}
          markerHeight="10"
          orient="auto"
        >
          {s === "guess" ? (
            <path d="M0.75 1.2 L7.4 5 L0.75 8.8 z" className="cx-head-guess" />
          ) : (
            <path d="M0 0 L9 5 L0 10 z" className={`cx-head-${s}`} />
          )}
        </marker>
      ))}
    </defs>
  );
}

/** The classes of a link's line. */
export const edgeClass = (kind: string, sureness: Sureness) => `cx-fedge cx-fedge-${family(kind)} cx-fedge-${sureness}`;

type Side = "left" | "right" | "top" | "bottom";
type Line = { from: string; to: string; out: Side; into: Side; sureness: Sureness };
const SLOT = 9;

/** The sides of its boxes a line joins: right to left, or left to right for one going back; between two
 * symbols of one column both on the right. */
export function sides(a: Anchor, b: Anchor): { out: Side; into: Side } {
  if (a.column === b.column) return { out: "right", into: "right" };
  return a.x <= b.x ? { out: "right", into: "left" } : { out: "left", into: "right" };
}

/** How far above or below the middle of its boxes each line starts and ends, so that no line or head hides
 * another. At each side of a box, heads that are equally sure share a place and the others stand apart, the
 * surest on top; lines that leave from that side start in places after them (before them on the right, so
 * that a line and one going back run side by side), and lines to the same box each in a place of its own.
 * Four or more places close up to stay within the row, and heads there may overlap. */
export function spread(lines: Line[]): { start: number; end: number }[] {
  const order: Sureness[] = ["sure", "likely", "guess"];
  const heads = new Map<string, Set<Sureness>>();
  const pairs = new Map<string, number>();
  const leaving = new Map<string, number>(); // the most lines from one side of a box to any one other box
  const pair = (l: Line) => `${l.out} ${l.from} ${l.to}`;
  for (const l of lines) {
    const target = `${l.into} ${l.to}`;
    const source = `${l.out} ${l.from}`;
    heads.set(target, (heads.get(target) ?? new Set()).add(l.sureness));
    const n = (pairs.get(pair(l)) ?? 0) + 1;
    pairs.set(pair(l), n);
    leaving.set(source, Math.max(leaving.get(source) ?? 0, n));
  }
  const place = (side: Side, id: string, i: number, head: boolean) => {
    const [h, n] = [heads.get(`${side} ${id}`)?.size ?? 0, leaving.get(`${side} ${id}`) ?? 0];
    const at = side === "right" ? (head ? n + i : i) : head ? i : h + i;
    return (at - (h + n - 1) / 2) * Math.min(SLOT, (2 * SLOT) / Math.max(1, h + n - 1));
  };
  const drawn = new Map<string, number>();
  return lines.map((l) => {
    const i = drawn.get(pair(l)) ?? 0;
    drawn.set(pair(l), i + 1);
    const spare = ((leaving.get(`${l.out} ${l.from}`) ?? 1) - (pairs.get(pair(l)) ?? 1)) / 2;
    const level = order.filter((s) => heads.get(`${l.into} ${l.to}`)?.has(s)).indexOf(l.sureness);
    return { start: place(l.out, l.from, spare + i, false), end: place(l.into, l.to, level, true) };
  });
}

/** A short piece of line, drawn as in the graph; with a `sureness` it has its colour and head. */
export function EdgeSample({
  kind = "calls",
  sureness,
  disputed = false,
}: {
  kind?: string;
  sureness?: Sureness;
  disputed?: boolean;
}) {
  const s = sureness ?? "plain";
  return (
    <svg className="cx-line-sample" width="40" height="10" viewBox="0 0 40 10" aria-hidden="true">
      <path
        d={sureness ? "M1 5 L30 5" : "M1 5 L39 5"}
        className={`cx-fedge cx-fedge-${family(kind)} cx-fedge-${s}${disputed ? " cx-fedge-disputed" : ""}`}
      />
      {sureness === "guess" && <path d="M30.75 1.2 L37.4 5 L30.75 8.8 z" className="cx-head-guess" />}
      {sureness && sureness !== "guess" && <path d="M30 0 L39 5 L30 10 z" className={`cx-head-${sureness}`} />}
    </svg>
  );
}

/** What the look of each level means, with the confidence word that lists and filters use for it. */
export const SURE_WORDS: [Sureness, string, Confidence, string][] = [
  ["sure", "Confirmed", "high", "the code says so, or a check or a run showed it"],
  ["likely", "Likely", "medium", "the name leads here through this file and its imports"],
  ["guess", "Guess", "low", "only the name matches"],
];
export const FAMILY_WORDS: [Family, string, string][] = [
  ["runs", "calls", "calls, inherits or imports"],
  ["uses", "reads", "reads, writes or names it"],
  ["tests", "tests", "tests"],
];

/** The key under a drawing: only what is in it now. */
export function EdgeKey({
  lines,
  children,
}: {
  lines: { kind: string; sureness: Sureness; disputed?: boolean }[];
  children?: ReactNode;
}) {
  if (lines.length === 0) return null;
  const families = FAMILY_WORDS.filter(([f]) => lines.some((l) => family(l.kind) === f));
  return (
    <div className="cx-edge-key cx-faint">
      <ul aria-label="What the arrows mean">
        {SURE_WORDS.filter(([s]) => lines.some((l) => l.sureness === s)).map(([s, name, , words]) => (
          <li key={s}>
            <EdgeSample sureness={s} />
            <span>
              <strong>{name}</strong>: {words}
            </span>
          </li>
        ))}
        {lines.some((l) => l.disputed) && (
          <li>
            <EdgeSample sureness="guess" disputed />
            <span>
              <strong>Disputed</strong>: a closer check of the call could not confirm it
            </span>
          </li>
        )}
        {lines.some((l) => family(l.kind) !== "runs") &&
          families.map(([f, kind, words]) => (
            <li key={f}>
              <EdgeSample kind={kind} />
              <span>{words}</span>
            </li>
          ))}
      </ul>
      {children}
    </div>
  );
}
