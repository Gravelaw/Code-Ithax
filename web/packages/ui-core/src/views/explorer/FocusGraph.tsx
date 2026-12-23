import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { motionMs } from "../../motion.ts";
import { type Bookmark, BookmarkMark, bookmarkWords, useBookmarkMarks } from "../bookmarks/BookmarkParts.tsx";
import { GraphExport } from "../GraphExport.tsx";
import { type Spot, useGlide } from "../glide.ts";
import { type Mark, markWords, NoteMark, useNoteMarks } from "../notes/marks.tsx";
import { ScrollCanvas } from "../ScrollCanvas.tsx";
import { Segmented } from "../Segmented.tsx";
import { accent, StyleLabel, useNodeStyles } from "../styles/NodeStyles.tsx";
import { num, plural } from "../words.ts";
import { DisputedNote, useHiddenCalls } from "./disputed.tsx";
import { CONFIDENCE_MARK, ConfidenceLegend, Evidence, RESOLVER_WORDS } from "./Evidence.tsx";
import { disputedParam, type Filters, kindsParam, listNarrowed, showsSymbol } from "./FocusFilters.tsx";
import { type Anchor, boxKey, classKey, collapse, layout, SIZE } from "./focus/layout.ts";

type Focus = components["schemas"]["FocusGraphOut"];
type Hops = "1" | "2" | "3";
const PAD = 24;
/** A path that fits the box header (about 27 mono characters at 12px), keeping its end in view. */
export function fitPath(path: string, room = 27): string {
  return path.length <= room ? path : `…${path.slice(path.length - room + 1)}`;
}
/** Where to scroll so that a part at `at`, `size` long, is in view: as it is when it already is, else with the
 * part in the middle. */
export function scrollFor(scroll: number, room: number, at: number, size: number): number {
  if (at >= scroll && at + size <= scroll + room) return scroll;
  return Math.max(0, at + size / 2 - room / 2);
}
/** The focus graph after the Symbols, Language and Tests filters, which the client applies: the server walks
 * every kind of symbol. The symbol in focus always stays. `hidden` counts every symbol the filters
 * took out of the drawing, including those whose only link ran through a hidden one. */
export function filterFocus(f: Focus, filters: Filters) {
  const nodes = f.nodes.filter((n) => n.id === f.root || showsSymbol(filters, n.kind, n.id));
  const kept = new Set(nodes.map((n) => n.id));
  const edges = f.edges.filter((e) => kept.has(e.src) && kept.has(e.dst));
  const drawn = layout(f.root, nodes, edges);
  const unfiltered = nodes.length === f.nodes.length ? drawn : layout(f.root, f.nodes, f.edges);
  return { edges, drawn, hidden: unfiltered.placed.length - drawn.placed.length };
}

type DrawnEdge = Focus["edges"][number];

/** The lines to draw once file boxes fold: each edge goes between its ends' anchors; edges inside one
 * folded box are not drawn, and edges that now share both ends and a kind become one line, counted.
 * The line keeps the weakest confidence among those it stands for, so a mark is never lost. */
export function foldLines(edges: DrawnEdge[], anchors: Map<string, Anchor>) {
  const rank: Record<string, number> = { low: 0, medium: 1, high: 2 };
  const lines = new Map<string, { edge: DrawnEdge; a: Anchor; b: Anchor; count: number; disputed: number }>();
  for (const e of edges) {
    const a = anchors.get(e.src);
    const b = anchors.get(e.dst);
    if (!a || !b || (a.box && a.box === b.box)) continue;
    const key = `${a.box ?? e.src}>${b.box ?? e.dst}:${e.kind}`;
    const seen = lines.get(key);
    if (!seen) lines.set(key, { edge: e, a, b, count: 1, disputed: e.disputed ? 1 : 0 });
    else {
      seen.count += 1;
      if (e.disputed) seen.disputed += 1;
      if ((rank[e.confidence] ?? 0) < (rank[seen.edge.confidence] ?? 0)) seen.edge = e;
    }
  }
  return [...lines.values()];
}

/** The path of a line from one anchor to another: from the right edge of its start to the left edge of
 * its end, or the other way for a line going left; between two symbols in one column it loops out to
 * the right, whatever their indent (rows of a class box sit further in). */
export function edgePath(a: Anchor, b: Anchor): { d: string; mid: { x: number; y: number } } {
  const same = a.column === b.column;
  const forward = same || a.x <= b.x;
  const x1 = forward ? a.x + a.w : a.x;
  const x2 = same ? b.x + b.w : forward ? b.x : b.x + b.w;
  const y1 = a.y + SIZE.row / 2 - 2;
  const y2 = b.y + SIZE.row / 2 - 2;
  if (same) {
    const out = Math.max(x1, x2) + 40;
    const d = `M${x1} ${y1} C${out} ${y1}, ${out} ${y2}, ${x2} ${y2}`;
    return { d, mid: { x: (Math.max(x1, x2) + out) / 2 + 8, y: (y1 + y2) / 2 } };
  }
  const d = `M${x1} ${y1} C${x1 + (forward ? 50 : -50)} ${y1}, ${x2 + (forward ? -50 : 50)} ${y2}, ${x2} ${y2}`;
  return { d, mid: { x: (x1 + x2) / 2, y: (y1 + y2) / 2 } };
}

// Drawn per kind: line style and end marker (design/system/components/GraphEdge/README.md). Kinds the
// table draws alike share a style.
const STYLE: Record<string, string> = {
  calls: "calls",
  reads: "reads",
  writes: "writes",
  references: "references",
  tests: "tests",
  covers: "tests",
  inherits: "inherits",
  overrides: "inherits",
  imports: "imports",
};
const MARKER: Record<string, string | undefined> = {
  calls: "cx-mk-arrow",
  reads: "cx-mk-open-dot",
  writes: "cx-mk-dot",
  tests: "cx-mk-bar",
  inherits: "cx-mk-triangle",
  imports: "cx-mk-open-arrow",
};

/** The neighbourhood of one symbol (VIEW-02): what reaches it on the left, what it reaches on the
 * right, each symbol inside its file's box, with a table of the same edges. Clicking a symbol
 * focuses it (ADR-28). */
export function FocusGraph({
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
  const marks = useNoteMarks(ws);
  const styles = useNodeStyles(ws);
  const bookmarks = useBookmarkMarks(ws);
  const [hops, setHops] = useState<Hops>("1"); // Screens.md: the focus graph opens at 1 step
  const [asTable, setAsTable] = useState(false);
  const disputedIn = useHiddenCalls(ws, id, filters, "in");
  const disputedOut = useHiddenCalls(ws, id, filters, "out");
  const kinds = kindsParam(filters.kinds);
  const focus = useQuery({
    queryKey: ["focus", ws, id, hops, kinds, filters.minConfidence, disputedParam(filters)],
    // The old picture stays until the new one is here, also when another symbol is focused, so that the symbols
    // both show can glide to their new places. It is drawn around its own symbol (`f.root`), not `id`.
    placeholderData: (previous, query) => (query?.queryKey[1] === ws ? previous : undefined),
    queryFn: async (): Promise<Focus> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/graph/focus", {
            params: {
              path: { ws },
              query: {
                id,
                hops: Number(hops),
                min_confidence: filters.minConfidence,
                ...(kinds ? { kinds } : {}),
                ...disputedParam(filters),
              },
            },
          })
        ).data,
      ),
  });
  const f = focus.data;
  const root = f?.root ?? id;
  // Folded file boxes (VIEW-04, ADR-31), kept for the symbol in focus and dropped when another is, so
  // coming back to an earlier symbol starts with every box open too.
  const [fold, setFold] = useState<{ id: string; keys: Set<string> }>({ id: root, keys: new Set() });
  if (fold.id !== root) setFold({ id: root, keys: new Set() });
  const folded = fold.id === root ? fold.keys : new Set<string>();
  const toggle = (key: string) => {
    const keys = new Set(folded);
    if (keys.has(key)) keys.delete(key);
    else keys.add(key);
    setFold({ id: root, keys });
  };
  const shown = f ? filterFocus(f, filters) : undefined;
  const drawn = shown?.drawn;
  const edges = shown?.edges ?? [];
  const hidden = shown?.hidden ?? 0;
  const at = new Map((drawn?.placed ?? []).map((p) => [p.id, p]));
  const names = new Map((f?.nodes ?? []).map((n) => [n.id, n.name]));
  const drawnEdges = edges.filter((e) => e.kind !== "contains" && at.has(e.src) && at.has(e.dst));
  const still = drawn && f ? collapse(f.root, drawn, folded) : undefined;
  const spots = new Map<string, Spot>();
  for (const b of still?.boxes ?? []) spots.set(`box ${boxKey(b)}`, { x: b.x, y: b.y, w: SIZE.colW, h: b.h });
  for (const k of still?.classes ?? []) spots.set(`class ${classKey(k)}`, { x: k.x, y: k.y, w: SIZE.colW, h: k.h });
  for (const [n, a] of still?.anchors ?? []) spots.set(`symbol ${n}`, { x: a.x, y: a.y, w: a.w, h: SIZE.row });
  const glide = useGlide(spots, ws);
  const to = <T extends object>(part: T, key: string): T => ({ ...part, ...glide.spots.get(key) });
  // The view as it is drawn now: each part on its way to its place.
  const view = still && {
    ...still,
    boxes: still.boxes.map((b) => to(b, `box ${boxKey(b)}`)),
    classes: still.classes.map((k) => to(k, `class ${classKey(k)}`)),
    placed: still.placed.map((n) => to(n, `symbol ${n.id}`)),
    anchors: new Map([...still.anchors].map(([n, a]) => [n, to(a, `symbol ${n}`)])),
  };
  const come = (...keys: string[]) => {
    const opacity = glide.opacity(...keys);
    return opacity < 1 ? { opacity } : undefined;
  };
  // The symbol in focus is in view: a drawing scrolled for the last one can leave the next one outside.
  const section = useRef<HTMLElement>(null);
  const middle = still?.placed.find((n) => n.id === f?.root);
  const [mx, my] = [middle?.x, middle?.y];
  const shownRoot = useRef<string>(undefined);
  // biome-ignore lint/correctness/useExhaustiveDependencies: only when another symbol is in focus, not on a fold
  useLayoutEffect(() => {
    const box = section.current?.querySelector("figure");
    if (!box || mx === undefined || my === undefined || !f) return;
    const first = shownRoot.current === undefined;
    shownRoot.current = f.root;
    const left = scrollFor(box.scrollLeft, box.clientWidth, mx + PAD, SIZE.colW);
    const top = scrollFor(box.scrollTop, box.clientHeight, my + PAD, SIZE.row);
    if (left === box.scrollLeft && top === box.scrollTop) return;
    box.scrollTo?.({ left, top, behavior: first || motionMs("duration-graph") <= 0 ? "auto" : "smooth" });
  }, [f?.root, asTable, mx === undefined]);
  const lines = view ? foldLines(drawnEdges, view.anchors) : [];
  return (
    <section ref={section} className="cx-focus" aria-labelledby="cx-focus-title" aria-busy={root !== id}>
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
        <GraphExport
          ws={ws}
          query={{
            view: "focus",
            id,
            hops: Number(hops),
            min_confidence: filters.minConfidence,
            ...(kinds ? { kinds } : {}),
            ...disputedParam(filters),
          }}
        />
        {root !== id && <span className="cx-faint cx-wait">Loading.</span>}
      </div>
      {focus.isError && <p className="cx-empty">Could not load the focus graph. {focus.error.message}</p>}
      {/* These notes speak of the symbol in focus, so none while the picture is still the last one's. */}
      {f?.truncated && root === id && (
        <p className="cx-empty">
          {hops === "1"
            ? `This symbol has more direct links than can be shown; only the first ${num(f.nodes.length - 1)} linked symbols are drawn.`
            : `Only the ${num(f.nodes.length)} nearest symbols are shown. Choose fewer steps to see all of the nearest ones.`}
        </p>
      )}
      {hidden > 0 && root === id && (
        <p className="cx-faint">
          {plural(hidden, "linked symbol is", "linked symbols are")} hidden by the Symbols, Language or Tests filter.
        </p>
      )}
      {drawn && root === id && drawnEdges.length === 0 && (
        <p className="cx-empty">
          {listNarrowed(filters) || hidden > 0
            ? "No links match these filters. Clear filters to see them all."
            : disputedIn + disputedOut > 0
              ? "No confirmed link to this symbol."
              : "Nothing calls, reads or tests this symbol."}
        </p>
      )}
      {drawn && root === id && <DisputedNote count={disputedIn} direction="in" />}
      {drawn && root === id && <DisputedNote count={disputedOut} direction="out" />}
      {drawn && drawnEdges.length > 0 && !asTable && (
        <ScrollCanvas label="Focus graph: callers on the left, callees on the right" margin={PAD}>
          <svg width={drawn.width + PAD * 2} height={(view?.height ?? drawn.height) + PAD * 2}>
            <title>{`${plural(drawn.placed.length, "symbol")} and ${plural(drawnEdges.length, "link")}; the table view lists them`}</title>
            <defs>
              {/* End markers from the edge table; ids are per kind, drawn in the edge colour. */}
              <marker
                id="cx-mk-arrow"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
              </marker>
              <marker
                id="cx-mk-open-arrow"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8" className="cx-mk-open" />
              </marker>
              <marker
                id="cx-mk-triangle"
                viewBox="0 0 10 10"
                refX="9"
                refY="5"
                markerWidth="9"
                markerHeight="9"
                orient="auto"
              >
                <path d="M1 1 L9 5 L1 9 z" className="cx-mk-open" />
              </marker>
              <marker id="cx-mk-dot" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="6" markerHeight="6">
                <circle cx="4" cy="4" r="3" className="cx-mk" />
              </marker>
              <marker id="cx-mk-open-dot" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="6" markerHeight="6">
                <circle cx="4" cy="4" r="3" className="cx-mk-open" />
              </marker>
              <marker
                id="cx-mk-bar"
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
              {(view?.boxes ?? []).map((b) => (
                <g key={boxKey(b)} style={come(`box ${boxKey(b)}`)}>
                  <rect x={b.x} y={b.y} width={SIZE.colW} height={b.h} rx={8} className="cx-filebox" />
                  <text x={b.x + SIZE.pad} y={b.y + 18} className="cx-filebox-path">
                    <title>{b.path}</title>
                    {b.folded ? `${fitPath(b.path, 17)} · ${num(b.nodes.length)}` : fitPath(b.path, 24)}
                  </text>
                  {!b.nodes.includes(f?.root ?? "") && (
                    <foreignObject x={b.x + SIZE.colW - 30} y={b.y + 4} width={24} height={20}>
                      <button
                        type="button"
                        className="cx-fold"
                        aria-expanded={!b.folded}
                        aria-label={`${b.folded ? "Expand" : "Collapse"} ${b.path} (${plural(b.nodes.length, "symbol")})`}
                        onClick={() => toggle(boxKey(b))}
                      >
                        {b.folded ? "+" : "−"}
                      </button>
                    </foreignObject>
                  )}
                </g>
              ))}
              {(view?.classes ?? [])
                .filter((k) => !view?.boxes.some((b) => b.folded && b.column === k.column && b.path === k.path))
                .map((k) => {
                  const n = `${plural(k.nodes.length, "symbol")}`;
                  return (
                    <g key={classKey(k)} style={come(`class ${classKey(k)}`)}>
                      <rect
                        x={k.x}
                        y={k.y}
                        width={SIZE.colW - SIZE.pad * 2}
                        height={k.h - 2}
                        rx={6}
                        className="cx-classbox"
                      />
                      <text x={k.x + SIZE.pad} y={k.y + 16} className="cx-filebox-path">
                        <title>{k.label}</title>
                        {k.folded ? `${fitPath(k.label, 15)} · ${num(k.nodes.length)}` : fitPath(k.label, 21)}
                      </text>
                      {!k.nodes.includes(f?.root ?? "") && (
                        <foreignObject x={k.x + SIZE.colW - SIZE.pad * 2 - 28} y={k.y + 2} width={24} height={20}>
                          <button
                            type="button"
                            className="cx-fold"
                            aria-expanded={!k.folded}
                            aria-label={`${k.folded ? "Expand" : "Collapse"} ${k.label} in ${k.path} (${n})`}
                            onClick={() => toggle(classKey(k))}
                          >
                            {k.folded ? "+" : "−"}
                          </button>
                        </foreignObject>
                      )}
                    </g>
                  );
                })}
              {lines.map(({ edge: e, a, b, count, disputed }) => {
                const { d, mid } = edgePath(a, b);
                const kind = STYLE[e.kind] ?? "references";
                const hot = e.src === f?.root || e.dst === f?.root;
                const mark = CONFIDENCE_MARK[e.confidence];
                return (
                  <g
                    key={`${a.box ?? e.src}>${b.box ?? e.dst}:${e.kind}`}
                    style={come(`symbol ${e.src}`, `symbol ${e.dst}`)}
                  >
                    <path
                      d={d}
                      className={`cx-fedge cx-fedge-${kind}${hot ? " cx-fedge-sel" : ""}${e.confidence === "low" ? " cx-fedge-low" : ""}${disputed === count ? " cx-fedge-disputed" : ""}`}
                      markerEnd={MARKER[kind] ? `url(#${MARKER[kind]})` : undefined}
                      data-kind={kind}
                    >
                      <title>
                        {count > 1
                          ? `${num(count)} ${e.kind} links between ${a.box ? "a folded box" : names.get(e.src)} and ${b.box ? "a folded box" : names.get(e.dst)} · weakest: ${e.confidence}${disputed ? ` · ${num(disputed)} disputed` : ""}`
                          : `${names.get(e.src)} ${e.kind} ${names.get(e.dst)}${e.line ? ` at line ${e.line}` : ""} · ${RESOLVER_WORDS[e.resolver] ?? e.resolver} · ${e.confidence}${e.disputed ? " · disputed" : ""}`}
                      </title>
                    </path>
                    {mark && (
                      <g>
                        <text x={mid.x} y={mid.y - 4} className="cx-fedge-mark">
                          {mark}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
              {(view?.placed ?? []).map((n) => (
                <foreignObject
                  key={n.id}
                  x={n.x}
                  y={n.y}
                  width={n.w}
                  height={SIZE.row - 4}
                  style={come(`symbol ${n.id}`)}
                >
                  <button
                    type="button"
                    // The one just picked is marked at once, while its own picture loads.
                    className={n.id === f?.root || n.id === id ? "cx-fnode cx-fnode-root" : "cx-fnode"}
                    // What it shows, in that order, its icons in words, then the file (2.5.3, label in name).
                    aria-label={`${[
                      n.kind,
                      n.name,
                      styles.get(n.id)?.label,
                      marks.symbols.has(n.id) && markWords(marks.symbols.get(n.id) as Mark),
                      bookmarks.has(n.id) && bookmarkWords(bookmarks.get(n.id) as Bookmark),
                    ]
                      .filter(Boolean)
                      .join(" ")} in ${n.path}${n.id === f?.root ? " (in focus)" : ""}`}
                    aria-current={n.id === f?.root ? "true" : undefined}
                    title={styles.get(n.id)?.tooltip || n.id}
                    style={accent(styles.get(n.id))}
                    // Also the last symbol, while the one picked by mistake loads.
                    onClick={() => n.id !== id && onSelect(n.id)}
                  >
                    <span className="cx-kind-tag">{n.kind}</span>{" "}
                    <span className="cx-mono cx-fnode-name">{n.name}</span> <StyleLabel style={styles.get(n.id)} />{" "}
                    <NoteMark mark={marks.symbols.get(n.id)} /> <BookmarkMark mark={bookmarks.get(n.id)} />
                  </button>
                </foreignObject>
              ))}
            </g>
          </svg>
        </ScrollCanvas>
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
                  <Evidence confidence={e.confidence} resolver={e.resolver} disputed={e.disputed} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {drawn && <ConfidenceLegend items={asTable ? drawnEdges : lines.map((l) => l.edge)} />}
    </section>
  );
}
