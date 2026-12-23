import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ToggleButton } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { type BookmarkCount, BookmarkCountMark, countBookmarks, useBookmarks } from "./bookmarks/BookmarkParts.tsx";
import { GraphExport } from "./GraphExport.tsx";
import { type Mark, NoteMark, pathOf, useNoteMarks } from "./notes/marks.tsx";
import { ClusterPanel } from "./overview/ClusterPanel.tsx";
import { isHidden, useHidden } from "./overview/hidden.ts";
import { modulesKey } from "./overview/key.ts";
import { fitLabel } from "./overview/label.ts";
import { BOX, layout, type Placed } from "./overview/layout.ts";
import { markStep, markText, OVERLAYS, type OverlayKind, OverlayPanel, overlaySummary } from "./overview/Overlay.tsx";
import { StartHere, useStartHere } from "./overview/StartHere.tsx";
import { fitZoom, MAX_ZOOM, MIN_ZOOM, stepZoom } from "./overview/zoom.ts";
import "./overview/overview.css";
import { among, useAddress } from "./address.ts";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { useFolderHint } from "./folderHint.ts";
import { Panes } from "./Panes.tsx";
import { SavedViews, useOpenedView } from "./SavedViews.tsx";
import { ScrollCanvas } from "./ScrollCanvas.tsx";
import { Segmented } from "./Segmented.tsx";
import { useTestsFound } from "./testsFound.ts";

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
/** Past this many dependencies the lines are drawn faint until a box is hovered or selected. */
const BUSY = 40;
/** Ctrl+wheel distance for one zoom step: one mouse-wheel notch (about 100), or a few pinch events. */
const WHEEL_STEP = 50;

const route = getRouteApi("/overview");

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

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
  title: string;
}) {
  const { l, a, b, hot, faint, cycle } = props;
  overviewDraws.lines++;
  const x1 = a.x + BOX.w;
  const y1 = a.y + BOX.h / 2;
  const x2 = b.x;
  const y2 = b.y + BOX.h / 2;
  const bend = l.back ? BOX.h * 2 : 0; // backwards edges curve below the row
  const d = `M${x1} ${y1} C${x1 + 60} ${y1 + bend}, ${x2 - 60} ${y2 + bend}, ${x2} ${y2}`;
  return (
    <path
      d={d}
      className={`cx-mod-edge${cycle ? " cx-mod-edge-cycle" : ""}${hot ? " cx-mod-edge-sel" : ""}${faint ? " cx-mod-edge-faint" : ""}`}
      strokeWidth={edgeWidth(l.count)}
      markerEnd="url(#cx-arrow)"
    >
      <title>{props.title}</title>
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
}) {
  const { n, onHover } = props;
  overviewDraws.boxes++;
  return (
    <foreignObject x={n.x} y={n.y} width={BOX.w} height={BOX.h}>
      {/* The pointer and focus are followed on the box and its Hide button together, so moving from one
          to the other keeps the box's lines lit. */}
      {/* biome-ignore lint/a11y/noStaticElementInteractions: it only follows the hover of the buttons inside */}
      <div
        className="cx-mod-wrap"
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
  const hint = useFolderHint(ws);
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
  const [pathInput, setPathInput] = useState("");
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
  const named = (graph.data?.nodes ?? []).filter((n) => n.name);
  const uses = new Map<string, number>();
  for (const n of named) uses.set(n.name as string, (uses.get(n.name as string) ?? 0) + 1);
  const where = (n: (typeof named)[number]) => n.folder || "project root";
  const pairs = new Map<string, number>();
  for (const n of named) pairs.set(`${n.name}\n${where(n)}`, (pairs.get(`${n.name}\n${where(n)}`) ?? 0) + 1);
  // Clusters that share their folder too are numbered, in the server's order (largest first).
  const seen = new Map<string, number>();
  const names = new Map(
    named.map((n) => {
      if ((uses.get(n.name as string) ?? 0) < 2) return [n.id, n.name as string];
      const pair = `${n.name}\n${where(n)}`;
      const of = pairs.get(pair) ?? 1;
      const k = (seen.get(pair) ?? 0) + 1;
      seen.set(pair, k);
      return [n.id, of > 1 ? `${n.name} (${where(n)}, ${k} of ${of})` : `${n.name} (${where(n)})`];
    }),
  );
  const folderOf = new Map((graph.data?.nodes ?? []).map((n) => [n.id, n.folder ?? ""]));
  const label = (id: string) => names.get(id) ?? relative(id, prefix);
  const at = useMemo(() => new Map((drawn?.placed ?? []).map((p) => [p.id, p])), [drawn]);
  const focus = hovered !== undefined && at.has(hovered) ? hovered : selected;
  const touches = (l: { src: string; dst: string }) => focus !== undefined && (l.src === focus || l.dst === focus);
  const open = (n: Placed) => {
    if (level !== "file") setTrail([...trail, here]);
    if (level === "cluster") {
      const opened = { id: n.id.replace(/^cluster:/, ""), name: names.get(n.id) ?? n.id, from: prefix };
      showView({ prefix: "", level: "file", direct: false, cluster: opened });
    } else if (level === "folder")
      showView({ prefix: n.id === "." ? "" : n.id, level: "file", direct: true, cluster: undefined });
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
  const showView = (v: View, choices: OverviewSearch = {}) => {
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
      showView(last);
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
  const size = drawn ? { w: drawn.width + PAD * 2, h: drawn.height + PAD * 2 } : undefined;
  const fit = () => {
    const box = canvasRef.current?.querySelector("figure");
    if (!size || !box) return;
    setZoom(fitZoom(size.w, size.h, box.clientWidth, window.innerHeight * 0.7));
  };
  const hasCanvas = Boolean(drawn && drawn.placed.length > 0 && !asTable);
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
  // Files beside the drawing (owner, 2026-12-14): with Sync on it opens to the picked box, or to the folder
  // whose files are shown; a folder picked there opens here, and a file opens its folder with it picked.
  const node = selected !== undefined ? graph.data?.nodes.find((x) => x.id === selected) : undefined;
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
  return (
    <Panes
      title="Overview"
      side={side}
      meta={graph.data ? `${shown?.length ?? 0} ${noun} · ${drawn?.links.length ?? 0} dependencies` : undefined}
      // No inspector until there is something in it: what the overlay marks, an opened cluster, or the
      // folder's reading order.
      inspector={
        overlay !== "none" || cluster || startHere ? (
          <>
            {overlay !== "none" && (
              <OverlayPanel
                ws={ws}
                kind={overlay}
                data={over?.data}
                level={level}
                selected={selected}
                selectedName={selected === undefined ? undefined : (names.get(selected) ?? selected)}
                onFile={(path) => openPath({ path, folder: false })}
              />
            )}
            {cluster ? (
              <ClusterPanel
                key={cluster.id}
                ws={ws}
                id={cluster.id}
                onRenamed={(name) => void set({ cluster: { ...cluster, name } })}
              />
            ) : (
              startHere && <StartHere ws={ws} folder={prefix} onFolder={goTo} />
            )}
          </>
        ) : undefined
      }
    >
      <p className="cx-intro">
        Which folders, files or clusters use which. Point at a box to highlight what it uses and what uses it; click it
        to keep them highlighted
        {level === "cluster"
          ? ", double-click a cluster to see its files."
          : level === "folder"
            ? ", double-click a folder to see its files."
            : "."}{" "}
        Thicker edges mean more uses.
      </p>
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
      <form
        className="cx-overview-path"
        onSubmit={(e) => {
          e.preventDefault();
          goTo(pathInput.trim().replace(/^\/+|\/+$/g, ""));
        }}
      >
        <label>
          Folder path{" "}
          <input
            className="cx-input"
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            placeholder={hint}
          />
        </label>{" "}
        <button type="submit" className="cx-button">
          Show
        </button>
      </form>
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
      </div>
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
              aria-label={`Show ${names.get(h) ?? h} again`}
              title="Show it again"
              onClick={() => showAgain(h)}
            >
              <bdi>{names.get(h) ?? h}</bdi> ×
            </button>
          ))}
          <button type="button" className="cx-link" onClick={showEvery}>
            Show all
          </button>
        </fieldset>
      )}
      {drawn && drawn.placed.length === 0 && (
        <p className="cx-empty">
          {hiddenHere > 0
            ? "Every box here is hidden: choose Show all to bring them back."
            : "Nothing indexed under this path."}
        </p>
      )}
      {graph.data?.truncated && (
        <p className="cx-empty">
          {direct || cluster
            ? `This ${cluster ? "cluster" : "folder"} has more than ${DIRECT_LIMIT} files below it, so some of its own files with the fewest symbols may not be listed.`
            : level === "cluster"
              ? `Only the ${graph.data.nodes.length} largest clusters are shown. Type a folder path above to see the clusters there.`
              : level === "folder"
                ? `Only the ${graph.data.nodes.length} folders with the most symbols are shown. Open a folder in the path, or type a path above, to see the rest.`
                : `Only the ${graph.data.nodes.length} files with the most symbols are shown. Switch to Folders, or type a folder path above, and open a folder box to see the files in it.`}
        </p>
      )}
      {/* One line whether or not a box is pointed at: a line that came and went moved the drawing under
          the pointer, which then pointed at another box (the hover flicker of the owner's beta run). */}
      {drawn && drawn.links.length > BUSY && !asTable && (
        <p className="cx-faint cx-one-line">
          {focus === undefined
            ? `${drawn.links.length - inCycle} dependencies are drawn faint: point at a box to see its own, open a folder, or choose Show as table.`
            : `Showing what ${label(focus)} uses and what uses it; the other dependencies are faint${inCycle > 0 ? ", except those in a cycle" : ""}.`}
        </p>
      )}
      {hasCanvas && (
        <fieldset className="cx-zoom" aria-label="Zoom">
          <button
            type="button"
            className="cx-button"
            aria-label="Zoom out"
            disabled={zoom <= MIN_ZOOM}
            onClick={() => setZoom((z) => stepZoom(z, -1))}
          >
            −
          </button>
          <output className="cx-zoom-level" aria-label="Zoom level">
            {Math.round(zoom * 100)}%
          </output>
          <button
            type="button"
            className="cx-button"
            aria-label="Zoom in"
            disabled={zoom >= MAX_ZOOM}
            onClick={() => setZoom((z) => stepZoom(z, 1))}
          >
            +
          </button>
          <button type="button" className="cx-button" onClick={fit}>
            Fit
          </button>
          <button type="button" className="cx-button" disabled={zoom === 1} onClick={() => setZoom(1)}>
            100%
          </button>
          <span className="cx-faint">Ctrl and the mouse wheel zoom too</span>
        </fieldset>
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
            if (step) setZoom((z) => stepZoom(z, step));
            else if (e.key === "0") setZoom(1);
            else return;
            e.preventDefault();
          }}
        >
          <ScrollCanvas label={`Dependencies between ${noun}`}>
            <svg width={size.w * zoom} height={size.h * zoom} viewBox={`0 0 ${size.w} ${size.h}`}>
              <title>{`${drawn.placed.length} ${noun} and ${drawn.links.length} dependencies; the table view lists them`}</title>
              <defs>
                {/* In user units, so a wide edge keeps a small head. */}
                <marker
                  id="cx-arrow"
                  viewBox="0 0 8 8"
                  refX="7"
                  refY="4"
                  markerUnits="userSpaceOnUse"
                  markerWidth="8"
                  markerHeight="8"
                  orient="auto"
                >
                  <path d="M0 0 L8 4 L0 8 z" className="cx-mk" />
                </marker>
              </defs>
              <g transform={`translate(${PAD} ${PAD})`}>
                {[...drawn.links]
                  .sort((x, y) => Number(touches(x)) - Number(touches(y))) // highlighted ones drawn on top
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
                        title={`${label(l.src)} uses ${label(l.dst)}: ${l.count} (${l.kinds.join(", ")})${cycle ? ", part of an import cycle" : ""}`}
                      />
                    );
                  })}
                {drawn.placed.map((n) => (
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
                  <td className="cx-mono">{names.get(m.id) ?? m.id}</td>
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
        <table className="cx-table">
          <caption className="cx-faint">Dependencies, most used first</caption>
          <thead>
            <tr>
              <th>From</th>
              <th>To</th>
              <th>Kinds</th>
              <th className="cx-num">Uses</th>
            </tr>
          </thead>
          <tbody>
            {[...drawn.links]
              .sort((x, y) => y.count - x.count)
              .map((l) => (
                <tr key={`${l.src}>${l.dst}`}>
                  <td className="cx-mono">{names.get(l.src) ?? l.src}</td>
                  <td className="cx-mono">{names.get(l.dst) ?? l.dst}</td>
                  <td>{l.kinds.join(", ")}</td>
                  <td className="cx-num">{l.count}</td>
                </tr>
              ))}
          </tbody>
        </table>
      )}
    </Panes>
  );
}
