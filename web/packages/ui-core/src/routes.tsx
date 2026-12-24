import { createRootRoute, createRoute, lazyRouteComponent, redirect } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { VIEW_MODES, type ViewMode, ZOOMS, type Zoom } from "./views/explorer/ExplorerToolbar.tsx";
import { NotFound, NotLoaded, ScreenError } from "./views/Fallback.tsx";
import type { OpenCluster, OverviewSearch } from "./views/Overview.tsx";

/** What every host shows for an address with no screen, and for a screen that could not be shown. */
export const FALLBACKS = { defaultNotFoundComponent: NotFound, defaultErrorComponent: ScreenError };

type Given = Record<string, unknown>;

/** The named parameters that hold text (the router reads `?q=12` as a number). The folder or file picked in
 * Files (`in`) loses the slashes around it, as on the server, so that a typed `?in=tests/` is that folder. */
function text<K extends string>(s: Given, ...keys: K[]): { [P in K]?: string } {
  const held = keys
    .filter((k) => ["string", "number"].includes(typeof s[k]))
    .map((k) => [k, k === "in" ? String(s[k]).replace(/^\/+|\/+$/g, "") : String(s[k])])
    .filter(([, v]) => v !== "");
  return Object.fromEntries(held) as { [P in K]?: string };
}

/** The named parameters that are switched on. */
function on<K extends string>(s: Given, ...keys: K[]): { [P in K]?: true } {
  return Object.fromEntries(keys.filter((k) => s[k] === true).map((k) => [k, true])) as { [P in K]?: true };
}

/** An opened cluster (Overview), which no single value names. */
function openCluster(c: unknown): { cluster?: OpenCluster } {
  const { id, name, from } = (c ?? {}) as Partial<Record<keyof OpenCluster, unknown>>;
  return typeof id === "string" && typeof name === "string" && typeof from === "string"
    ? { cluster: { id, name, from } }
    : {};
}

/** A screen whose code is fetched when it is first opened. A failed fetch is passed on as our own error: for the
 * browser's, the router reloads the page at once, and with the server stopped that leaves no app at all. */
export function onDemand<M extends Record<string, unknown>, N extends keyof M>(load: () => Promise<M>, name: N) {
  return lazyRouteComponent(
    () =>
      load().catch((cause: unknown) => {
        throw new NotLoaded(cause);
      }),
    name,
  );
}

/**
 * Every screen's route, under a root that a host gives: the browser app's shell, or a VS Code panel's
 * (architecture "Shared UI library"). The views link and navigate by these paths and read their search
 * parameters, so every host mounts the same tree. Each screen's code is
 * loaded when it is first opened (one bundle in a panel, whose build has no separate files).
 */
export function makeRouteTree(Root: () => ReactNode) {
  const root = createRootRoute({ component: Root });
  const home = createRoute({
    getParentRoute: () => root,
    path: "/",
    beforeLoad: () => {
      throw redirect({ to: "/explorer" });
    },
  });
  const explorer = createRoute({
    getParentRoute: () => root,
    path: "/explorer",
    component: onDemand(() => import("./views/Explorer.tsx"), "ExplorerScreen"),
    // ?symbol=<id> is the selected symbol, so a selection is a deep link; ?tab= opens one of its inspector
    // tabs (history, say), for links from an editor; ?zoom= opens the graph at project, file or function level;
    // ?view= opens it as its code (first unless the person picked another), the graph, or both side by side
    // (split, the editor panel's);
    // ?in= is the folder or file summed up while no symbol is open.
    validateSearch: (s: Given): { symbol?: string; in?: string; tab?: string; zoom?: Zoom; view?: ViewMode } => ({
      ...(typeof s.symbol === "string" ? { symbol: s.symbol } : {}),
      ...text(s, "in"),
      ...(typeof s.tab === "string" ? { tab: s.tab } : {}),
      ...(ZOOMS.includes(s.zoom as Zoom) ? { zoom: s.zoom as Zoom } : {}),
      ...(VIEW_MODES.includes(s.view as ViewMode) ? { view: s.view as ViewMode } : {}),
    }),
  });
  const ask = createRoute({
    getParentRoute: () => root,
    path: "/ask",
    component: onDemand(() => import("./views/Ask.tsx"), "AskScreen"),
    // ?q=<question> is what was asked, so an answer is a link; ?word=<term> is the word in the inspector.
    validateSearch: (s: Record<string, unknown>): { q?: string; word?: string } => ({
      ...(s.q !== undefined && s.q !== "" ? { q: String(s.q) } : {}),
      ...(s.word !== undefined && s.word !== "" ? { word: String(s.word) } : {}),
    }),
  });
  const overview = createRoute({
    getParentRoute: () => root,
    path: "/overview",
    component: onDemand(() => import("./views/Overview.tsx"), "OverviewScreen"),
    // ?path=<folder> opens that folder's own files (Explorer's "Show in Overview"; empty for the project's
    // root); with ?level= it shows the folders, files or clusters under it. ?cluster= is an opened cluster;
    // the rest are the screen's choices.
    validateSearch: (s: Given): OverviewSearch => ({
      ...(typeof s.path === "string" ? { path: s.path } : {}),
      ...openCluster(s.cluster),
      ...text(s, "level", "confidence", "mark"),
      ...on(s, "table"),
    }),
  });
  const stats = createRoute({
    getParentRoute: () => root,
    path: "/stats",
    component: onDemand(() => import("./views/Stats.tsx"), "StatsScreen"),
    // ?in=<folder> narrows the numbers; ?by= and ?testsby= group them, ?commits= is how far back hotspots look,
    // ?notests= leaves the tests' own code out and ?generated= counts generated code.
    validateSearch: (s: Given) => ({
      ...text(s, "in", "by", "testsby"),
      ...(typeof s.commits === "number" ? { commits: s.commits } : {}),
      ...on(s, "notests", "generated"),
    }),
  });
  const tests = createRoute({
    getParentRoute: () => root,
    path: "/tests",
    component: onDemand(() => import("./views/Tests.tsx"), "TestsScreen"),
    // ?at=<id>, here and on the lists below, is the symbol whose code is shown in the inspector (`Beside`).
    // ?test=<id> is the selected test, so the symbol inspector can link to one; the rest filter the list.
    validateSearch: (s: Given) => text(s, "test", "at", "view", "show", "name", "in"),
  });
  const notes = createRoute({
    getParentRoute: () => root,
    path: "/notes",
    component: onDemand(() => import("./views/Notes.tsx"), "NotesScreen"),
    // ?note=<id> is the selected note, so a note is a link; ?show=, ?find= and ?in=<folder> filter the list.
    validateSearch: (s: Given) => text(s, "note", "at", "show", "find", "in"),
  });
  const bookmarks = createRoute({
    getParentRoute: () => root,
    path: "/bookmarks",
    component: onDemand(() => import("./views/Bookmarks.tsx"), "BookmarksScreen"),
    // ?mark=<id> is the selected bookmark; ?category=, ?review= and ?in=<folder> filter the list.
    validateSearch: (s: Given) => ({ ...text(s, "mark", "at", "category", "in"), ...on(s, "review") }),
  });
  const flows = createRoute({
    getParentRoute: () => root,
    path: "/flows",
    component: onDemand(() => import("./views/Flows.tsx"), "FlowsScreen"),
    // ?entry=<id> is the selected entry point, read at ?step=<id>, ?depth= calls deep, ?disputed= along calls that are not confirmed too; ?kind= and ?in=<folder>
    // filter the list.
    validateSearch: (s: Given) => ({
      ...text(s, "entry", "step", "kind", "in"),
      ...on(s, "disputed"),
      ...(typeof s.depth === "number" ? { depth: s.depth } : {}),
    }),
  });
  const impact = createRoute({
    getParentRoute: () => root,
    path: "/impact",
    component: onDemand(() => import("./views/Impact.tsx"), "ImpactScreen"),
    // Weighs the uncommitted changes; ?symbol=<id> a change to that symbol, ?paste= a pasted diff. ?at=<id> shows a symbol's code beside
    // the lists, ?test=<id> the test it was picked as. ?depth= is how many calls up the callers go, ?unsure= shows the callers that are not
    // confirmed.
    validateSearch: (s: Given) => ({
      ...text(s, "symbol", "at", "test"),
      ...(typeof s.depth === "number" ? { depth: s.depth } : {}),
      ...on(s, "paste", "unsure"),
    }),
  });
  const changes = createRoute({
    getParentRoute: () => root,
    path: "/changes",
    component: onDemand(() => import("./views/Changes.tsx"), "ChangesScreen"),
    // ?symbol=<id> is the changed symbol whose diff is shown; ?in=<folder> filters the list.
    validateSearch: (s: Given) => text(s, "symbol", "in"),
  });
  const errors = createRoute({
    getParentRoute: () => root,
    path: "/errors",
    component: onDemand(() => import("./views/Errors.tsx"), "ErrorsScreen"),
    // ?error=<id> is the selected traced error, ?at=<id> the symbol whose code is shown beside it.
    validateSearch: (s: Given) => text(s, "error", "at"),
  });
  const indexStatus = createRoute({
    getParentRoute: () => root,
    path: "/index-status",
    component: onDemand(() => import("./views/IndexStatus.tsx"), "IndexStatusScreen"),
  });
  const jobs = createRoute({
    getParentRoute: () => root,
    path: "/jobs",
    component: onDemand(() => import("./views/Jobs.tsx"), "JobsScreen"),
    // ?job=<id> is the job shown in the inspector.
    validateSearch: (s: Record<string, unknown>): { job?: string } => (typeof s.job === "string" ? { job: s.job } : {}),
  });
  const summaries = createRoute({
    getParentRoute: () => root,
    path: "/summaries",
    component: onDemand(() => import("./views/Summaries.tsx"), "SummariesScreen"),
    // ?summary=<id> is the summary under review in the inspector; ?show= filters the list.
    validateSearch: (s: Given) => text(s, "summary", "show"),
  });

  const workspaces = createRoute({
    getParentRoute: () => root,
    path: "/workspaces",
    component: onDemand(() => import("./views/Workspaces.tsx"), "WorkspacesScreen"),
    // ?ws=<id> is the workspace shown in the inspector.
    validateSearch: (s: Record<string, unknown>): { ws?: string } => (typeof s.ws === "string" ? { ws: s.ws } : {}),
  });
  const read = createRoute({
    getParentRoute: () => root,
    path: "/read",
    component: onDemand(() => import("./views/Reading.tsx"), "ReadingScreen"),
    // ?symbol=<id> is the symbol read; the shell's chrome is hidden here.
    validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
      typeof s.symbol === "string" ? { symbol: s.symbol } : {},
  });
  const settings = createRoute({
    getParentRoute: () => root,
    path: "/settings",
    component: onDemand(() => import("./views/Settings.tsx"), "SettingsScreen"),
  });
  return root.addChildren([
    home,
    explorer,
    ask,
    errors,
    overview,
    stats,
    tests,
    flows,
    impact,
    changes,
    notes,
    bookmarks,
    indexStatus,
    jobs,
    summaries,
    workspaces,
    settings,
    read,
  ]);
}
