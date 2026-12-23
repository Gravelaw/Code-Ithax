/** What the app keeps of the server's answers, by the first part of each query key, and what makes an answer
 * out of date (C2 of the 2026-12 design review). A key is `[name, workspace, ...]`; those in SHARED belong to
 * no one workspace. A key whose name is not here does not compile, so a new query says when it is read again.
 *
 * - `edges`: an index pass, or a check that confirms, disputes or rebinds edges
 * - `index`: an index pass
 * - `job`: the end of any job (a test run, coverage, a history read, indexing)
 * - `own`: only its own event in `live.ts`, or what the person does on its screen */
type When = "edges" | "index" | "job" | "own";

export const QUERIES = {
  symbol: ["edges"],
  references: ["edges"],
  calls: ["edges"],
  focus: ["edges"],
  modules: ["edges"],
  files: ["index", "job"],
  // By file: an index pass that names its files reads only those again.
  outline: ["own"],
  source: ["own"],
  "error-line": ["index"],
  search: ["index"],
  editor: ["index"],
  "symbol-blocks": ["index"],
  "start-here": ["index"],
  "symbol-docs": ["index"],
  clusters: ["index"],
  // Answers and the project's words are worked out from the index (NAV-05, NAV-06).
  explore: ["index"],
  concepts: ["index"],
  concept: ["index"],
  workspaces: ["index"],
  // The Workspaces inspector's counts, size and index time.
  workspace: ["index"],
  // A whole pass may take the commit's stats snapshot (ADR-42).
  stats: ["index"],
  "stats-trend": ["index", "job"],
  "stats-health": ["index", "job"],
  "test-summary": ["index", "job"],
  // They follow their code (NOTE-02, ADPT-08), and a summary turns stale with it (DOC-05).
  notes: ["index"],
  bookmarks: ["index"],
  summaries: ["index"],
  summary: ["index"],
  "call-suggestions": ["index"],
  // A pull can bring saved views with the code; one that brings only views is read on the window's next focus.
  views: ["index"],
  flows: ["index"],
  // A flow's steps say whether a test's coverage ran them (ADR-51).
  "flow-trace": ["index", "job"],
  // Tests to run follow coverage and test links (ADPT-03).
  impact: ["index", "job"],
  // Uncommitted changes and diffs are read from the files again (ADR-54, ADR-56).
  uncommitted: ["index"],
  "symbol-diff": ["index"],
  "graph-changes": ["index"],
  history: ["job"],
  // A hotspot's score counts its lines now, and a history read adds commits to the window (ADR-55).
  hotspots: ["index", "job"],
  tests: ["job"],
  // The rail's count of tests found (the shell).
  "tests-count": ["job"],
  "test-status": ["job"],
  "tests-for": ["job"],
  "test-links": ["job"],
  "test-coverage": ["job"],
  "test-gaps": ["job"],
  "test-unreached": ["job"],
  "test-map": ["job"],
  "tests-flaky": ["job"],
  "test-history": ["job"],
  // Suspects are ranked by the tests' last results and coverage, the path's neighbours by test links and
  // coverage (TRACE-04, TRACE-05).
  "error-suspects": ["index", "job"],
  "error-graph": ["index", "job"],
  // Whether the test an error came from passes now.
  errors: ["job"],
  error: ["job"],
  "error-hypotheses": ["own"],
  jobs: ["job"],
  job: ["own"], // asked again while it runs
  approvals: ["own"],
  "node-styles": ["own"],
  "notes-sharing": ["own"],
  "block-cases": ["own"],
  "ws-settings": ["own"],
  "editor-settings": ["own"],
  "editor-command": ["own"],
  llm: ["own"],
  hello: ["own"],
} as const satisfies Record<string, readonly When[]>;

export type QueryName = keyof typeof QUERIES;

declare module "@tanstack/react-query" {
  interface Register {
    queryKey: readonly [QueryName, ...unknown[]];
  }
}

/** Not of one workspace: the list of them, and what is set for the whole program. */
export const SHARED: ReadonlySet<QueryName> = new Set([
  "workspaces",
  "editor-settings",
  "editor-command",
  "llm",
  "hello",
]);

/** Everything kept under a name: in one workspace, or in all when the name is shared or no workspace is known. */
export const all = (name: QueryName, ws?: string) => ({
  queryKey: (SHARED.has(name) || !ws ? [name] : [name, ws]) as [QueryName, ...string[]],
});

/** The names out of date after one of these. */
export function outdated(...after: When[]): QueryName[] {
  return (Object.keys(QUERIES) as QueryName[]).filter((name) =>
    (QUERIES[name] as readonly When[]).some((when) => after.includes(when)),
  );
}
