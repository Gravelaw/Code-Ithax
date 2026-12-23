import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { SyntaxText } from "../Syntax.tsx";
import { highlight, langOf } from "../syntax.ts";
import { num, plural } from "../words.ts";
import { DisputedNote, useHiddenCalls } from "./disputed.tsx";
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
 * or overlap share one snippet, and a repeated use is listed once. Snippets keep the order of their
 * first use, as References lists it. */
export function snippetWindows(sites: Site[], context = CONTEXT): Snippet[] {
  const same = (a: Site, b: Site) => a.user_id === b.user_id && a.line === b.line && a.kind === b.kind;
  const uses = sites
    .map((site, order) => ({ site, order, line: site.line }))
    .filter((u): u is { site: Site; order: number; line: number } => u.line != null)
    .sort((a, b) => (a.site.path < b.site.path ? -1 : a.site.path > b.site.path ? 1 : a.line - b.line));
  // One sweep over each file's uses in line order joins every run of touching windows.
  const out: (Snippet & { first: number })[] = [];
  for (const { site, order, line } of uses) {
    const start = Math.max(1, line - context);
    const end = line + context;
    const last = out.at(-1);
    if (last && last.path === site.path && start <= last.end + 1) {
      last.end = Math.max(last.end, end);
      last.first = Math.min(last.first, order);
      if (!last.sites.some((s) => same(s, site))) last.sites.push(site);
    } else out.push({ path: site.path, start, end, sites: [site], first: order });
  }
  return out
    .sort((a, b) => a.first - b.first)
    .map(({ path, start, end, sites: inside }) => ({ path, start, end, sites: inside }));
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
          <p className="cx-faint cx-wait">Loading the lines.</p>
        ) : (
          <>
            {source.data.stale && (
              <p className="cx-faint" role="status">
                This file changed since it was indexed, so the lines may be off.
              </p>
            )}
            {/* biome-ignore lint/a11y/noNoninteractiveTabindex: a box that scrolls takes focus, so keys scroll it (2.1.1) */}
            <pre className="cx-code cx-source" tabIndex={0}>
              {highlight(source.data.lines, langOf(path)).map((toks, i) => {
                const n = (source.data?.start_line ?? start) + i;
                const hit = hits.has(n);
                return (
                  <span key={n} className={hit ? "cx-source-line cx-source-hit" : "cx-source-line"}>
                    <span className="cx-source-n" aria-hidden="true">
                      {n}
                    </span>
                    {hit ? (
                      <mark>
                        <SyntaxText toks={toks} />
                      </mark>
                    ) : (
                      <SyntaxText toks={toks} />
                    )}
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
  const disputed = useHiddenCalls(ws, id, filters, "in", !noLanguage);
  const [shown, setShown] = useState<{ id: string; n: number }>({ id, n: STEP });
  const limit = shown.id === id ? shown.n : STEP;
  const body = (() => {
    if (noLanguage) return <p className="cx-empty">No uses match these filters. Clear filters to see them all.</p>;
    if (pages.isError) return <p className="cx-empty">Could not load the uses. {pages.error.message}</p>;
    if (!pages.data) return <p className="cx-faint cx-wait">Loading the uses.</p>;
    const sites = pages.data.pages.flatMap((p) => p.items);
    const total = pages.data.pages[0]?.total ?? 0;
    if (total === 0)
      return (
        <>
          <p className="cx-empty">
            {isNarrowed(filters)
              ? "No uses match these filters. Clear filters to see them all."
              : disputed > 0
                ? "No confirmed use, so there is no calling code to show."
                : "Nothing in the index uses this symbol, so there is no calling code to show. Its own code is in the inspector."}
          </p>
          <DisputedNote count={disputed} />
        </>
      );
    const snippets = snippetWindows(sites);
    const noLine = sites.filter((s) => s.line == null).length;
    const more = snippets.length > limit || pages.hasNextPage;
    return (
      <>
        <p className="cx-faint">
          {sites.length < total ? `${num(sites.length)} of ${num(total)} uses loaded` : plural(total, "use")}
          {noLine > 0 && ` · ${num(noLine)} without a line, listed under References`}
        </p>
        <DisputedNote count={disputed} />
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
        Where it is used
      </h2>
      {body}
    </section>
  );
}
