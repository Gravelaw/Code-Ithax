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

/** The `kinds` query parameter for the picked kinds; empty when all are picked (the server's default). */
export function kindsParam(kinds: string[]): string | undefined {
  if (kinds.length === ALL_KINDS.length) return undefined;
  return EDGE_KINDS.filter(([k]) => kinds.includes(k))
    .flatMap(([, , sent]) => sent)
    .join(",");
}

const CONFIDENCE: [Confidence, string][] = [
  ["low", "Any confidence"],
  ["medium", "Medium or high"],
  ["high", "High only"],
];

/** The filter bar over the focus graph (VIEW-05, Screens.md "Filter bar"): each filter is a button that
 * opens a popover and says in words when it narrows the view, never by colour alone. */
export function FocusFilters({ value, onChange }: { value: Filters; onChange: (f: Filters) => void }) {
  const narrowed = value.kinds.length < ALL_KINDS.length || value.minConfidence !== "low";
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
                {label}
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
        <button type="button" className="cx-link" onClick={() => onChange(NO_FILTERS)}>
          Clear filters
        </button>
      )}
    </div>
  );
}
