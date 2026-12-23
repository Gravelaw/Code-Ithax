import { createRootRoute, createRoute, lazyRouteComponent, redirect } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { VIEW_MODES, type ViewMode, ZOOMS, type Zoom } from "./views/explorer/ExplorerToolbar.tsx";
import { NotFound, NotLoaded, ScreenError } from "./views/Fallback.tsx";

/** What every host shows for an address with no screen, and for a screen that could not be shown. */
export const FALLBACKS = { defaultNotFoundComponent: NotFound, defaultErrorComponent: ScreenError };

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
    // ?view= opens it as the graph, the code of each use, or both side by side (split, the editor panel's).
    validateSearch: (s: Record<string, unknown>): { symbol?: string; tab?: string; zoom?: Zoom; view?: ViewMode } => ({
      ...(typeof s.symbol === "string" ? { symbol: s.symbol } : {}),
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
    // ?path=<folder> opens that folder's files (Explorer's "Show in Overview").
    validateSearch: (s: Record<string, unknown>): { path?: string } =>
      typeof s.path === "string" ? { path: s.path } : {},
  });
  const stats = createRoute({
    getParentRoute: () => root,
    path: "/stats",
    component: onDemand(() => import("./views/Stats.tsx"), "StatsScreen"),
  });
  const tests = createRoute({
    getParentRoute: () => root,
    path: "/tests",
    component: onDemand(() => import("./views/Tests.tsx"), "TestsScreen"),
    // ?test=<id> is the selected test, so the symbol inspector can link to one.
    validateSearch: (s: Record<string, unknown>): { test?: string } =>
      typeof s.test === "string" ? { test: s.test } : {},
  });
  const notes = createRoute({
    getParentRoute: () => root,
    path: "/notes",
    component: onDemand(() => import("./views/Notes.tsx"), "NotesScreen"),
    // ?note=<id> is the selected note, so a note is a link.
    validateSearch: (s: Record<string, unknown>): { note?: string } =>
      typeof s.note === "string" ? { note: s.note } : {},
  });
  const bookmarks = createRoute({
    getParentRoute: () => root,
    path: "/bookmarks",
    component: onDemand(() => import("./views/Bookmarks.tsx"), "BookmarksScreen"),
    // ?mark=<id> is the selected bookmark.
    validateSearch: (s: Record<string, unknown>): { mark?: string } =>
      typeof s.mark === "string" ? { mark: s.mark } : {},
  });
  const flows = createRoute({
    getParentRoute: () => root,
    path: "/flows",
    component: onDemand(() => import("./views/Flows.tsx"), "FlowsScreen"),
    // ?entry=<id> is the selected entry point.
    validateSearch: (s: Record<string, unknown>): { entry?: string } =>
      typeof s.entry === "string" ? { entry: s.entry } : {},
  });
  const impact = createRoute({
    getParentRoute: () => root,
    path: "/impact",
    component: onDemand(() => import("./views/Impact.tsx"), "ImpactScreen"),
    // ?symbol=<id> is the symbol whose change is weighed; without it a pasted diff is.
    validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
      typeof s.symbol === "string" ? { symbol: s.symbol } : {},
  });
  const changes = createRoute({
    getParentRoute: () => root,
    path: "/changes",
    component: onDemand(() => import("./views/Changes.tsx"), "ChangesScreen"),
    // ?symbol=<id> is the changed symbol whose diff is shown.
    validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
      typeof s.symbol === "string" ? { symbol: s.symbol } : {},
  });
  const errors = createRoute({
    getParentRoute: () => root,
    path: "/errors",
    component: onDemand(() => import("./views/Errors.tsx"), "ErrorsScreen"),
    // ?error=<id> is the selected traced error.
    validateSearch: (s: Record<string, unknown>): { error?: string } =>
      typeof s.error === "string" ? { error: s.error } : {},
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
    // ?summary=<id> is the summary under review in the inspector.
    validateSearch: (s: Record<string, unknown>): { summary?: string } =>
      typeof s.summary === "string" ? { summary: s.summary } : {},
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
