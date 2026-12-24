import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { must, useApi } from "../api.tsx";
import { useLiveJob } from "../live.ts";
import { useWorkspace } from "../workspace.ts";
import { useAddress } from "./address.ts";
import { CallCards } from "./explorer/CallCards.tsx";
import { CodeSnippets } from "./explorer/CodeSnippets.tsx";
import { ShowDisputed } from "./explorer/disputed.tsx";
import {
  EdgeLegend,
  ExplorerToolbar,
  VIEW_MODES,
  type ViewMode,
  type Zoom,
  zoomed,
} from "./explorer/ExplorerToolbar.tsx";
import {
  ALL_KINDS,
  ALL_SYMBOLS,
  ALL_TESTS,
  disputedParam,
  type Filters,
  FocusFilters,
  isNarrowed,
  NO_FILTERS,
  narrowedCount,
  testsNarrowed,
} from "./explorer/FocusFilters.tsx";
import { FocusGraph } from "./explorer/FocusGraph.tsx";
import { PlaceSummary } from "./explorer/PlaceSummary.tsx";
import { ProjectLevel } from "./explorer/ProjectLevel.tsx";
import { SymbolCode } from "./explorer/SymbolCode.tsx";
import { SymbolInspector } from "./explorer/SymbolInspector.tsx";
import { SymbolSearch } from "./explorer/SymbolSearch.tsx";
import { type Place, reveal, useFiles, useFilesSide, useFilesState, useFollow } from "./files/FilesPane.tsx";
import { NoCode } from "./NoCode.tsx";
import { pathOf } from "./notes/marks.tsx";
import { Panes } from "./Panes.tsx";
import { type ExplorerState, SavedViews, useOpenedView } from "./SavedViews.tsx";
import { isFile, plural } from "./words.ts";

const route = getRouteApi("/explorer");

/** How to begin, for someone new to the code and for someone who knows it and is changing it, while
 * nothing is open yet (owner, 2026-12-14: the screen did not say how either would use it). */
function WaysIn() {
  return (
    <section className="cx-ways" aria-label="Where to start">
      <div className="cx-way">
        <h2 className="cx-way-title">New to this code</h2>
        <p>
          Open a folder in Files to see what it holds, or let <Link to="/overview">Overview</Link> pick the files to
          read first. Open a function to read its code with what calls it and the tests that run it.
        </p>
      </div>
      <div className="cx-way">
        <h2 className="cx-way-title">Changing code you know</h2>
        <p>
          Find the function or class above. Relations lists what calls it and what it calls, Tests the tests that run
          it, and Impact what a change would reach and which tests to run first.
        </p>
      </div>
    </section>
  );
}

/** What the Explorer shows, as a saved view keeps it, and back; a value this version does not offer is dropped. */
const stateOf = (symbol: string, zoom: Zoom, mode: ViewMode, f: Filters): ExplorerState => ({
  symbol,
  zoom,
  mode,
  kinds: f.kinds,
  min_confidence: f.minConfidence,
  symbols: f.symbols,
  hide_langs: f.hideLangs,
  disputed: f.disputed,
  tests: f.tests,
});
/** The saved choices this version offers; all when none is left, as the filter menus never allow none. */
function offered<T extends string>(all: readonly T[], saved: readonly string[]): T[] {
  const kept = all.filter((k) => saved.includes(k));
  return kept.length > 0 ? kept : [...all];
}
const filtersOf = (s: ExplorerState): Filters => ({
  kinds: offered(ALL_KINDS, s.kinds),
  minConfidence: s.min_confidence,
  symbols: offered(ALL_SYMBOLS, s.symbols),
  hideLangs: s.hide_langs,
  disputed: s.disputed,
  tests: offered(ALL_TESTS, s.tests),
});

const MODE_KEY = "codeithax.explorerView";
function keptMode(): ViewMode {
  const kept = localStorage.getItem(MODE_KEY);
  return VIEW_MODES.find((m) => m === kept) ?? "code";
}

export function ExplorerScreen() {
  const navigate = useNavigate();
  const { workspace, isSuccess: loaded, isError: failed } = useWorkspace();
  const [given, setAddress] = useAddress(route.useSearch(), workspace?.id ?? "", ["in"]);
  const { symbol, in: within, tab, zoom: askedZoom, view: askedView } = given;
  const files = useFiles(workspace?.id);
  // The folder or file picked, in the address so that Back, a reload and a link show it (NAV-04): summed up in
  // the main pane while no symbol is open.
  const place = useMemo(() => {
    if (!within || !files.data) return undefined;
    if (files.data.some((f) => f.path === within)) return { path: within, folder: false };
    return files.data.some((f) => f.path.startsWith(`${within}/`)) ? { path: within, folder: true } : undefined;
  }, [within, files.data]);
  // A link, or Back, to a file or folder that was deleted, renamed or ignored since.
  const reading = useLiveJob(workspace?.id ?? "", "index") !== undefined;
  const gone = !symbol && within !== undefined && files.data !== undefined && place === undefined;
  // The one last picked, kept while other screens are shown: coming back to the bare screen opens it again.
  const last = useFilesState(workspace?.id ?? "").places["/explorer"];
  // One set of filters for the focus graph, the file tree and the inspector lists (Screens.md "Filter bar").
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  // The symbol's code, the graph or both side by side: its code first (ADPT-06), or the one the person picked
  // last, kept in this browser. The asked one (`?view=`, split in the editor panel; the graph for a link with a
  // zoom level, which only the graph has) applies until the person picks another.
  const asks = askedView ?? (askedZoom ? "graph" : undefined);
  const [modeAt, setModeAt] = useState<{ asked?: ViewMode; mode: ViewMode }>(() => ({
    asked: asks,
    mode: asks ?? keptMode(),
  }));
  if (modeAt.asked !== asks) setModeAt({ asked: asks, mode: asks ?? modeAt.mode });
  const mode = modeAt.mode;
  const setMode = (m: ViewMode) => setModeAt((at) => ({ ...at, mode: m }));
  // The zoom level (spec: Zoom levels and edges): the asked one (`?zoom=`) until the person picks another,
  // else Function, the one symbol and its call cards.
  const [zoomAt, setZoomAt] = useState<{ asked?: Zoom; zoom: Zoom }>({
    asked: askedZoom,
    zoom: askedZoom ?? "function",
  });
  // A link without ?zoom= keeps the level and forgets the last ask, so the same ask later applies again.
  if (zoomAt.asked !== askedZoom) setZoomAt({ asked: askedZoom, zoom: askedZoom ?? zoomAt.zoom });
  const zoom = zoomAt.zoom;
  const setZoom = (z: Zoom) => setZoomAt((at) => ({ ...at, zoom: z }));
  const [legend, setLegend] = useState(false);
  // The filter bar, with a symbol open, shows on the toolbar's Filters button or the F key; without one it
  // shows only while a filter is on, so the tree it narrows can always be cleared.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [focusBar, setFocusBar] = useState(0);
  // The Tests filter reads each symbol's test state; loaded only while that filter is on.
  const api = useApi();
  const status = useQuery({
    queryKey: ["test-status", workspace?.id],
    enabled: Boolean(workspace) && testsNarrowed(filters),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/status", { params: { path: { ws: workspace?.id ?? "" } } })).data)
        .symbols,
  });
  const applied: Filters = status.data ? { ...filters, status: status.data } : filters;
  const select = (id: string) => navigate({ to: "/explorer", search: { symbol: id } });
  // A file found by its name opens as one, as from Files.
  const selectOrFile = (id: string) => {
    const path = isFile(id) ? pathOf(id) : undefined;
    return path ? navigate({ to: "/explorer", search: { in: path } }) : select(id);
  };
  // The key handler below is set up once; it reads the open symbol from here.
  const symbolRef = useRef(symbol);
  symbolRef.current = symbol;
  // A file always opens. A folder's summary shows while no symbol is open; an open one stays, so opening
  // folders to reach another symbol does not lose it. Picked from a summary, the tree opens down to it.
  const pick = (p: Place) => {
    const path = p.path === "." ? "" : p.path;
    if (symbol && !p.folder) void navigate({ to: "/explorer", search: { in: path } });
    else if (!symbol && path !== (within ?? "")) void setAddress({ in: path || undefined }, true);
  };
  // Files opens to the place shown and picks its row, however it was reached (a click, Back, a link).
  // Only for another place: a new list of files must not open again what the person folded.
  const [placePath, placeFolder] = [place?.path, place?.folder];
  useEffect(() => {
    if (!symbol && placePath !== undefined) reveal({ path: placePath, folder: placeFolder === true }, "/explorer");
  }, [symbol, placePath, placeFolder]);
  // A file's own relations, tests and notes stand beside its code, as a function's do.
  const filePath = !symbol && place && !place.folder ? place.path : undefined;
  const outline = useQuery({
    queryKey: ["outline", workspace?.id, filePath],
    enabled: Boolean(workspace) && filePath !== undefined,
    queryFn: async () => {
      const params = { path: { ws: workspace?.id ?? "" }, query: { path: filePath ?? "" } };
      return must((await api.GET("/api/v1/ws/{ws}/outline", { params })).data);
    },
  });
  const codeOpen = Boolean(symbol) || filePath !== undefined;
  const inspected = symbol ?? (filePath !== undefined ? outline.data?.items.find((s) => isFile(s.id))?.id : undefined);
  const bare = !symbol && !within;
  // biome-ignore lint/correctness/useExhaustiveDependencies: only as the screen opens, not after Back clears it
  useEffect(() => {
    if (bare && last) void setAddress({ in: last.path });
  }, []);
  // On the bare screen no row is picked, whatever was before Back: it can be picked again, and another screen
  // does not lead back to it.
  useEffect(() => {
    if (bare) reveal({ path: "", folder: true }, "/explorer");
  }, [bare]);
  const ws = workspace?.id;
  // With Sync on, Files opens down to the open symbol.
  useFollow(ws, symbol ? { symbol } : undefined);
  const langs = [...new Set((files.data ?? []).map((f) => f.lang))].sort();
  const langCounts: [string, number][] = langs.map((l) => [l, (files.data ?? []).filter((f) => f.lang === l).length]);
  // Read by the key handler, which outlives a render.
  const modeRef = useRef(mode);
  modeRef.current = mode;
  // F opens the filter bar and moves to it (Screens.md "Filter bar"); R reads the open symbol in Reading mode; + and −
  // zoom the graph of the open symbol in and out (spec: Core shortcuts). None while the person is typing, or in a
  // dialog (Help, a ?), which would act on the page behind it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
      if (!["f", "r", "+", "=", "-", "−"].includes(e.key)) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.closest("input, textarea, select, [contenteditable='true'], [role='dialog']") || t.isContentEditable))
        return;
      if (e.key === "r") {
        if (!symbolRef.current) return;
        e.preventDefault();
        navigate({ to: "/read", search: { symbol: symbolRef.current } });
        return;
      }
      if (e.key !== "f") {
        if (!symbolRef.current || modeRef.current === "code") return;
        e.preventDefault();
        setZoomAt((at) => ({ ...at, zoom: zoomed(at.zoom, e.key === "+" || e.key === "=" ? 1 : -1) }));
        return;
      }
      // Without a symbol the bar shows only while a filter is on, and F leaves the toolbar's toggle as it
      // was, so the next symbol opens with the bar as the person left it.
      if (!symbolRef.current && !document.querySelector(".cx-filterbar")) return;
      e.preventDefault();
      if (symbolRef.current) setFiltersOpen(true);
      setFocusBar((n) => n + 1);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [navigate]);
  // F focuses the bar's first filter once the bar is drawn.
  useEffect(() => {
    if (focusBar > 0) document.querySelector<HTMLElement>(".cx-filterbar button")?.focus();
  }, [focusBar]);
  // A saved view (VIEW-09) sets the zoom, the layout and the filters; its link opened the symbol.
  useOpenedView("explorer", (s) => {
    setZoom(s.zoom);
    setMode(s.mode);
    setFilters(filtersOf(s));
    if (isNarrowed(filtersOf(s))) setFiltersOpen(true);
  });
  const symbolPath = symbol ? pathOf(symbol) : undefined;
  const side = useFilesSide(ws, {
    filters: applied,
    selected: symbol,
    within: symbol ? undefined : (within ?? ""),
    onSymbol: select,
    onPath: pick,
    keepPlace: true,
  });
  const filterBar = symbol ? filtersOpen : isNarrowed(filters);
  // At the Project level a click on the symbol's own file goes back in; another file opens its summary.
  const openFile = (path: string) => {
    if (path === symbolPath) return setZoom("file");
    navigate({ to: "/explorer", search: { in: path } });
  };
  // "Show them" in a note on hidden disputed calls. Every other filter that could still hide them goes off too
  // (they are low confidence calls, from any kind of symbol), so that the button never seems to do nothing.
  const showDisputed = useCallback(
    () =>
      setFilters((f) => ({
        ...NO_FILTERS,
        kinds: ALL_KINDS.filter((k) => k === "calls" || f.kinds.includes(k)),
        disputed: true,
      })),
    [],
  );
  return (
    <ShowDisputed value={showDisputed}>
      <Panes
        title="Explorer"
        // With code open the location bar names it, so the code gets the heading's room.
        quietTitle={codeOpen}
        // Split needs the width for the graph beside the code, and the graph shows what Relations lists, so
        // there only a tab that is asked for opens the inspector.
        foldInspector={Boolean(symbol) && mode === "split"}
        inspectorFor={inspected ? `${inspected}\n${tab ?? ""}` : undefined}
        askedTab={symbol && tab ? `${symbol}\n${tab}` : undefined}
        meta={files.data ? `${plural(files.data.length, "file")} indexed` : undefined}
        // No inspector until a file or symbol is open (Screens.md "Explorer"): the search and summaries get the width.
        inspector={
          ws && inspected ? (
            <SymbolInspector
              ws={ws}
              id={inspected}
              tab={tab}
              // Beside its code, what it is linked to: the same code twice would say nothing new.
              usualTab={symbol && mode === "graph" ? "code" : "relations"}
              filters={applied}
              langs={langs}
              onSelect={select}
            />
          ) : undefined
        }
        // The files beside the search and the graph, not under the screens' list (owner, 2026-12-14).
        side={side}
      >
        {ws ? (
          <>
            {!codeOpen && (
              <div className="cx-explorer-toolbar">
                <SavedViews ws={ws} />
              </div>
            )}
            {!codeOpen && <SymbolSearch ws={ws} langs={langs} selected={symbol} onSelect={selectOrFile} />}
            {!symbol && filterBar && <FocusFilters value={filters} langs={langCounts} onChange={setFilters} />}
            {status.isError && testsNarrowed(filters) && (
              <p className="cx-empty" role="alert">
                Could not load the test states, so the Tests filter hides nothing. {status.error.message}
              </p>
            )}
            {!symbol && !within && (files.data?.length === 0 ? <NoCode ws={ws} /> : <WaysIn />)}
            {gone && reading && <p className="cx-empty">Reading the files of this folder.</p>}
            {gone && !reading && (
              <p className="cx-empty">
                <span className="cx-mono">{within}</span> is not in the index. It may have been renamed, deleted or
                ignored since. Pick another file or folder in Files.
              </p>
            )}
            {!symbol && place && files.data && (
              <PlaceSummary ws={ws} place={place} files={files.data} onPick={pick} onSelect={select} />
            )}
            {symbol && (
              <>
                <ExplorerToolbar
                  mode={mode}
                  onMode={(m) => {
                    localStorage.setItem(MODE_KEY, m);
                    setMode(m);
                  }}
                  zoom={zoom}
                  onZoom={setZoom}
                  legend={legend}
                  onLegend={setLegend}
                  filters={filtersOpen}
                  onFilters={setFiltersOpen}
                  narrowed={narrowedCount(filters)}
                  disputed={"include_disputed" in disputedParam(filters)}
                >
                  <SavedViews ws={ws} shown={{ screen: "explorer", state: stateOf(symbol, zoom, mode, filters) }} />
                </ExplorerToolbar>
                {filterBar && <FocusFilters value={filters} langs={langCounts} onChange={setFilters} />}
                {legend && <EdgeLegend />}
                <div className={mode === "split" ? "cx-graph-code" : undefined}>
                  {mode !== "code" &&
                    (zoom === "function" ? (
                      <CallCards key={symbol} ws={ws} id={symbol} filters={applied} onSelect={select} />
                    ) : zoom === "file" || symbolPath === undefined ? (
                      <FocusGraph ws={ws} id={symbol} filters={applied} onSelect={select} />
                    ) : (
                      <ProjectLevel ws={ws} path={symbolPath} onOpen={openFile} />
                    ))}
                  {mode !== "graph" && (
                    <div className="cx-code-pane">
                      <SymbolCode ws={ws} id={symbol} filters={applied} onSelect={select} />
                      <CodeSnippets ws={ws} id={symbol} filters={applied} langs={langs} onSelect={select} />
                    </div>
                  )}
                </div>
              </>
            )}
          </>
        ) : failed ? (
          <p className="cx-empty">Could not load the workspace list. Reload to try again.</p>
        ) : loaded ? (
          <p className="cx-empty">No workspace is open. Run `codeithax serve --open FOLDER`.</p>
        ) : null}
      </Panes>
    </ShowDisputed>
  );
}
