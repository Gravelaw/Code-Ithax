import { BookmarksScreen } from "@codeithax/ui-core/views/Bookmarks.tsx";
import { ChangesScreen } from "@codeithax/ui-core/views/Changes.tsx";
import { ErrorsScreen } from "@codeithax/ui-core/views/Errors.tsx";
import { ExplorerScreen } from "@codeithax/ui-core/views/Explorer.tsx";
import { ZOOMS, type Zoom } from "@codeithax/ui-core/views/explorer/ExplorerToolbar.tsx";
import { FlowsScreen } from "@codeithax/ui-core/views/Flows.tsx";
import { ImpactScreen } from "@codeithax/ui-core/views/Impact.tsx";
import { IndexStatusScreen } from "@codeithax/ui-core/views/IndexStatus.tsx";
import { JobsScreen } from "@codeithax/ui-core/views/Jobs.tsx";
import { NotesScreen } from "@codeithax/ui-core/views/Notes.tsx";
import { OverviewScreen } from "@codeithax/ui-core/views/Overview.tsx";
import { ReadingScreen } from "@codeithax/ui-core/views/Reading.tsx";
import { SettingsScreen } from "@codeithax/ui-core/views/Settings.tsx";
import { StatsScreen } from "@codeithax/ui-core/views/Stats.tsx";
import { SummariesScreen } from "@codeithax/ui-core/views/Summaries.tsx";
import { TestsScreen } from "@codeithax/ui-core/views/Tests.tsx";
import { WorkspacesScreen } from "@codeithax/ui-core/views/Workspaces.tsx";
import { createRootRoute, createRoute, createRouter, type RouterHistory, redirect } from "@tanstack/react-router";
import { Shell } from "./shell/Shell.tsx";

const root = createRootRoute({ component: Shell });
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
  component: ExplorerScreen,
  // ?symbol=<id> is the selected symbol, so a selection is a deep link; ?tab= opens one of its inspector
  // tabs (history, say), for links from an editor; ?zoom= opens the graph at project, file or function level.
  validateSearch: (s: Record<string, unknown>): { symbol?: string; tab?: string; zoom?: Zoom } => ({
    ...(typeof s.symbol === "string" ? { symbol: s.symbol } : {}),
    ...(typeof s.tab === "string" ? { tab: s.tab } : {}),
    ...(ZOOMS.includes(s.zoom as Zoom) ? { zoom: s.zoom as Zoom } : {}),
  }),
});
const overview = createRoute({
  getParentRoute: () => root,
  path: "/overview",
  component: OverviewScreen,
  // ?path=<folder> opens that folder's files (Explorer's "Show in Overview").
  validateSearch: (s: Record<string, unknown>): { path?: string } =>
    typeof s.path === "string" ? { path: s.path } : {},
});
const stats = createRoute({ getParentRoute: () => root, path: "/stats", component: StatsScreen });
const tests = createRoute({
  getParentRoute: () => root,
  path: "/tests",
  component: TestsScreen,
  // ?test=<id> is the selected test, so the symbol inspector can link to one.
  validateSearch: (s: Record<string, unknown>): { test?: string } =>
    typeof s.test === "string" ? { test: s.test } : {},
});
const notes = createRoute({
  getParentRoute: () => root,
  path: "/notes",
  component: NotesScreen,
  // ?note=<id> is the selected note, so a note is a link.
  validateSearch: (s: Record<string, unknown>): { note?: string } =>
    typeof s.note === "string" ? { note: s.note } : {},
});
const bookmarks = createRoute({
  getParentRoute: () => root,
  path: "/bookmarks",
  component: BookmarksScreen,
  // ?mark=<id> is the selected bookmark.
  validateSearch: (s: Record<string, unknown>): { mark?: string } =>
    typeof s.mark === "string" ? { mark: s.mark } : {},
});
const flows = createRoute({
  getParentRoute: () => root,
  path: "/flows",
  component: FlowsScreen,
  // ?entry=<id> is the selected entry point.
  validateSearch: (s: Record<string, unknown>): { entry?: string } =>
    typeof s.entry === "string" ? { entry: s.entry } : {},
});
const impact = createRoute({
  getParentRoute: () => root,
  path: "/impact",
  component: ImpactScreen,
  // ?symbol=<id> is the symbol whose change is weighed; without it a pasted diff is.
  validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
    typeof s.symbol === "string" ? { symbol: s.symbol } : {},
});
const changes = createRoute({
  getParentRoute: () => root,
  path: "/changes",
  component: ChangesScreen,
  // ?symbol=<id> is the changed symbol whose diff is shown.
  validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
    typeof s.symbol === "string" ? { symbol: s.symbol } : {},
});
const errors = createRoute({
  getParentRoute: () => root,
  path: "/errors",
  component: ErrorsScreen,
  // ?error=<id> is the selected traced error.
  validateSearch: (s: Record<string, unknown>): { error?: string } =>
    typeof s.error === "string" ? { error: s.error } : {},
});
const indexStatus = createRoute({ getParentRoute: () => root, path: "/index-status", component: IndexStatusScreen });
const jobs = createRoute({
  getParentRoute: () => root,
  path: "/jobs",
  component: JobsScreen,
  // ?job=<id> is the job shown in the inspector.
  validateSearch: (s: Record<string, unknown>): { job?: string } => (typeof s.job === "string" ? { job: s.job } : {}),
});
const summaries = createRoute({
  getParentRoute: () => root,
  path: "/summaries",
  component: SummariesScreen,
  // ?summary=<id> is the summary under review in the inspector.
  validateSearch: (s: Record<string, unknown>): { summary?: string } =>
    typeof s.summary === "string" ? { summary: s.summary } : {},
});

const workspaces = createRoute({
  getParentRoute: () => root,
  path: "/workspaces",
  component: WorkspacesScreen,
  // ?ws=<id> is the workspace shown in the inspector.
  validateSearch: (s: Record<string, unknown>): { ws?: string } => (typeof s.ws === "string" ? { ws: s.ws } : {}),
});
const read = createRoute({
  getParentRoute: () => root,
  path: "/read",
  component: ReadingScreen,
  // ?symbol=<id> is the symbol read; the shell's chrome is hidden here.
  validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
    typeof s.symbol === "string" ? { symbol: s.symbol } : {},
});
const settings = createRoute({ getParentRoute: () => root, path: "/settings", component: SettingsScreen });

export const routeTree = root.addChildren([
  home,
  explorer,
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

export function makeRouter(history?: RouterHistory) {
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
