import type { ReactNode } from "react";
import type { Edge } from "../../../model.ts";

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

type Line = { from: string; to: string; side: string; sureness: Sureness };
const SLOT = 9;

/** How far above or below the middle of its boxes each line starts and ends, so that no line or head hides
 * another: heads that meet at one side of a box share a point when they are equally sure and stand apart when
 * they are not, and lines between the same two boxes leave from places of their own, further out when some
 * go the other way, so that none starts under the head of another. */
export function spread(lines: Line[]): { start: number; end: number }[] {
  const order: Sureness[] = ["sure", "likely", "guess"];
  const heads = new Map<string, Set<Sureness>>();
  const pairs = new Map<string, { n: number; from: string; both: boolean }>();
  const target = (l: Line) => `${l.side} ${l.to}`;
  const pair = (l: Line) => [l.from, l.to].sort().join(" ");
  for (const l of lines) {
    heads.set(target(l), (heads.get(target(l)) ?? new Set()).add(l.sureness));
    const p = pairs.get(pair(l)) ?? { n: 0, from: l.from, both: false };
    pairs.set(pair(l), { ...p, n: p.n + 1, both: p.both || p.from !== l.from });
  }
  const drawn = new Map<string, number>();
  const slot = (i: number, n: number, gap = SLOT) => (i - (n - 1) / 2) * Math.min(gap, (2 * SLOT) / Math.max(1, n - 1));
  return lines.map((l) => {
    const here = order.filter((s) => heads.get(target(l))?.has(s));
    const i = drawn.get(pair(l)) ?? 0;
    drawn.set(pair(l), i + 1);
    const p = pairs.get(pair(l));
    return { start: slot(i, p?.n ?? 1, p?.both ? 2 * SLOT : SLOT), end: slot(here.indexOf(l.sureness), here.length) };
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
