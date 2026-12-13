import type { components } from "@codeithax/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button, Input, Label, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useFolderHint } from "./folderHint.ts";

const PAGE = 100;
type Page = components["schemas"]["UntestedLinesOut"];
type FileRow = components["schemas"]["UnreachedFileOut"];

/** Line numbers as runs: [3, 4, 5, 9] reads "3-5, 9". */
export function lineRuns(lines: number[]): string {
  const sorted = [...new Set(lines)].sort((a, b) => a - b);
  const runs: string[] = [];
  for (let i = 0; i < sorted.length; ) {
    let j = i;
    while (j + 1 < sorted.length && sorted[j + 1] === (sorted[j] ?? 0) + 1) j++;
    runs.push(j === i ? `${sorted[i]}` : `${sorted[i]}-${sorted[j]}`);
    i = j + 1;
  }
  return runs.join(", ");
}

/** Lines of a file outside every function listed for it (module level code). */
function outside(file: FileRow): number[] {
  const inside = new Set(file.symbols.flatMap((s) => s.missing));
  return file.missing.filter((n) => !inside.has(n));
}

/** Lines no test reaches (TEST-07; Screens.md "Tests"): for the files the last coverage runs measured
 * and that have not changed since, the executable lines no test ran (`GET /tests/unreached`), grouped
 * under the innermost function. Each function opens on the graph. */
export function TestUnreached({ ws }: { ws: string }) {
  const hint = useFolderHint(ws, " (Enter to apply)");
  const api = useApi();
  const navigate = useNavigate();
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const pages = useInfiniteQuery({
    queryKey: ["test-unreached", ws, prefix],
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total && last.items.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/tests/unreached", {
            params: { path: { ws }, query: { prefix, limit: PAGE, offset: pageParam } },
          })
        ).data,
      ),
  });
  const first = pages.data?.pages[0];
  const files = pages.data?.pages.flatMap((p) => p.items) ?? [];
  const where = prefix ? `under ${prefix}` : "in the project";
  return (
    <section aria-label="Unreached lines">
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
      {pages.isError && <p className="cx-empty">Could not load the unreached lines. {pages.error.message}</p>}
      {first && (
        <p className="cx-faint" role="status">
          {first.files === 0
            ? `No measured files ${where}.`
            : `${first.reached} of ${first.executable} lines reached in ${first.files} measured file${first.files === 1 ? "" : "s"} ${where} · ${first.total} with lines left`}
        </p>
      )}
      {first && first.files === 0 && (
        <p className="cx-empty">
          Measure coverage from a test to see which lines no test reaches. A file shows again once it is measured after
          a change.
        </p>
      )}
      {first && first.files > 0 && first.total === 0 && (
        <p className="cx-empty">Every measured line {where} is reached by a test.</p>
      )}
      {files.map((f) => {
        const rest = outside(f);
        return (
          <section key={f.path} aria-label={f.path} className="cx-unreached-file">
            <h3 className="cx-rel-head">
              <span className="cx-mono">{f.path}</span>{" "}
              <span className="cx-faint">
                {f.reached} of {f.executable} lines reached
              </span>
            </h3>
            <ul className="cx-rel-list">
              {f.symbols.map((s) => (
                <li key={s.id}>
                  <button
                    type="button"
                    className="cx-edge-row"
                    onClick={() => navigate({ to: "/explorer", search: { symbol: s.id } })}
                  >
                    <span className="cx-mono">{s.name}</span>
                    <span className="cx-faint">lines {lineRuns(s.missing)}</span>
                  </button>
                </li>
              ))}
              {rest.length > 0 && <li className="cx-faint">Outside any function: lines {lineRuns(rest)}</li>}
            </ul>
          </section>
        );
      })}
      {pages.hasNextPage && (
        <Button className="cx-button" onPress={() => pages.fetchNextPage()} isDisabled={pages.isFetchingNextPage}>
          {pages.isFetchingNextPage ? "Loading more" : `Show more (${(first?.total ?? 0) - files.length} left)`}
        </Button>
      )}
    </section>
  );
}
