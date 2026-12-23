import { Button, Dialog, DialogTrigger, Popover, Toolbar } from "react-aria-components";
import { langName, plural } from "../words.ts";

export type Confidence = "low" | "medium" | "high";
/** `disputed`: also show low-confidence calls a precise indexer checked and could not confirm, which the server
 * leaves out unless asked (IDX-07). Off by default; turning it on shows more, so it is not a filter. */
export type Filters = {
  kinds: string[];
  minConfidence: Confidence;
  symbols: string[];
  hideLangs: string[];
  disputed: boolean;
  tests: TestState[];
  /** Each tested symbol's state from `/tests/status`, which the Tests filter reads; a symbol it does not
   * list is untested. Loaded by the Explorer, not picked by the person. */
  status?: Record<string, string>;
};

/** What the tests linked to a symbol say (Screens.md "Filter bar": Tests). */
export type TestState = "passing" | "failing" | "not_run" | "untested";
export const TEST_STATES: [TestState, string][] = [
  ["passing", "Passing"],
  ["failing", "Failing"],
  ["not_run", "Not run"],
  ["untested", "Untested"],
];
export const ALL_TESTS = TEST_STATES.map(([k]) => k);

/** Symbol kinds a person can pick (Screens.md "Filter bar": Symbols), each with the index kinds it
 * stands for. A kind in no group (module, namespace, block, cell) always shows. */
export const SYMBOL_KINDS: [string, string, string[]][] = [
  ["function", "Functions", ["function"]],
  ["method", "Methods", ["method"]],
  ["class", "Classes and types", ["class", "struct", "interface", "enum", "type_alias"]],
  ["constant", "Constants", ["constant"]],
  ["variable", "Variables", ["variable"]],
  ["attribute", "Attributes", ["attribute"]],
  ["test", "Tests", ["test"]],
];
export const ALL_SYMBOLS = SYMBOL_KINDS.map(([k]) => k);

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
export const NO_FILTERS: Filters = {
  kinds: ALL_KINDS,
  minConfidence: "low",
  symbols: ALL_SYMBOLS,
  hideLangs: [],
  disputed: false,
  tests: ALL_TESTS,
};

/** The `include_disputed` query parameter: sent only when the person asked to see disputed calls, and
 * only while low confidence is shown, since every disputed call is low confidence. */
export function disputedParam(f: Filters): { include_disputed: true } | Record<string, never> {
  return f.disputed && f.minConfidence === "low" ? { include_disputed: true } : {};
}
const RANK: Record<string, number> = { low: 0, medium: 1, high: 2 };

/** Whether a filter is on: compared by value, so re-checking every kind counts as no filter. */
export function isNarrowed(f: Filters): boolean {
  return (
    f.kinds.length < ALL_KINDS.length ||
    f.minConfidence !== "low" ||
    f.symbols.length < ALL_SYMBOLS.length ||
    f.hideLangs.length > 0 ||
    testsNarrowed(f)
  );
}

/** How many of the five filters narrow the view, for the Explorer toolbar's Filters button. */
export function narrowedCount(f: Filters): number {
  return [
    f.kinds.length < ALL_KINDS.length,
    f.minConfidence !== "low",
    f.symbols.length < ALL_SYMBOLS.length,
    f.hideLangs.length > 0,
    testsNarrowed(f),
  ].filter(Boolean).length;
}

/** Whether the Tests filter hides any state. */
export function testsNarrowed(f: Filters): boolean {
  return f.tests.length < ALL_TESTS.length;
}

/** Whether a filter the server applies to the focus graph (Edges or Confidence) is on: with nothing
 * hidden on the client, only then may an empty graph blame the filters. */
export function listNarrowed(f: Filters): boolean {
  return f.kinds.length < ALL_KINDS.length || f.minConfidence !== "low";
}

/** Every symbol kind the index writes (`SymbolKind`), so a Symbols pick can be sent as the kinds it
 * keeps: the kinds of the picked groups and the kinds in no group, which always show. */
export const INDEX_SYMBOL_KINDS = [
  "module",
  "class",
  "struct",
  "function",
  "method",
  "variable",
  "constant",
  "import",
  "test",
  "block",
  "cell",
  "attribute",
  "interface",
  "enum",
  "type_alias",
  "namespace",
];

/** The `test_states` query parameter of /references for the picked test states; none when all are picked. */
export function testStatesParam(tests: TestState[]): string | undefined {
  return tests.length < ALL_TESTS.length ? tests.join(",") : undefined;
}

/** The `symbol_kinds` query parameter of /references for the picked groups; none when all are picked. */
export function symbolKindsParam(symbols: string[]): string | undefined {
  if (symbols.length === ALL_SYMBOLS.length) return undefined;
  const dropped = SYMBOL_KINDS.filter(([k]) => !symbols.includes(k)).flatMap(([, , kinds]) => kinds);
  return INDEX_SYMBOL_KINDS.filter((k) => !dropped.includes(k)).join(",");
}

/** The `langs` query parameter of /references: the languages present and not hidden; none when no
 * language is hidden. An empty string means every known language is hidden: the caller shows no uses
 * rather than sending no filter, so a filter that is on never widens the list. */
export function langsParam(present: string[], hideLangs: string[]): string | undefined {
  if (hideLangs.length === 0) return undefined;
  return present.filter((l) => !hideLangs.includes(l)).join(",");
}

/** Whether a symbol shows under the Symbols, Language and Tests filters. Its language is the first part
 * of its id (`py:app/area.py:total_area`), as the index writes it. Until the test states load, the
 * Tests filter hides nothing. */
export function showsSymbol(f: Filters, kind: string, id: string): boolean {
  if (f.hideLangs.includes(id.split(":", 1)[0] ?? "")) return false;
  const group = SYMBOL_KINDS.find(([, , kinds]) => kinds.includes(kind));
  if (group && !f.symbols.includes(group[0])) return false;
  if (!testsNarrowed(f) || !f.status) return true;
  return f.tests.includes((f.status[id] ?? "untested") as TestState);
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

/** One filter button and its popover of checkboxes; at least one box stays checked. */
function CheckFilter({
  name,
  label,
  options,
  picked,
  onPick,
}: {
  name: string;
  label: string;
  options: [string, string][];
  picked: string[];
  onPick: (picked: string[]) => void;
}) {
  const on = picked.length < options.length;
  const toggle = (k: string) => {
    const next = picked.includes(k) ? picked.filter((x) => x !== k) : [...picked, k];
    if (next.length > 0) onPick(options.map(([o]) => o).filter((o) => next.includes(o)));
  };
  return (
    <DialogTrigger>
      <Button className={on ? "cx-button cx-filter-on" : "cx-button"}>
        {on ? `${name} · ${picked.length} of ${options.length}` : name} ▾
      </Button>
      <Popover className="cx-popover" placement="bottom start">
        <Dialog aria-label={label} className="cx-popover-body">
          {options.map(([k, text]) => (
            <label key={k} className="cx-check">
              <input type="checkbox" checked={picked.includes(k)} onChange={() => toggle(k)} />
              <span className="cx-check-label">{text}</span>
            </label>
          ))}
        </Dialog>
      </Popover>
    </DialogTrigger>
  );
}

/** The filter bar of the Explorer (VIEW-05, Screens.md "Filter bar"). Edges and Confidence narrow the
 * focus graph and the inspector lists alike; Symbols and Language narrow the focus graph, the file
 * tree and the inspector lists by the other symbol's kind and language. Each filter is a button that opens a popover and says in words when it narrows
 * the view, never by colour alone. */
export function FocusFilters({
  value,
  langs,
  onChange,
}: {
  value: Filters;
  /** Languages present in the workspace, with their file counts. */
  langs: [string, number][];
  onChange: (f: Filters) => void;
}) {
  const narrowed = isNarrowed(value);
  const toggle = (k: string) => {
    const kinds = value.kinds.includes(k) ? value.kinds.filter((x) => x !== k) : [...value.kinds, k];
    // Keep at least one kind: a graph of nothing is not a filter.
    if (kinds.length > 0) onChange({ ...value, kinds: ALL_KINDS.filter((x) => kinds.includes(x)) });
  };
  return (
    <Toolbar className="cx-filterbar" aria-label="Filters">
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
            ? value.disputed
              ? "Confidence · with disputed"
              : "Confidence"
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
            <label className="cx-check cx-check-sep">
              <input
                type="checkbox"
                checked={value.disputed}
                disabled={value.minConfidence !== "low"}
                onChange={() => onChange({ ...value, disputed: !value.disputed })}
              />
              <span className="cx-check-label">
                Show disputed calls
                <span className="cx-faint cx-check-note">a closer check could not confirm the target</span>
              </span>
            </label>
          </Dialog>
        </Popover>
      </DialogTrigger>
      <CheckFilter
        name="Symbols"
        label="Symbol kinds"
        options={SYMBOL_KINDS.map(([k, text]) => [k, text])}
        picked={value.symbols}
        onPick={(symbols) => onChange({ ...value, symbols })}
      />
      {langs.length > 1 && (
        <CheckFilter
          name="Language"
          label="Languages"
          options={langs.map(([l, n]) => [l, `${langName(l)} · ${plural(n, "file")}`])}
          picked={langs.map(([l]) => l).filter((l) => !value.hideLangs.includes(l))}
          onPick={(shown) => onChange({ ...value, hideLangs: langs.map(([l]) => l).filter((l) => !shown.includes(l)) })}
        />
      )}
      <CheckFilter
        name="Tests"
        label="Test states"
        options={TEST_STATES}
        picked={value.tests}
        onPick={(tests) => onChange({ ...value, tests: tests as TestState[] })}
      />
      {narrowed && (
        <Button className="cx-button cx-ghost" onPress={() => onChange({ ...NO_FILTERS, disputed: value.disputed })}>
          Clear filters
        </Button>
      )}
    </Toolbar>
  );
}
