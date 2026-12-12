import { createRootRoute, createRoute, createRouter, type RouterHistory, redirect } from "@tanstack/react-router";
import { BookmarksScreen } from "./screens/Bookmarks.tsx";
import { ChangesScreen } from "./screens/Changes.tsx";
import { ErrorsScreen } from "./screens/Errors.tsx";
import { ExplorerScreen } from "./screens/Explorer.tsx";
import { FlowsScreen } from "./screens/Flows.tsx";
import { ImpactScreen } from "./screens/Impact.tsx";
import { IndexStatusScreen } from "./screens/IndexStatus.tsx";
import { NotesScreen } from "./screens/Notes.tsx";
import { OverviewScreen } from "./screens/Overview.tsx";
import { StatsScreen } from "./screens/Stats.tsx";
import { TestsScreen } from "./screens/Tests.tsx";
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
  // ?symbol=<id> is the selected symbol, so a selection is a deep link.
  validateSearch: (s: Record<string, unknown>): { symbol?: string } =>
    typeof s.symbol === "string" ? { symbol: s.symbol } : {},
});
const overview = createRoute({ getParentRoute: () => root, path: "/overview", component: OverviewScreen });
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
]);

export function makeRouter(history?: RouterHistory) {
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
