import { useInfiniteQuery } from "@tanstack/react-query";
import { must, useApi } from "../../api.tsx";
import { MarkedLines } from "../MarkedCode.tsx";
import { num } from "../words.ts";
import { useDefinition } from "./SourceNames.tsx";

/** Lines of a file shown at first, and added by each Show more. */
export const LINES = 400;
const NO_MARKS = new Map<number, never>();

/** A file's code from its first line, each name a way to its definition. */
export function FileCode({ ws, path, onSymbol }: { ws: string; path: string; onSymbol: (id: string) => void }) {
  const api = useApi();
  // In parts of their own, as the server gives at most 5,000 lines at a time.
  const source = useInfiniteQuery({
    queryKey: ["source", ws, path, "parts"],
    initialPageParam: 1,
    queryFn: async ({ pageParam: start }) => {
      const query = { path, start, end: start + LINES - 1 };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
    getNextPageParam: (last) => (last.end_line < last.total_lines ? last.end_line + 1 : undefined),
  });
  const { note, goTo } = useDefinition(ws, { id: path, path }, onSymbol);
  if (source.isError && !source.data)
    return <p className="cx-empty">Could not load the code. {source.error.message}</p>;
  const parts = source.data?.pages ?? [];
  const last = parts.at(-1);
  if (!last) return <p className="cx-empty cx-wait">Loading the code.</p>;
  const lines = parts.flatMap((p) => p.lines);
  const total = last.total_lines;
  if (total === 0) return <p className="cx-empty">This file is empty.</p>;
  return (
    <>
      {parts.some((p) => p.stale) && (
        <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>
      )}
      <p className="cx-faint">Click a name to go to its definition.</p>
      {note && <p role="status">{note}</p>}
      <MarkedLines
        label={`Code of ${path}`}
        start={1}
        lines={lines}
        marks={NO_MARKS}
        path={path}
        onName={goTo}
        scroll
      />
      {source.isError && <p role="status">Could not load more of the code. {source.error.message}</p>}
      {source.hasNextPage && (
        <button
          type="button"
          className="cx-button"
          disabled={source.isFetchingNextPage}
          onClick={() => void source.fetchNextPage()}
        >
          Show more ({num(lines.length)} of {num(total)} lines)
        </button>
      )}
    </>
  );
}
