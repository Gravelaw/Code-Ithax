// Layout for the Focus graph (VIEW-02, ADR-28): the selected symbol in the middle column, what reaches
// it in columns to the left (callers, then their callers) and what it reaches to the right (callees,
// then theirs). Inside a column, symbols are grouped in boxes by the file they live in, so where a
// symbol lives is always visible (design: UI Mockups, "Graph zoom levels", level 3). Inside a file box,
// members of a class (or namespace, or function) sit in a box of their own under its name (ADR-31).

export type FocusNode = { id: string; name: string; kind: string; path: string; parent?: string | null; hop: number };
export type FocusEdge = { src: string; dst: string; kind: string; confidence: string; resolver: string };

export type FileBox = { path: string; column: number; x: number; y: number; h: number; nodes: string[] };
/** The members of one parent (class, namespace or function) inside a file box. */
export type ClassBox = {
  parent: string;
  label: string;
  path: string;
  column: number;
  x: number;
  y: number;
  h: number;
  nodes: string[];
};
export type PlacedNode = FocusNode & { column: number; x: number; y: number; w: number };

export const SIZE = { colW: 220, colGap: 72, head: 28, sub: 24, row: 32, boxGap: 16, pad: 8 };

/** Labels for the parents in one file box: the qualified name, and where two share it (C++ overloads),
 * the overload tag too, so their boxes can be told apart. */
export function distinctLabels(parents: string[]): { parent: string; label: string }[] {
  const named = parents.map((parent) => ({ parent, label: parentLabel(parent) }));
  const seen = new Map<string, number>();
  for (const { label } of named) seen.set(label, (seen.get(label) ?? 0) + 1);
  return named.map(({ parent, label }) => {
    if ((seen.get(label) ?? 0) < 2) return { parent, label };
    const qual = parent.slice(parent.indexOf(":", parent.indexOf(":") + 1) + 1).split("/")[0] ?? "";
    const tag = qual.includes("#") ? qual.slice(qual.indexOf("#") + 1) : "";
    // The tag is a hash of the parameter types (core/ids.py), not a parameter list, so it is not
    // written like one.
    return { parent, label: tag ? `${label} · ${tag}` : label };
  });
}

/** A parent's name as a person reads it: the qualified name from its id (`lang:path:qualname#tag/blocks`,
 * core/ids.py), unescaped, without the language, file, C++ overload tag or block path. */
export function parentLabel(parent: string): string {
  const first = parent.indexOf(":");
  const second = parent.indexOf(":", first + 1);
  if (first < 0 || second < 0) return parent;
  const qual =
    parent
      .slice(second + 1)
      .split("/")[0]
      ?.split("#")[0] ?? "";
  return qual.replace(/%([0-9A-Fa-f]{2})/g, (_, hex: string) => String.fromCharCode(Number.parseInt(hex, 16)));
}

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

export type Drawn = { boxes: FileBox[]; classes: ClassBox[]; placed: PlacedNode[]; width: number; height: number };

/** Places file boxes in their columns and symbols in rows inside them: top-level symbols first, then
 * one box per parent for the members of a class, namespace or function. Columns run from the most
 * negative to the most positive; files, parents and symbols are sorted by name so the picture is
 * stable. */
export function layout(focus: string, nodes: FocusNode[], edges: FocusEdge[]): Drawn {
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
  const classes: ClassBox[] = [];
  const placed: PlacedNode[] = [];
  const byName = (a: FocusNode, b: FocusNode) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id);
  let height = 0;
  for (const c of keys) {
    const x = (c - first) * (SIZE.colW + SIZE.colGap);
    let y = 0;
    const files = [...(byCol.get(c) ?? new Map<string, FocusNode[]>()).entries()].sort(([a], [b]) =>
      a.localeCompare(b),
    );
    for (const [path, members] of files) {
      // What stands in the file itself needs no box of its own: its file box says where it is.
      const inner = (m: FocusNode) => (m.parent?.endsWith(":<module>") ? undefined : m.parent);
      const top = members.filter((m) => !inner(m)).sort(byName);
      const groups = new Map<string, FocusNode[]>();
      for (const m of members) if (m.parent && inner(m)) groups.set(m.parent, [...(groups.get(m.parent) ?? []), m]);
      let row = y + SIZE.head;
      const ids: string[] = [];
      for (const m of top) {
        placed.push({ ...m, column: c, x: x + SIZE.pad, y: row, w: SIZE.colW - SIZE.pad * 2 });
        ids.push(m.id);
        row += SIZE.row;
      }
      const parents = distinctLabels([...groups.keys()]).sort(
        (a, b) => a.label.localeCompare(b.label) || a.parent.localeCompare(b.parent),
      );
      for (const { parent, label } of parents) {
        const inner = (groups.get(parent) ?? []).sort(byName);
        const start = row;
        row += SIZE.sub;
        for (const m of inner) {
          placed.push({ ...m, column: c, x: x + SIZE.pad * 2, y: row, w: SIZE.colW - SIZE.pad * 4 });
          ids.push(m.id);
          row += SIZE.row;
        }
        row += SIZE.pad / 2;
        classes.push({
          parent,
          label,
          path,
          column: c,
          x: x + SIZE.pad,
          y: start,
          h: row - start,
          nodes: inner.map((m) => m.id),
        });
      }
      const h = row - y + SIZE.pad;
      boxes.push({ path, column: c, x, y, h, nodes: ids });
      y += h + SIZE.boxGap;
    }
    height = Math.max(height, y - SIZE.boxGap);
  }
  const width = keys.length === 0 ? 0 : keys.length * (SIZE.colW + SIZE.colGap) - SIZE.colGap;
  return { boxes, classes, placed, width, height: Math.max(0, height) };
}

/** Where an edge meets a symbol: its own row, or the header of the file box it is folded into. */
export type Anchor = { x: number; y: number; w: number; column: number; box?: string };

/** The key of a file box: a file can have a box in more than one column. */
export const boxKey = (b: FileBox) => `${b.column}:${b.path}`;
/** The key of a class box: its file box's key and its parent. */
export const classKey = (b: ClassBox) => `${b.column}:${b.path}#${b.parent}`;

export type FoldedFile = FileBox & { folded: boolean };
export type FoldedClass = ClassBox & { folded: boolean };

/** Folds the file and class boxes named in `collapsed` to their header (VIEW-04, ADR-31). A box that
 * holds the focus never folds. Boxes and rows below a folded one move up, symbols in a folded box are
 * not drawn, and every symbol gets an anchor: its row, or the header of the outermost folded box it is
 * in, where its edges meet. Class boxes inside a folded file box are not drawn. */
export function collapse(
  focus: string,
  drawn: Drawn,
  collapsed: Set<string>,
): { boxes: FoldedFile[]; classes: FoldedClass[]; placed: PlacedNode[]; anchors: Map<string, Anchor>; height: number } {
  const holdsFocus = (nodes: string[]) => nodes.includes(focus);
  const lift = new Map<number, number>(); // column: total height folded away so far
  const boxes: FoldedFile[] = [];
  const classes: FoldedClass[] = [];
  const anchors = new Map<string, Anchor>();
  const placed: PlacedNode[] = [];
  const rows = new Map<string, PlacedNode>();
  for (const p of drawn.placed) rows.set(`${p.column}:${p.id}`, p);
  for (const b of drawn.boxes) {
    const up = lift.get(b.column) ?? 0;
    const key = boxKey(b);
    const inside = drawn.classes.filter((k) => k.column === b.column && k.path === b.path);
    if (collapsed.has(key) && !holdsFocus(b.nodes)) {
      const h = SIZE.head + SIZE.pad;
      boxes.push({ ...b, y: b.y - up, h, folded: true });
      for (const id of b.nodes)
        anchors.set(id, {
          x: b.x + SIZE.pad,
          y: b.y - up + 4,
          w: SIZE.colW - SIZE.pad * 2,
          column: b.column,
          box: key,
        });
      lift.set(b.column, up + (b.h - h));
      continue;
    }
    let shrink = 0; // height folded away inside this box so far
    const moved = (id: string, by: number) => {
      const p = rows.get(`${b.column}:${id}`);
      if (!p) return;
      anchors.set(id, { x: p.x, y: p.y - by, w: p.w, column: p.column });
      placed.push({ ...p, y: p.y - by });
    };
    for (const id of b.nodes) if (!inside.some((k) => k.nodes.includes(id))) moved(id, up);
    for (const k of inside) {
      const ck = classKey(k);
      const y = k.y - up - shrink;
      if (collapsed.has(ck) && !holdsFocus(k.nodes)) {
        classes.push({ ...k, y, h: SIZE.sub, folded: true });
        for (const id of k.nodes)
          anchors.set(id, { x: k.x + SIZE.pad, y: y + 2, w: SIZE.colW - SIZE.pad * 4, column: k.column, box: ck });
        shrink += k.h - SIZE.sub;
      } else {
        classes.push({ ...k, y, folded: false });
        for (const id of k.nodes) moved(id, up + shrink);
      }
    }
    boxes.push({ ...b, y: b.y - up, h: b.h - shrink, folded: false });
    lift.set(b.column, up + shrink);
  }
  const height = Math.max(0, ...boxes.map((b) => b.y + b.h));
  return { boxes, classes, placed, anchors, height };
}
