import type { components } from "@codeithax/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { num } from "./words.ts";

const PAGE = 100;
type Page = components["schemas"]["CoverageGapsOut"];

/** Coverage gaps (TEST-07; Screens.md "Tests"): the functions and methods under a folder or file that no
 * test is linked to (statically, by name or by coverage, `GET /tests/gaps`), with the tested share.
 * Each shows its code in the inspector. */
export function TestGaps({ ws, prefix, onSymbol }: { ws: string; prefix: string; onSymbol: (id: string) => void }) {
  const api = useApi();
  const pages = useInfiniteQuery({
    queryKey: ["test-gaps", ws, prefix],
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total && last.items.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/tests/gaps", {
            params: { path: { ws }, query: { prefix, limit: PAGE, offset: pageParam } },
          })
        ).data,
      ),
  });
  const first = pages.data?.pages[0];
  const items = pages.data?.pages.flatMap((p) => p.items) ?? [];
  const where = prefix ? `under ${prefix}` : "in the project";
  return (
    <section aria-label="Functions without a test">
      {pages.isError && <p className="cx-empty">Could not load the coverage gaps. {pages.error.message}</p>}
      {first && (
        <p className="cx-faint" role="status">
          {first.functions === 0
            ? `No functions ${where}.`
            : `${num(first.tested)} of ${num(first.functions)} functions ${where} have a linked test · ${num(first.total)} untested`}
        </p>
      )}
      {first && first.functions > 0 && first.total === 0 && (
        <p className="cx-empty">Every function {where} has a linked test.</p>
      )}
      {items.length > 0 && (
        <ul className="cx-rel-list">
          {items.map((s) => (
            <li key={s.id}>
              <button type="button" className="cx-edge-row" onClick={() => onSymbol(s.id)}>
                <span className="cx-mono">{s.qualname}</span>
                <span className="cx-faint">
                  {s.path}:{s.start_line}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {pages.hasNextPage && (
        <Button className="cx-button" onPress={() => pages.fetchNextPage()} isDisabled={pages.isFetchingNextPage}>
          {pages.isFetchingNextPage ? "Loading more" : `Show more (${num((first?.total ?? 0) - items.length)} left)`}
        </Button>
      )}
    </section>
  );
}
