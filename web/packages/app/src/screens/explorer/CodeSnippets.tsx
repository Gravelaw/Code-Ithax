import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { Evidence } from "./Evidence.tsx";
import { type Filters, isNarrowed } from "./FocusFilters.tsx";
import { useReferences } from "./References.tsx";

type Site = components["schemas"]["SiteOut"];

/** Lines shown above and below each use. */
export const CONTEXT = 2;
/** Snippets added per "Show more" press. */
export const STEP = 10;

/** A run of lines in one file and the uses inside it. */
export type Snippet = { path: string; start: number; end: number; sites: Site[] };

/** Each use with a line becomes CONTEXT lines either side of it; uses in one file whose lines touch
 * or overlap share one snippet. Snippets keep the order of their first use, as References lists it. */
export function snippetWindows(sites: Site[], context = CONTEXT): Snippet[] {
  const out: Snippet[] = [];
  for (const site of sites) {
    if (site.line == null) continue;
    const start = Math.max(1, site.line - context);
    const end = site.line + context;
    const near = out.find((s) => s.path === site.path && start <= s.end + 1 && end >= s.start - 1);
    if (near) {
      near.start = Math.min(near.start, start);
      near.end = Math.max(near.end, end);
      if (!near.sites.some((s) => s.user_id === site.user_id && s.line === site.line && s.kind === site.kind))
        near.sites.push(site);
    } else out.push({ path: site.path, start, end, sites: [site] });
  }
  // A widened snippet can reach the next one in its file: join those too.
  for (let i = 0; i < out.length; i++) {
    for (let j = i + 1; j < out.length; ) {
      const a = out[i] as Snippet;
      const b = out[j] as Snippet;
      if (a.path === b.path && b.start <= a.end + 1 && b.end >= a.start - 1) {
        a.start = Math.min(a.start, b.start);
        a.end = Math.max(a.end, b.end);
        a.sites.push(...b.sites);
        out.splice(j, 1);
      } else j++;
    }
  }
  return out;
}

function SnippetView({ ws, snippet, onSelect }: { ws: string; snippet: Snippet; onSelect: (id: string) => void }) {
  const api = useApi();
  const { path, start, end, sites } = snippet;
  const source = useQuery({
    queryKey: ["source", ws, path, start, end],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query: { path, start, end } } })).data),
  });
  const hits = new Set(sites.map((s) => s.line));
  const lines = sites.map((s) => s.line).filter((n): n is number => n != null);
  const label = `${path}, ${lines.length === 1 ? "line" : "lines"} ${[...new Set(lines)].sort((a, b) => a - b).join(", ")}`;
  return (
    <li className="cx-snippet">
      <figure className="cx-figure" aria-label={label}>
        <figcaption className="cx-snippet-head">
          <span className="cx-mono">{path}</span>
          {sites.map((s) => (
            <button
              key={`${s.kind}:${s.user_id}:${s.line}`}
              type="button"
              className="cx-snippet-user"
              onClick={() => onSelect(s.user_id)}
            >
              <span className="cx-faint">
                {s.kind} in {s.user_name} :{s.line}
              </span>
              <Evidence confidence={s.confidence} resolver={s.resolver} disputed={s.disputed} />
            </button>
          ))}
        </figcaption>
        {source.isError ? (
          <p className="cx-empty">Could not load these lines. {source.error.message}</p>
        ) : !source.data ? (
          <p className="cx-faint">Loading the lines.</p>
        ) : (
          <>
            {source.data.stale && (
              <p className="cx-faint" role="status">
                This file changed since it was indexed, so the lines may be off.
              </p>
            )}
            <pre className="cx-code cx-source">
              {source.data.lines.map((text, i) => {
                const n = (source.data?.start_line ?? start) + i;
                const hit = hits.has(n);
                return (
                  <span key={n} className={hit ? "cx-source-line cx-source-hit" : "cx-source-line"}>
                    <span className="cx-source-n" aria-hidden="true">
                      {n}
                    </span>
                    {hit ? <mark>{text}</mark> : text}
                    {"\n"}
                  </span>
                );
              })}
            </pre>
          </>
        )}
      </figure>
    </li>
  );
}

/** The selected symbol's uses as code, beside the Focus graph (ADPT-06): a few lines around each use,
 * read from the same pages as References, so the filter bar narrows both alike. */
export function CodeSnippets({
  ws,
  id,
  filters,
  langs,
  onSelect,
}: {
  ws: string;
  id: string;
  filters: Filters;
  langs: string[];
  onSelect: (id: string) => void;
}) {
  const { pages, noLanguage } = useReferences(ws, id, filters, langs);
  const [shown, setShown] = useState<{ id: string; n: number }>({ id, n: STEP });
  const limit = shown.id === id ? shown.n : STEP;
  const body = (() => {
    if (noLanguage) return <p className="cx-empty">No uses match these filters. Clear filters to see them all.</p>;
    if (pages.isError) return <p className="cx-empty">Could not load the uses. {pages.error.message}</p>;
    if (!pages.data) return <p className="cx-faint">Loading the uses.</p>;
    const sites = pages.data.pages.flatMap((p) => p.items);
    const total = pages.data.pages[0]?.total ?? 0;
    if (total === 0)
      return (
        <p className="cx-empty">
          {isNarrowed(filters)
            ? "No uses match these filters. Clear filters to see them all."
            : "Nothing in the index uses this symbol."}
        </p>
      );
    const snippets = snippetWindows(sites);
    const noLine = sites.filter((s) => s.line == null).length;
    const more = snippets.length > limit || pages.hasNextPage;
    return (
      <>
        <p className="cx-faint">
          {sites.length < total
            ? `${sites.length} of ${total} uses loaded`
            : `${total} ${total === 1 ? "use" : "uses"}`}
          {noLine > 0 && ` · ${noLine} without a line, listed under References`}
        </p>
        <ul className="cx-snippets">
          {snippets.slice(0, limit).map((s) => (
            <SnippetView key={`${s.path}:${s.start}`} ws={ws} snippet={s} onSelect={onSelect} />
          ))}
        </ul>
        {more && (
          <Button
            className="cx-button"
            isDisabled={pages.isFetchingNextPage}
            onPress={() => {
              // Load the next page of uses once every loaded one is on screen.
              if (snippets.length <= limit + STEP && pages.hasNextPage) pages.fetchNextPage();
              setShown({ id, n: limit + STEP });
            }}
          >
            Show more code
          </Button>
        )}
      </>
    );
  })();
  return (
    <section className="cx-code-beside" aria-labelledby="cx-code-title">
      <h2 id="cx-code-title" className="cx-focus-title">
        Code
      </h2>
      {body}
    </section>
  );
}
