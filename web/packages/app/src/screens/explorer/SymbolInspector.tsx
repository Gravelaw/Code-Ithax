import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Tab, TabList, TabPanel, Tabs } from "react-aria-components";
import { useApi } from "../../api.tsx";
import { CONFIDENCE_MARK, type Edge, KIND_TAG, RELATIONS, type SymbolDetail } from "../../model.ts";

function EdgeRow({ edge, onSelect }: { edge: Edge; onSelect: (id: string) => void }) {
  const mark = CONFIDENCE_MARK[edge.confidence];
  return (
    <li>
      <button type="button" className="cx-edge-row" onClick={() => onSelect(edge.other_id)}>
        <span className="cx-mono">{edge.other_name}</span>
        <span className="cx-faint">
          {edge.other_path}
          {edge.line ? `:${edge.line}` : ""}
        </span>
        <span className="cx-faint cx-evidence">
          {mark && (
            <span className="cx-conf-mark" aria-hidden="true">
              {mark}
            </span>
          )}
          {edge.confidence} · {edge.resolver}
        </span>
      </button>
    </li>
  );
}

function Relations({ detail, onSelect }: { detail: SymbolDetail; onSelect: (id: string) => void }) {
  const groups = RELATIONS.map((g) => ({
    ...g,
    edges: (g.dir === "in" ? detail.callers : detail.callees).filter((e) => g.kinds.includes(e.kind)),
  })).filter((g) => g.edges.length > 0);
  if (groups.length === 0) return <p className="cx-empty">No relations found by the index yet.</p>;
  return (
    <>
      {groups.map((g) => (
        <section key={g.label} className="cx-rel" aria-label={g.label}>
          <h3 className="cx-rel-head">
            {g.label} <span className="cx-faint">{g.edges.length}</span>
          </h3>
          <ul className="cx-rel-list">
            {g.edges.map((e) => (
              <EdgeRow key={`${e.kind}:${e.other_id}:${e.line ?? ""}`} edge={e} onSelect={onSelect} />
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

/** The selected symbol: name, then Code and Relations tabs (spec: Inspector tabs; NAV-02). */
export function SymbolInspector({ ws, id, onSelect }: { ws: string; id?: string; onSelect: (id: string) => void }) {
  const api = useApi();
  const detail = useQuery({
    queryKey: ["symbol", ws, id],
    enabled: Boolean(id),
    queryFn: async () =>
      (await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id: id ?? "" } } }))
        .data as SymbolDetail,
  });
  if (!id) return <p className="cx-empty">Select a symbol to see its code and relations.</p>;
  if (detail.isError) {
    const gone = detail.error instanceof ApiError && detail.error.problem.status === 404;
    return (
      <p className="cx-empty">
        {gone
          ? "This symbol is not in the index any more. Search again."
          : "Could not load this symbol. Reload to try again."}
      </p>
    );
  }
  if (!detail.data) return <p className="cx-empty">Loading.</p>;
  const s = detail.data;
  return (
    <div className="cx-symbol">
      <p className="cx-faint">
        <span className="cx-tag">{KIND_TAG[s.kind] ?? s.kind}</span> {s.path}:{s.start_line}–{s.end_line}
      </p>
      <h2 className="cx-symbol-name">{s.qualname}</h2>
      <Tabs className="cx-tabs">
        <TabList aria-label="Symbol views" className="cx-tablist">
          <Tab id="code" className="cx-tab">
            Code
          </Tab>
          <Tab id="relations" className="cx-tab">
            Relations
          </Tab>
        </TabList>
        <TabPanel id="code">
          {s.signature && <pre className="cx-code">{s.signature}</pre>}
          {s.docstring && <p className="cx-reading">{s.docstring}</p>}
          <p className="cx-empty">The source view needs a newer server.</p>
        </TabPanel>
        <TabPanel id="relations">
          <Relations detail={s} onSelect={onSelect} />
        </TabPanel>
      </Tabs>
    </div>
  );
}
