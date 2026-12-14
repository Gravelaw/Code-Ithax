import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { Input, Label, SearchField, ToggleButton } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import type { TestRow } from "../model.ts";
import { CONFIDENCE_MARK } from "./explorer/Evidence.tsx";
import { useFolderHint } from "./folderHint.ts";
import { testName, testStatus } from "./Tests.tsx";

type MapOut = components["schemas"]["TestMapOut"];
type Link = components["schemas"]["TestMapLinkOut"];
type Tone = "pass" | "fail" | "warn" | "neutral";

/** One row's height in pixels: both columns use it, so a line's ends are at `i * ROW + ROW / 2`. */
export const ROW = 28;

export interface MapLayout {
  tests: { test: TestRow; tone: Tone }[];
  symbols: { symbol: MapOut["symbols"][number]; tone: Tone | "untested" }[];
  lines: { link: Link; from: number; to: number; tone: Tone }[];
}

const WORST: Tone[] = ["fail", "warn", "pass", "neutral"];

/**
 * Where everything goes on the Test map. Symbols keep the server's order (path, then line). Each test sits
 * at the mean row of the symbols it is linked to, so lines cross less; ties keep file order. A test's
 * result comes from `live` when it is there (the Tests list, which `tests.result` events update as each
 * test ends), so the map shows a run while it happens. A symbol takes the worst result of its tests:
 * failed or error, then skipped, then passed, then not run; with no test it is untested.
 */
export function mapLayout(map: MapOut, live: Map<string, TestRow>): MapLayout {
  const row = new Map(map.symbols.map((s, i) => [s.id, i]));
  const mine = new Map<string, number[]>();
  for (const lk of map.links) {
    const at = row.get(lk.symbol_id);
    if (at !== undefined) mine.set(lk.test_id, [...(mine.get(lk.test_id) ?? []), at]);
  }
  const mean = (id: string) => {
    const at = mine.get(id) ?? [];
    return at.length ? at.reduce((a, b) => a + b, 0) / at.length : Number.POSITIVE_INFINITY;
  };
  const tests = map.tests
    .map((t, i) => ({ test: live.get(t.id) ?? (t as TestRow), i }))
    .sort((a, b) => mean(a.test.id) - mean(b.test.id) || a.i - b.i)
    .map(({ test }) => ({ test, tone: testStatus(test).tone }));
  const testRow = new Map(tests.map((t, i) => [t.test.id, i]));
  const toneOf = new Map(tests.map((t) => [t.test.id, t.tone]));
  const lines = map.links.flatMap((link) => {
    const from = testRow.get(link.test_id);
    const to = row.get(link.symbol_id);
    return from === undefined || to === undefined
      ? []
      : [{ link, from, to, tone: toneOf.get(link.test_id) ?? "neutral" }];
  });
  // Each symbol's worst tone in one pass over the lines (WORST order: a lower index is worse).
  const worst = new Map<string, Tone>();
  for (const l of lines) {
    const had = worst.get(l.link.symbol_id);
    if (had === undefined || WORST.indexOf(l.tone) < WORST.indexOf(had)) worst.set(l.link.symbol_id, l.tone);
  }
  const symbols = map.symbols.map((symbol) => ({ symbol, tone: worst.get(symbol.id) ?? ("untested" as const) }));
  return { tests, symbols, lines };
}

/** A function's result in words, beside its dot: colour is never the only signal (design README). */
const FUNCTION_WORD: Record<Tone | "untested", string> = {
  fail: "failing",
  warn: "skipped",
  pass: "passing",
  neutral: "not run",
  untested: "no test",
};

/** A status word after a name: shown faint, or only to screen readers when `quiet` (passing, the usual
 * case, so the eye goes to what is not), where no word then means passing. */
function Said({ word, quiet }: { word: string; quiet: boolean }) {
  return <span className={quiet ? "cx-visually-hidden" : "cx-faint"}>{word}</span>;
}

/** A line's hover text: the test, the function, the test's result and how sure the link is. */
export function lineTitle(l: MapLayout["lines"][number], layout: MapLayout): string {
  const test = layout.tests[l.from]?.test;
  const symbol = layout.symbols[l.to]?.symbol;
  const result = test ? testStatus(test).word : "not run";
  return `${test ? testName(test).name : l.link.test_id} → ${symbol?.qualname ?? l.link.symbol_id} · ${result} · linked by ${l.link.types.map((k) => LINKED_BY[k] ?? k).join(", ")}, ${l.link.confidence} confidence`;
}

const LINKED_BY: Record<string, string> = { static: "a call", naming: "its name", coverage: "coverage" };

/** The Test map (spec "Graph pane modes", TEST-02, TEST-03, TEST-05; Screens.md "Tests"): the tests on
 * the left, the functions and methods under a folder or file on the right, a line for each link. A line
 * takes its test's last result as its colour, live while a run goes; a low-confidence link is dashed.
 * Hovering or focusing either end lights its lines. A test opens in the inspector, where it can run; a
 * symbol opens on the Explorer. "Show as table" lists the same links as rows. */
export function TestMap({
  ws,
  live,
  selected,
  onSelect,
}: {
  ws: string;
  live: TestRow[];
  selected?: string;
  onSelect: (test: string) => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const hint = useFolderHint(ws, " (Enter to apply)");
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const [table, setTable] = useState(false);
  const [hot, setHot] = useState<string | null>(null);
  const map = useQuery({
    queryKey: ["test-map", ws, prefix],
    placeholderData: keepPreviousData,
    queryFn: async (): Promise<MapOut> =>
      must((await api.GET("/api/v1/ws/{ws}/tests/map", { params: { path: { ws }, query: { prefix } } })).data),
  });
  const byId = useMemo(() => new Map(live.map((t) => [t.id, t])), [live]);
  const layout = useMemo(() => (map.data ? mapLayout(map.data, byId) : null), [map.data, byId]);
  const where = map.data?.path_prefix ? `under ${map.data.path_prefix}` : "in the project";
  const openSymbol = (symbol: string) => navigate({ to: "/explorer", search: { symbol } });
  const untested = layout?.symbols.filter((s) => s.tone === "untested").length ?? 0;
  const lit = (l: MapLayout["lines"][number]) => hot === l.link.test_id || hot === l.link.symbol_id;
  // Both ends of every lit line, so a hovered test lights its functions and a hovered function its tests.
  const litEnds = useMemo(() => {
    const on = new Set<string>();
    if (!hot || !layout) return on;
    for (const l of layout.lines)
      if (l.link.test_id === hot || l.link.symbol_id === hot) on.add(l.link.test_id).add(l.link.symbol_id);
    return on;
  }, [hot, layout]);
  const height = layout ? Math.max(layout.tests.length, layout.symbols.length) * ROW : 0;
  const ends = (id: string) => ({
    onMouseEnter: () => setHot(id),
    onMouseLeave: () => setHot(null),
    onFocus: () => setHot(id),
    onBlur: () => setHot(null),
  });
  return (
    <section aria-label="Test map" className="cx-tmap-section">
      <div className="cx-tmap-bar">
        <SearchField
          className="cx-field"
          value={draft}
          onChange={setDraft}
          onSubmit={() => setPrefix(draft.trim())}
          onClear={() => setPrefix("")}
        >
          <Label className="cx-field-label">Folder or file</Label>
          <Input className="cx-input" placeholder={hint} />
        </SearchField>
        {layout && layout.lines.length > 0 && (
          <ToggleButton className="cx-button" isSelected={table} onChange={setTable}>
            Show as table
          </ToggleButton>
        )}
      </div>
      {map.isError && <p className="cx-empty">Could not load the test map. {map.error.message}</p>}
      {map.data && layout && (
        <p className="cx-faint" role="status" aria-busy={map.isPlaceholderData || undefined}>
          {map.data.functions === 0
            ? `No functions ${where}.`
            : `${layout.symbols.length} of ${map.data.functions} functions ${where} · ${layout.tests.length} linked tests · ${untested} untested`}
          {map.data.truncated && " · showing the first ones; name a folder or file to see the rest"}
        </p>
      )}
      {layout && layout.symbols.length > 0 && layout.lines.length === 0 && (
        <p className="cx-empty">
          No test is linked to these functions yet. Find tests, then measure coverage to link them by what they run.
        </p>
      )}
      {layout && layout.lines.length > 0 && table && (
        <MapTable layout={layout} onSelect={onSelect} onOpen={openSymbol} />
      )}
      {layout && layout.lines.length > 0 && !table && (
        <>
          <p className="cx-faint cx-tmap-legend">
            A line's colour is its test's last result; a dashed line is a low-confidence link.
          </p>
          <div className={`cx-tmap${hot ? " cx-tmap-hot" : ""}`} style={{ height }}>
            <ul className="cx-tmap-col" aria-label="Tests">
              {layout.tests.map(({ test, tone }) => (
                <li key={test.id} className={litEnds.has(test.id) ? "cx-tmap-lit" : undefined}>
                  <button
                    type="button"
                    className="cx-tmap-node cx-mono"
                    title={test.id}
                    aria-current={test.id === selected ? "true" : undefined}
                    onClick={() => onSelect(test.id)}
                    {...ends(test.id)}
                  >
                    <span className={`cx-dot cx-dot-${tone}`} aria-hidden="true" />
                    {testName(test).name} <Said word={testStatus(test).word} quiet={tone === "pass"} />
                  </button>
                </li>
              ))}
            </ul>
            <div className="cx-tmap-wires" aria-hidden="true">
              <svg
                className="cx-tmap-lines"
                aria-hidden="true"
                height={height}
                viewBox={`0 0 100 ${height}`}
                preserveAspectRatio="none"
              >
                {layout.lines.map((l) => {
                  const y1 = l.from * ROW + ROW / 2;
                  const y2 = l.to * ROW + ROW / 2;
                  return (
                    <path
                      key={`${l.link.test_id}\u0000${l.link.symbol_id}`}
                      d={`M0 ${y1} C50 ${y1} 50 ${y2} 100 ${y2}`}
                      className={`cx-tmap-line cx-tmap-${l.tone} cx-tmap-${l.link.confidence}${lit(l) ? " cx-tmap-on" : ""}`}
                      vectorEffect="non-scaling-stroke"
                    >
                      <title>{lineTitle(l, layout)}</title>
                    </path>
                  );
                })}
              </svg>
              {/* The confidence mark at each line's midpoint, as on the Focus graph. It is HTML over the
                  drawing, because the drawing stretches sideways and would stretch text with it. */}
              {layout.lines.map((l) =>
                CONFIDENCE_MARK[l.link.confidence] ? (
                  <span
                    key={`${l.link.test_id}\u0000${l.link.symbol_id}`}
                    className="cx-tmap-mark"
                    style={{ top: ((l.from + l.to) * ROW) / 2 + ROW / 2 }}
                  >
                    {CONFIDENCE_MARK[l.link.confidence]}
                  </span>
                ) : null,
              )}
            </div>
            <ul className="cx-tmap-col" aria-label="Functions">
              {layout.symbols.map(({ symbol, tone }) => (
                <li key={symbol.id} className={litEnds.has(symbol.id) ? "cx-tmap-lit" : undefined}>
                  <button
                    type="button"
                    className="cx-tmap-node cx-mono"
                    title={`${symbol.path}:${symbol.start_line}`}
                    onClick={() => openSymbol(symbol.id)}
                    {...ends(symbol.id)}
                  >
                    <span
                      className={tone === "untested" ? "cx-tmap-untested" : `cx-dot cx-dot-${tone}`}
                      aria-hidden="true"
                    />
                    {symbol.qualname} <Said word={FUNCTION_WORD[tone]} quiet={tone === "pass"} />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </>
      )}
    </section>
  );
}

/** The map's links as rows: test, its result, the function and how they are linked. */
function MapTable({
  layout,
  onSelect,
  onOpen,
}: {
  layout: MapLayout;
  onSelect: (test: string) => void;
  onOpen: (symbol: string) => void;
}) {
  const tests = new Map(layout.tests.map((t) => [t.test.id, t.test]));
  const symbols = new Map(layout.symbols.map((s) => [s.symbol.id, s.symbol]));
  return (
    <table className="cx-table">
      <thead>
        <tr>
          <th>Test</th>
          <th>Result</th>
          <th>Function</th>
          <th>Linked by</th>
          <th>Confidence</th>
        </tr>
      </thead>
      <tbody>
        {layout.lines.map(({ link }) => {
          const t = tests.get(link.test_id);
          const s = symbols.get(link.symbol_id);
          if (!t || !s) return null;
          return (
            <tr key={`${link.test_id}\u0000${link.symbol_id}`}>
              <td>
                <button type="button" className="cx-link cx-mono" title={t.id} onClick={() => onSelect(t.id)}>
                  {testName(t).name}
                </button>
              </td>
              <td>{testStatus(t).word}</td>
              <td>
                <button type="button" className="cx-link cx-mono" onClick={() => onOpen(s.id)}>
                  {s.qualname}
                </button>
              </td>
              <td>{link.types.map((k) => LINKED_BY[k] ?? k).join(", ")}</td>
              <td>{link.confidence}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
