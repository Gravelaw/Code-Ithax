import { Button, Dialog, DialogTrigger, Popover } from "react-aria-components";

export type Confidence = "low" | "medium" | "high";
export type Filters = { kinds: string[]; minConfidence: Confidence };

/** Edge kinds a person can pick, in the order of the edge table (GraphEdge/README.md). Each sends the
 * server kinds it stands for: `inherits` also covers `overrides`, `tests` also covers `covers`. */
export const EDGE_KINDS: [string, string, string[]][] = [
  ["calls", "Calls", ["calls"]],
  ["reads", "Reads", ["reads"]],
  ["writes", "Writes", ["writes"]],
  ["references", "References", ["references"]],
  ["tests", "Tests", ["tests", "covers"]],
  ["inherits", "Inherits", ["inherits", "overrides"]],
  ["imports", "Imports", ["imports"]],
];
export const ALL_KINDS = EDGE_KINDS.map(([k]) => k);
export const NO_FILTERS: Filters = { kinds: ALL_KINDS, minConfidence: "low" };
const RANK: Record<string, number> = { low: 0, medium: 1, high: 2 };

/** Whether a filter is on: compared by value, so re-checking every kind counts as no filter. */
export function isNarrowed(f: Filters): boolean {
  return f.kinds.length < ALL_KINDS.length || f.minConfidence !== "low";
}

/** The `kinds` query parameter of /graph/focus for the picked kinds; none when all are picked. The
 * server's default walk leaves out `covers`, so a narrower pick never sends it either: a filter shows
 * a subset of the unfiltered graph, never more. */
export function kindsParam(kinds: string[]): string | undefined {
  if (kinds.length === ALL_KINDS.length) return undefined;
  return EDGE_KINDS.filter(([k]) => kinds.includes(k))
    .flatMap(([, , sent]) => sent)
    .filter((k) => k !== "covers")
    .join(",");
}

/** The `kinds` query parameter of /references for the picked kinds; none when all are picked. Uses of
 * a symbol include coverage, so Tests sends `covers` here. */
export function referenceKindsParam(kinds: string[]): string | undefined {
  if (kinds.length === ALL_KINDS.length) return undefined;
  return EDGE_KINDS.filter(([k]) => kinds.includes(k))
    .flatMap(([, , sent]) => sent)
    .join(",");
}

/** Whether one edge or use shows under the filters, for lists the client filters itself. A kind no
 * filter names (such as `contains`) always shows. */
export function passes(f: Filters, kind: string, confidence: string): boolean {
  if ((RANK[confidence] ?? 0) < (RANK[f.minConfidence] ?? 0)) return false;
  const owner = EDGE_KINDS.find(([, , sent]) => sent.includes(kind));
  return !owner || f.kinds.includes(owner[0]);
}

/** A short line sample of each kind, drawn as in the graph (GraphEdge/README.md). */
const SAMPLE: Record<string, { dash?: string; end: string }> = {
  calls: { end: "arrow" },
  reads: { dash: "1.5 3", end: "open-dot" },
  writes: { dash: "1.5 3", end: "dot" },
  references: { dash: "1.5 3", end: "" },
  tests: { dash: "6 4", end: "bar" },
  inherits: { end: "triangle" },
  imports: { end: "open-arrow" },
};

function LineSample({ kind }: { kind: string }) {
  const s = SAMPLE[kind] ?? { end: "" };
  return (
    <svg className="cx-line-sample" width="40" height="10" viewBox="0 0 40 10" aria-hidden="true">
      <path d="M2 5 L32 5" strokeDasharray={s.dash} />
      {s.end === "arrow" && <path className="cx-fill" d="M32 1 L39 5 L32 9 z" />}
      {s.end === "open-arrow" && <path d="M32 1 L39 5 L32 9" />}
      {s.end === "triangle" && <path className="cx-hollow" d="M31 1 L39 5 L31 9 z" />}
      {s.end === "dot" && <circle className="cx-fill" cx="35" cy="5" r="3" />}
      {s.end === "open-dot" && <circle className="cx-hollow" cx="35" cy="5" r="2.6" />}
      {s.end === "bar" && <path d="M36 0 L36 10" />}
    </svg>
  );
}

const CONFIDENCE: [Confidence, string][] = [
  ["low", "Any confidence"],
  ["medium", "Medium or high"],
  ["high", "High only"],
];

/** The filter bar of the Explorer (VIEW-05, Screens.md "Filter bar"): it narrows the focus graph and the
 * inspector lists alike. Each filter is a button that opens a popover and says in words when it narrows
 * the view, never by colour alone. */
export function FocusFilters({ value, onChange }: { value: Filters; onChange: (f: Filters) => void }) {
  const narrowed = isNarrowed(value);
  const toggle = (k: string) => {
    const kinds = value.kinds.includes(k) ? value.kinds.filter((x) => x !== k) : [...value.kinds, k];
    // Keep at least one kind: a graph of nothing is not a filter.
    if (kinds.length > 0) onChange({ ...value, kinds: ALL_KINDS.filter((x) => kinds.includes(x)) });
  };
  return (
    <div className="cx-filterbar" role="toolbar" aria-label="Filters">
      <DialogTrigger>
        <Button className={value.kinds.length < ALL_KINDS.length ? "cx-button cx-filter-on" : "cx-button"}>
          {value.kinds.length < ALL_KINDS.length ? `Edges · ${value.kinds.length} of ${ALL_KINDS.length}` : "Edges"} ▾
        </Button>
        <Popover className="cx-popover" placement="bottom start">
          <Dialog aria-label="Edge kinds" className="cx-popover-body">
            {EDGE_KINDS.map(([k, label]) => (
              <label key={k} className="cx-check">
                <input type="checkbox" checked={value.kinds.includes(k)} onChange={() => toggle(k)} />
                <span className="cx-check-label">{label}</span>
                <LineSample kind={k} />
              </label>
            ))}
          </Dialog>
        </Popover>
      </DialogTrigger>
      <DialogTrigger>
        <Button className={value.minConfidence !== "low" ? "cx-button cx-filter-on" : "cx-button"}>
          {value.minConfidence === "low"
            ? "Confidence"
            : `Confidence · ${value.minConfidence === "high" ? "high only" : "medium or high"}`}{" "}
          ▾
        </Button>
        <Popover className="cx-popover" placement="bottom start">
          <Dialog aria-label="Minimum confidence" className="cx-popover-body">
            {CONFIDENCE.map(([c, label]) => (
              <label key={c} className="cx-check">
                <input
                  type="radio"
                  name="cx-min-confidence"
                  checked={value.minConfidence === c}
                  onChange={() => onChange({ ...value, minConfidence: c })}
                />
                {label}
              </label>
            ))}
          </Dialog>
        </Popover>
      </DialogTrigger>
      {narrowed && (
        <Button className="cx-button cx-ghost" onPress={() => onChange(NO_FILTERS)}>
          Clear filters
        </Button>
      )}
    </div>
  );
}
