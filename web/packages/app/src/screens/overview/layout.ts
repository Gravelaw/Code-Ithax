// A small layered layout for the module graph: dependencies point left to right, each node in the
// column after the longest chain that reaches it. Cycles are broken at the edge that closes them,
// which is then drawn backwards. No layout library: the graph is folders or files, not symbols.

export type ModNode = { id: string; files: number; symbols: number; external_in: number; external_out: number };
export type ModEdge = { src: string; dst: string; kind: string; count: number };
export type Placed = ModNode & { x: number; y: number; rank: number };
export type Link = { src: string; dst: string; count: number; kinds: string[]; back: boolean };

export const BOX = { w: 200, h: 48, colGap: 96, rowGap: 16 };

/** Merges the per-kind edges between the same two nodes and drops self-links. */
export function mergeEdges(edges: ModEdge[]): Omit<Link, "back">[] {
  const byPair = new Map<string, Omit<Link, "back">>();
  for (const e of edges) {
    if (e.src === e.dst) continue;
    const key = `${e.src}\u0000${e.dst}`;
    const link = byPair.get(key) ?? { src: e.src, dst: e.dst, count: 0, kinds: [] };
    link.count += e.count;
    if (!link.kinds.includes(e.kind)) link.kinds.push(e.kind);
    byPair.set(key, link);
  }
  return [...byPair.values()];
}

export function layout(
  nodes: ModNode[],
  edges: ModEdge[],
): { placed: Placed[]; links: Link[]; width: number; height: number } {
  const ids = new Set(nodes.map((n) => n.id));
  const merged = mergeEdges(edges).filter((l) => ids.has(l.src) && ids.has(l.dst));
  const out = new Map<string, string[]>();
  for (const l of merged) out.set(l.src, [...(out.get(l.src) ?? []), l.dst]);

  // Depth-first search in id order marks the edges that close a cycle (back edges).
  const state = new Map<string, "open" | "done">();
  const back = new Set<string>();
  const visit = (id: string) => {
    state.set(id, "open");
    for (const next of [...(out.get(id) ?? [])].sort()) {
      if (state.get(next) === "open") back.add(`${id}\u0000${next}`);
      else if (!state.has(next)) visit(next);
    }
    state.set(id, "done");
  };
  for (const id of [...ids].sort()) if (!state.has(id)) visit(id);

  // Longest path from a source over the forward edges gives each node its column. The forward edges
  // form a DAG, so one pass in topological order (Kahn) is enough: linear in nodes and edges.
  const rank = new Map<string, number>([...ids].map((id) => [id, 0]));
  const forward = merged.filter((l) => !back.has(`${l.src}\u0000${l.dst}`));
  const next = new Map<string, string[]>();
  const indegree = new Map<string, number>([...ids].map((id) => [id, 0]));
  for (const l of forward) {
    next.set(l.src, [...(next.get(l.src) ?? []), l.dst]);
    indegree.set(l.dst, (indegree.get(l.dst) ?? 0) + 1);
  }
  const ready = [...ids].filter((id) => indegree.get(id) === 0);
  while (ready.length > 0) {
    const id = ready.pop() as string;
    const r = (rank.get(id) ?? 0) + 1;
    for (const dst of next.get(id) ?? []) {
      if (r > (rank.get(dst) ?? 0)) rank.set(dst, r);
      const left = (indegree.get(dst) ?? 0) - 1;
      indegree.set(dst, left);
      if (left === 0) ready.push(dst);
    }
  }

  const columns = new Map<number, ModNode[]>();
  for (const n of nodes) {
    const r = rank.get(n.id) ?? 0;
    columns.set(r, [...(columns.get(r) ?? []), n]);
  }
  const placed: Placed[] = [];
  let tallest = 0;
  for (const [r, col] of columns) {
    col.sort((a, b) => a.id.localeCompare(b.id));
    col.forEach((n, i) => {
      placed.push({ ...n, rank: r, x: r * (BOX.w + BOX.colGap), y: i * (BOX.h + BOX.rowGap) });
    });
    tallest = Math.max(tallest, col.length);
  }
  const ranks = columns.size === 0 ? 0 : Math.max(...columns.keys()) + 1;
  return {
    placed,
    links: merged.map((l) => ({ ...l, back: back.has(`${l.src}\u0000${l.dst}`) })),
    width: Math.max(0, ranks * (BOX.w + BOX.colGap) - BOX.colGap),
    height: Math.max(0, tallest * (BOX.h + BOX.rowGap) - BOX.rowGap),
  };
}
