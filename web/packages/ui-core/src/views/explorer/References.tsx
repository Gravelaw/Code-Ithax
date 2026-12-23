import type { components } from "@codeithax/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { num, plural } from "../words.ts";
import { DisputedNote, useHiddenCalls } from "./disputed.tsx";
import { ConfidenceLegend, Evidence } from "./Evidence.tsx";
import {
  disputedParam,
  type Filters,
  isNarrowed,
  langsParam,
  referenceKindsParam,
  symbolKindsParam,
  testStatesParam,
} from "./FocusFilters.tsx";

const PAGE = 50;
type Page = components["schemas"]["ReferencesOut"];
/** Reading order for the kinds of use, with the words shown for each. */
const KIND_LABEL: [string, string][] = [
  ["calls", "Calls"],
  ["reads", "Reads"],
  ["writes", "Writes"],
  ["references", "Other uses"],
  ["tests", "Tests"],
  ["covers", "Covered by"],
  ["inherits", "Subclasses"],
  ["overrides", "Overrides"],
  ["imports", "Imported by"],
];

/** Two uses on one line by the same symbol share every field, so a repeat gets a counter. */
function withKeys<T extends { kind: string; user_id: string; path: string; line: number | null }>(sites: T[]) {
  const seen = new Map<string, number>();
  return sites.map((site) => {
    const base = `${site.kind}:${site.user_id}:${site.path}:${site.line ?? ""}`;
    const n = (seen.get(base) ?? 0) + 1;
    seen.set(base, n);
    return { site, key: n === 1 ? base : `${base}#${n}` };
  });
}

/** One symbol's uses, page by page, with the filter bar applied on the server. References and the
 * code beside the graph share it, so they read the same pages from one cache. */
export function useReferences(ws: string, id: string, filters: Filters, present: string[]) {
  const api = useApi();
  const minConfidence = filters.minConfidence;
  const kinds = referenceKindsParam(filters.kinds);
  const symbolKinds = symbolKindsParam(filters.symbols);
  const testStates = testStatesParam(filters.tests);
  const langs = langsParam(present, filters.hideLangs);
  const disputed = disputedParam(filters);
  const noLanguage = langs === ""; // every known language is hidden: nothing can match
  const pages = useInfiniteQuery({
    enabled: !noLanguage,
    // The server applies both filters before paging, so `total` counts only the uses they let through.
    queryKey: ["references", ws, id, minConfidence, kinds, symbolKinds, testStates, langs, disputed],
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total && last.items.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/references", {
            params: {
              path: { ws },
              query: {
                id,
                limit: PAGE,
                offset: pageParam,
                min_confidence: minConfidence,
                ...(kinds ? { kinds } : {}),
                ...(symbolKinds ? { symbol_kinds: symbolKinds } : {}),
                ...(testStates ? { test_states: testStates } : {}),
                ...(langs ? { langs } : {}),
                ...disputed,
              },
            },
          })
        ).data,
      ),
  });
  return { pages, noLanguage };
}

/** Every place that uses the symbol (find references, NAV-02), grouped by how it uses it. */
export function References({
  ws,
  id,
  filters,
  langs: present,
  onSelect,
}: {
  ws: string;
  id: string;
  filters: Filters;
  langs: string[];
  onSelect: (id: string) => void;
}) {
  const { pages, noLanguage } = useReferences(ws, id, filters, present);
  const disputed = useHiddenCalls(ws, id, filters, "in", !noLanguage);
  if (noLanguage) return <p className="cx-empty">No uses match these filters. Clear filters to see them all.</p>;
  if (pages.isError) return <p className="cx-empty">Could not load the references. {pages.error.message}</p>;
  if (!pages.data) return <p className="cx-empty cx-wait">Loading the references.</p>;
  const sites = pages.data.pages.flatMap((p) => p.items);
  const total = pages.data.pages[0]?.total ?? 0;
  if (total === 0)
    return (
      <>
        <p className="cx-empty">
          {isNarrowed(filters)
            ? "No uses match these filters. Clear filters to see them all."
            : disputed > 0
              ? "No confirmed use."
              : "Nothing in the index uses this symbol."}
        </p>
        <DisputedNote count={disputed} />
      </>
    );
  const known = new Set(KIND_LABEL.map(([k]) => k));
  const groups = [
    ...KIND_LABEL.map(([kind, label]) => ({ label, sites: sites.filter((s) => s.kind === kind) })),
    { label: "Other", sites: sites.filter((s) => !known.has(s.kind)) },
  ].filter((g) => g.sites.length > 0);
  return (
    <>
      <p className="cx-faint">{plural(total, "use")}</p>
      <DisputedNote count={disputed} />
      {groups.map((g) => (
        <section key={g.label} className="cx-rel" aria-label={g.label}>
          <h3 className="cx-rel-head">
            {g.label} <span className="cx-faint">{num(g.sites.length)}</span>
          </h3>
          <ul className="cx-rel-list">
            {withKeys(g.sites).map(({ site: s, key }) => (
              <li key={key}>
                <button type="button" className="cx-edge-row" onClick={() => onSelect(s.user_id)}>
                  <span className="cx-mono">{s.user_name}</span>
                  <span className="cx-faint">
                    {s.path}
                    {s.line ? `:${s.line}` : ""}
                  </span>
                  <Evidence
                    confidence={s.confidence}
                    resolver={s.resolver}
                    disputed={s.disputed}
                    {...(g.label === "Other" ? { kind: s.kind } : {})}
                  />
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
      <ConfidenceLegend items={groups.flatMap((g) => g.sites)} />
      {pages.hasNextPage && (
        <Button className="cx-button" onPress={() => pages.fetchNextPage()} isDisabled={pages.isFetchingNextPage}>
          Show more of {num(total)}
        </Button>
      )}
    </>
  );
}
