import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../../api.tsx";
import { num, plural } from "../words.ts";
import { withCode } from "./SymbolInspector.tsx";

/** What the project's own documents say of a symbol (`GET /symbol/docs`, DOC-08): the passages that name it,
 * folded above its code. Nothing is shown when none does. */
export function SymbolDocs({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const docs = useQuery({
    queryKey: ["symbol-docs", ws, id],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol/docs", { params: { path: { ws }, query: { id } } })).data),
  });
  if (docs.isError) return <p className="cx-empty">Could not look in the docs. {docs.error.message}</p>;
  if (!docs.data?.total) return null;
  const { items, total } = docs.data;
  return (
    <details className="cx-docs">
      <summary>Named in {plural(total, "section")} of the project's docs</summary>
      <ul className="cx-rel-list" aria-label="In the project's docs">
        {items.map((d) => (
          <li key={`${d.path}:${d.line}`} className="cx-doc">
            <p className="cx-doc-head">
              {d.heading || d.path.split("/").at(-1)}{" "}
              <span className="cx-faint cx-mono">
                {d.path}:{d.line}
              </span>
            </p>
            <p className="cx-reading">{withCode(d.text)}</p>
          </li>
        ))}
      </ul>
      {total > items.length && <p className="cx-faint">The first {num(items.length)} are shown.</p>}
    </details>
  );
}
