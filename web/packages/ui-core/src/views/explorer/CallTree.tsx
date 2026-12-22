import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { DisputedNote, useHiddenCalls } from "./disputed.tsx";
import { ConfidenceLegend, Evidence } from "./Evidence.tsx";
import { disputedParam, type Filters, showsSymbol } from "./FocusFilters.tsx";

type Hierarchy = components["schemas"]["CallHierarchyOut"];
type CallEdge = components["schemas"]["CallEdgeOut"];
type CallNode = components["schemas"]["CallNodeOut"];
type Branch = { key: string; node: CallNode; edge: CallEdge; seen: boolean; children: Branch[] };

/** Turns the flat node and edge lists into a tree from the root. A symbol reached a second time is
 * shown once more but not expanded again, so cycles (recursion) end. */
export function buildCallTree(h: Hierarchy): Branch[] {
  const nodes = new Map(h.nodes.map((n) => [n.id, n]));
  const next = new Map<string, CallEdge[]>();
  for (const e of h.edges) {
    const from = h.direction === "out" ? e.src : e.dst;
    next.set(from, [...(next.get(from) ?? []), e]);
  }
  const expanded = new Set<string>([h.root]);
  const grow = (id: string, path: string): Branch[] =>
    (next.get(id) ?? []).flatMap((edge, i) => {
      const otherId = h.direction === "out" ? edge.dst : edge.src;
      const node = nodes.get(otherId);
      if (!node) return [];
      const seen = expanded.has(otherId);
      expanded.add(otherId);
      // The path from the root plus the position keeps keys unique even for repeated calls.
      const key = `${path}/${i}:${otherId}`;
      return [{ key, node, edge, seen, children: seen ? [] : grow(otherId, key) }];
    });
  return grow(h.root, "");
}

/** The branches whose symbol shows under the Symbols, Language and Tests filters. A hidden symbol takes its
 * branch with it, since lifting its callers up would show calls that do not exist; `hidden` counts
 * every symbol left out that way. */
export function pruneCalls(branches: Branch[], filters: Filters): { kept: Branch[]; hidden: number } {
  let hidden = 0;
  const size = (b: Branch): number => 1 + b.children.reduce((n, c) => n + size(c), 0);
  const walk = (list: Branch[]): Branch[] =>
    list.flatMap((b) => {
      if (!showsSymbol(filters, b.node.kind, b.node.id)) {
        hidden += size(b);
        return [];
      }
      return [{ ...b, children: walk(b.children) }];
    });
  const kept = walk(branches);
  return { kept, hidden };
}

/** The edges of the branches left after the filters, so the legend explains only lines on screen. */
function keptEdges(branches: Branch[]): CallEdge[] {
  return branches.flatMap((b) => [b.edge, ...keptEdges(b.children)]);
}

function Rows({ branches, onSelect }: { branches: Branch[]; onSelect: (id: string) => void }) {
  return (
    <ul className="cx-calltree">
      {branches.map((b) => (
        <li key={b.key}>
          <button type="button" className="cx-edge-row" onClick={() => onSelect(b.node.id)}>
            <span className="cx-mono">{b.node.name}</span>
            <span className="cx-faint">
              {b.node.path}
              {b.edge.line ? `:${b.edge.line}` : ""}
              {b.seen ? " · already listed" : ""}
            </span>
            <Evidence confidence={b.edge.confidence} resolver={b.edge.resolver} disputed={b.edge.disputed} />
          </button>
          {b.children.length > 0 && <Rows branches={b.children} onSelect={onSelect} />}
        </li>
      ))}
    </ul>
  );
}

/** Calls into or out of one symbol, as a layered tree (VIEW-08). */
export function CallTree({
  ws,
  id,
  filters,
  onSelect,
}: {
  ws: string;
  id: string;
  filters: Filters;
  onSelect: (id: string) => void;
}) {
  const api = useApi();
  const [dir, setDir] = useState<"in" | "out">("in");
  const [depth, setDepth] = useState(2);
  // The confidence floor is the Explorer's filter bar's, shared with the graph and the other lists.
  const minConfidence = filters.minConfidence;
  const callsOff = !filters.kinds.includes("calls");
  const disputed = disputedParam(filters);
  const tree = useQuery({
    queryKey: ["calls", ws, id, dir, depth, minConfidence, disputed],
    enabled: !callsOff,
    // Keep the old tree while changing direction, depth or confidence, not when the symbol changes.
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[2] === id ? previous : undefined),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/symbol/calls", {
            params: { path: { ws }, query: { id, dir, depth, min_confidence: minConfidence, ...disputed } },
          })
        ).data,
      ),
  });
  const unconfirmed = useHiddenCalls(ws, id, filters, dir);
  const { kept: branches, hidden } = pruneCalls(tree.data ? buildCallTree(tree.data) : [], filters);
  return (
    <div className="cx-calltree-panel">
      <ToggleButtonGroup
        aria-label="Direction"
        className="cx-segmented"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={[dir]}
        onSelectionChange={(keys) => setDir([...keys][0] as "in" | "out")}
      >
        <ToggleButton id="in" className="cx-seg-item">
          Callers
        </ToggleButton>
        <ToggleButton id="out" className="cx-seg-item">
          Callees
        </ToggleButton>
      </ToggleButtonGroup>
      <div className="cx-calltree-controls">
        <label className="cx-field-label">
          Depth{" "}
          <select className="cx-input" value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
            {[1, 2, 3, 4, 5].map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </label>
      </div>
      {callsOff ? (
        <p className="cx-empty">The Edges filter hides calls. Check Calls in the filter bar to see the call tree.</p>
      ) : tree.isError ? (
        <p className="cx-empty">Could not load the call tree. {tree.error.message}</p>
      ) : !tree.data ? (
        <p className="cx-empty">Loading the call tree.</p>
      ) : branches.length === 0 ? (
        <>
          <p className="cx-empty">
            {hidden > 0
              ? "No calls match these filters. Clear filters to see them all."
              : unconfirmed > 0
                ? "No confirmed call."
                : `${dir === "in" ? "Nothing in the index calls this" : "This calls nothing the index resolved"}${
                    minConfidence !== "low" ? ` with ${minConfidence} confidence or better.` : "."
                  }`}
          </p>
          <DisputedNote count={unconfirmed} direction={dir} />
        </>
      ) : (
        <>
          <Rows branches={branches} onSelect={onSelect} />
          {hidden > 0 && (
            <p className="cx-faint">
              {hidden} {hidden === 1 ? "call is" : "calls are"} hidden by the Symbols, Language or Tests filter.
            </p>
          )}
          <DisputedNote count={unconfirmed} direction={dir} />
          <ConfidenceLegend items={keptEdges(branches)} />
          {tree.data.truncated && (
            <p className="cx-empty">
              The tree is cut off here. Lower the depth or raise the confidence to see all of it.
            </p>
          )}
        </>
      )}
    </div>
  );
}
