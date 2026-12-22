import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { RESOLVER_WORDS } from "../explorer/Evidence.tsx";
import { edgePath } from "../explorer/FocusGraph.tsx";
import "../explorer/focus/focus.css";
import { SIZE } from "../explorer/focus/layout.ts";
import "../overview/overview.css";
import "./errors.css";
import { ScrollCanvas } from "../ScrollCanvas.tsx";
import { type ErrorGraph, layoutPath, pathSteps, stepLine } from "./pathLayout.ts";
import { useSuspects } from "./suspects.ts";
import "../a11y.css";

const PAD = 16;
// Line style and end marker per kind (design/system/components/GraphEdge/README.md).
const STYLE: Record<string, string> = {
  calls: "calls",
  reads: "reads",
  writes: "writes",
  tests: "tests",
  covers: "tests",
};
const MARKER: Record<string, string> = {
  calls: "cx-ep-arrow",
  reads: "cx-ep-open-dot",
  writes: "cx-ep-dot",
  tests: "cx-ep-bar",
};
const ROLE: Record<string, string> = { caller: "calls it", data: "data it uses", test: "tests it" };

type Edge = ErrorGraph["edges"][number];

/** An edge in words, for its title and the table: "run calls area at line 4 · seen only in the trace". */
function evidence(e: Edge): string {
  if (!e.indexed) return "seen only in the trace";
  return `${RESOLVER_WORDS[e.resolver] ?? e.resolver} · ${e.confidence ?? "unknown"}${e.disputed ? " · disputed" : ""}`;
}

/** The graph cut to the path's own steps and the links between them. */
export function pathOnly(g: ErrorGraph): ErrorGraph {
  const on = new Set(g.path);
  return {
    ...g,
    nodes: g.nodes.filter((n) => on.has(n.id)),
    edges: g.edges.filter((e) => on.has(e.src) && on.has(e.dst)),
  };
}

/** The path an error took through the code (TRACE-04, ADR-53): its mapped symbols from where the trace enters
 * the project, at the top, to the one that raised it; on request also the callers on the left and the data and tests on
 * the right. The path's lines are drawn in the accent; a call only the trace shows is dash-dotted, and frames left
 * out of the path (a library, code not in the index) break it. Suspects
 * (TRACE-05) are marked with their rank, as many as the Suspects list shows. */
export function ErrorPath(props: { ws: string; id: string; suspects: number; onOpen: (symbol: string) => void }) {
  const { ws, id, onOpen, suspects: limit } = props;
  const api = useApi();
  const [asTable, setAsTable] = useState(false);
  // The path alone by default (entry, steps, raise, suspects on it); what calls, uses and tests each step
  // on request.
  const [around, setAround] = useState(false);
  const graph = useQuery({
    queryKey: ["error-graph", ws, id],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/errors/{error_id}/graph", { params: { path: { ws, error_id: id } } })).data),
  });
  const suspects = useSuspects(ws, id, limit);
  const rank = new Map((suspects.data?.items ?? []).map((s, i) => [s.symbol_id, i + 1]));
  const full = graph.data;
  const g = full && !around ? pathOnly(full) : full;
  const drawn = g ? layoutPath(g) : undefined;
  const at = new Map((drawn?.placed ?? []).map((n) => [n.id, n]));
  // Steps drawn below a break; a recursion's gap has no break drawn, only its table row.
  const after = new Set((drawn?.breaks ?? []).filter((b) => b.y !== null).map((b) => b.to));
  const names = new Map((g?.nodes ?? []).map((n) => [n.id, n.name]));
  const edges = (g?.edges ?? []).filter((e) => at.has(e.src) && at.has(e.dst));
  const steps = g ? pathSteps(g) : [];
  const stepOf = new Map(steps.map((sid, i) => [sid, i + 1]));
  const last = g?.path[g.path.length - 1];
  /** What a node says after its kind and name. */
  const words = (n: ErrorGraph["nodes"][number]) => {
    const where = `${n.path}${n.line ? `:${n.line}` : ""}`;
    const what =
      n.role === "path"
        ? `step ${stepOf.get(n.id)} of ${steps.length}${after.has(n.id) ? ", after frames left out" : ""}${n.id === last ? ", raised the error" : ""}`
        : (ROLE[n.role] ?? n.role);
    const r = rank.get(n.id);
    return `in ${where}, ${what}${r ? `, suspect ${r}` : ""}`;
  };
  // An error deleted elsewhere: the inspector says so, and there is no path to draw.
  if (graph.error instanceof ApiError && graph.error.problem.status === 404) return null;
  return (
    <section aria-labelledby="cx-error-path-title">
      <h3 id="cx-error-path-title">Error path</h3>
      {graph.isError && <p className="cx-empty">Could not draw the error path. {graph.error.message}</p>}
      {g && g.path.length === 0 && (
        <p className="cx-empty">No frame of this error maps to a symbol, so there is no path to draw.</p>
      )}
      {g && g.path.length > 0 && (
        <>
          <p className="cx-faint">
            {`${steps.length} ${steps.length === 1 ? "step" : "steps"} from where the trace enters the project to the raise${around ? ", with what calls, uses and tests each one" : ""}.`}
            {edges.some((e) => !e.indexed) && " Dash-dotted calls are seen only in the trace, not in the index."}
            {drawn?.breaks.some((b) => b.y !== null) &&
              " A break marks frames left out between two steps: a library, or code not in the index."}
            {drawn?.breaks.some((b) => b.y === null) &&
              " The trace also went back to an earlier step through frames left out: the table lists where."}
            {around && g.truncated && " Only the strongest few beside each step are shown."}
          </p>
          <div className="cx-note-fields">
            <ToggleButton isSelected={asTable} onChange={setAsTable} className="cx-button">
              {asTable ? "Show as graph" : "Show as table"}
            </ToggleButton>
            {around || (full && full.nodes.length > (g?.nodes.length ?? 0)) ? (
              <ToggleButton isSelected={around} onChange={setAround} className="cx-button cx-ghost">
                {around ? "Show the path only" : "Show what calls, uses and tests each step"}
              </ToggleButton>
            ) : null}
          </div>
        </>
      )}
      {g && drawn && g.path.length > 0 && !asTable && (
        <ScrollCanvas label="Error path: from the entry at the top to the raise, callers on the left, data and tests on the right">
          <svg width={drawn.width + PAD * 2} height={drawn.height + PAD * 2}>
            <title>{`${steps.length} steps and ${edges.length} links; the table view lists them`}</title>
            <defs>
              <marker
                id="cx-ep-arrow"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
              </marker>
              <marker id="cx-ep-dot" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="6" markerHeight="6">
                <circle cx="4" cy="4" r="3" className="cx-mk" />
              </marker>
              <marker id="cx-ep-open-dot" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="6" markerHeight="6">
                <circle cx="4" cy="4" r="3" className="cx-mk-open" />
              </marker>
              <marker
                id="cx-ep-bar"
                viewBox="0 0 4 10"
                refX="2"
                refY="5"
                markerWidth="3"
                markerHeight="9"
                orient="auto"
              >
                <path d="M2 0 L2 10" className="cx-mk-open" />
              </marker>
            </defs>
            <g transform={`translate(${PAD} ${PAD})`}>
              {edges.map((e) => {
                const a = at.get(e.src);
                const b = at.get(e.dst);
                if (!a || !b) return null;
                const kind = STYLE[e.kind] ?? "calls";
                // A call to the next step runs straight down; any other call between steps (back up in a
                // recursion, or past a step) loops out to the right.
                const down = a.role === "path" && (stepOf.get(e.dst) ?? 0) === (stepOf.get(e.src) ?? 0) + 1;
                const d = down ? stepLine(a, b) : edgePath(a, b).d;
                const cls = [
                  "cx-fedge",
                  `cx-fedge-${kind}`,
                  e.on_path ? "cx-fedge-sel" : "",
                  e.indexed ? "" : "cx-fedge-trace",
                  // The trace proves a call on the path, so it is not drawn as disputed or weak there.
                  e.disputed && !e.on_path ? "cx-fedge-disputed" : "",
                  e.confidence === "low" && !e.on_path ? "cx-fedge-low" : "",
                ]
                  .filter(Boolean)
                  .join(" ");
                return (
                  <path
                    key={`${e.src}>${e.dst}:${e.kind}`}
                    d={d}
                    className={cls}
                    markerEnd={MARKER[kind] ? `url(#${MARKER[kind]})` : undefined}
                    data-kind={kind}
                    data-indexed={String(e.indexed)}
                  >
                    <title>
                      {`${names.get(e.src)} ${e.kind} ${names.get(e.dst)}${e.line ? ` at line ${e.line}` : ""} · ${evidence(e)}`}
                    </title>
                  </path>
                );
              })}
              {drawn.breaks.map((b) =>
                b.y === null ? null : (
                  <text key={`break@${b.at}`} x={drawn.pathX + SIZE.colW / 2} y={b.y} className="cx-path-break">
                    <title>{`Frames left out between ${names.get(b.from)} and ${names.get(b.to)}`}</title>⋮ frames left
                    out
                  </text>
                ),
              )}
              {drawn.placed.map((n) => {
                const r = rank.get(n.id);
                const cls = ["cx-fnode", n.role === "path" ? "cx-fnode-path" : "", r ? "cx-fnode-suspect" : ""]
                  .filter(Boolean)
                  .join(" ");
                return (
                  <foreignObject key={n.id} x={n.x} y={n.y} width={n.w} height={SIZE.row - 4}>
                    <button
                      type="button"
                      className={cls}
                      title={`${n.id}${n.line ? ` · line ${n.line}` : ""}`}
                      onClick={() => onOpen(n.id)}
                    >
                      {n.role === "path" && (
                        <span className="cx-kind-tag" aria-hidden="true">
                          {stepOf.get(n.id)}
                        </span>
                      )}
                      <span className="cx-kind-tag">{n.kind}</span> <span className="cx-mono">{n.name}</span>{" "}
                      <span className="cx-visually-hidden">{words(n)}</span>
                      {r && <span className="cx-tag" aria-hidden="true">{`suspect ${r}`}</span>}
                    </button>
                  </foreignObject>
                );
              })}
            </g>
          </svg>
        </ScrollCanvas>
      )}
      {g && g.path.length > 0 && asTable && (
        <table className="cx-table">
          <caption className="cx-faint">Links along the error path</caption>
          <thead>
            <tr>
              <th>From</th>
              <th>Kind</th>
              <th>To</th>
              <th>Evidence</th>
            </tr>
          </thead>
          <tbody>
            {edges.map((e) => (
              <tr key={`${e.src}>${e.dst}:${e.kind}`}>
                <td className="cx-mono">{names.get(e.src)}</td>
                <td>{e.on_path ? `${e.kind} (on the path)` : e.kind}</td>
                <td className="cx-mono">{names.get(e.dst)}</td>
                <td>{evidence(e)}</td>
              </tr>
            ))}
            {drawn?.breaks.map((b) => (
              <tr key={`break@${b.at}`}>
                <td className="cx-mono">{names.get(b.from)}</td>
                <td>frames left out</td>
                <td className="cx-mono">{names.get(b.to)}</td>
                <td>a library, or code not in the index</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
