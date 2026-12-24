import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { RESOLVER_WORDS } from "../explorer/Evidence.tsx";
import { edgePath } from "../explorer/FocusGraph.tsx";
import { EdgeHeads, EdgeKey, edgeClass, SURENESS, spread } from "../explorer/focus/edges.tsx";
import { SIZE } from "../explorer/focus/layout.ts";
import { ScrollCanvas } from "../ScrollCanvas.tsx";
import { num, plural } from "../words.ts";
import { type ErrorGraph, layoutPath, pathSteps, stepLine } from "./pathLayout.ts";
import { useSuspects } from "./suspects.ts";

const PAD = 16;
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
 * the right. The path's calls are drawn as confirmed, because the trace shows them; a call only the trace shows is dash-dotted, and frames left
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
  const lines = edges.flatMap((e) => {
    const a = at.get(e.src);
    const b = at.get(e.dst);
    // The trace proves a call on the path, whatever the index made of it.
    const sureness = e.on_path || !e.indexed ? "sure" : SURENESS[e.confidence as keyof typeof SURENESS];
    return a && b ? [{ edge: e, a, b, from: e.src, to: e.dst, sureness }] : [];
  });
  const steps = g ? pathSteps(g) : [];
  const stepOf = new Map(steps.map((sid, i) => [sid, i + 1]));
  // A call to the next step runs straight down and enters at the top; any other call between steps (back up in a
  // recursion, or past a step) loops out to the right.
  const down = (e: Edge) => at.get(e.src)?.role === "path" && (stepOf.get(e.dst) ?? 0) === (stepOf.get(e.src) ?? 0) + 1;
  const sideOf = (l: (typeof lines)[number]) =>
    down(l.edge) ? "top" : l.a.column !== l.b.column && l.a.x <= l.b.x ? "left" : "right";
  const offs = spread(lines.map((l) => ({ ...l, side: sideOf(l) })));
  const last = g?.path[g.path.length - 1];
  /** A box's name: what it shows, in that order (2.5.3, label in name), then the details in words. */
  const words = (n: ErrorGraph["nodes"][number]) => {
    const where = `${n.path}${n.line ? `:${n.line}` : ""}`;
    const what =
      n.role === "path"
        ? `step ${stepOf.get(n.id)} of ${num(steps.length)}${after.has(n.id) ? ", after frames left out" : ""}${n.id === last ? ", raised the error" : ""}`
        : (ROLE[n.role] ?? n.role);
    const r = rank.get(n.id);
    const step = n.role === "path" ? `${stepOf.get(n.id)} ` : "";
    return `${step}${n.kind} ${n.name}${r ? ` suspect ${r}` : ""} in ${where}, ${what}`;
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
            {`${plural(steps.length, "step")} from where the trace enters the project to the raise${around ? ", with what calls, uses and tests each one" : ""}.`}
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
        <ScrollCanvas
          label="Error path: from the entry at the top to the raise, callers on the left, data and tests on the right"
          margin={PAD}
        >
          <svg width={drawn.width + PAD * 2} height={drawn.height + PAD * 2}>
            <title>{`${plural(steps.length, "step")} and ${plural(edges.length, "link")}; the table view lists them`}</title>
            <EdgeHeads id="cx-path-head" />
            <g transform={`translate(${PAD} ${PAD})`}>
              {lines.map(({ edge: e, a, b, sureness }, i) => {
                const d = down(e) ? stepLine(a, b) : edgePath(a, b, offs[i]);
                const cls = [
                  edgeClass(e.kind, sureness),
                  e.indexed ? "" : "cx-fedge-trace",
                  e.disputed && !e.on_path ? "cx-fedge-disputed" : "",
                ]
                  .filter(Boolean)
                  .join(" ");
                return (
                  <path
                    key={`${e.src}>${e.dst}:${e.kind}`}
                    d={d}
                    className={cls}
                    markerEnd={`url(#cx-path-head-${sureness})`}
                    data-kind={e.kind}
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
                      aria-label={words(n)}
                      title={`${n.id}${n.line ? ` · line ${n.line}` : ""}`}
                      onClick={() => onOpen(n.id)}
                    >
                      {n.role === "path" && <span className="cx-kind-tag">{stepOf.get(n.id)}</span>}{" "}
                      <span className="cx-kind-tag">{n.kind}</span>{" "}
                      <span className="cx-mono cx-fnode-name">{n.name}</span>{" "}
                      {r && <span className="cx-tag">{`suspect ${r}`}</span>}
                    </button>
                  </foreignObject>
                );
              })}
            </g>
          </svg>
        </ScrollCanvas>
      )}
      {g && drawn && g.path.length > 0 && !asTable && (
        <EdgeKey
          lines={lines.map((l) => ({
            kind: l.edge.kind,
            sureness: l.sureness,
            disputed: l.edge.disputed && !l.edge.on_path,
          }))}
        />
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
