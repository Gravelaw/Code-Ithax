import { useQuery } from "@tanstack/react-query";
import { useMatch, useNavigate } from "@tanstack/react-router";
import { type ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useSyncExternalStore } from "react";
import { must, useApi } from "../../api.tsx";
import type { FileItem } from "../../model.ts";
import { FileTree, rowOf } from "../explorer/FileTree.tsx";
import type { Filters } from "../explorer/FocusFilters.tsx";
import { pathOf } from "../notes/marks.tsx";
import { isStacked } from "../Panes.tsx";

/** All indexed files, page by page (the API caps a page at 500). */
export function useFiles(ws: string | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["files", ws],
    enabled: Boolean(ws),
    queryFn: async () => {
      const all: FileItem[] = [];
      for (let offset = 0; ; offset += 500) {
        const res = await api.GET("/api/v1/ws/{ws}/files", {
          params: { path: { ws: ws ?? "" }, query: { limit: 500, offset } },
        });
        const data = must(res.data);
        all.push(...data.items);
        const total = Object.values(data.counts).reduce((a: number, b: number) => a + b, 0);
        if (all.length >= total || data.items.length === 0) return all;
      }
    },
  });
}

export type Place = { path: string; folder: boolean };
/** What the Files pane points at: a folder or file row, or a symbol's row inside its file. */
export type Target = Place | { symbol: string };

/** `symbol` is a symbol being revealed: its class opens once its file's outline is in, then it is done.
 * `places` is each screen's own picked folder or file row, by its route. */
type State = {
  ws: string;
  expanded: Set<string>;
  places: Record<string, Place | undefined>;
  symbol?: string;
  scrollTo?: string;
};
const EMPTY: State = { ws: "", expanded: new Set(), places: {} };

/** The Files pane's open rows, shared by every screen that shows the pane, so moving from Overview to
 * Explorer keeps the tree as it was. Per workspace: another one starts closed. */
let state: State = EMPTY;
const listeners = new Set<() => void>();
function set(next: Partial<State>) {
  state = { ...state, ...next };
  for (const l of listeners) l();
}
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useFilesState(ws: string) {
  // Another workspace has other folders: its tree starts closed, with nothing picked.
  useEffect(() => {
    if (ws && state.ws !== ws) set({ ws, expanded: new Set(), places: {}, symbol: undefined, scrollTo: undefined });
  }, [ws]);
  return useSyncExternalStore(subscribe, () => (state.ws === ws ? state : EMPTY));
}
/** Closes every row, as a new page does (for tests). */
export const resetFilesPane = () =>
  set({ ws: "", expanded: new Set(), places: {}, symbol: undefined, scrollTo: undefined });
/** Opens the rows the symbol being revealed is in and ends the reveal, so the person can fold it again. */
const openRows = (ids: string[]) => set({ expanded: new Set([...state.expanded, ...ids]), symbol: undefined });
export const setExpanded = (expanded: Set<string>) => set({ expanded });
/** The folder a click is taking `screen` to: showing it there must not open again what the click folded. */
let clicked: { row: string; screen: string } | undefined;
const toggleRow = (id: string) => {
  const expanded = new Set(state.expanded);
  if (!expanded.delete(id)) expanded.add(id);
  set({ expanded });
};
const setPlace = (screen: string, place: Place | undefined) =>
  set({ places: { ...state.places, [screen]: place }, symbol: undefined });
/** The route the screen was drawn for. Not the location: that is the next screen's while this one closes. */
const useScreen = (): string => String(useMatch({ strict: false }).fullPath);

/** The rows to open so a folder, file or symbol shows: its folders, and the file of a symbol. */
export function rowsToOpen(t: Target): string[] {
  const path = "symbol" in t ? pathOf(t.symbol) : t.path;
  if (path === undefined || path === "" || path === ".") return [];
  const folder = !("symbol" in t) && t.folder;
  const parts = path.split("/");
  const dirs = parts.slice(0, folder ? parts.length : -1).map((_, i) => `#dir:${parts.slice(0, i + 1).join("/")}`);
  return [...dirs, ...(folder ? [] : [`#file:${path}`])];
}

/** Opens the tree down to a target, picks its row on `screen` and scrolls it into view. */
export function reveal(t: Target, screen: string) {
  const rows = rowsToOpen(t);
  const expanded = new Set([
    ...state.expanded,
    ...(rows.at(-1) === clicked?.row && screen === clicked?.screen ? rows.slice(0, -1) : rows),
  ]);
  clicked = undefined;
  const pick = (place: Place | undefined) => ({ ...state.places, [screen]: place });
  // A symbol keeps the folder or file row last picked: the Explorer shows its summary again once the
  // symbol is closed.
  if ("symbol" in t) set({ expanded, symbol: t.symbol, scrollTo: rowOf(t.symbol) });
  else if (t.path === "" || t.path === ".") set({ expanded, places: pick(undefined), symbol: undefined });
  else set({ expanded, places: pick(t), symbol: undefined, scrollTo: `${t.folder ? "#dir:" : "#file:"}${t.path}` });
}

const SYNC_KEY = "codeithax.filesSync";
const syncListeners = new Set<() => void>();
/** Whether the Files pane follows what is picked on the screen (on unless the person turned it off). */
export function useFilesSync(): [boolean, (on: boolean) => void] {
  const on = useSyncExternalStore(
    (l) => {
      syncListeners.add(l);
      return () => syncListeners.delete(l);
    },
    () => localStorage.getItem(SYNC_KEY) !== "0",
  );
  return [
    on,
    (next) => {
      if (next) localStorage.removeItem(SYNC_KEY);
      else localStorage.setItem(SYNC_KEY, "0");
      for (const l of syncListeners) l();
    },
  ];
}

/** Points the Files pane at what the screen has picked, while Sync is on: when the pick changes, and when
 * Sync is turned on again. */
export function useFollow(ws: string | undefined, target: Target | undefined) {
  useFilesState(ws ?? ""); // its workspace first, so a reveal is not undone by the switch
  const [sync] = useFilesSync();
  const screen = useScreen();
  const key = target ? JSON.stringify(target) : "";
  // Not before the workspace is known: its arrival starts the tree afresh, which would undo the reveal.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the key stands for the target
  useEffect(() => {
    if (ws && sync && target) reveal(target, screen);
  }, [key, sync, ws]);
}

/** Scrolls the row last revealed into view once it is drawn: when the pane itself is drawn (on a deep link
 * the files load after the reveal), and a symbol's row once its file's outline is in. It gives up after a
 * while, so a row a filter hides is not scrolled to long after. */
function useScrollTo(id: string | undefined, drawn: boolean) {
  useEffect(() => {
    if (!id || !drawn) return;
    const find = () => document.querySelector<HTMLElement>(`.cx-side [data-key="${CSS.escape(id)}"]`);
    const go = (el: HTMLElement) => {
      const list = el.closest(".cx-side-body");
      // With the panes stacked the page scrolls too: move the list only, not the page off what was picked.
      if (list && isStacked()) {
        const row = el.getBoundingClientRect();
        const box = list.getBoundingClientRect();
        // As block "nearest" does: a row in view stays where it is.
        if (row.top < box.top) list.scrollTop += row.top - box.top;
        else if (row.bottom > box.bottom) list.scrollTop += row.bottom - box.bottom;
      } else el.scrollIntoView?.({ block: "nearest" });
      set({ scrollTo: undefined });
    };
    const now = find();
    if (now) return go(now);
    const tree = document.querySelector(".cx-side");
    if (!tree) return;
    const watch = new MutationObserver(() => {
      const el = find();
      if (el) {
        watch.disconnect();
        go(el);
      }
    });
    watch.observe(tree, { childList: true, subtree: true });
    const stop = setTimeout(() => watch.disconnect(), 10_000);
    return () => {
      watch.disconnect();
      clearTimeout(stop);
    };
  }, [id, drawn]);
}

/** A target, as editors mark "show the open file": two round arrows read as Refresh. */
function SyncGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true" focusable="false">
      <circle cx="8" cy="8" r="4.5" stroke="currentColor" />
      <path d="M8 1v4M8 11v4M1 8h4M11 8h4" stroke="currentColor" />
    </svg>
  );
}

function SyncToggle() {
  const [sync, setSync] = useFilesSync();
  const words = sync
    ? "Sync is on: Files opens to what you pick on this screen. Click to turn it off."
    : "Sync is off. Click to have Files open to what you pick on this screen.";
  return (
    <button
      type="button"
      className="cx-icon-button cx-pane-toggle cx-files-sync"
      aria-label="Sync files with this screen"
      aria-pressed={sync}
      title={words}
      onClick={() => setSync(!sync)}
    >
      <SyncGlyph />
    </button>
  );
}

/** The Files pane for any screen (Panes `side`): the project's folders, files and symbols, following what
 * the screen picks while Sync is on. A row opens what it names, the same on every screen (owner, 2026-12-24): a
 * folder's opens or folds it in the tree, a file's shows its code and a symbol's the symbol, both in the Explorer.
 * The Explorer and the Overview show the folder or file themselves (`onPath`); Impact weighs the symbol. The picked
 * row is this screen's own and goes with it; `keepPlace` (the Explorer, which
 * shows a summary of it) keeps it for when the person comes back. */
export function useFilesSide(
  ws: string | undefined,
  opts: {
    onPath?: (p: Place) => void;
    onSymbol?: (id: string) => void;
    filters?: Filters;
    selected?: string;
    /** The folder or file the screen shows, by its address ("" for none): its row is the picked one. */
    within?: string;
    keepPlace?: boolean;
  } = {},
): { label: string; content: ReactNode; tools: ReactNode } | undefined {
  const files = useFiles(ws);
  const s = useFilesState(ws ?? "");
  const [sync] = useFilesSync();
  const navigate = useNavigate();
  const screen = useScreen();
  const { keepPlace = false, onPath } = opts;
  useEffect(() => {
    return () => {
      clicked = undefined;
      if (!keepPlace) setPlace(screen, undefined);
    };
  }, [keepPlace, screen]);
  useScrollTo(s.scrollTo, Boolean(ws && files.data));
  // The tree is drawn again only when what it shows changed, not each time its screen is: a hover on the
  // Overview draws the screen, and hundreds of rows with it made the pointer lag (NFR-04).
  const { filters, selected, within, onSymbol } = opts;
  const now = useRef({ onPath, onSymbol, within });
  useLayoutEffect(() => {
    now.current = { onPath, onSymbol, within };
  });
  const place = s.places[screen];
  const [expanded, shown] = [s.expanded, sync ? s.symbol : undefined];
  const selectedPath = useMemo(() => {
    if (within === undefined) return place;
    return within ? { path: within, folder: !files.data?.some((f) => f.path === within) } : undefined;
  }, [within, place, files.data]);
  const content = useMemo(
    () =>
      ws &&
      files.data && (
        <FileTree
          ws={ws}
          files={files.data}
          filters={filters}
          expanded={expanded}
          onExpandedChange={setExpanded}
          // The screen's own pick only: a symbol another screen revealed is not picked here.
          selected={selected}
          reveal={shown}
          onExpand={openRows}
          onSelectSymbol={(id) => {
            if (now.current.onSymbol) now.current.onSymbol(id);
            else void navigate({ to: "/explorer", search: { symbol: id } });
          }}
          selectedPath={selectedPath}
          onSelectPath={(path, folder) => {
            if (folder) toggleRow(`#dir:${path}`);
            if (now.current.onPath) {
              // Only a click that moves the screen: a second one on the folder shown is followed by no reveal.
              if (folder && path !== selectedPath?.path) clicked = { row: `#dir:${path}`, screen };
              if (now.current.within === undefined) setPlace(screen, { path, folder });
              now.current.onPath({ path, folder });
            } else if (!folder) void navigate({ to: "/explorer", search: { in: path } });
          }}
        />
      ),
    [ws, files.data, filters, expanded, selected, shown, selectedPath, screen, navigate],
  );
  return content ? { label: "Files", tools: <SyncToggle />, content } : undefined;
}
