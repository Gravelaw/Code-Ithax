import type { components } from "@codeithax/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { ConfidenceLegend, Evidence } from "./Evidence.tsx";
import { type Filters, passes } from "./FocusFilters.tsx";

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

/** Every place that uses the symbol (find references, NAV-02), grouped by how it uses it. */
export function References({
  ws,
  id,
  filters,
  onSelect,
}: {
  ws: string;
  id: string;
  filters: Filters;
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const minConfidence = filters.minConfidence;
  const pages = useInfiniteQuery({
    // The server applies the confidence floor, so `total` counts what the floor lets through.
    queryKey: ["references", ws, id, minConfidence],
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total && last.items.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/references", {
            params: { path: { ws }, query: { id, limit: PAGE, offset: pageParam, min_confidence: minConfidence } },
          })
        ).data,
      ),
  });
  if (pages.isError) return <p className="cx-empty">Could not load the references. {pages.error.message}</p>;
  if (!pages.data) return <p className="cx-empty">Loading the references.</p>;
  const loaded = pages.data.pages.flatMap((p) => p.items);
  const total = pages.data.pages[0]?.total ?? 0;
  if (total === 0)
    return (
      <p className="cx-empty">
        {minConfidence === "low"
          ? "Nothing in the index uses this symbol."
          : `Nothing uses this symbol with ${minConfidence} confidence or better. Clear filters to see every use.`}
      </p>
    );
  // The Edges filter is applied here, to the uses loaded so far: the server pages by confidence only.
  const sites = loaded.filter((s) => passes(filters, s.kind, s.confidence));
  const hidden = loaded.length - sites.length;
  const known = new Set(KIND_LABEL.map(([k]) => k));
  const groups = [
    ...KIND_LABEL.map(([kind, label]) => ({ label, sites: sites.filter((s) => s.kind === kind) })),
    { label: "Other", sites: sites.filter((s) => !known.has(s.kind)) },
  ].filter((g) => g.sites.length > 0);
  return (
    <>
      <p className="cx-faint">
        {total} {total === 1 ? "use" : "uses"}
        {hidden > 0 ? ` · ${hidden} of those loaded hidden by the Edges filter` : ""}
      </p>
      {groups.map((g) => (
        <section key={g.label} className="cx-rel" aria-label={g.label}>
          <h3 className="cx-rel-head">
            {g.label} <span className="cx-faint">{g.sites.length}</span>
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
          Show more of {total}
        </Button>
      )}
    </>
  );
}
