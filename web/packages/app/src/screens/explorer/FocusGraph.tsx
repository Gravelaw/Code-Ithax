import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { CONFIDENCE_MARK, ConfidenceLegend, Evidence, RESOLVER_WORDS } from "./Evidence.tsx";
import { layout, SIZE } from "./focus/layout.ts";
import "../overview/overview.css";
import "./focus/focus.css";

type Focus = components["schemas"]["FocusGraphOut"];
type Hops = "1" | "2" | "3";
const PAD = 24;
/** A path that fits the box header (about 27 mono characters at 12px), keeping its end in view. */
export function fitPath(path: string, room = 27): string {
  return path.length <= room ? path : `…${path.slice(path.length - room + 1)}`;
}
// Drawn per kind: line style and end marker (design/system/components/GraphEdge/README.md).
const KINDS = new Set(["calls", "reads", "writes", "references", "tests", "inherits", "imports"]);

function Segmented<T extends string>(props: {
  label: string;
  value: T;
  options: [T, string][];
  onChange: (v: T) => void;
}) {
  return (
    <ToggleButtonGroup
      aria-label={props.label}
      className="cx-segmented"
      selectionMode="single"
      disallowEmptySelection
      selectedKeys={[props.value]}
      onSelectionChange={(keys) => props.onChange([...keys][0] as T)}
    >
      {props.options.map(([v, text]) => (
        <ToggleButton key={v} id={v} className="cx-seg-item">
          {text}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}

/** The neighbourhood of one symbol (VIEW-02): what reaches it on the left, what it reaches on the
 * right, each symbol inside its file's box, with a table of the same edges. Clicking a symbol
 * focuses it (ADR-28). */
export function FocusGraph({ ws, id, onSelect }: { ws: string; id: string; onSelect: (id: string) => void }) {
  const api = useApi();
  const [hops, setHops] = useState<Hops>("1"); // Screens.md: the focus graph opens at 1 step
  const [asTable, setAsTable] = useState(false);
  const focus = useQuery({
    queryKey: ["focus", ws, id, hops],
    // Keep the old picture only while the hop count changes, not when another symbol is focused.
    placeholderData: (previous, query) => (query?.queryKey[2] === id ? previous : undefined),
    queryFn: async (): Promise<Focus> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/graph/focus", {
            params: { path: { ws }, query: { id, hops: Number(hops) } },
          })
        ).data,
      ),
  });
  const f = focus.data;
  const drawn = f ? layout(f.root, f.nodes, f.edges) : undefined;
  const at = new Map((drawn?.placed ?? []).map((p) => [p.id, p]));
  const names = new Map((f?.nodes ?? []).map((n) => [n.id, n.name]));
  const drawnEdges = (f?.edges ?? []).filter((e) => e.kind !== "contains" && at.has(e.src) && at.has(e.dst));
  return (
    <section className="cx-focus" aria-labelledby="cx-focus-title">
      <h2 id="cx-focus-title" className="cx-focus-title">
        Focus
      </h2>
      <div className="cx-overview-controls">
        <Segmented<Hops>
          label="Steps from the symbol"
          value={hops}
          options={[
            ["1", "1 step"],
            ["2", "2 steps"],
            ["3", "3 steps"],
          ]}
          onChange={setHops}
        />
        <ToggleButton isSelected={asTable} onChange={setAsTable} className="cx-button">
          {asTable ? "Show as graph" : "Show as table"}
        </ToggleButton>
      </div>
      {focus.isError && <p className="cx-empty">Could not load the focus graph. {focus.error.message}</p>}
      {f?.truncated && (
        <p className="cx-empty">
          {hops === "1"
            ? `This symbol has more than ${f.nodes.length} direct links; only the first ${f.nodes.length} symbols are shown.`
            : `Only the ${f.nodes.length} nearest symbols are shown. Choose fewer steps to see all of the nearest ones.`}
        </p>
      )}
      {drawn && drawnEdges.length === 0 && <p className="cx-empty">Nothing calls, reads or tests this symbol.</p>}
      {drawn && drawnEdges.length > 0 && !asTable && (
        <figure className="cx-overview-canvas" aria-label="Focus graph: callers on the left, callees on the right">
          <svg width={drawn.width + PAD * 2} height={drawn.height + PAD * 2}>
            <title>{`${drawn.placed.length} symbols and ${drawnEdges.length} links; the table view lists them`}</title>
            <defs>
              <marker
                id="cx-arrow-f"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
              </marker>
            </defs>
            <g transform={`translate(${PAD} ${PAD})`}>
              {drawn.boxes.map((b) => (
                <g key={`${b.column}:${b.path}`}>
                  <rect x={b.x} y={b.y} width={SIZE.colW} height={b.h} rx={8} className="cx-filebox" />
                  <text x={b.x + SIZE.pad} y={b.y + 18} className="cx-filebox-path">
                    <title>{b.path}</title>
                    {fitPath(b.path)}
                  </text>
                </g>
              ))}
              {drawnEdges.map((e) => {
                const a = at.get(e.src);
                const b = at.get(e.dst);
                if (!a || !b) return null;
                const w = SIZE.colW - SIZE.pad * 2;
                const forward = a.x <= b.x;
                const x1 = forward ? a.x + w : a.x;
                const x2 = forward ? b.x : b.x + w;
                const y1 = a.y + SIZE.row / 2 - 2;
                const y2 = b.y + SIZE.row / 2 - 2;
                const bend = a.x === b.x ? 40 : 0; // two symbols in one column: loop out to the side
                const d = `M${x1} ${y1} C${x1 + (forward ? 50 : -50) + bend} ${y1}, ${x2 + (forward ? -50 : 50) + bend} ${y2}, ${x2} ${y2}`;
                const kind = KINDS.has(e.kind) ? e.kind : "references";
                const hot = e.src === f?.root || e.dst === f?.root;
                const mark = CONFIDENCE_MARK[e.confidence];
                return (
                  <g key={`${e.src}>${e.dst}:${e.kind}`}>
                    <path
                      d={d}
                      className={`cx-fedge cx-fedge-${kind}${hot ? " cx-fedge-sel" : ""}${e.confidence === "low" ? " cx-fedge-low" : ""}`}
                      markerEnd={kind === "calls" ? "url(#cx-arrow-f)" : undefined}
                    >
                      <title>{`${names.get(e.src)} ${e.kind} ${names.get(e.dst)}${e.line ? ` at line ${e.line}` : ""} · ${RESOLVER_WORDS[e.resolver] ?? e.resolver} · ${e.confidence}`}</title>
                    </path>
                    {mark && (
                      <g>
                        <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 - 4} className="cx-fedge-mark">
                          {mark}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
              {drawn.placed.map((n) => (
                <foreignObject key={n.id} x={n.x} y={n.y} width={SIZE.colW - SIZE.pad * 2} height={SIZE.row - 4}>
                  <button
                    type="button"
                    className={n.id === f?.root ? "cx-fnode cx-fnode-root" : "cx-fnode"}
                    aria-label={`${n.kind} ${n.name} in ${n.path}${n.id === f?.root ? " (in focus)" : ""}`}
                    aria-current={n.id === f?.root ? "true" : undefined}
                    title={n.id}
                    onClick={() => n.id !== f?.root && onSelect(n.id)}
                  >
                    <span className="cx-kind-tag">{n.kind}</span> <span className="cx-mono">{n.name}</span>
                  </button>
                </foreignObject>
              ))}
            </g>
          </svg>
        </figure>
      )}
      {drawn && drawnEdges.length > 0 && asTable && (
        <table className="cx-table">
          <caption className="cx-faint">Links around the symbol in focus</caption>
          <thead>
            <tr>
              <th>From</th>
              <th>Kind</th>
              <th>To</th>
              <th>Evidence</th>
            </tr>
          </thead>
          <tbody>
            {drawnEdges.map((e) => (
              <tr key={`${e.src}>${e.dst}:${e.kind}`}>
                <td className="cx-mono">{names.get(e.src)}</td>
                <td>{e.kind}</td>
                <td className="cx-mono">{names.get(e.dst)}</td>
                <td>
                  <Evidence confidence={e.confidence} resolver={e.resolver} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {drawn && <ConfidenceLegend items={drawnEdges} />}
    </section>
  );
}
