import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useEffect, useSyncExternalStore } from "react";
import { must, useApi } from "../../api.tsx";
import type { FileItem } from "../../model.ts";
import { FileTree } from "../explorer/FileTree.tsx";
import type { Filters } from "../explorer/FocusFilters.tsx";
import { pathOf } from "../notes/marks.tsx";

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

/** `symbol` is a symbol being revealed: its class opens once its file's outline is in, then it is done. */
type State = { ws: string; expanded: Set<string>; place?: Place; symbol?: string; scrollTo?: string };
const EMPTY: State = { ws: "", expanded: new Set() };

/** The Files pane's open rows and picked row, shared by every screen that shows the pane, so moving from
 * Overview to Explorer keeps the tree as it was. Per workspace: another one starts closed. */
let state: State = { ws: "", expanded: new Set() };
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
    if (ws && state.ws !== ws)
      set({ ws, expanded: new Set(), place: undefined, symbol: undefined, scrollTo: undefined });
  }, [ws]);
  return useSyncExternalStore(subscribe, () => (state.ws === ws ? state : EMPTY));
}
/** Closes every row, as a new page does (for tests). */
export const resetFilesPane = () =>
  set({ ws: "", expanded: new Set(), place: undefined, symbol: undefined, scrollTo: undefined });
/** Opens the class of the method being revealed and ends the reveal, so the person can fold it again. */
const openClass = (id: string) => set({ expanded: new Set([...state.expanded, id]), symbol: undefined });
export const setExpanded = (expanded: Set<string>) => set({ expanded });
export const setPlace = (place: Place | undefined) => set({ place, symbol: undefined });

/** The rows to open so a folder, file or symbol shows: its folders, and the file of a symbol. */
export function rowsToOpen(t: Target): string[] {
  const path = "symbol" in t ? pathOf(t.symbol) : t.path;
  if (path === undefined || path === "" || path === ".") return [];
  const folder = !("symbol" in t) && t.folder;
  const parts = path.split("/");
  const dirs = parts.slice(0, folder ? parts.length : -1).map((_, i) => `#dir:${parts.slice(0, i + 1).join("/")}`);
  return [...dirs, ...(folder ? [] : [`#file:${path}`])];
}

/** Opens the tree down to a target, picks its row and scrolls it into view. */
export function reveal(t: Target) {
  const expanded = new Set([...state.expanded, ...rowsToOpen(t)]);
  // A symbol keeps the folder or file row last picked: the Explorer shows its summary again once the
  // symbol is closed.
  if ("symbol" in t) set({ expanded, symbol: t.symbol, scrollTo: t.symbol });
  else if (t.path === "" || t.path === ".") set({ expanded, place: undefined, symbol: undefined });
  else set({ expanded, place: t, symbol: undefined, scrollTo: `${t.folder ? "#dir:" : "#file:"}${t.path}` });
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
  const key = target ? JSON.stringify(target) : "";
  // Not before the workspace is known: its arrival starts the tree afresh, which would undo the reveal.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the key stands for the target
  useEffect(() => {
    if (ws && sync && target) reveal(target);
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
      el.scrollIntoView?.({ block: "nearest" });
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

/** Two arrows chasing each other: the files follow the screen. */
function SyncGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true" focusable="false">
      <path d="M2.5 7A5.5 5.5 0 0 1 12.3 4.2M13.5 9a5.5 5.5 0 0 1-9.8 2.8" stroke="currentColor" />
      <path d="M12.8 1.5v3.2H9.6M3.2 14.5v-3.2h3.2" stroke="currentColor" />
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
 * the screen picks while Sync is on. A symbol row opens it in the Explorer unless the screen says
 * otherwise; a folder or file row goes to `onPath`, where the screen has a use for it. */
export function useFilesSide(
  ws: string | undefined,
  opts: { onPath?: (p: Place) => void; onSymbol?: (id: string) => void; filters?: Filters; selected?: string } = {},
): { label: string; content: ReactNode; tools: ReactNode } | undefined {
  const files = useFiles(ws);
  const s = useFilesState(ws ?? "");
  const [sync] = useFilesSync();
  const navigate = useNavigate();
  useScrollTo(s.scrollTo, Boolean(ws && files.data));
  if (!ws || !files.data) return undefined;
  return {
    label: "Files",
    tools: <SyncToggle />,
    content: (
      <FileTree
        ws={ws}
        files={files.data}
        filters={opts.filters}
        expanded={s.expanded}
        onExpandedChange={setExpanded}
        // The screen's own pick only: a symbol another screen revealed is not picked here.
        selected={opts.selected}
        reveal={sync ? s.symbol : undefined}
        onExpand={openClass}
        onSelectSymbol={(id) =>
          opts.onSymbol ? opts.onSymbol(id) : navigate({ to: "/explorer", search: { symbol: id } })
        }
        selectedPath={s.place}
        onSelectPath={(path, folder) => {
          setPlace({ path, folder });
          opts.onPath?.({ path, folder });
        }}
      />
    ),
  };
}
