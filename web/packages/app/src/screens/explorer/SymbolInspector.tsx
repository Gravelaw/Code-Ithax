import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Tab, TabList, TabPanel, Tabs } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { CONFIDENCE_MARK, type Edge, KIND_TAG, RELATIONS, type SymbolDetail } from "../../model.ts";
import { CallTree } from "./CallTree.tsx";

function EdgeRow({ edge, showKind, onSelect }: { edge: Edge; showKind: boolean; onSelect: (id: string) => void }) {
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
          {showKind && `${edge.kind} · `}
          {edge.confidence} · {edge.resolver}
        </span>
      </button>
    </li>
  );
}

function Relations({ detail, onSelect }: { detail: SymbolDetail; onSelect: (id: string) => void }) {
  const grouped = RELATIONS.map((g) => ({
    ...g,
    edges: (g.dir === "in" ? detail.callers : detail.callees).filter((e) => g.kinds.includes(e.kind)),
  }));
  // Kinds no group names (contains is shown by nesting, not listed) still appear, under Other.
  const known = new Set(RELATIONS.flatMap((g) => g.kinds).concat("contains"));
  const other = [
    ...detail.callers.filter((e) => !known.has(e.kind)).map((e) => ({ ...e, kind: `${e.kind} (in)` })),
    ...detail.callees.filter((e) => !known.has(e.kind)).map((e) => ({ ...e, kind: `${e.kind} (out)` })),
  ];
  const groups = [...grouped, { label: "Other", edges: other }].filter((g) => g.edges.length > 0);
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
              <EdgeRow
                key={`${e.kind}:${e.other_id}:${e.line ?? ""}`}
                edge={e}
                showKind={g.label === "Other"}
                onSelect={onSelect}
              />
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

/** The symbol's own lines from the file (GET /source), numbered as in the editor. */
function SourceView({ ws, symbol }: { ws: string; symbol: SymbolDetail }) {
  const api = useApi();
  const source = useQuery({
    queryKey: ["source", ws, symbol.path, symbol.start_line, symbol.end_line],
    queryFn: async () => {
      const query = { path: symbol.path, start: symbol.start_line, end: symbol.end_line };
      return must((await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query } })).data);
    },
  });
  if (source.isError) {
    return (
      <>
        {symbol.signature && <pre className="cx-code">{symbol.signature}</pre>}
        <p className="cx-empty">Could not load the source. {source.error.message}</p>
      </>
    );
  }
  if (!source.data) return <p className="cx-empty">Loading the source.</p>;
  const src = source.data;
  const numbered = src.lines.map((text, i) => ({ n: src.start_line + i, text }));
  return (
    <>
      {src.stale && (
        <p className="cx-banner" role="status">
          This file changed on disk since it was indexed, so lines may be off. Re-index to update it.
        </p>
      )}
      <figure className="cx-figure" aria-label={`${symbol.path}, lines ${src.start_line} to ${src.end_line}`}>
        <pre className="cx-code cx-source">
          {numbered.map(({ n, text }) => (
            <span key={n} className="cx-source-line">
              <span className="cx-source-n" aria-hidden="true">
                {n}
              </span>
              {text}
              {"\n"}
            </span>
          ))}
        </pre>
      </figure>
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
      must((await api.GET("/api/v1/ws/{ws}/symbol", { params: { path: { ws }, query: { id: id ?? "" } } })).data),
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
          <Tab id="calls" className="cx-tab">
            Call tree
          </Tab>
        </TabList>
        <TabPanel id="code">
          {s.docstring && <p className="cx-reading">{s.docstring}</p>}
          <SourceView ws={ws} symbol={s} />
        </TabPanel>
        <TabPanel id="calls">
          <CallTree ws={ws} id={s.id} onSelect={onSelect} />
        </TabPanel>
        <TabPanel id="relations">
          <Relations detail={s} onSelect={onSelect} />
        </TabPanel>
      </Tabs>
    </div>
  );
}
