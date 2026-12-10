import { useQuery } from "@tanstack/react-query";
import { useApi } from "../../api.tsx";
import { KIND_TAG, type SymbolDetail } from "../../model.ts";

/** The selected symbol: kind, location, signature and docstring. Code and Relations tabs come next. */
export function SymbolInspector({ ws, id }: { ws: string; id?: string }) {
  const api = useApi();
  const detail = useQuery({
    queryKey: ["symbol", ws, id],
    enabled: Boolean(id),
    queryFn: async () =>
      (await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id: id ?? "" } } }))
        .data as SymbolDetail,
  });
  if (!id) return <p className="cx-empty">Select a symbol to see its code and relations.</p>;
  if (detail.isError) return <p className="cx-empty">This symbol is not in the index any more. Search again.</p>;
  if (!detail.data) return <p className="cx-empty">Loading.</p>;
  const s = detail.data;
  return (
    <div className="cx-symbol">
      <p className="cx-faint">
        <span className="cx-tag">{KIND_TAG[s.kind] ?? s.kind}</span> {s.path}:{s.start_line}–{s.end_line}
      </p>
      <h2 className="cx-symbol-name">{s.qualname}</h2>
      {s.signature && <pre className="cx-code">{s.signature}</pre>}
      {s.docstring && <p className="cx-reading">{s.docstring}</p>}
    </div>
  );
}
