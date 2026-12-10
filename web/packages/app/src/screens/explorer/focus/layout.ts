// Layout for the Focus graph (VIEW-02, ADR-28): the selected symbol in the middle column, what reaches
// it in columns to the left (callers, then their callers) and what it reaches to the right (callees,
// then theirs). Inside a column, symbols are grouped in boxes by the file they live in, so where a
// symbol lives is always visible (design: UI Mockups, "Graph zoom levels", level 3).

export type FocusNode = { id: string; name: string; kind: string; path: string; hop: number };
export type FocusEdge = { src: string; dst: string; kind: string; confidence: string; resolver: string };

export type FileBox = { path: string; column: number; x: number; y: number; h: number; nodes: string[] };
export type PlacedNode = FocusNode & { column: number; x: number; y: number };

export const SIZE = { colW: 220, colGap: 72, head: 28, row: 32, boxGap: 16, pad: 8 };

/** Signed column of each symbol: negative for symbols that reach the focus, positive for those it
 * reaches, by distance (the nearer side, and the callee side on a tie). The server walks edges both
 * ways at every step, so it also sends symbols with no directed path to or from the focus, such as
 * another caller of a callee: each of those goes one column beside the placed symbol it is linked to,
 * left of it if it calls that symbol and right if it is called (breadth first, so the nearest link
 * decides). Symbols linked to nothing placed are left out. */
export function columns(focus: string, edges: FocusEdge[]): Map<string, number> {
  const out = new Map<string, string[]>();
  const into = new Map<string, string[]>();
  for (const e of edges) {
    if (e.src === e.dst) continue;
    out.set(e.src, [...(out.get(e.src) ?? []), e.dst]);
    into.set(e.dst, [...(into.get(e.dst) ?? []), e.src]);
  }
  const walk = (next: Map<string, string[]>) => {
    const dist = new Map<string, number>([[focus, 0]]);
    let frontier = [focus];
    while (frontier.length > 0) {
      const after: string[] = [];
      for (const id of frontier)
        for (const n of next.get(id) ?? [])
          if (!dist.has(n)) {
            dist.set(n, (dist.get(id) ?? 0) + 1);
            after.push(n);
          }
      frontier = after;
    }
    return dist;
  };
  const ahead = walk(out);
  const behind = walk(into);
  const col = new Map<string, number>([[focus, 0]]);
  for (const id of new Set([...ahead.keys(), ...behind.keys()])) {
    if (id === focus) continue;
    const a = ahead.get(id);
    const b = behind.get(id);
    col.set(id, a !== undefined && (b === undefined || a <= b) ? a : -(b as number));
  }
  // The rest, outward from what is placed, in order of distance from the focus.
  let frontier = [...col.keys()].sort((x, y) => Math.abs(col.get(x) ?? 0) - Math.abs(col.get(y) ?? 0));
  while (frontier.length > 0) {
    const after: string[] = [];
    for (const id of frontier) {
      const c = col.get(id) ?? 0;
      for (const n of [...(out.get(id) ?? [])].sort())
        if (!col.has(n)) {
          col.set(n, c + 1);
          after.push(n);
        }
      for (const n of [...(into.get(id) ?? [])].sort())
        if (!col.has(n)) {
          col.set(n, c - 1);
          after.push(n);
        }
    }
    frontier = after;
  }
  return col;
}

/** Places file boxes in their columns and symbols in rows inside them. Columns run from the most
 * negative to the most positive; files and symbols are sorted by name so the picture is stable. */
export function layout(
  focus: string,
  nodes: FocusNode[],
  edges: FocusEdge[],
): { boxes: FileBox[]; placed: PlacedNode[]; width: number; height: number } {
  const ids = new Set(nodes.map((n) => n.id));
  const col = columns(
    focus,
    edges.filter((e) => ids.has(e.src) && ids.has(e.dst)),
  );
  const byCol = new Map<number, Map<string, FocusNode[]>>();
  for (const n of nodes) {
    const c = col.get(n.id);
    if (c === undefined) continue;
    const files = byCol.get(c) ?? new Map<string, FocusNode[]>();
    files.set(n.path, [...(files.get(n.path) ?? []), n]);
    byCol.set(c, files);
  }
  const keys = [...byCol.keys()].sort((a, b) => a - b);
  const first = keys[0] ?? 0;
  const boxes: FileBox[] = [];
  const placed: PlacedNode[] = [];
  let height = 0;
  for (const c of keys) {
    const x = (c - first) * (SIZE.colW + SIZE.colGap);
    let y = 0;
    const files = [...(byCol.get(c) ?? new Map<string, FocusNode[]>()).entries()].sort(([a], [b]) =>
      a.localeCompare(b),
    );
    for (const [path, members] of files) {
      members.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
      const h = SIZE.head + members.length * SIZE.row + SIZE.pad;
      boxes.push({ path, column: c, x, y, h, nodes: members.map((m) => m.id) });
      members.forEach((m, i) => {
        placed.push({ ...m, column: c, x: x + SIZE.pad, y: y + SIZE.head + i * SIZE.row });
      });
      y += h + SIZE.boxGap;
    }
    height = Math.max(height, y - SIZE.boxGap);
  }
  const width = keys.length === 0 ? 0 : keys.length * (SIZE.colW + SIZE.colGap) - SIZE.colGap;
  return { boxes, placed, width, height: Math.max(0, height) };
}

/** Where an edge meets a symbol: its own row, or the header of the file box it is folded into. */
export type Anchor = { x: number; y: number; box?: string };

/** The key of a file box: a file can have a box in more than one column. */
export const boxKey = (b: FileBox) => `${b.column}:${b.path}`;

/** Folds the file boxes named in `collapsed` to their header (VIEW-04, ADR-31). The box holding the
 * focus never folds. Boxes below a folded one in its column move up, symbols in a folded box are not
 * drawn, and every symbol gets an anchor: its row, or the folded box's header, where its edges meet. */
export function collapse(
  focus: string,
  drawn: { boxes: FileBox[]; placed: PlacedNode[]; width: number; height: number },
  collapsed: Set<string>,
): { boxes: (FileBox & { folded: boolean })[]; placed: PlacedNode[]; anchors: Map<string, Anchor>; height: number } {
  const folded = (b: FileBox) => collapsed.has(boxKey(b)) && !b.nodes.includes(focus);
  const shift = new Map<string, number>(); // box key: how far it moves up
  const lift = new Map<number, number>(); // column: total height folded away so far
  const boxes = drawn.boxes.map((b) => {
    const up = lift.get(b.column) ?? 0;
    shift.set(boxKey(b), up);
    const f = folded(b);
    const h = f ? SIZE.head + SIZE.pad : b.h;
    lift.set(b.column, up + (b.h - h));
    return { ...b, y: b.y - up, h, folded: f };
  });
  const byNode = new Map<string, FileBox & { folded: boolean }>();
  for (const b of boxes) for (const id of b.nodes) byNode.set(`${b.column}:${id}`, b);
  const anchors = new Map<string, Anchor>();
  const placed: PlacedNode[] = [];
  for (const p of drawn.placed) {
    const b = byNode.get(`${p.column}:${p.id}`);
    if (b?.folded) {
      anchors.set(p.id, { x: b.x + SIZE.pad, y: b.y + 4, box: boxKey(b) });
      continue;
    }
    const y = p.y - (b ? (shift.get(boxKey(b)) ?? 0) : 0);
    anchors.set(p.id, { x: p.x, y });
    placed.push({ ...p, y });
  }
  const height = Math.max(0, ...boxes.map((b) => b.y + b.h));
  return { boxes, placed, anchors, height };
}
