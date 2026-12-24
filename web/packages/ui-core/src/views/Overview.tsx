import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { type CSSProperties, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { among, useAddress } from "./address.ts";
import { type BookmarkCount, BookmarkCountMark, countBookmarks, useBookmarks } from "./bookmarks/BookmarkParts.tsx";
import { filtersLabel } from "./explorer/ExplorerToolbar.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { GraphExport } from "./GraphExport.tsx";
import { useGlide, useGlideNumber } from "./glide.ts";
import { NoCode } from "./NoCode.tsx";
import { type Mark, NoteMark, pathOf, useNoteMarks } from "./notes/marks.tsx";
import { BoxPanel } from "./overview/BoxPanel.tsx";
import { ClusterPanel } from "./overview/ClusterPanel.tsx";
import { DependencyTable } from "./overview/DependencyTable.tsx";
import { isHidden, useHidden } from "./overview/hidden.ts";
import { modulesKey } from "./overview/key.ts";
import { fitLabel } from "./overview/label.ts";
import { ASIDE, BOX, layout, type Placed } from "./overview/layout.ts";
import { LinkHead, linkPath } from "./overview/links.tsx";
import { markStep, markText, OVERLAYS, type OverlayKind, OverlayPanel, overlaySummary } from "./overview/Overlay.tsx";
import { arrive, endPassage, leave } from "./overview/passage.ts";
import { StartHere, useStartHere } from "./overview/StartHere.tsx";
import { fitZoom, MAX_ZOOM, MIN_ZOOM, stepZoom } from "./overview/zoom.ts";
import { Panes } from "./Panes.tsx";
import { SavedViews, useOpenedView } from "./SavedViews.tsx";
import { ScrollCanvas } from "./ScrollCanvas.tsx";
import { Segmented } from "./Segmented.tsx";
import { useTestsFound } from "./testsFound.ts";
import { num, plural } from "./words.ts";

type Level = "folder" | "file" | "cluster";
/** A module cluster opened from its box (ADPT-01): the view lists all its files, wherever they are, and
 * going back shows the clusters under the path it was opened from. */
export type OpenCluster = { id: string; name: string; from: string };
/** What the graph shows, kept when a box is opened so Back returns to it. */
type View = { prefix: string; level: Level; direct: boolean; cluster: OpenCluster | undefined };
type Confidence = "low" | "medium" | "high";
const LEVELS = ["folder", "file", "cluster"] as const;
const CONFIDENCES = ["low", "medium", "high"] as const;
/** What is shown, as the address keeps it (NAV-04): a path alone is a folder opened to its own files. */
export type OverviewSearch = {
  path?: string;
  level?: string;
  cluster?: OpenCluster;
  confidence?: string;
  mark?: string;
  table?: true;
};
const OWN = ["path", "level", "cluster"] as const;
const viewOf = (s: OverviewSearch): View => ({
  prefix: (s.path ?? "").replace(/^\/+|\/+$/g, ""),
  level: among(LEVELS, s.level, s.path === undefined ? "folder" : "file"),
  direct: s.path !== undefined && s.level === undefined,
  cluster: s.cluster,
});
const searchOf = (v: View): OverviewSearch => ({
  path: v.prefix || (v.direct ? "" : undefined),
  level: v.direct || (v.level === "folder" && !v.prefix) ? undefined : v.level,
  cluster: v.cluster,
});
/** Two views with one key show the same boxes (a cluster can be renamed while it is open). */
const keyOf = (v: View) => JSON.stringify([v.prefix, v.level, v.direct, v.cluster?.id]);
const PAD = 24;
/** A folder opened from its box lists its own files: up to the server cap, then filtered to direct children. */
const DIRECT_LIMIT = 2000;
/** The inspector opens for a picked box once a second click can no longer make it a double click: opening it
 * makes the drawing narrower, which could move the box from under the pointer. */
const SETTLE = 500;
/** Past this many dependencies the lines are drawn faint until a box is hovered or selected. */
const BUSY = 40;
/** Ctrl+wheel distance for one zoom step: one mouse-wheel notch (about 100), or a few pinch events. */
const WHEEL_STEP = 50;
/** In a larger drawing a zoom, and a line's look, change at once: each frame would take too long (NFR-04). */
const LIVELY = 300;

const route = getRouteApi("/overview");

/** The folder box of the files right in the project's folder, which the server calls ".". */
const ROOT = "project root";

/** A node's name under the current folder, so two "adapters" folders stay tell-apart. */
function relative(id: string, prefix: string) {
  return prefix && id.startsWith(`${prefix}/`) ? id.slice(prefix.length + 1) : id;
}

function edgeWidth(count: number) {
  return Math.min(1 + Math.log2(count), 6);
}

type Link = ReturnType<typeof layout>["links"][number];

/** How many times boxes and lines were drawn, for the test that a hover redraws only what changes. */
export const overviewDraws = { boxes: 0, lines: 0 };

/** One dependency line. Lines and boxes are memoised one by one, so pointing at a box redraws only the
 * lines whose look changes, not the 2,000 boxes and their lines at the cap (NFR-04: measured at 23 frames
 * per second before, by `scripts/overview_fps.mjs`). */
const EdgeLine = memo(function EdgeLine(props: {
  l: Link;
  a: Placed;
  b: Placed;
  hot: boolean;
  faint: boolean;
  /** Part of an import cycle, while those are marked (VIEW-07). */
  cycle: boolean;
  /** The names of its two boxes, for its tooltip. */
  from: string;
  to: string;
  /** Under 1 while a line to a new box comes in. */
  opacity: number;
}) {
  const { l, a, b, hot, faint, cycle } = props;
  overviewDraws.lines++;
  return (
    <path
      d={linkPath(a, b, l.back)}
      className={`cx-mod-edge${cycle ? " cx-mod-edge-cycle" : ""}${hot ? " cx-mod-edge-sel" : ""}${faint ? " cx-mod-edge-faint" : ""}`}
      strokeWidth={edgeWidth(l.count)}
      markerEnd={`url(#cx-arrow${hot ? "-hot" : cycle ? "-cycle" : ""})`}
      style={props.opacity < 1 ? ({ "--arrived": props.opacity } as CSSProperties) : undefined}
    >
      <title>{`${props.from} uses ${props.to}: ${num(l.count)} (${l.kinds.join(", ")})${cycle ? ", part of an import cycle" : ""}`}</title>
    </path>
  );
});

/** One folder, file or cluster box. */
const ModBox = memo(function ModBox(props: {
  n: Placed;
  label: string;
  /** The name before it was cut to fit, for the Hide button. */
  full: string;
  title: string;
  selected: boolean;
  notes: Mark | undefined;
  bookmarks: BookmarkCount | undefined;
  /** With an overlay on: what the box says in place of its size, and how wide its stripe is. */
  mark: string | undefined;
  step: 0 | 1 | 2 | 3;
  onPick: (n: Placed) => void;
  onOpen: (n: Placed) => void;
  onHover: (id: string | undefined, leaving?: boolean) => void;
  onHide: (id: string) => void;
  /** Under 1 while a new box comes in. */
  opacity: number;
}) {
  const { n, onHover } = props;
  overviewDraws.boxes++;
  return (
    <foreignObject
      x={n.x}
      y={n.y}
      width={BOX.w}
      height={BOX.h}
      style={props.opacity < 1 ? { opacity: props.opacity } : undefined}
    >
      {/* The pointer and focus are followed on the box and its Hide button together, so moving from one
          to the other keeps the box's lines lit. */}
      {/* biome-ignore lint/a11y/noStaticElementInteractions: it only follows the hover of the buttons inside */}
      <div
        className="cx-mod-wrap"
        data-box={n.id}
        onPointerEnter={() => onHover(n.id)}
        onPointerLeave={() => onHover(n.id, true)}
        onFocus={() => onHover(n.id)}
        onBlur={() => onHover(n.id, true)}
      >
        <button
          type="button"
          className={`cx-mod${props.selected ? " cx-mod-sel" : ""}${props.step ? ` cx-mod-mark-${props.step}` : ""}`}
          aria-pressed={props.selected}
          title={props.title}
          // A click keeps the box's lines lit; a double click, or Enter, opens it (owner, 2026-12-14).
          onClick={() => props.onPick(n)}
          onDoubleClick={() => props.onOpen(n)}
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            e.preventDefault(); // not a click as well
            props.onOpen(n);
          }}
        >
          {/* Named by what it shows (WCAG 2.5.3, label in name): its label, counts and marks; the full
            path is in the tooltip. */}
          <span className="cx-mod-name">
            <bdi>{props.label}</bdi>
          </span>{" "}
          <span className="cx-mod-meta">
            {props.mark ?? `${plural(n.files, "file")} · ${plural(n.symbols, "symbol")}`}
            {/* Spaces between the marks, so the box's name reads "… 9 symbols 1 open note 1 bookmark". */}
            {(props.notes?.open ?? 0) > 0 && " "}
            <NoteMark mark={props.notes} />
            {(props.bookmarks?.count ?? 0) > 0 && " "}
            <BookmarkCountMark count={props.bookmarks} />
          </span>
        </button>
        <button
          type="button"
          className="cx-mod-hide"
          aria-label={`Hide ${props.full}`}
          title="Hide this box and its lines (Show all brings it back)"
          onClick={() => props.onHide(n.id)}
        >
          ×
        </button>
      </div>
    </foreignObject>
  );
});

/** Folders or files and the dependencies between them (VIEW-01), with a table view of the same edges. */
export function OverviewScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const [given, set] = useAddress(route.useSearch(), ws, OWN);
  // `direct`: a folder box was opened, so the view shows that folder's own files, as its box counts them.
  const here = viewOf(given);
  const { prefix, level, direct, cluster } = here;
  const viewKey = keyOf(here);
  const minConfidence = among(CONFIDENCES, given.confidence, "low");
  const asTable = given.table ?? false;
  const overlay = among(
    OVERLAYS.map(([kind]) => kind),
    given.mark,
    "none",
  );
  const startHere = (useStartHere(ws, prefix).data?.steps.length ?? 0) > 0;
  const testsFound = useTestsFound(ws);
  // The picked box belongs to the view it is in, so another view (the browser's Back, too) starts with none.
  const [pick, setPick] = useState<{ view: string; id?: string }>({ view: "" });
  const selected = pick.view === viewKey ? pick.id : undefined;
  // The box under the pointer or keyboard focus: its dependencies are drawn on top of the rest.
  const [hovered, setHovered] = useState<string>();
  // The views opened boxes came from, newest last: Back returns to the last. The browser's Back can return to
  // one of them too, and the ones after it no longer count.
  const [steps, setTrail] = useState<View[]>([]);
  const [stepsOf, setStepsOf] = useState(ws);
  if (stepsOf !== ws) {
    setStepsOf(ws);
    setTrail([]); // folders of the workspace that was open
    setPick({ view: "" });
  }
  const returned = steps.findIndex((v) => keyOf(v) === viewKey);
  const trail = returned < 0 ? steps : steps.slice(0, returned);
  const [zoom, setZoom] = useState(1);
  const [zoomOf, setZoomOf] = useState(viewKey);
  if (zoomOf !== viewKey) {
    setZoomOf(viewKey);
    setZoom(1); // a zoom that fitted the last drawing would shrink the next one
  }
  const { hidden, hide, show, showAll, setAll } = useHidden(ws);
  const graph = useQuery({
    queryKey: modulesKey(ws, prefix, level, direct, minConfidence, cluster?.id, overlay),
    enabled: Boolean(ws),
    // Keep the old graph on screen only while the confidence filter or the overlay changes: after a drill-down the old
    // nodes would be drawn with the new level and prefix.
    placeholderData: (previous, query) =>
      query?.queryKey[2] === prefix &&
      query.queryKey[3] === level &&
      query.queryKey[4] === direct &&
      query.queryKey[6] === cluster?.id
        ? previous
        : undefined,
    queryFn: async () => {
      const data = must(
        (
          await api.GET("/api/v1/ws/{ws}/graph/modules", {
            params: {
              path: { ws },
              query: {
                prefix,
                level,
                min_confidence: minConfidence,
                ...(direct || cluster ? { limit: DIRECT_LIMIT } : {}),
                ...(cluster ? { cluster: cluster.id } : {}),
                ...(overlay === "none" ? {} : { overlay }),
              },
            },
          })
        ).data,
      );
      if (!direct) return data;
      const own = (id: string) =>
        prefix ? id.startsWith(`${prefix}/`) && !id.slice(prefix.length + 1).includes("/") : !id.includes("/");
      return { ...data, nodes: data.nodes.filter((n) => own(n.id)) };
    },
  });
  // Hidden boxes are left out before the layout, so the rest close up; their lines go with them.
  const shown = useMemo(
    () => graph.data?.nodes.filter((n) => !isHidden(n.id, hidden, level)),
    [graph.data, hidden, level],
  );
  // The overlay's facts for the boxes shown, once they are those of the overlay picked (VIEW-07).
  const over = useMemo(() => {
    const data = graph.data?.overlay;
    if (!data || data.kind !== overlay) return undefined;
    const ids = new Set(shown?.map((n) => n.id));
    const marks = data.marks.filter((m) => ids.has(m.id));
    // The answer can hold more than is shown: an opened folder's subfolders, and hidden boxes.
    const cycles = data.cycles.filter((c) => c.nodes.some((id) => ids.has(id)));
    return {
      data: { ...data, marks, cycles },
      marks: new Map(marks.map((m) => [m.id, m])),
      links: new Set(data.links.map((l) => `${l.src}>${l.dst}`)),
    };
  }, [graph.data, shown, overlay]);
  const hiddenHere = (graph.data?.nodes.length ?? 0) - (shown?.length ?? 0);
  const drawn = useMemo(() => (graph.data && shown ? layout(shown, graph.data.edges) : undefined), [graph.data, shown]);
  // Lines that are part of a cycle are never drawn faint.
  const inCycle = drawn?.links.filter((l) => over?.links.has(`${l.src}>${l.dst}`)).length ?? 0;
  // Open notes and bookmarks in each folder and file box (NOTE-05, ADPT-08); a cluster box has none. A
  // folder box holds only the files right in its folder, "." those in the project root, as the server
  // groups them, so a box counts what is on its own files' symbols.
  const noteMarks = useNoteMarks(ws);
  const bookmarks = useBookmarks(ws, {});
  const bookmarkItems = bookmarks.data?.items;
  // Kept between renders, so a hover hands each memoised box the same mark objects as before.
  const { notesByBox, bookmarkCounts } = useMemo(() => {
    const boxOf = (path: string) =>
      level === "file" ? path : path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ".";
    const notes = new Map<string, Mark>();
    for (const [symbol, m] of noteMarks.symbols) {
      const path = pathOf(symbol);
      if (path === undefined) continue;
      const was = notes.get(boxOf(path)) ?? { open: 0, review: 0 };
      notes.set(boxOf(path), { open: was.open + m.open, review: was.review + m.review });
    }
    return {
      notesByBox: notes,
      bookmarkCounts: countBookmarks(Array.isArray(bookmarkItems) ? bookmarkItems : [], boxOf),
    };
  }, [level, noteMarks, bookmarkItems]);
  const notesIn = (id: string) => (level === "cluster" ? undefined : notesByBox.get(id));
  const bookmarksIn = (id: string) => (level === "cluster" ? undefined : bookmarkCounts.get(id));
  // Cluster nodes are named by the server; their ids ("cluster:<id>") are not for people. Names come from
  // shared words, so two clusters can share one: those also carry their folder.
  const names = useMemo(() => {
    const named = (graph.data?.nodes ?? []).filter((n) => n.name);
    const uses = new Map<string, number>();
    for (const n of named) uses.set(n.name as string, (uses.get(n.name as string) ?? 0) + 1);
    const where = (n: (typeof named)[number]) => n.folder || ROOT;
    const pairs = new Map<string, number>();
    for (const n of named) pairs.set(`${n.name}\n${where(n)}`, (pairs.get(`${n.name}\n${where(n)}`) ?? 0) + 1);
    // Clusters that share their folder too are numbered, in the server's order (largest first).
    const seen = new Map<string, number>();
    return new Map(
      named.map((n) => {
        if ((uses.get(n.name as string) ?? 0) < 2) return [n.id, n.name as string];
        const pair = `${n.name}\n${where(n)}`;
        const of = pairs.get(pair) ?? 1;
        const k = (seen.get(pair) ?? 0) + 1;
        seen.set(pair, k);
        return [n.id, of > 1 ? `${n.name} (${where(n)}, ${k} of ${of})` : `${n.name} (${where(n)})`];
      }),
    );
  }, [graph.data]);
  const folderOf = new Map((graph.data?.nodes ?? []).map((n) => [n.id, n.folder ?? ""]));
  // In full, for lists that stand apart from the folder shown.
  const full = (id: string) => names.get(id) ?? (id === "." ? ROOT : id);
  const label = (id: string) => names.get(id) ?? (id === "." ? ROOT : relative(id, prefix));
  // In one view boxes glide to new places (one hidden or shown, another filter); another view is another drawing.
  const places = useMemo(
    () => new Map((drawn?.placed ?? []).map((p) => [p.id, { x: p.x, y: p.y, w: BOX.w, h: BOX.h }])),
    [drawn],
  );
  const glide = useGlide(places, viewKey);
  const boxes = useMemo(
    () =>
      (drawn?.placed ?? []).map((p) => {
        const s = glide.spots.get(p.id);
        return !s || (s.x === p.x && s.y === p.y) ? p : { ...p, x: s.x, y: s.y };
      }),
    [drawn, glide.spots],
  );
  const at = useMemo(() => new Map(boxes.map((p) => [p.id, p])), [boxes]);
  const focus = hovered !== undefined && at.has(hovered) ? hovered : selected;
  const touches = (l: { src: string; dst: string }) => focus !== undefined && (l.src === focus || l.dst === focus);
  const open = (n: { id: string }) => {
    if (level !== "file") setTrail([...trail, here]);
    if (level === "cluster") {
      const opened = { id: n.id.replace(/^cluster:/, ""), name: names.get(n.id) ?? n.id, from: prefix };
      showView({ prefix: "", level: "file", direct: false, cluster: opened }, {}, { from: n.id });
    } else if (level === "folder")
      showView(
        { prefix: n.id === "." ? "" : n.id, level: "file", direct: true, cluster: undefined },
        {},
        { from: n.id },
      );
    else setPick({ view: viewKey, id: n.id }); // a file: the double click's two clicks leave it as it was, so pick it
  };

  // Stable for the memoised boxes: they call the latest open through a ref.
  const openRef = useRef(open);
  openRef.current = open;
  const onOpen = useCallback((n: Placed) => openRef.current(n), []);
  const onPick = useCallback(
    (n: Placed) => setPick((p) => ({ view: viewKey, id: p.view === viewKey && p.id === n.id ? undefined : n.id })),
    [viewKey],
  );
  const onHover = useCallback(
    (id: string | undefined, leaving = false) => setHovered((h) => (leaving ? (h === id ? undefined : h) : id)),
    [],
  );
  const showView = (v: View, choices: OverviewSearch = {}, way: { from?: string; into?: string } = {}) => {
    if (keyOf(v) !== viewKey) leave(canvasRef.current?.querySelector("figure"), way);
    void set({ ...searchOf(v), ...choices }, true);
    setPick({ view: "" });
    setZoom(1);
  };
  // A saved view (VIEW-09) replaces what is shown, the hidden boxes too.
  useOpenedView("overview", (s) => {
    showView(
      { prefix: s.prefix, level: s.level, direct: s.direct, cluster: undefined },
      {
        confidence: s.min_confidence === "low" ? undefined : s.min_confidence,
        table: s.table || undefined,
        mark: s.overlay === "none" ? undefined : s.overlay,
      },
    );
    setTrail([]);
    // A view names no clusters (their ids are this index's own), so the ones hidden here stay hidden.
    setAll([...s.hidden, ...hidden.filter((h) => h.startsWith("cluster:"))]);
  });
  // Stepping back to a path shows the folders under it, or the clusters there when clusters are shown.
  const goTo = (p: string) => {
    showView({
      prefix: p,
      level: level === "cluster" || cluster ? "cluster" : "folder",
      direct: false,
      cluster: undefined,
    });
    setTrail([]);
  };
  const switchLevel = (l: Level) => {
    showView({ prefix, level: l, direct: false, cluster: undefined });
    setTrail([]);
  };
  // Back to the graph an opened box came from; a folder opened by a link goes back to the whole project.
  const last = trail.at(-1);
  const canGoBack = last !== undefined || direct || cluster !== undefined;
  const back = () => {
    if (last) {
      // Into the box this folder or cluster was opened from.
      showView(last, {}, { into: cluster ? `cluster:${cluster.id}` : prefix || "." });
      setTrail(trail.slice(0, -1));
    } else if (cluster) backToClusters();
    else goTo("");
  };
  const backText = last
    ? `Back to ${last.level === "cluster" ? "clusters" : last.level === "folder" ? "folders" : "files"}`
    : cluster
      ? "Back to clusters"
      : "Back to all folders";
  // Zoom: the buttons, Ctrl or ⌘ with the mouse wheel over the drawing, or + − 0 once it has focus.
  const canvasRef = useRef<HTMLDivElement>(null);
  // This view's zoom: on the pass that finds another view in the address, `zoom` is still the last one's.
  const zoomNow = useGlideNumber(zoomOf === viewKey ? zoom : 1, viewKey, (drawn?.placed.length ?? 0) > LIVELY);
  // The point that stays where it is while the drawing grows or shrinks: under the pointer for the wheel, else
  // the middle of what is in view.
  const pointAt = useRef<{ x: number; y: number }>(undefined);
  const drawnAt = useRef({ view: viewKey, zoom: zoomNow });
  // That point in the pane and in the drawing at 100%, for the zoom to `to`. Kept for the whole move: the browser
  // holds the scroll at 0 while the drawing still fits, so a point read again on each frame would drift.
  const pin = useRef<{ to: number; x: number; y: number; left: number; top: number }>(undefined);
  useLayoutEffect(() => {
    const was = drawnAt.current;
    drawnAt.current = { view: viewKey, zoom: zoomNow };
    const box = canvasRef.current?.querySelector("figure");
    if (was.view !== viewKey) pin.current = undefined;
    if (!box || was.view !== viewKey || was.zoom === zoomNow) return;
    if (pin.current?.to !== zoom) {
      const { x, y } = pointAt.current ?? { x: box.clientWidth / 2, y: box.clientHeight / 2 };
      pin.current = { to: zoom, x, y, left: (box.scrollLeft + x) / was.zoom, top: (box.scrollTop + y) / was.zoom };
    }
    const { x, y, left, top } = pin.current;
    box.scrollLeft = left * zoomNow - x;
    box.scrollTop = top * zoomNow - y;
    if (zoomNow === zoom) pin.current = undefined;
  }, [zoomNow, zoom, viewKey]);
  const zoomTo = (to: number | ((z: number) => number)) => {
    pointAt.current = undefined;
    setZoom(to);
  };
  const size = drawn ? { w: drawn.width + PAD * 2, h: drawn.height + PAD * 2 } : undefined;
  const fit = () => {
    const box = canvasRef.current?.querySelector("figure");
    if (!size || !box) return;
    zoomTo(fitZoom(size.w, size.h, box.clientWidth, window.innerHeight * 0.7));
  };
  const hasCanvas = Boolean(drawn && drawn.placed.length > 0 && !asTable);
  // biome-ignore lint/correctness/useExhaustiveDependencies: each view's drawing arrives once
  useLayoutEffect(() => {
    if (hasCanvas) arrive(canvasRef.current?.querySelector("figure"));
  }, [viewKey, hasCanvas]);
  // Nothing to draw here (every box hidden, a table, a failure): the picture of the last drawing goes at once.
  const bare = !hasCanvas && (asTable || graph.isError || drawn !== undefined);
  // biome-ignore lint/correctness/useExhaustiveDependencies: once for each view
  useLayoutEffect(() => {
    if (bare) endPassage();
  }, [viewKey, bare]);
  useEffect(() => endPassage, []);
  useEffect(() => {
    const el = canvasRef.current;
    if (!el || !hasCanvas) return;
    // A trackpad pinch sends many small Ctrl+wheel events: they add up to a step, as one mouse notch does.
    let pending = 0;
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault(); // not the browser's own zoom
      pending += e.deltaY;
      if (Math.abs(pending) < WHEEL_STEP) return;
      const dir = pending < 0 ? 1 : -1;
      pending = 0;
      const box = el.querySelector("figure")?.getBoundingClientRect();
      pointAt.current = box && { x: e.clientX - box.left, y: e.clientY - box.top };
      setZoom((z) => stepZoom(z, dir));
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [hasCanvas]);
  const backToClusters = () => {
    showView({ prefix: cluster ? cluster.from : prefix, level: "cluster", direct: false, cluster: undefined });
    setTrail([]);
  };
  // Hiding or showing a box takes away the button that had focus: focus moves to Show all after hiding,
  // and after showing to the chip that takes its place, or to the drawing when none is left.
  const focusNext = useRef<"show-all" | number | "drawing">(undefined);
  const hiddenRef = useRef<HTMLFieldSetElement>(null);
  const [filters, setFilters] = useState(false);
  // Where focus goes when there is no drawing to take it (the table view, nothing to draw, a failed load).
  const viewToggleRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const want = focusNext.current;
    if (want === undefined) return;
    const list = hiddenRef.current;
    const chips = list ? [...list.querySelectorAll<HTMLElement>(".cx-hidden-chip")] : [];
    const target =
      want === "show-all"
        ? list?.querySelector<HTMLElement>(".cx-link")
        : typeof want === "number" && chips.length > 0
          ? chips[Math.min(want, chips.length - 1)]
          : canvasRef.current?.querySelector("figure");
    // Settled now either way: a request left waiting would move focus much later, out of the blue.
    focusNext.current = undefined;
    (target ?? viewToggleRef.current)?.focus();
  });
  const showAgain = (h: string) => {
    focusNext.current = hidden.indexOf(h);
    show(h);
  };
  const showEvery = () => {
    focusNext.current = "drawing";
    showAll();
  };
  const onHide = useCallback(
    (id: string) => {
      focusNext.current = "show-all";
      hide(id);
      setHovered((h) => (h === id ? undefined : h));
      setPick((p) => (p.id === id ? { view: "" } : p));
    },
    [hide],
  );
  // The picked box's details, in the inspector (owner, 2026-12-24).
  const node = selected !== undefined ? graph.data?.nodes.find((x) => x.id === selected) : undefined;
  const intoPanel = useRef(false);
  /** The view that focus leaves for the drawing of the next one. */
  const intoMap = useRef<string>(undefined);
  const [settled, setSettled] = useState<string>();
  useEffect(() => {
    if (selected === undefined) return setSettled(undefined);
    const wait = setTimeout(() => setSettled(selected), SETTLE);
    return () => clearTimeout(wait);
  }, [selected]);
  const toBox = (id: string, of: Level) => {
    // The pressed row goes with its box's details: focus goes on to those of the next, or to the folder opened.
    const known = of === level && graph.data?.nodes.some((n) => n.id === id);
    if (of === "folder" && !known) intoMap.current = viewKey;
    else intoPanel.current = true;
    // One hidden here has its details all the same.
    if (known) setPick({ view: viewKey, id });
    else if (of === "cluster") {
      const all: View = { prefix: "", level: "cluster", direct: false, cluster: undefined };
      setTrail([...trail, here]);
      showView(all);
      setPick({ view: keyOf(all), id });
    } else openPath({ path: id === "." ? "" : id, folder: of === "folder" });
  };
  useEffect(() => {
    // Another view's drawing, once it is there.
    if (intoMap.current === undefined || intoMap.current === viewKey || !drawn) return;
    intoMap.current = undefined;
    (canvasRef.current?.querySelector("figure") ?? viewToggleRef.current)?.focus();
  });
  useEffect(() => {
    if (!intoPanel.current || !node) return;
    intoPanel.current = false;
    document.querySelector<HTMLElement>(".cx-box-panel")?.focus();
  });
  const toBoxRef = useRef(toBox);
  toBoxRef.current = toBox;
  const onBox = useCallback((id: string, of: Level) => toBoxRef.current(id, of), []);
  const openPicked = useCallback(() => {
    if (selected === undefined) return;
    // To see the files of a box hidden here is to want it back.
    const kept = hidden.filter((h) => !isHidden(selected, [h], level));
    if (kept.length < hidden.length) setAll(kept);
    intoMap.current = viewKey; // the pressed button goes
    openRef.current({ id: selected });
  }, [selected, hidden, setAll, level, viewKey]);
  const closeBox = useCallback(() => {
    focusNext.current = "drawing"; // its Close button goes
    setPick({ view: "" });
  }, []);
  // Files beside the drawing (owner, 2026-12-14): with Sync on it opens to the picked box, or to the folder
  // whose files are shown; a folder picked there opens here, and a file opens its folder with it picked.
  useFollow(
    ws,
    selected !== undefined
      ? level === "cluster"
        ? node?.folder
          ? { path: node.folder, folder: true }
          : undefined
        : { path: selected, folder: level === "folder" }
      : direct && !cluster
        ? { path: prefix, folder: true }
        : undefined,
  );
  const openPath = (p: { path: string; folder: boolean }) => {
    const folder = p.folder ? p.path : p.path.includes("/") ? p.path.slice(0, p.path.lastIndexOf("/")) : "";
    const to: View = { prefix: folder, level: "file", direct: true, cluster: undefined };
    if (keyOf(to) !== viewKey) {
      setTrail([...trail, here]);
      showView(to);
    }
    setPick({ view: keyOf(to), id: p.folder ? undefined : p.path });
  };
  const side = useFilesSide(ws, { onPath: openPath });
  const noun = level === "folder" ? "folders" : level === "cluster" ? "clusters" : "files";
  const rootFiles = direct && prefix === "";
  const crumbs = prefix ? prefix.split("/") : [];
  // An empty drawing of the whole project, with nothing narrowing it: there is no code to draw.
  const nowhere = hiddenHere === 0 && !direct && !prefix && !cluster;
  const inside = rootFiles || cluster !== undefined || crumbs.length > 0;
  const percent = `${Math.round(zoom * 100)}%`;
  const narrowed = Number(minConfidence !== "low") + Number(overlay !== "none");
  const opens = level === "file" ? "" : `, double-click a ${level} to see its files`;
  return (
    <Panes
      title="Overview"
      side={side}
      meta={
        graph.data
          ? `${plural(shown?.length ?? 0, noun.slice(0, -1))} · ${plural(drawn?.links.length ?? 0, "dependency", "dependencies")}`
          : undefined
      }
      // Always there while there are boxes, so the first click on one does not make the drawing narrower under
      // the pointer: until then it holds an opened cluster, the folder's reading order or a hint.
      inspector={
        overlay !== "none" || cluster || startHere || (!graph.isError && drawn?.placed.length !== 0) ? (
          <>
            {overlay !== "none" && (
              <OverlayPanel
                ws={ws}
                kind={overlay}
                data={over?.data}
                level={level}
                selected={selected}
                selectedName={selected === undefined ? undefined : full(selected)}
                onFile={(path) => openPath({ path, folder: false })}
              />
            )}
            {node ? (
              <BoxPanel
                key={`${level}:${node.id}`}
                ws={ws}
                box={node}
                level={level}
                confidence={minConfidence}
                names={names}
                root={ROOT}
                onBox={onBox}
                onOpen={openPicked}
                onClose={closeBox}
              />
            ) : cluster ? (
              <ClusterPanel
                key={cluster.id}
                ws={ws}
                id={cluster.id}
                onRenamed={(name) =>
                  void set(({ cluster: now }) => (now?.id === cluster.id ? { cluster: { ...now, name } } : {}))
                }
              />
            ) : startHere ? (
              <StartHere ws={ws} folder={prefix} onFolder={goTo} />
            ) : (
              overlay === "none" && (
                <p className="cx-empty">
                  Click a {level} to see {level === "file" ? "its code" : "its files"}, what it uses and what uses it.
                </p>
              )
            )}
          </>
        ) : undefined
      }
      inspectorFor={settled}
      picked={settled}
    >
      {(canGoBack || inside) && (
        <div className="cx-crumbs-row">
          {canGoBack && (
            <button type="button" className="cx-button cx-back" onClick={back}>
              ← {backText}
            </button>
          )}
          <nav aria-label="Path" className="cx-crumbs">
            <button type="button" className="cx-link" onClick={() => goTo("")}>
              Project
            </button>
            {rootFiles && <span> / files in the root</span>}
            {cluster && (
              <span>
                {" / "}
                <button type="button" className="cx-link" onClick={backToClusters}>
                  Clusters
                </button>
                {` / ${cluster.name}`}
              </span>
            )}
            {crumbs.map((c, i) => (
              <span key={crumbs.slice(0, i + 1).join("/")}>
                {" / "}
                <button type="button" className="cx-link" onClick={() => goTo(crumbs.slice(0, i + 1).join("/"))}>
                  {c}
                </button>
              </span>
            ))}
          </nav>
        </div>
      )}
      <div className="cx-overview-controls">
        <Segmented<Level>
          label="Level"
          value={level}
          options={[
            ["folder", "Folders"],
            ["file", "Files"],
            ["cluster", "Clusters"],
          ]}
          onChange={switchLevel}
        />
        <ToggleButton
          isSelected={filters}
          onChange={setFilters}
          className={narrowed > 0 ? "cx-button cx-filters-toggle cx-filter-on" : "cx-button cx-filters-toggle"}
        >
          {filtersLabel(narrowed, false)} {filters ? "▾" : "▸"}
        </ToggleButton>

        <ToggleButton
          ref={viewToggleRef}
          isSelected={asTable}
          onChange={(is) => void set({ table: is || undefined })}
          className="cx-button"
        >
          {asTable ? "Show as graph" : "Show as table"}
        </ToggleButton>
        <SavedViews
          ws={ws}
          shown={{
            screen: "overview",
            state: {
              // A cluster's id means nothing on another machine: the view opens the clusters it was in.
              prefix: cluster ? cluster.from : prefix,
              level: cluster ? "cluster" : level,
              direct,
              min_confidence: minConfidence,
              table: asTable,
              overlay,
              hidden: hidden.filter((h) => !h.startsWith("cluster:")),
            },
          }}
        />
        <GraphExport
          ws={ws}
          query={{
            view: "modules",
            prefix,
            level,
            min_confidence: minConfidence,
            ...(direct || cluster ? { limit: DIRECT_LIMIT } : {}),
            ...(cluster ? { cluster: cluster.id } : {}),
          }}
        />
        {hasCanvas && (
          <fieldset className="cx-zoom" aria-label="Zoom">
            <button
              type="button"
              className="cx-button"
              aria-label="Zoom out"
              title="Zoom out (Ctrl and the mouse wheel zoom too)"
              disabled={zoom <= MIN_ZOOM}
              onClick={() => zoomTo((z) => stepZoom(z, -1))}
            >
              −
            </button>
            <button
              type="button"
              className="cx-button cx-zoom-level"
              aria-label={`${percent}: back to 100%`}
              title="Back to 100%"
              disabled={zoom === 1}
              onClick={() => zoomTo(1)}
            >
              {percent}
            </button>
            <output className="cx-visually-hidden" aria-label="Zoom level">
              {percent}
            </output>
            <button
              type="button"
              className="cx-button"
              aria-label="Zoom in"
              title="Zoom in (Ctrl and the mouse wheel zoom too)"
              disabled={zoom >= MAX_ZOOM}
              onClick={() => zoomTo((z) => stepZoom(z, 1))}
            >
              +
            </button>
            <button type="button" className="cx-button" onClick={fit}>
              Fit
            </button>
          </fieldset>
        )}
      </div>
      {filters && (
        <div className="cx-overview-controls" role="toolbar" aria-label="Filters">
          <Segmented<Confidence>
            label="Minimum confidence"
            value={minConfidence}
            options={[
              ["low", "All edges"],
              ["medium", "Medium or high"],
              ["high", "High only"],
            ]}
            onChange={(c) => void set({ confidence: c === "low" ? undefined : c })}
          />
          <span className="cx-overlay-choice">
            <span className="cx-faint" aria-hidden="true">
              Mark
            </span>
            <Segmented<OverlayKind>
              label="Mark on the boxes"
              value={overlay}
              options={OVERLAYS}
              onChange={(kind) => void set({ mark: kind === "none" ? undefined : kind })}
            />
          </span>
        </div>
      )}
      {/* The same two lines, whether or not a box is pointed at: a line that came and went moved the
          drawing under the pointer, which then pointed at another box (the owner's beta run). */}
      {graph.isError || drawn?.placed.length === 0 ? null : drawn && drawn.links.length > BUSY && !asTable ? (
        <p className="cx-faint cx-one-line">
          {focus === undefined
            ? `${num(drawn.links.length - inCycle)} dependencies are drawn faint: point at a box to see its own, click it for its details${opens}.`
            : `Showing what ${label(focus)} uses and what uses it; the other dependencies are faint${inCycle > 0 ? ", except those in a cycle" : ""}.`}
        </p>
      ) : (
        <p className="cx-faint">
          {asTable
            ? `Which ${noun} use which, most uses first.`
            : `Which ${noun} use which: point at a box to see its own lines, click it for its details${opens}. Thicker lines mean more uses.`}
        </p>
      )}
      {graph.isError &&
        (cluster ? (
          // Clusters are computed again as the code changes, so an opened one can be gone.
          <p className="cx-empty">
            Could not load this cluster's files: the clusters may have changed. {graph.error.message}{" "}
            <button type="button" className="cx-link" onClick={backToClusters}>
              Show the clusters again
            </button>
          </p>
        ) : (
          <p className="cx-empty">Could not load the overview. {graph.error.message}</p>
        ))}
      <p role="status" className="cx-faint cx-overlay-summary">
        {over ? overlaySummary(over.data, testsFound) : overlay !== "none" && graph.isFetching ? "Marking…" : ""}
      </p>
      {hidden.length > 0 && (
        <fieldset ref={hiddenRef} className="cx-hidden-list" aria-label="Hidden boxes">
          <span className="cx-faint">Hidden{hiddenHere > 0 ? ` (${hiddenHere} here)` : ""}:</span>
          {hidden.map((h) => (
            <button
              key={h}
              type="button"
              className="cx-hidden-chip"
              aria-label={`Show ${full(h)} again`}
              title="Show it again"
              onClick={() => showAgain(h)}
            >
              <bdi>{full(h)}</bdi> ×
            </button>
          ))}
          <button type="button" className="cx-link" onClick={showEvery}>
            Show all
          </button>
        </fieldset>
      )}
      {drawn && drawn.placed.length === 0 && nowhere && <NoCode ws={ws} />}
      {drawn && drawn.placed.length === 0 && !nowhere && (
        <p className="cx-empty">
          {hiddenHere > 0 ? "Every box here is hidden: choose Show all to bring them back." : "No code files here."}
        </p>
      )}
      {graph.data?.truncated && (
        <p className="cx-empty">
          {direct || cluster
            ? `This ${cluster ? "cluster" : "folder"} has more than ${num(DIRECT_LIMIT)} files below it, so some of its own files with the fewest symbols may not be listed.`
            : level === "cluster"
              ? `Only the ${num(graph.data.nodes.length)} largest clusters are shown. Pick a folder in Files, then Clusters, to see the clusters there.`
              : level === "folder"
                ? `Only the ${num(graph.data.nodes.length)} folders with the most symbols are shown. Pick a folder in Files, then Folders, to see the rest.`
                : `Only the ${num(graph.data.nodes.length)} files with the most symbols are shown. Switch to Folders and open a box, or pick a folder in Files, to see the files in it.`}
        </p>
      )}
      {drawn && size && hasCanvas && (
        // biome-ignore lint/a11y/noStaticElementInteractions: keys reach it from the focusable drawing inside
        <div
          ref={canvasRef}
          onKeyDown={(e) => {
            if (e.key === "Escape" && selected !== undefined) {
              setPick({ view: "" }); // from a box too: the pinned lines go back to faint
              e.preventDefault();
              return;
            }
            if (!(e.target instanceof HTMLElement) || e.target.tagName !== "FIGURE") return; // not on a box
            const step = e.key === "+" || e.key === "=" ? 1 : e.key === "-" ? -1 : 0;
            if (step) zoomTo((z) => stepZoom(z, step));
            else if (e.key === "0") zoomTo(1);
            else return;
            e.preventDefault();
          }}
        >
          <ScrollCanvas label={`Dependencies between ${noun}`} margin={PAD * zoomNow}>
            <svg
              className={drawn.links.length <= LIVELY ? "cx-lively" : undefined}
              width={size.w * zoomNow}
              height={size.h * zoomNow}
              viewBox={`0 0 ${size.w} ${size.h}`}
            >
              <title>{`${plural(drawn.placed.length, noun.slice(0, -1))} and ${plural(drawn.links.length, "dependency", "dependencies")}; the table view lists them`}</title>
              <defs>
                <LinkHead id="cx-arrow" />
                <LinkHead id="cx-arrow-hot" look="hot" />
                <LinkHead id="cx-arrow-cycle" look="cycle" />
              </defs>
              <g transform={`translate(${PAD} ${PAD})`}>
                {drawn.asideAt !== undefined && (
                  <text x={0} y={drawn.asideAt - 16} className="cx-mod-band">
                    {ASIDE}
                  </text>
                )}
                {[...drawn.links.filter((l) => !touches(l)), ...drawn.links.filter(touches)] // highlighted ones on top
                  .map((l) => {
                    const a = at.get(l.src);
                    const b = at.get(l.dst);
                    if (!a || !b) return null;
                    const hot = touches(l);
                    const cycle = over?.links.has(`${l.src}>${l.dst}`) ?? false;
                    return (
                      <EdgeLine
                        key={`${l.src}>${l.dst}`}
                        l={l}
                        a={a}
                        b={b}
                        hot={hot}
                        faint={!cycle && (focus !== undefined ? !hot : drawn.links.length > BUSY)}
                        cycle={cycle}
                        from={label(l.src)}
                        to={label(l.dst)}
                        opacity={glide.opacity(l.src, l.dst)}
                      />
                    );
                  })}
                {boxes.map((n) => (
                  <ModBox
                    key={n.id}
                    n={n}
                    label={names.has(n.id) ? label(n.id) : fitLabel(label(n.id))}
                    full={label(n.id)}
                    title={
                      names.has(n.id) ? `${names.get(n.id)}, in ${folderOf.get(n.id) || "the project root"}` : n.id
                    }
                    selected={n.id === selected}
                    notes={notesIn(n.id)}
                    bookmarks={bookmarksIn(n.id)}
                    mark={over && markText(overlay, over.marks.get(n.id), level)}
                    step={markStep(over?.marks.get(n.id))}
                    onPick={onPick}
                    onOpen={onOpen}
                    onHover={onHover}
                    onHide={onHide}
                    opacity={glide.opacity(n.id)}
                  />
                ))}
              </g>
            </svg>
          </ScrollCanvas>
        </div>
      )}
      {over && asTable && over.data.marks.some((m) => m.marked > 0) && (
        <table className="cx-table">
          <caption className="cx-faint">Marked {noun}, most marked first</caption>
          <thead>
            <tr>
              <th>{level === "folder" ? "Folder" : level === "file" ? "File" : "Cluster"}</th>
              <th>{OVERLAYS.find(([k]) => k === overlay)?.[1]}</th>
            </tr>
          </thead>
          <tbody>
            {over.data.marks
              .filter((m) => m.marked > 0)
              .sort((a, b) => b.marked - a.marked)
              .map((m) => (
                <tr key={m.id}>
                  <td className="cx-mono">{full(m.id)}</td>
                  <td>{markText(overlay, m, level)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      )}
      {drawn && drawn.placed.length > 0 && drawn.links.length === 0 && asTable && (
        <p className="cx-empty">No dependencies between these {noun}.</p>
      )}
      {drawn && drawn.links.length > 0 && asTable && (
        <DependencyTable links={drawn.links} name={full} onOpen={(id) => setPick({ view: viewKey, id })} />
      )}
    </Panes>
  );
}
