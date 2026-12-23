// A small layered layout for the module graph: dependencies point left to right, each node in the
// column after the longest chain that reaches it. Cycles are broken at the edge that closes them,
// which is then drawn backwards. No layout library: the graph is folders or files, not symbols.
// Tests, generated files and sample projects are laid out the same way in a band of their own under the
// code: mostly they use the code and it does not use them, so they would fill the first column.

export type ModNode = {
  id: string;
  files: number;
  symbols: number;
  external_in: number;
  external_out: number;
  aside?: boolean | null;
};
export type ModEdge = { src: string; dst: string; kind: string; count: number };
export type Placed = ModNode & { x: number; y: number; rank: number };
export type Link = { src: string; dst: string; count: number; kinds: string[]; back: boolean };

export const BOX = { w: 200, h: 48, colGap: 96, rowGap: 16, bandGap: 56 };

/** How far a line's curve reaches out from the boxes it joins. */
export const BEND = 60;

/** What the band under the code holds. */
export const ASIDE = "Tests, generated files and fixtures";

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

type Drawn = { placed: Placed[]; links: Link[]; width: number; height: number };

/** The whole drawing. `asideAt` is where the band of tests, generated files and samples starts, when there
 * is one and the project's own code is above it. */
export function layout(nodes: ModNode[], edges: ModEdge[]): Drawn & { asideAt?: number } {
  const merged = mergeEdges(edges);
  const own = nodes.filter((n) => !n.aside);
  if (own.length === 0 || own.length === nodes.length) return band(nodes, merged);
  const code = band(own, merged);
  const aside = band(
    nodes.filter((n) => n.aside),
    merged,
  );
  const asideAt = code.height + BOX.bandGap;
  const placed = [...code.placed, ...aside.placed.map((n) => ({ ...n, y: n.y + asideAt }))];
  const isAside = new Map(nodes.map((n) => [n.id, Boolean(n.aside)]));
  const across = merged.filter(
    (l) => isAside.has(l.src) && isAside.has(l.dst) && isAside.get(l.src) !== isAside.get(l.dst),
  );
  const x = new Map(placed.map((n) => [n.id, n.x]));
  // A line between two boxes of one column runs in the gap to its right, which the last column has not got.
  const beside = across.map((l) => (x.get(l.src) === x.get(l.dst) ? (x.get(l.src) ?? 0) + BOX.w + BEND : 0));
  return {
    placed,
    links: [...code.links, ...aside.links, ...across.map((l) => ({ ...l, back: false }))],
    width: Math.max(code.width, aside.width, ...beside),
    height: asideAt + aside.height,
    asideAt,
  };
}

/** The layers of these nodes, from the links between them. */
function band(nodes: ModNode[], links: Omit<Link, "back">[]): Drawn {
  const ids = new Set(nodes.map((n) => n.id));
  const merged = links.filter((l) => ids.has(l.src) && ids.has(l.dst));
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
