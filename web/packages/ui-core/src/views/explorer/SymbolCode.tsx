import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../../api.tsx";
import { MarkedLines, MarksLegend, useLineMarks } from "../MarkedCode.tsx";
import { nameOf } from "../words.ts";
import { disputedParam, type Filters } from "./FocusFilters.tsx";
import { useDefinition } from "./SourceNames.tsx";

/** The Explorer's Code view of the open symbol: its lines with a coverage mark beside each, as Reading
 * mode shows them, and each name a way to its definition; the symbol detail is the inspector's, under the
 * same key. */
export function SymbolCode({
  ws,
  id,
  lines,
  brief = false,
  filters,
  onSelect,
}: {
  ws: string;
  id: string;
  /** Lines to point out, as the ones a trace names. */
  lines?: number[] | undefined;
  /** Beside a list: no word on coverage when no line has a mark. */
  brief?: boolean;
  filters: Filters;
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const disputed = disputedParam(filters);
  const detail = useQuery({
    queryKey: ["symbol", ws, id, disputed],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id, ...disputed } } })).data),
  });
  const s = detail.data?.id === id ? detail.data : undefined;
  const source = useQuery({
    queryKey: ["source", ws, s?.path, s?.start_line, s?.end_line],
    enabled: Boolean(s),
    queryFn: async () => {
      const query = { path: s?.path ?? "", start: s?.start_line, end: s?.end_line };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
  });
  const { note, goTo } = useDefinition(ws, { id, path: s?.path ?? "" }, onSelect);
  const { tests, measured, marks } = useLineMarks(ws, id, s);
  if (detail.isError) return <p className="cx-empty">Could not load this symbol. {detail.error.message}</p>;
  if (!s) return <p className="cx-faint cx-wait">Loading.</p>;
  return (
    <section className="cx-symbol-code" aria-label="Its code">
      <p className="cx-faint">
        <strong className="cx-mono">{nameOf(s)}</strong> · {s.path}:{s.start_line}
        {marks.size > 0 && " · coverage marks beside each line"}
      </p>
      {source.isError && <p className="cx-empty">Could not load the source. {source.error.message}</p>}
      {source.data && (
        <MarkedLines
          label={`${s.path}, lines ${s.start_line} to ${s.end_line}`}
          start={source.data.start_line}
          lines={source.data.lines}
          marks={marks}
          pointed={lines}
          path={s.path}
          onName={goTo}
          scroll
        />
      )}
      <p className="cx-faint">Click a name to go to its definition.</p>
      {note && <p role="status">{note}</p>}
      {lines && lines.length > 0 && !lines.some((l) => l >= s.start_line && l <= s.end_line) && (
        <p className="cx-faint">
          {`Line ${lines.join(", ")} is not in this code now: it changed since, or was not the same file.`}
        </p>
      )}
      {source.data?.stale && <p className="cx-faint">The file changed since it was indexed: lines may be off.</p>}
      {(!brief || marks.size > 0) && <MarksLegend tests={tests.data} measured={measured} marked={marks.size} />}
    </section>
  );
}
