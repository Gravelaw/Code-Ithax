# Code-Ithax — Build Plan

Dec 8, 2026 · @Akshay

## Approach

We build the full product from the ground up in seven phases, with AI coding agents doing most of the work. Progress is measured by gates, not by calendar time. There is no throwaway MVP: phase 0 lays down the final data model, IDs, job runner and adapter interfaces, and every later phase adds complete features on top of them.

### Build principles

1.  **Foundations first.** Symbol IDs, the SQLite schema (including notes and history tables), the job runner and the adapter interfaces are built in phase 0 and do not change shape later.

2.  **Vertical slices.** Each feature ships through all layers at once: engine, REST, MCP tool, UI, tests and docs. A feature is not done until an agent can use it too.

3.  **Python first, then widen.** Each subsystem is finished for Python, then JS/TS, then C++. Python gives the fastest feedback (one-run per-test coverage).

4.  **Dogfood.** From the end of phase 1, Code-Ithax indexes its own repository every day in CI.

5.  **Measure.** Performance targets from the spec are CI benchmarks from the start, not a final clean-up.

6.  **Pin and verify.** Exact versions for tree-sitter, grammars and the MCP SDK. Upgrades go through golden-file tests.

## Work queue

The ordered list agents work from (AGENTS.md, "The loop"). The top item is next. Each line is one pull
request; update this list in the PR that changes it. Reproduced correctness bugs come before features,
because the file watcher and every later phase build on the index being right.

**Done so far:** NAV-01 filters (#14); index integrity (#16); incremental edge refresh and the
unchanged-file skip (#21); Explorer API, typed REST and `/source` (#23); consistent reads (#24); file
watcher with nested `.gitignore` (#25); index accuracy (#26); go to definition and find references
(#28); project stats (#30); watcher jobs and polling fallback (#31); call hierarchy and module graph
(#32); incremental import tier (#33); parse pool and batch writes (#34); reads and writes (#35, #39);
Jedi upgrade of Python calls (#38); JS and TS adapters (#40, #49); Jedi helper process (#41);
`tsconfig.json` paths and workspace packages (#53); focus graph endpoint (#57); JS/TS follow-ups (#58, #61); confidence and kind filters on edges and references (#63, #65); open in editor (#67, #78); `parent` on Focus graph nodes (#80); NFR-01 to NFR-03
measured (#83); JS/TS reads and writes (#84); Jedi reads (#85); disputed edges. Frontend: design fixes (#17), web workspace and shell (#18, #19),
Explorer search (#22), inspector Code and Relations tabs (#27), file tree (#29), Index status screen
(#36), re-index error handling (#37), live index and WebSocket (#44), go to definition and references
(#45), call tree (#46), Overview graph (#47), Project stats screen (#48), edge confidence and the Jedi
check (#50), review minors (#56), Focus graph and filter bar (#60 to #82), show disputed calls (#89),
combined graph and code view in the browser app (ADPT-06, #97).

**Now** (as of 2026-12-22; the lanes below are finished unless they name a next item. Next for this list:
"Journeys by career level" under the Journeys lane, items 2 to 9 in order)

0. **Clicks and simple screens** (owner, 2026-12-24: every screen judged by what someone new expects; the five
   rules are first under "Interaction rules" in the spec). Four pull requests, in order:
   1. Files opens a file's code on every screen, lists methods, and never filters; the path at the top is
      links; files go by their names; Folder is a choice on the screens it narrows (VIEW-03, NAV-01, NAV-04).
      Done in the PR that adds this item.
   2. A bookmark, note, test, error step and Impact caller show their code beside the list (ADPT-08, NOTE-01,
      TEST-01, TRACE-04, ADPT-03). Done in the PR after it.
   3. Screens open on their most useful answer: the first screen on the project, Impact on the uncommitted
      changes, Tests on the list (found on opening a trusted project), Changes without the compare form open,
      Errors on the newest error (VIEW-01, ADPT-03, TEST-01, HIST-06, TRACE-02). Done in the PR after that.
   4. The function page with code and links first (Filters, Legend and Saved views behind Options) and only
      unsure links labelled; a shorter menu (Keep folded, Impact the second part of Changes); plainer words, as
      listed in `design/system/Screens.md` (VIEW-05, VIEW-06, NAV-01, HIST-02, ADPT-03). Done in the last PR.
1. Done (#324): the beta-run and tutorial-run bugs #321 and #323 left (VIEW-01, VIEW-02, STATS-05,
   WS-01, NAV-02, ADPT-02, TRACE-04, NOTE-01): Project stats says finding tests needs trust on an
   untrusted workspace; a graph wider than its pane says so and scrolls by keys; the server's terminal
   shows plain warning lines, not JSON; switching workspace keeps the screen; `GET /symbol` lists every
   kind of relation (the inspector's Reads, Tests and Inherits groups were always empty) and Covered by
   lists the tests the Tests tab lists; a package's `__main__.py` is an entry point; the error path no
   longer sits right of an empty column; long names stay in their Explorer cards; note bodies are
   rendered Markdown. The build uses another pnpm 10 when corepack's cannot download pnpm.
2. Done (#324): the open review minors (#282's `cx-visually-hidden` home and `withCode` tests, #323's
   traceability row; #309's were fixed in #314), and #324's three in the next PR (a comment before a
   `__main__.py` docstring, tests with no symbol in Covered by, Reading mode's caller count). Left for the owner: Docs site PR 320's `paths` miss
   `pyproject.toml` and `uv.lock` (`.github/`).
3. Simplicity lane item 3. Done (#326): Overview, Flows and Impact reviewed for cognitive load: no empty
   inspector (Overview shows one for Start here or a cluster, Flows for a selected entry point), one-line
   intros in place of the hint paragraphs, Flows' Kind as a segmented control on one row with the folder
   filter, Impact's diff field as wide as the pane with its controls under it. The design-token pass
   followed (Simplicity lane item 4).
4. Phase 6, frontend: the NFR-04 frame rate measured in the browser (done, #327: 23 frames per second
   while pointing at 2,000 Overview boxes, 42 to 48 after memoising them), and the WCAG 2.1 AA
   accessibility audit of the screens and the list-based graph views (done, #328: axe over every screen
   in both colour schemes and a keyboard pass; the Overview and Project-level box names fixed; left:
   screen reader runs by a person, the Phase 5 panels; 400% zoom and reflow followed, 2026-12-22; see
   `docs/reviews/accessibility-2026-12.md`).
5. Phase 2 and 3 web leftovers: the Test map graph mode, live test results on the graph (done, #329: the
   Tests screen's Map view, `GET /tests/map`, recoloured as each `tests.result` event arrives).
6. Phase 5: VS Code panels from ui-core (graph, call tree, test map, stats, the graph and code view)
   that follow the cursor (done, #336, #339, the graph and code view as the panel's graph), with a Run block command (done, #337); test-to-code links in the Testing view (done, #337); the
   JupyterLab frontend (side panel, cell toolbar, note markers, ui-core panels; done, #340 and this PR); remote setups (SSH,
   WSL, containers, Codespaces) checked end to end (in progress: VS Code's remote extension host checked with `code serve-web`, which found and fixed Testing view IDs VS Code refused; `docs/guides/remote.md` says what to install where and lists the checks; a run on a real SSH host, WSL and a codespace needs a person); the extensions' end-to-end tests (done for both, #343 and this PR; running them in CI is the owner's `.github` change).
7. The design and frontend review of 2026-12-22 (owner's ask): the report is done
   (`docs/reviews/design-frontend-2026-12.md`); its fixes are the "Design and frontend review lane" below.
8. Waiting on the owner: merging PR 320 and setting Pages to GitHub Actions; pre-release builds on the
   VS Code Marketplace and Open VSX (PyPI is done: `code-ithax` 0.1.0 was uploaded on 2026-12-24 by the
   upload job in `release.yml` through a trusted publisher; `docs/guides/release.md` has the steps); the subscription route for LLM features (MCP deprecated
   sampling in its 2026-07-28 spec, SEP-2577); outside beta users. Seen in the beta but not planned: ava
   tests (ky's) are not recognized; a new test framework needs a spec change first.
8. Leftovers (2026-12-22). Done (#352): 400% zoom and reflow (NFR-11); a picked folder or file row in
   Files is each screen's own (the open minors of #338 and #349). Done (#356): the other open minors (README links
   for PyPI, git log encoding, corepack on Node 25, the licence policy for build tools), and the speed
   targets measured on real projects (`scripts/bench_index.py --real`, item "Performance pass" under
   Phase 6). Done (#359): saved views (VIEW-09, ADR-85). Done (#362): graph overlays on the
   Overview (VIEW-07, ADR-86). Done (this PR): the VS Code and JupyterLab panels pass the accessibility
   rules (NFR-11, `docs/reviews/accessibility-2026-12.md`).

**Backend lane**

1. C++ and JS/TS follow-ups. Done (#96, #101): the #55 review minors in extraction and the name
   fallback; include folders from `compile_commands.json` (angle includes only through them; ADR-29
   addendum 2), self-includes, tsconfig references to configs with other names, the extended-config set
   read off the watcher thread (IDX-03, IDX-06); GoogleTest, Catch2 and CTest reports and parsers (#108).
   The C++ TestAdapters (`tests_sub/cpp/adapters.py`, #112), driven by the backend registry (#118).
   Their review minors (#117), and #117's: CTest properties that change results, probes per place
   and only for the executables a run needs. The per-workspace build command run before C++ tests
   (WS-02, ADR-36) and environment detection (uv, Poetry, conda, pnpm and yarn).
2. Done (#143, #149): C++ follow-ups. `using` declarations and directives; calls looked up in
   the files a file includes, with argument counts from their declarations (ADR-41); C++ in the
   benchmark (`scripts/bench_index.py --cpp`) and the dogfood check (`scripts/dogfood.py`, every
   language of this repository, C++ from its fixtures); the per-pass C++ store check bounded to what
   the changed files touch (ADR-41 addendum). CI runs both (jobs `dogfood` and `bench`), on every
   run and nightly (#160).
3. Done (#87): CI jobs `test-sqlite-min` (the suite on SQLite 3.43.0) and `bench` (NFR-01 to NFR-03
   budgets on the 106,000-line project; on a hosted runner the focus graph took 120 ms of its 200 ms).
4. Done (#88): `include_disputed` on every edge, reference and graph read (REST and MCP; `disputed` on
   each edge row, a count on module-graph links), for the frontend's toggle to show disputed edges.
   Its review minors (dispute rule without a bound-variable list, schema 20, REST and MCP tests) are in
   #91.
5. Phase 2, tests (TEST-*). Done: the pytest adapter (ADR-32, #95); tests and results stored and served
   with `/tests`, `/tests/discover`, `/tests/run` and `tests.result` events (#100). Static and
   naming links (`tests` edges, ADR-33) and test status per symbol (`/tests/status`, `/tests/for`,
   #103). A framework registry, so discovery and runs use every adapter the project uses (pytest and
   the JS lane's Vitest, Jest and Mocha; ADR-32 addendum, #106). `/tests/links` (the symbols a test
   is linked to) and `test_states` on `/references` and MCP `find_references` (#109). The coverage
   methods of the TestAdapter interface take the project (ADR-32 amendment 2) and pytest measures
   every test's coverage in one run (#111). The `tests.coverage` job storing each test's lines per
   symbol, and `/tests/coverage` (ADR-34, #115). `covers` edges and coverage as a link type
   (ADR-34 addendum, #116). The C++ adapters in the framework registry, C++ tests counted as their
   `TEST` symbols (ADR-33 addendum), state.db version 3 (#118). Coverage of a changed file served as
   stale and linking nothing (ADR-34 addendum 3, #119). Calls seen during pytest coverage runs as
   runtime evidence on call edges (ADR-35, state.db version 4, #122). Its minors and `measured` on
   `/tests/coverage` (state.db version 5, #127). MCP `list_tests`, `get_tests_for`,
   `get_code_for_test` and `coverage_gaps`, and `GET /tests/gaps` (TEST-07, #128). MCP
   `run_tests` under a per-folder agent policy set with `codeithax policy`, approvals over REST (ADR-37,
   #132, #135). Lines no test reaches for pytest (`GET /tests/unreached`, MCP `untested_lines`,
   ADR-39, state.db version 6, #137). Statement lines from JS and C++ coverage (#140). Test stats for a
   folder or file (`GET /tests/summary`, STATS-05, #146). Run history per test and flaky tests, test
   counts by state and per framework, language or folder (TEST-06, STATS-04, ADR-40; MCP
   `get_test_stats`, `get_test_history`; #147). Stats snapshots per commit and their trend (STATS-08,
   ADR-42, state.db version 8; `GET /stats/trend`, MCP `get_stats_trend`; #151). Health counts (STATS-07, ADR-44: import cycles,
   unused functions, unreadable files, notes needing review; `GET /stats/health`, MCP
   `get_project_health`; #154). Phase 3 notes: notes on symbols kept on them by ID,
   fingerprint and text likeness after every pass, needs-review, filters (NOTE-01, -02, -03, -06;
   ADR-45; REST `/notes`, MCP `list_notes`; #157). The #157 minors (re-anchoring under the
   index lock, peers left out of the likeness step, state.db version 9; #159). Git sharing as
   `.codeithax/notes` JSON files (NOTE-04, ADR-46, state.db version 10; #162). MCP `add_note`
   under the agent policy (ADR-37 addendum) with the #162 minors (#164). Bookmarks anchored
   as notes are and node labels, colours and tooltips by symbol ID (ADPT-07, -08; ADR-48, state.db
   version 12; REST `/bookmarks`, `/node-styles`; #169). Notes on inner blocks by block path
   confirmed by text (NOTE-01, -02; ADR-49, state.db version 13) with the #169 minors (#170). The #170
   minors (blocks in anonymous callbacks, block lines kept out of shared files; #173). Error
   tracing, part 1 (TRACE-02 for Python, TRACE-03, TRACE-10, TRACE-11; ADR-50, state.db version 14):
   Python tracebacks and pytest reports parsed, frames mapped to symbols (library and unmapped frames
   marked; a moved function found by its name), repeats grouped by path, secrets redacted; REST
   `/errors`, MCP `trace_error` (#177). Node and V8 stacks (ADR-50 addendum) and the #177 minor (#182).
   C++ sanitizer reports and gdb and lldb backtraces (ADR-50 addendum 2) and the #182 minors (#185).
   Suspects ranked on request (TRACE-05, ADR-52) and the #185 minors (#190). The error path on the graph
   (TRACE-04 server side, ADR-53; the screen is the frontend's) and the #190 minors (#194). Runtime
   edges from traces (TRACE-08, ADR-53 addendum) and the #194 minors (#196). Errors captured
   from failing tests (TRACE-01, ADR-50 addendum 3, state.db version 15) and the #196 minors (#199).
   Node source maps (TRACE-02, ADR-50 addendum 4) and the #199 minor (#202). The #202 minors
   (long inline maps, links out of the workspace, one map read per run; #204). Errors from block runs
   came with the block runner (Phase 4, ADR-57). Calls seen in JS and C++ runs stay optional (G2 asks
   only for pytest's). The JavaScript and C++ test adapters are other lanes' work, on the same interface.
6. Module clusters on the server (ADPT-01; C++ lane). Done (#155, ADR-43): Louvain clusters per
   sub-project stored in `index.db` (INDEX_SCHEMA_VERSION 26) and computed again only when a
   sub-project's input changes; `GET /clusters`, `level=cluster` and `cluster=` on `/graph/modules`,
   `cluster` on file and folder nodes. Done (#163, #166, ADR-47): renames and pins in `state.db`
   (version 11, `cluster_overrides`), `PATCH /clusters/{id}`, MCP `list_clusters`, and #155's review
   minors. CI runs `scripts/dogfood.py` and `bench_index.py --cpp` (#160).

**JS test lane** (Phase 2, parallel to the backend lane)

1. Done (#94): Vitest, Jest and Mocha commands and report parsers (TEST-01, TEST-03, TEST-05, TEST-08).
2. Done (#99): `VitestAdapter`, `JestAdapter`, `MochaAdapter` (ADR-32 contract) with per-test coverage
   through `coverage(project, test, opts)`; test files that fail to load are broken tests (all three
   runners); the #94 review minors.
3. Done (#105): live results during a run (a small reporter per runner, `tests_sub/js/live/`, appends a
   line per finished test that the adapter reads as the run goes); nyc for Mocha coverage when the
   project has no c8; the #99 review minors (a failing Mocha `after` hook makes the test it followed
   `error`; broken file names with glob characters are left out).
4. Done (#114): the #105 review minors (Mocha `after all` teardowns skip pending tests and later
   sibling suites; `--ignore` never leaves out a healthy neighbour file).
5. Done (#121): per-test coverage under the TestAdapter name `run_with_coverage(project, test, opts)`
   (ADR-32 amendment 2); a Mocha test's line from where its file writes its title; the #114 minor
   (a hook for a title with a newline).
6. Done (#124): a `// comment.` before a Mocha test no longer hides its line.
7. Done (#125): the #124 minor (Mocha test lines come from a tree-sitter parse of the file, so no
   comment, string or regex can hide or fake a test).

**G2 and history lane** (this lane, after the JS test lane; agreed with the backend lane)

1. Done (#130): the G2 check. A small real project per framework (`tests/fixtures/g2/`: pytest,
   unittest through the pytest adapter, Vitest, Jest, Mocha, GoogleTest, Catch2, CTest) discovered,
   run (all, and one chosen test) and measured through the services (`tests/e2e/test_g2_frameworks.py`;
   `scripts/g2_check.sh` fails when a framework was skipped for a missing tool). It found and fixed: a
   chosen run or coverage run of a C++ test got no name back from the store and could not run; c8 and
   Jest's v8 coverage counted blank lines and the header of a function that never ran. Known limit
   kept: `vitest list` leaves out skipped tests, so they are not discovered.
2. Done (#138): Phase 3 history walker (HIST-01, HIST-04; ADR-38): per-symbol history from git with
   pygit2, renames and moves paired by fingerprint, `history_commits` in state.db (version 7), `POST /history/walk`, `GET /history`, MCP
   `walk_history` and `get_history`; with the #130 minors (unittest in G2; V8 line-form coverage of
   `static` and TypeScript-modifier headers and of a line where an uncalled callback ends).
3. Done: history of SHA-256 repositories (Code-Ithax's own is one; libgit2 cannot open them)
   through the `git` program (`log`, `diff-tree`, `cat-file --batch`; ADR-38), with the #138 minors:
   a file unreadable on one side is left out, and a shallow clone's oldest commit waits for its
   parent.
4. Done: uncommitted changes per symbol (HIST-02) and symbol diffs between two versions (HIST-03),
   computed on request from git objects and the files (ADR-54): `GET /history/uncommitted`,
   `GET /history/diff`, MCP `uncommitted_changes` and `diff_symbol`; with the #204 source-map minors.
5. Done: hotspots (HIST-05; ADR-55): changes over a window of walked commits times lines now,
   `GET /history/hotspots`, MCP `hotspots`; with the #205 minor (submodule files left out of
   uncommitted changes).
6. Done: graph changes between two versions (HIST-06; ADR-56): edges added and removed, read
   from the files that differ, `GET /history/graph`, MCP `graph_changes`; with the #206 minor (the
   walked count read inside the caller's snapshot).
7. Done (#210): the #208 minors (ADR-56 addendum): imports match a module by its whole path or below a
   source root (Python only); committed symbolic links are no files. With the frontend's
   graph-change view (#211), the Phase 3 history work is done.
8. Done (#212): the #210 minors (ADR-56 addendum 2): import bindings matched by the index's module rule
   (package roots) and only within the referring file's language.
9. Done (#214): mangled C++ names in traces read for their function name (TRACE-02, ADR-50 addendum 5;
   `errors/demangle.py`, no program run); with the #212 minor (names and module files read in one
   snapshot).
10. Done (#215): index source maps (`sections`, TRACE-02, ADR-50 addendum 6), with the #214 minors
    (unscoped `std::` names; TRACE-02 traceability text).
11. Done (#216): Phase 4's Python block runs (RUN-01, RUN-03, ADR-57): a harness in the project's
    interpreter, JSON inputs, limits, `POST /blocks/run` as a job, saved cases; a raised traceback is
    traced with source `block`, which closes Phase 3's error tracing.
12. Done (#217): a case turned into a pytest file (RUN-02, ADR-57 addendum), with the #216 minors.
13. Done (#220): MCP `run_block` (ADR-58), off until the user turns it on per folder, with the #217
    minors.
14. Done (#223): JavaScript and TypeScript blocks in Node (RUN-01, RUN-03, ADR-59), with the #220
    minors.
15. Done (#225, #231, #236): C++ blocks (RUN-04, ADR-63): a generated stub includes the block's file,
    declares each argument with the parameter's type, and is built with the file's flags from the
    compilation database (only what the call reaches is linked); with the #223 minor (private
    `#methods`, setters). Then (#247, #249, #252): a block that calls other files links the project's
    built code (ADR-66), and a crash runs again with the sanitizers, whose report is the traced error
    (ADR-68).
16. Done (#239): JavaScript and TypeScript blocks in the project's Vitest or Jest (RUN-01, ADR-64): a
    scratch test beside the file, so `.tsx`, `.jsx`, TypeScript transforms, aliases and DOM code run;
    with the #236 minors.
17. Done (#241): a JavaScript or TypeScript case exported as a Vitest or Jest test (RUN-02, ADR-64
    addendum), with the #239 minors.
18. Done (#261): the workspace settings page's API (WS-01, WS-02, ADR-71): more detail on `GET /ws/{ws}`,
    `DELETE /ws/{ws}` (keeps `state.db` unless `purge`), `GET|PUT /ws/{ws}/settings` (skip patterns,
    test run time limit; commands stay CLI-only).
19. Done (#264): the PR 259 and PR 261 minors (ADR-70 and ADR-71 addenda) and paging on `GET /notes`
    (a count-only call for the frontend's rail). Next: on-demand LSP lookup.
20. Done (#271): `covers` on `GET /tests` for the Tests table's Covers column (TEST-02, frontend ask).
21. Done (#278): on-demand LSP lookup for one symbol (IDX-07, ADR-72: `POST /precise/lsp?id=`, pyright,
    typescript-language-server, clangd), with the PR 264 and PR 271 minors.
22. Done (#283): the PR 278 minors and clangd's header answers kept on the definitions (ADR-72
    addendum).
23. Done (#285): LLM summaries, part A (DOC-02, DOC-03, DOC-05, DOC-06; ADR-73): the summary context from
    the index, drafts in state.db with review and accept into `README.md`, staleness, MCP
    `get_summary_context` and `save_summary` (gated). Next: part B, the provider adapter (MCP sampling,
    own API key in the OS keychain, local OpenAI-compatible server) and `POST /summaries` as a job
    (DOC-01, DOC-04, DOC-07); then LLM error assist.
24. Done (#288, #291): LLM summaries, part B (DOC-01, DOC-04, DOC-07; ADR-75): `codeithax llm` sets the route
    (API key for Anthropic or OpenAI, kept in the OS keychain; or a local OpenAI-compatible server on
    a loopback address), `POST /summaries` writes a draft as a cancellable job, and a README.md that is
    a folder is refused. #291: one LLM job at a time on the server, OpenAI `max_completion_tokens`,
    read timeout from `max_tokens`. The subscription route waits on the owner (MCP deprecated sampling
    in its 2026-07-28 spec, SEP-2577).
25. Done (#292): LLM error assist, part A (TRACE-06; ADR-76): `POST /errors/{id}/explain` as a job,
    hypotheses stored as suggestions (state.db v17), `GET /errors/{id}/hypotheses`. Next: running a
    hypothesis's check (block-runner case or generated test) to confirm or rule it out, then LLM
    suggestion edges (TRACE-09); the Errors screen's Explain is the frontend's.
26. Done (#294): LLM error assist, part B (TRACE-06; ADR-77): a hypothesis's case runs as a block run
    (`POST /errors/{id}/hypotheses/{hid}/check`, state.db v18) and confirms or rules it out; PR 292
    minors.
27. Done (#296): PR 294 minors: the check asked for last decides, an inconclusive run (or a returned
    generator) changes nothing, cancel and delete during a check.
28. Done (#297): LLM suggested targets for low-confidence calls (TRACE-09; ADR-78): `POST
    /symbol/suggest-calls`, `GET /symbol/call-suggestions`, state.db v19, kept apart from edges; PR 296
    minors (`decided` on a check's result, stamps after the stored one). Showing them is the frontend's.
29. Done (#299): performance pass, part 1 (NFR-02, NFR-05): the benchmark measures the watcher's
    saved-file pass and peak memory summed over the parse-pool workers (a million lines: 618 MB); the C++
    include lookup reads only C++ files' refs; PR 297 minors.
30. Done (#300): performance pass, part 2 (NFR-02): a saved file at a million lines from 0.8-1 s to 0.02 s.
    A pass over named files reads import bindings per file, keeps the module tables while the file layout
    is unchanged (`Store.layout_gen`), lists only the named files, and syncs test, coverage and runtime
    links through partial indexes (INDEX_SCHEMA_VERSION 36). Next: NFR-04 frame rate is the frontend's;
    the full index at a million lines (87 s) and its query times are recorded, not budgeted.
31. Done (#301): security review, part 1 (NFR-08, NFR-09): the stdio MCP proxy checks and percent-encodes
    every id it puts in a REST path; every string of a summary's LLM context is redacted.
32. Done (#303): security review, part 2 (NFR-08): the history walker's `git` fallback never reaches a
    remote (every transport off; promisor remotes found through included config) and runs `git` by
    absolute path; `codeithax mcp` starts the server in the home folder; a run's leftover processes
    (double-forked daemons, children after a normal exit) are killed by a per-run marker (ADR-24
    addendum).
33. Done (#306): security review, part 3 (NFR-08, NFR-09): LLM requests need a trusted workspace,
    checked again when the job starts (ADR-18 addendum); a folder untrusted inside a trusted one stays
    untrusted; every response forbids framing; redaction leaves code such as `max_tokens: Optional[int]`
    alone (PR 301 minors); ftp and ftps off in the git fallback (PR 303 minor).
34. Done (#308): security review, part 4 (NFR-08): clients check the server's proof of the token before
    sending it (ADR-18 addendum 2); the runtime folder must be the user's own; MCP refuses non-project
    folders; WebSocket and discovery-file tests; the review's report (`docs/security/review-2026-12.md`).
35. Done (#311): review minors of PRs 302 and 308 (a namespace `main::` frame stays in sanitizer reports;
    a dangling link or a file in place of the runtime folder is a message; ADR-18 addendum 2 consequences).
36. Done (#313): the docs site (ADR-79): MkDocs 1.x with Material 9.x over `docs/`, offline, strict; the
    command line, MCP tools and REST API reference written from the code (`scripts/gen_reference.py`,
    a test keeps it current); every CLI argument has help. PR 311 minor (a project's own `main::` lambda
    stays). Published to GitHub Pages by `.github/workflows/docs.yml` (#320, owner's go-ahead, ADR-79 addendum).
37. Done (#318): Journeys PR 317 minor (the precise job's result carries the `skipped` count; services test).
38. Done (#321): fixes from the owner's beta run (installed from a clone, httpx, ky and a small trusted
    project): a workspace first indexed by `codeithax index` gets its Jedi check on the server's first
    pass (IDX-07); `codeithax index` prints how many files it wrote, not every path; an MCP call that
    names no workspace takes the open one holding the agent's folder; Flows says where each registration
    of a handler registered many times is (ADPT-02).

**Phase 5 and 6 lane** (parallel to the others; tasks that need neither Phase 4's block runner nor the ui-core views)

1. Done (#224): the VS Code extension's connection (discovery file, headless start, API version check),
   CodeLens and hovers (VSC-01, VSC-02; ADR-60); `/outline` nests every symbol of the file.
2. Done (#226): gutter marks and commands (VSC-03, VSC-07; ADR-60 addendum; `/launch?next=`), with the
   #224 start lock.
3. Done (#230): the Testing view and MCP registration (VSC-04, VSC-09; ADR-60 addendum 2), with the
   #226 minors.
4. Done (#233): notes as comment threads, kept current through the server's events (VSC-05; ADR-60
   addendum 3), with the #230 minors.
5. Done (#235): notebooks indexed as Python through a virtual file of their code cells (NB-01, -02, -03,
   -07; ADR-61; INDEX_SCHEMA_VERSION 30), with the #233 minors (ADR-60 addendum 4).
6. Done (#238): the Jupyter server extension (`jupyter/`, package codeithax-jupyter): discovery, start,
   API version check and request forwarding (NB-04's server part; ADR-65), with the #235 minors (ADR-61
   addendum).
7. Done (#242): graph export as JSON, GraphML, DOT and Mermaid over REST and MCP (WS-03, ADR-67), with
   the #238 minors (ADR-65 addendum).
8. Done (#243, #245): the first-run guide and MCP setup guides (`docs/guides/`), checked by a test that
   every command parses and every MCP tool named exists. Then #251 (VS Code looks for a server again after
   taking the start lock), #310 and #319 (the extension checks the server's proof before sending the token).
   The lane has no independent work left: the VS Code and JupyterLab panels are in the "Now" list above.

**Frontend lane** (restarted by the owner)

1. The Tests screen (list, Find tests, Run, live results, linked symbols with coverage bars, Measure
   coverage, Coverage gaps of untested functions, Unreached lines) and the Tests filter (VIEW-05) are
   built; Unreached lines shows JavaScript and C++ files once the server measures them.
   The symbol inspector's History tab (HIST-01, HIST-04 web) and the Tests block on Project stats
   (STATS-05 web), flaky tests with each test's run history (TEST-06 web), and test counts by state
   and per framework, language or folder on Project stats (STATS-04 web), and trend lines over the
   stats snapshots (STATS-08 web) are built. A Health block on Project stats
   (STATS-07 web) is built too, and the Overview by module cluster (ADPT-01 web: a Clusters level,
   each cluster opening on all its files, renamed or pinned there), and the Notes screen with a
   symbol's Notes tab (NOTE-01, -03, -04, -06 web: add, edit, resolve, delete, filters, needs review, sharing through git). The Agent
   requests prompt shows the note an agent's `add_note` would write. Note markers on the Explorer's
   tree rows, Focus graph nodes and code lines (NOTE-05 web) are built, and moving a note to another symbol (NOTE-01).
2. Custom node labels, colours and tooltips (ADPT-07 web) are built: the inspector's Style tab, and
   labels, colours and tooltips on graph nodes and tree rows. Bookmarks (ADPT-08 web) are built: a
   Bookmarks screen with categories and Bookmark in the inspector. Moving a note or bookmark to another
   symbol, and notes on inner blocks shown in the code and on Notes (ADR-49), are built. Adding a note on
   an inner block from the symbol's Notes tab is built. Bookmark markers on graph nodes and
   tree rows are built. The Overview's folder and file boxes show
   their open notes and bookmarks (not colours: custom styles are kept per symbol, and these boxes are files
   and folders). The Flows screen (ADPT-02 web: entry points and their flows, ADR-51), the inspector's Flows tab
   (flows that reach a symbol) and the Impact screen (ADPT-03 web: a diff or symbol to callers, entry points
   and tests to run) are built, and the Errors screen (TRACE-02, -03, -10 web: paste a trace, its frames,
   repeats counted, C++ included) with ranked suspects (TRACE-05 web) and the error's path on the graph
   (TRACE-04 web: entry to raise, callers, data and tests beside each step, calls only the trace shows
   dash-dotted, suspects marked). A break marks frames left out between two steps (`gaps`, TRACE-08), and an error
   from a failing test names the test and run (TRACE-01 web). The Changes screen (HIST-02, -03 web) lists
   the symbols changed since HEAD and shows a symbol's diff between any two versions, across uncommitted
   renames and moves, and a Hotspots block on Project stats (HIST-05 web) ranks symbols by changes times lines; the edges added and
   removed between two versions (HIST-06 web) are listed there too. The symbol inspector's Run tab runs a
   Python function or method with JSON inputs, limits and saved cases, and exports a case as a test
   (RUN-01, -02, -03 web), JavaScript, TypeScript (JSX and TSX in the project's Vitest or Jest, whose cases export as Vitest or Jest tests) and C++ ones too (ADR-59, ADR-63, ADR-64); `?tab=` opens an
   inspector tab from a link. The Jobs screen lists running and ended jobs with Stop, results and Retry. The Overview and the Focus graph export their graph as Mermaid, DOT, GraphML or JSON (WS-03 web, ADR-67). Jobs the app follows offer
   Retry when they failed or were cancelled (ADR-62). The Agent requests prompt shows the symbol, inputs and limits of an agent's
   `run_block` (ADR-58). Next: what the backend serves next.

**Simplicity lane** (owner, 2026-12-13: cut the UI's cognitive load and polish the design; next to the
frontend lane, which keeps the screens it is changing)

1. Done (#274): calmer shell and Explorer: the rail's screens in groups with the project's upkeep folded;
   ⌘K named once; no empty inspector on the Explorer; one toolbar row, with the filter bar behind Filters.
2. Done (#282): the symbol inspector's daily tabs (Code, Relations, Tests, Notes) with the rest under More, docstring code shown as
   code, long signatures cut at three lines, no Explorer heading while a symbol is open; #274's minors.
3. Done (#326): the same review for Overview, Flows and Impact (forms that apply alike, fewer explanatory
   lines).
4. Done (#331, owner 2026-12-14): the Explorer's file tree moved from under the rail's lists to a Files
   pane beside the main pane; the rail, Files and every inspector fold away by a button, as a chat app's
   sidebar does; "Where to start" on the empty Explorer for a newcomer and for a maintainer; the screens can sit in a
   VS Code-like menu bar at the top instead (Settings, Appearance, or the palette). Left: Files
   opening down to the open symbol.
5. Done (#334): design-token pass. Every stylesheet takes its type weights and sizes, radii and spacing
   from the tokens (colours already did); new layout tokens `control-inset` (10px) and `tree-indent`
   (14px); the palette's input, headings, items and key hints share one 20px left edge; two references
   to tokens that never existed fixed (call cards and the Legend had no border, a failing line in
   Errors no background); `ui-core/src/tokens/usage.test.ts` keeps it so.
6. Done (#338, owner 2026-12-14): one Files pane, its open rows shared, on the Explorer, Overview, Flows,
   Impact, Changes and Tests, with Sync (on by default) opening it to what the screen picks. Then (owner
   2026-12-16) on Errors (the symbol the error was raised in), Notes and Bookmarks (the selected one's
   symbol; a folder or file picked there filters the list), and the revealed row is scrolled to when the
   files load after a deep link (VIEW-03). Left: a folder or file picked is shared by every screen.
7. Done (#416 and its follow-up, owner 2026-12-24): the rail and Files are as wide as their right edge is dragged, as the
   inspector already was by its left one, kept in the browser (VIEW-03).
8. Done (this PR, owner 2026-12-24): a click on a box of the Overview shows its details in the inspector: a
   folder's files, what it uses and what uses it, and a file's code first (VIEW-01).

**Journeys lane** (owner, 2026-12-13: walk a maintainer taking over NumPy and a person learning to code
through the app, then fix what they hit)

1. Done (#305): Health took 70 s on NumPy, and its query held the workspace's reader, so every other
   screen stalled behind it (the inherited-member check now walks bases by index); a bare Python call to
   a built-in (`len`, `range`) no longer counts as a call the index could not follow; a Jedi upgrade cut
   off by a server that stopped runs again after the next whole pass (STATS-07, VIEW-02, IDX-07).
2. Done (#309, web): a test function says it is a test instead of "No test is linked to it"; while no
   test has been found in the folder, "Covered by" and Impact's tests say so and how to find them; Impact
   names a caller's distance plainly ("calls it directly", "2 calls away"); Errors shows the failing
   line's code and a one-line meaning of common Python exceptions (VIEW-02, ADPT-03, TRACE-02).
3. Done (#312, backend): `.c` files counted as C, not C++, on Project stats and the workspace page; f2c
   and other sources whose top comment says "This is generated code" or "This file was generated"
   counted as generated; asv benchmarks (`time_*`, `peakmem_*` and the rest, with their `setup`, in a
   `benchmarks` folder) not called unused; a test on an error's path no longer called "untested" among
   the suspects (STATS-01, STATS-06, STATS-07, TRACE-05).
4. Done (#314): a learner's Start here on the Overview (ADR-80: the files and folders the folder's README
   links to, in its order); switching workspace from the name in the location; Errors shows the code the
   trace printed on the failing line; #309 and #312 minors (VIEW-01, WS-01, TRACE-02, STATS-06, STATS-07).
5. Done (#315): Jedi runs in a worker process of its own (ADR-81), so a long check no longer slows the
   server's other requests (IDX-07); the #314 minor (a wrapped sentence is no generated mark, STATS-06).
   Then its review minors (a worker that stops is restarted and the file skipped; the worker checks its
   own import path; a title line above no longer hides a generated mark; #316, #317), the `skipped` count
   on the precise job (#318) and in Index status (#319). The Journeys lane ended with them.

**Graph lane** (owner, 2026-12-22: join the ideas of CodeGraph, NVIDIA Auto Ontology and Headroom in one
graph that people and agents can both walk; `docs/clean-room/nav-05-explore.md`)

1. Done: `explore`, a question in plain words to a reading path within a token budget (NAV-05, ADR-82;
   `GET /explore`, MCP `explore`), and the question sets that measure it.
2. Done: concepts, the project's own words drafted from names, files and docstrings, approved or corrected
   by the user and used by `explore` (NAV-06, ADR-83; `GET /concepts`, MCP `concepts`); docstrings of Python
   modules and classes are indexed.
3. Done: lean answers from every MCP tool, capped at about 4,000 tokens with the rest by handle, and
   `codeithax mcp --tools core` (NAV-07, ADR-84).
4. Done: the Find code screen (first called Ask): a question to its reading order with the code in place, and the project's words
   (NAV-05, NAV-06).
5. Done: `explore` follows functions handed on by name (NAV-05, ADR-82 as amended).
6. Next: measure what approved words add, and a whole agent session with and without these tools.

**Design and frontend review lane** (owner, 2026-12-22: review the design and the frontend of the
application, then fix what it finds). IDs such as D1 and C1 are findings in
`docs/reviews/design-frontend-2026-12.md`. Windows of 900 px or less, 400% zoom and reflow belong to the
Phase 6 accessibility item, not here.

1. Done (#357): D1, never say "nothing calls it" while disputed callers are hidden. `GET /symbol`,
   `POST /impact` and `GET /stats/health` count them; Explorer, Reading mode, Impact and Health say the
   number, and Explorer and Impact offer to show them (VIEW-02, ADPT-03, STATS-07, IDX-07; ADR-44 addendum,
   ADR-51 addendum 6).
2. Done (#364): the small clear bugs. The rail scrolls (D2), one base link style (D11), buttons that do
   not wrap (D12), page titles (D13), Summaries in the rail and the breadcrumb, without its
   "Write one above" when no model is set up (D10), no Show as table hint where there is no table (first
   half of D14), Skip to content (D16), the toolbar row (D17), status hints only where they work (D18), and
   no notes request before the workspace is known (D26) (NAV-04, NFR-11).
3. Done (#364): room for the content. No inspector until something is selected (D6); Split folds the
   inspector, so graph and code are side by side at 1440 px (D3); an error's facts are said once, in the
   headline (D15), and its long names and messages stay inside their pane (D25) (VIEW-02, TRACE-10). Files
   is not folded for the person on narrower windows, as D3 suggested: the owner asked for it on every screen
   (2026-12-14), and its fold button is one click.
4. Done (#368): the Tests screen (D4). One table with a row per file that folds; it opens the failing
   files and the first ones, up to about 100 tests, instead of drawing all 1,420; List, Map, Coverage gaps
   and Unreached lines on one control and the result filters on another. On this repository a filter
   keystroke takes about 45 ms (was 123) and picking a test 79 ms (was 220), within the 100 ms of NFR-15
   (TEST-05, TEST-06, TEST-07).
5. Done (#372): filters, tabs and the open folder are in the address, so Back and a reload keep them (D5)
   (NAV-04): Tests, Notes, Bookmarks, Flows, Changes, Impact, Summaries and the Overview. Project stats' choices
   came with its new layout (task 8).
6. Done (#376): shared frontend code. `ui-core/src/queries.ts` names every cached answer and what
   puts it out of date, and a query it does not name does not compile; the end of an index pass and of a job
   refresh only their own workspace, and an error's line, the editor's link and suggested callers are read
   again after an index pass too (C2). One copy of `Segmented`, of the number, plural and language words (`views/words.ts`), of a test's name
   and status (`views/testRow.tsx`), of an entry point's words and of the module drawings' lines (C3, D19, D20);
   no screen imports another screen's helpers or a stylesheet (C5). Kind names came with #370.
7. Done (#368): each screen's code is loaded when it is first opened (C1: the first script went from 998
   to 630 kB, React and the shared libraries); Not found and error pages inside the app's own frame, and a
   Forward button that is off when there is no step forward (D23) (NAV-04).
8. Done (#375): the Overview's toolbar on one row with its filters folded, so on a 900 px window the
   drawing starts at 250 px, not 464 (D7, D24); a folder is picked in Files on every screen that lists by
   folder, in place of ten path fields (D9); Project stats takes one folder for the whole page, gives wide
   tables the full width and lists its blocks (D8); the Project level has a table and clear counts (rest of
   D14) (VIEW-01, VIEW-02, STATS-01 to STATS-08).
9. Done (#368): names in place of internal IDs on Impact and for a file's bookmark, and note lines without
   Markdown marks (D21); wrapped code keeps its indentation, and nothing is called not covered before a
   linked test was measured (D22); Settings' Save and Discard on one row (D24; the Overview's small buttons go
   with task 8); a request body with an unknown field is refused (C6) (NOTE-01, NFR-08).

C4 (large components) has no task of its own: split each file in the task that changes it.

**Journeys by career level** (owner, 2026-12-22: user journey maps from a beginner to a principal
software developer). Each level was walked through the browser app on Code-Ithax's own repository
(491 files, 1,420 tests); the map with screenshots is the "Six developer journeys" artifact. Wrong answers
come first, then what stops a reader, then what is missing. The design and frontend review, and the
graph lane (concepts, guided exploring), keep their own lists.

1. Done (#354, its review minors in #355): three wrong answers. Calls between files of a `src/` or nested project were never confirmed by
   Jedi, or were hidden as disputed (IDX-07); Impact ignored code that reads a changed constant or is handed
   a function by name (ADPT-03); Changes said nothing was uncommitted after an edit outside every function
   (HIST-02).
2. Done (this PR): functions passed by value (`call(services.list_tests, ...)`, `set_defaults(fn=cmd_index)`)
   are followed in Flows and marked "Handed on by name"; Explorer lists them under "Handed on by"
   (ADPT-02, VIEW-08, IDX-03, ADR-87). `argparse` subcommands are listed under Commands in Flows. Left: the
   same for attributes of local names in JavaScript and TypeScript (`call(services.listTests)`): only a type
   checker can say what `services` is, so it waits for a language server or SCIP index to be read for them.
3. Junior: done (this PR): a constant used only as a receiver (`PATTERN.sub(...)`) gets a `reads` edge (IDX-03),
   in Python, JavaScript and TypeScript, and so does an imported variable not in capitals (`logger.info(...)`).
4. Beginner: Reading mode links the names it shows and steps to the next function, as the Code tab does
   (done, this PR, NAV-02); the search box finds files by their path, as its hint
   says (done, this PR, NAV-01); the Overview offers a place to start
   when the README links to no code (done, this PR, ADR-89), and opens on the project's own code, with
   tests, generated files and fixtures under it (done, this PR, VIEW-01); the Run tab
   names a function's parameters instead of asking for a JSON array (done, this PR, RUN-01). Short labels say what they
   mean (done, this PR, VIEW-06): kind tags, confidence levels, and the tools that find edges.
5. Senior: done (this PR): Vitest, Jest and Mocha tests in a subfolder project (`web/`) are found, or the
   Tests screen says they were not looked for (TEST-01, ADR-88). Done too: the
   suspects of an error count code changed since HEAD (TRACE-05), and Edges changed leaves out uses of names
   outside the project unless asked for (HIST-06).
6. Mid-level: done (this PR): a web client's call to a path (`api.GET("/api/v1/...")`) is linked to the route that
   serves it, and never to an unrelated constant called `GET` (IDX-10, ADR-90). Prefixes that another
   file gives a router are read too (done, ADR-92). Left: a client's own base path (`baseURL`).
7. Staff (graph overlays, VIEW-07, and saved views, VIEW-09, are done):
   dependency rules that say which folders may use which, checked on each index pass (done, STATS-10, ADR-94);
   cluster names a person can recognise, and one-file clusters folded together (done, ADPT-01).
8. Principal: a warning when shared notes are written to a folder git ignores (done, NOTE-04); a project trend
   filled in from history rather than from the first index onwards (done, STATS-08); decision records and other
   docs linked to the code they name (done, this PR, DOC-08, ADR-91).
9. Junior: done: progress while coverage of the whole suite is measured (it stayed at 0% for over six
   minutes; TEST-03), and the Jedi check that follows an index pass, the first one too, says "after indexing"
   instead of "because files changed" (IDX-07).
10. The journeys walked again for usage bugs and design problems (owner, 2026-12-23): J1 to J28 in
   `docs/reviews/journeys-2026-12.md`, with what is fixed and what is open. Done: J1 to J5 (#390: Impact of
   the uncommitted changes, the Explorer's folder or file in the address, a bookmark that keeps the reader
   there, a failing test's error), J6 to J15 with J25 (empty screens and wording), and J16 to J28 (the layout).

**Motion lane** (owner, 2026-12-23: fluid transitions in the app and the graphs, without more cognitive load):

1. Done (#401): motion tokens, the design system's Motion rules (ADR-98), screens, panes, menus, tabs and loading
   words, and Reduce motion in Settings (NFR-15, NFR-16).
2. Done (this PR): the graphs (VIEW-01, VIEW-02): opening a folder and going back, focusing another symbol, hiding and
   folding boxes, call cards, and zoom that keeps the point under the pointer in place;
   and the Files pane is no longer drawn again on every hover (NFR-04).
3. Done (this PR): quiet buttons (Clear on Ask, Discard changes in Settings, Cancel when removing a workspace) sat over
   other content and took no clicks, because the graph passage's picture used the same class name (VIEW-01, NFR-15).

**Newcomers lane** (owner, 2026-12-23: a basic tutorial or tooltips for people new to the app):

1. Done (PR 409): what each screen is for and what its words mean, as tips, behind a ? and in Help (NAV-08).
2. Done (PR 410): a five-step tutorial on the sample project, offered once and then opened from Help (NAV-08, ADR-99).
3. Done (PR 413): Flows reads like a story, one function's code at a time with Next and Back (ADPT-02).
4. Done (PR 414): a symbol opens at its code, with what it is linked to beside it; the graph is one click away (ADPT-06).
5. Done (PR 419): the Ask screen is called Find code and says that it lists code and writes no explanation; its old
   name promised a chat (NAV-05, NAV-08).
6. Done (this PR, owner 2026-12-24): a graph's arrows say how sure each link is by colour, weight and head, all heads are
   alike and end at their box, and the `~` and `?` are off the lines (VIEW-06, ADR-100).
7. Later: watch a function run with its values, and a first screen that says where to start.

## Repository layout

One monorepo holds the Python engine, the frontend, the adapters and the test fixtures. Each adapter is its own package folder so it can be tested alone.

```text
codeithax/
├── pyproject.toml
├── src/codeithax/
│ ├── cli.py                      # serve, mcp, index, doctor
│ ├── core/                       # ids.py, models.py, config.py, events.py
│ ├── store/                      # schema.sql, migrations/, repo.py (all SQL lives here)
│ ├── index/                      # pipeline.py, watcher.py, resolver.py, aggregate.py
│ ├── lang/                       # one folder per language adapter
│ │ ├── python/                   # adapter.py, queries/graph.scm, jedi_upgrade.py
│ │ ├── javascript/
│ │ ├── typescript/
│ │ ├── cpp/
│ │ └── notebook/                 # .ipynb support on top of the Python adapter
│ ├── precise/                    # scip.py, lsp.py (clangd, pyright, tsserver)
│ ├── tests_sub/                  # linker.py, coverage_map.py
│ │ └── adapters/                 # pytest, vitest, jest, mocha, gtest, catch2, ctest
│ ├── notes/                      # anchors.py, reanchor.py, git_share.py
│ ├── history/                    # walker.py, diff.py, hotspots.py, impact.py
│ ├── graph/                      # packed graph cache, clusters, flows, query views
│ ├── stats/                      # line counts, aggregates, snapshots
│ ├── errors/                     # trace parsers, frame mapping, suspect ranking
│ ├── llm/                        # provider routes, context builders, redaction
│ ├── runner/                     # jobs.py, sandbox.py, envdetect.py, block_harness/
│ ├── services/                   # the shared service layer used by API and MCP
│ ├── api/                        # FastAPI routers, websocket.py, auth.py
│ └── mcp/                        # server.py, tools/, resources.py, prompts.py
├── web/                          # pnpm workspace for all TypeScript front ends
│ ├── ui-core/                    # shared graph, tree, inspector and stats components
│ ├── api-client/                 # client generated from the OpenAPI schema
│ └── app/                        # browser app (React + Vite)
├── vscode/                       # VS Code extension (TypeScript)
├── jupyter/                      # Jupyter server extension (Python) + JupyterLab extension (TypeScript)
├── fixtures/                     # small sample repos per language with expected graphs
├── tests/                        # unit, golden, integration, mcp-contract, e2e
├── bench/                        # performance benchmarks on pinned public repos
└── docs/
```

**Rule:** only store/ writes SQL. Only services/ is called by api/ and mcp/. Adapters never import from api/, mcp/ or store/.

## Phases and milestones

The product reaches 1.0 after seven phases. Each phase ends at a gate; work on the next phase starts only when the gate's exit criteria pass.

![Build roadmap · 7 phases, 7 gates](media/build-roadmap.png)

Build roadmap · 7 phases, 7 gates

Phases 1 to 3 each finish Python first, then JavaScript and TypeScript, then C++.

### Gate exit criteria

Every gate also needs every review finding from the phase's pull requests closed: fixed, or recorded
as won't-fix with its reason (AGENTS.md step 6, "Closing findings", the owner's rule of 2026-12-11).
Carried findings are kept in `code-ithax/review-minors.md` in the project's shared files, outside the
repository; each fixing PR lists the ones it closes under "Review minors carried over".

| Gate                       | Exit criteria                                                                                                                                                                                                                       |
|----------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| G0 Schema frozen           | Schema, symbol IDs and adapter interfaces reviewed; job runner, REST, MCP and UI shells run end to end on a fixture                                                                                                                 |
| G1 Graph alpha             | All four languages indexed; golden graph tests pass; tree, focus, call tree and overview views work; 8 read MCP tools live; NFR-01 to NFR-03 met on benchmarks; size and language stats live                                        |
| G2 Test map beta           | All eight test frameworks discovered and run (unittest through the pytest adapter); per-test coverage links for all languages; test MCP tools live with approval policy; test state counts, coverage stats and trend snapshots live |
| G3 Notes survive refactors | Anchor torture tests pass; history timelines with rename detection; impact analysis works on real diffs; on seeded-bug fixtures, the real cause ranks in the top 5 suspects                                                         |
| G4 Core feature complete   | Block runner for all languages; SCIP precise mode upgrades edges; LLM summaries and error assist work through all three routes; all Must and Should items outside the VSC and NB groups done                                        |
| G5 Extensions beta         | VS Code extension and Jupyter extension pass their end-to-end tests; notebooks indexed with cell notes; both extensions published as pre-release builds                                                                             |
| 1.0 release                | All NFR targets met; security and accessibility reviews closed; beta users' blocking issues fixed                                                                                                                                   |

## Work breakdown

Each phase lists its tasks in build order. Every task includes its REST endpoint, MCP tool, UI part and tests where they apply.

`[x]` is done on `main`. `[ ] *In progress.*` has merged work and ends with "Open:", the part not built yet.
A plain `[ ]` is not started. A pull request that finishes or advances a task updates its box here.

### Phase 0: Foundations

- [x] Repo under the MIT license with a dependency license check in CI, CI (lint, type check, unit tests on Linux, macOS, Windows), release pipeline for wheel plus bundled frontend (`release.yml` on a `v*` tag: build and check, install on three systems, GitHub release; PyPI upload after the owner approves, first done for 0.1.0)

- [x] Symbol ID module with round-trip tests for all four languages, including C++ overload tags and block paths

- [x] Full SQLite schema (all tables, including notes and history) with a strings table, integer keys and compact encodings, migrations, store repository layer

- [x] Job runner: queue, progress events, cancel, retry (ADR-62), subprocess sandbox with time and memory limits

- [x] Event bus and WebSocket channel

- [x] Adapter interfaces: LanguageAdapter, TestAdapter, PreciseIndexer, EditorOpener

- [x] Service layer skeleton, FastAPI app, auth token, Host and Origin checks

- [x] MCP server skeleton on SDK 2.x, mounted at /mcp and as codeithax mcp stdio; contract test harness

- [x] Frontend shell: nav, three-pane layout, selection bus, command palette, theme

- [x] Fixture repos for each language with hand-written expected graphs

- [x] Shared ui-core package and generated API client, used by the browser app from the start, so the extensions can reuse every view later: ui-core holds the design tokens, fonts, the API and workspace context, live events and every view (`web/packages/ui-core/src/views`); the browser app keeps its shell, router and the tests that render the whole app

### Phase 1: Index and graph

- [x] Python adapter: extraction queries, import table, local and global resolution

- [x] Indexing pipeline: discovery, hashing, process pool, batch writes, aggregates

- [x] File watcher and incremental updates, including inbound edge re-resolution

- [x] Tree view, symbol search (FTS5), inspector Code and Relations tabs

- [x] Focus graph (SVG columns with file boxes, ADR-28) and call tree view (#46); file and class boxes fold in place (ADR-31, #77, #81)

- [x] Overview graph: server-side aggregation and an SVG view with drill-down (ADR-27, #47)

- [x] JavaScript and TypeScript adapters, tsconfig paths, workspaces (adapters, imports, `require`, tsconfig paths and workspace packages, reads and writes; #40, #49, #53, #58, #84, #101)

- [x] C++ adapter (#55): includes, namespaces, classes, overload tags; compile_commands.json detection

- [x] Jedi upgrade for Python edges (calls and reads, #38, #85; disputed edges: a low-confidence call Jedi checked and did not confirm); edge confidence filters in UI and MCP (#50, #62, #63); "Show disputed calls" in the Explorer's Confidence filter (#88 and the frontend PR after it)

- [x] MCP tools: search_symbols, get_symbol, file_outline, module_graph, go_to_definition, find_references, get_callers, get_callees

- [x] Open in editor (VS Code, JetBrains, custom command) for symbols (#67, #73) and for files on Index status (#78, #79)

- [x] Line counts per file (code, comment, blank); Project Stats screen with language share, size by folder and symbol counts (#30, #48)

- [x] Adopted features, part 1 (clean-room): combined graph and code view (browser app, #97), module clusters for the overview (ADR-43, ADR-47), bookmarks and custom node labels, colours and tooltips (ADR-48). Done: the graph and code view in the VS Code panel (#339) and JupyterLab (the Jupyter page and extension)

### Phase 2: Tests and test map

- [x] pytest adapter: discovery plugin, run with JSON results (ADR-32), one-run per-test coverage

- [x] Environment detection: venv, uv, poetry, conda, npm, pnpm, yarn, C++ build folder; the C++ build before its tests (WS-02, ADR-36)

- [x] Static and naming linkers; coverage linker mapping lines to symbols

- [x] Call tracing during pytest runs: a call that ran is runtime evidence for its edge, which confirms a low-confidence or disputed edge Jedi could not (owner's decision, 2026-12-11)

- [x] Vitest, Jest and Mocha adapters with per-test coverage jobs

- [x] GoogleTest, Catch2 and CTest adapters with LLVM per-test coverage; gcov fallback

- [x] Tests screen (list by file, find and run, live results), inspector Tests tab, Test map graph mode (placed on the Tests screen as its Map view, beside the test inspector that runs a picked test; the Explorer's graph pane does not offer it), coverage gaps view

- [x] Live results on the graph (web: the Test map recolours its tests, lines and functions as each result arrives); run history and flaky test detection (ADR-40)

- [x] MCP tools: get_tests_for, get_code_for_test, coverage_gaps, run_tests, job_status, with approval policy (ADR-37; the UI approvals prompt: Agent requests in the shell)

- [x] Test stats: counts by state (discovered, runnable, broken) and last result, coverage percentage, health counts, stats snapshots per commit (STATS-04, -05, -07, -08) with trend charts (web); MCP tool get_project_stats

### Phase 3: Notes, history and error tracing

- [x] Notes CRUD, markdown editor, tags, status; markers in tree, graph and code gutter (ADR-45; Notes screen, Notes tab, markers on tree rows, Focus graph nodes and the Code tab; bodies shown as rendered Markdown, #324)

- [x] Re-anchoring on every index event: symbol ID, fingerprint, block path, text context (ADR-45, block paths ADR-49)

- [x] needs_review queue; git sharing as JSON files in .codeithax/notes (ADR-45, ADR-46)

- [x] History walker with pygit2; rename and move detection by fingerprint (ADR-38: `history.walk` job,
  `/history`, MCP `walk_history` and `get_history`; state.db version 7)

- [x] Live uncommitted changes per symbol; symbol diff between versions (ADR-54: `/history/uncommitted`, `/history/diff`, MCP `uncommitted_changes`; a line diff of the symbol's own lines, difftastic left out for now)

- [x] Changes screen, impact analysis, hotspots (impact: `POST /impact` and the Impact screen, ADR-51 addendum; the Changes screen from `/history/uncommitted` and `/history/diff`; a Hotspots block on Project stats from `/history/hotspots`)

- [x] MCP tools: list_notes, add_note, get_history, diff_symbol, impact (diff_symbol: ADR-54)

- [x] Adopted features, part 2 (clean-room): execution flows with framework entry points and coverage confirmation (done: ADR-51, `GET /flows`, `GET /flows/trace`, MCP `list_entry_points` and `trace_flow`; entry points are the tool `list_entry_points`, not a resource), flow-aware change detection (done: `POST /impact`, MCP `impact`, ADR-51 addendum), read-only query_graph MCP tool (done: `POST /query`, MCP `query_graph`, ADR-51 addendum 2); clusters through the `list_clusters` tool (ADR-47)

- [x] Error tracing: trace parsers (Python, Node with source maps, C++ sanitizers and debuggers), frame-to-symbol mapping, error path on the graph, runtime edges from traces, suspect ranking (coverage, changes, data writes, missing tests), Errors screen, trace_error MCP tool, secret redaction (ADR-50 and its addenda, suspects ADR-52, error path ADR-53); errors from block runs (ADR-57)

### Phase 4: Block runner, precise mode and LLM features

- [x] Python block harness; saved input cases; export a case as a test (ADR-57 and its addendum)

- [x] JS and TS block runner: plain Node for `.js`, `.mjs`, `.cjs` and type-stripped `.ts` (ADR-59); in a project with Vitest or Jest, a scratch test in that runner, for `.tsx`, `.jsx`, DOM code, aliases and TypeScript that needs a transform (ADR-64)

- [x] C++ block runner: a generated stub built from the block's own file with its compilation-database flags (ADR-63); linking against the project's built objects and its target's libraries for blocks that call other files (ADR-66); sanitizer reports for crashes (ADR-68)

- [x] SCIP jobs for Python, TypeScript and C++; edge upgrade and dispute rules: scip-python and scip-typescript as a `scip` job (ADR-70); C++ is checked by clangd on demand (ADR-72 addendum), scip-clang left out (ADR-70: binaries for Linux x86_64 and macOS arm64 only)

- [x] On-demand LSP lookup (clangd, pyright, tsserver) for single symbols (ADR-72)

- [x] MCP: run_block (off by default; ADR-58), resources and prompts (ADR-69)

- [x] LLM summaries on request: provider settings (subscription through MCP sampling or VS Code, own API key, or local model), context builder, README and module drafts with review, get_summary_context and save_summary MCP tools (context builder, drafts with review, the Summaries review screen and the two MCP tools done, ADR-73; API-key and local routes with generation as a job done, ADR-75; guided key setup, and a coding agent's plan over MCP for summaries and error explanations done, ADR-96; a model of VS Code's, such as a Copilot plan's, done, ADR-97)

- [x] LLM error assist: explanations and cause hypotheses on request, each turned into a block-runner case or test and run to confirm or rule out; LLM suggestion edges kept separate (explanations with hypotheses stored as suggestions done, ADR-76; checks as block runs done, ADR-77; suggested call targets kept apart from edges done, ADR-78)

### Phase 5: VS Code and Jupyter extensions

- [x] Server discovery file, headless start, API version check (the server writes `server.json`, starts headless and serves its `api_version`; the VS Code extension and the Jupyter server extension find or start it and check that version, ADR-60, ADR-65)

- [x] VS Code extension: connection, CodeLens, gutter marks, hovers, commands (`web/packages/vscode`, ADR-60 and its addenda; Show in graph, history, changes and impact open the editor panel, and Run block opens its Run tab)

- [x] VS Code Testing view integration; notes as comment threads (Testing view: ADR-60 addendum 2; notes: addendum 3; test-to-code links: addendum 5)

- [x] VS Code panels with ui-core (graph, call tree, test map, stats, and the graph and code view of ADPT-06, all in ui-core) that follow the cursor: the editor panel with the graph as Split beside the code of each use, Tests and the Test map, and Stats, fed by message through the extension host and following the cursor (ADR-60 addendum 5)

- [ ] *In progress.* VS Code MCP server registration; remote setups (SSH, WSL, containers, Codespaces) (MCP: ADR-60 addendum 2; the extension runs on the workspace side, ADR-60). Open: remote setups checked end to end on real hosts (`scripts/check_remote.py` checks what needs no editor, and the checklist for the editor is in `docs/guides/remote.md`)

- [x] NotebookAdapter: cells as symbols, magic handling, cross-cell resolution, cell-ID note anchors, cell history (ADR-61)

- [x] Jupyter server extension (request forwarding) and JupyterLab frontend: side panel, cell toolbar, note markers, ui-core panels (server extension: `jupyter/`, ADR-65). Done: `/codeithax/panel`, ui-core's screens in a page the server extension serves (ADR-65 addendum 2), and the JupyterLab extension that frames it: side panel following the active cell, Show in graph on the cell toolbar, note markers (addendum 3). Left for later: NB-06 (a cell's calls with their test status, a Should); end-to-end tests are the box below

- [ ] *In progress.* Extension end-to-end tests; pre-release builds on the VS Code Marketplace, Open VSX and PyPI. Done: PyPI (`code-ithax` 0.1.0, 2026-12-24); JupyterLab with Galata against a real JupyterLab and a Code-Ithax server the server extension starts (`web/packages/jupyterlab-e2e`, `scripts/check_e2e.sh`); VS Code with @vscode/test-electron against a downloaded VS Code and a Code-Ithax server the extension starts (`web/packages/vscode-e2e`, same script, under xvfb-run on Linux). The extension's package is named `codeithax` (ID `codeithax.codeithax`), which `vsce` accepts, with a README, licence and repository for the Marketplace page (ADR-60 addendum 6). Both run in CI on `main`, nightly and on request (the `e2e` job). Open: the Marketplace and Open VSX pre-release builds (owner)

### Phase 6: Hardening and 1.0

- [ ] *In progress.* Performance pass against all NFR targets on benchmark repos (NFR-01 to NFR-03 at 100,000 lines and NFR-05 at a million lines measured by `scripts/bench_index.py`; CI checks the first). A saved file at a million lines re-indexes in 0.02 s (#300). NFR-04 measured in the browser by `scripts/overview_fps.mjs` (#327): 23 frames per second while pointing at the 2,000-box Overview, 42 to 48 once its boxes and lines were memoised. On real projects (2026-12-22, 4 cores, `--real`): Django 6.1.4 (555,000 lines) indexes in 21 s, a save of its most called file takes 0.8 s (1.9 s before each open name was looked up once per pass) and a 2-hop graph 62 ms; SymPy 1.14 (758,000 lines) 38 s, 1.1 to 1.3 s and about 0.2 s around a function with 2,035 calls (0.4 s before the walk read edges by integer ID). A save in a project with very many test links (SymPy 1.13 has 102,000, worked out again on every pass) went on 2026-12-23 from 1.4 to 1.8 s to 0.8 to 1.1 s for its most called file, and from 1.0 to 1.5 s to 0.7 to 0.9 s for another widely used one

- [ ] *In progress.* Accessibility audit (WCAG 2.1 AA) and the list-based graph alternative (table views beside the Overview and Focus graphs). Automated audit and keyboard pass done (#328, `docs/reviews/accessibility-2026-12.md`). 400% zoom and reflow done (`scripts/reflow_check.mjs`). Open: screen reader runs by a person (the script is `docs/guides/screen-reader.md`)

- [x] Design and frontend review of the application, and its fixes. Done: #351, #357, #364, #368, #372, #375, #376, #378; report in `docs/reviews/design-frontend-2026-12.md`

- [x] Security review of the sandbox, token flow, MCP approval paths and LLM data handling (redaction, what is sent). Done: #301, #303, #306, #308; report in `docs/security/review-2026-12.md`

- [x] codeithax doctor, first-run guide, docs site, MCP setup guides for common agent clients (`codeithax doctor` runs in CI). Done: the first-run guide and MCP setup guides (`docs/guides/`); the docs site (ADR-79, `scripts/build_docs.sh`; publishing it is PR 320's GitHub Pages workflow, waiting on the owner)

- [x] Export: JSON, GraphML, DOT, Mermaid. Done: the focus and module graphs over REST and MCP (ADR-67), and the web app's Export (Download, Copy) on the Overview and the Focus graph

- [ ] *In progress.* Beta with 5–10 outside users on real repos; fix list; 1.0 release (the owner's own runs so far: first run #254, #257, #258; NumPy and learner journeys #305 to #319; six career-level journeys, 2026-12-22; beta run from a clone #321; its leftovers and the tutorial run #324). What to send them, what to ask and how answers become a fix list: `docs/guides/beta.md`. Open: outside users, the 1.0 release

### Backlog: after 1.0

- [x] Pyright (or basedpyright) as an optional second precise checker for Python edges, beside Jedi: a whole-file pass whose answers upgrade or dispute edges as Jedi's do (owner's decision, 2026-12-11; Phase 4's on-demand LSP lookup covers single symbols only) (done, ADR-93)

## Quality and testing strategy

Code-Ithax is tested at eight levels. The golden graph tests matter most: they catch silent errors in extraction and resolution, which users cannot see.

| Level               | What it checks                                                                                             | Tooling                                                                            | Runs                                           |
|---------------------|------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|------------------------------------------------|
| Unit                | IDs, resolvers, anchors, linkers, SQL layer                                                                | pytest, hypothesis for ID round-trips                                              | Every commit                                   |
| Golden graph        | Each fixture repo produces exactly its expected symbols and edges (with confidence)                        | Snapshot files per language, reviewed on change                                    | Every commit                                   |
| Adapter integration | Each test framework is discovered, run and mapped on a real sample project                                 | Docker images with Python, Node, Clang and CMake                                   | Every commit (Linux), nightly (macOS, Windows) |
| MCP contract        | Every tool's input schema, output shape, paging and approval behaviour                                     | MCP SDK client in tests                                                            | Every commit                                   |
| End to end          | Main user flows in the browser: index, explore, run tests, add note, view history                          | Playwright                                                                         | Every pull request                             |
| Performance         | NFR targets: index time, update latency, query time, memory, index size                                    | bench/ on pinned public repos (one per language)                                   | Nightly, with trend chart                      |
| Extensions          | VS Code features and JupyterLab panels against a running server, including server start and version checks | @vscode/test-electron; Galata (JupyterLab's Playwright-based test tool)            | Every pull request                             |
| Fault localization  | Known bugs injected into fixture repos; the real cause must rank in the top suspects                       | Mutation tools (mutmut for Python, Stryker for JS and TS) plus hand-made C++ cases | Nightly                                        |

**Anchor torture tests.** A script applies scripted refactors (rename, move, extract method, reorder) to fixture repos and checks that every note ends attached or in needs_review, never on the wrong code.

**Definition of done for a feature:** engine code with tests, REST endpoint, MCP tool (if agent-facing), UI, docs page, and a passing golden or e2e test.

## Team and staffing

AI coding agents write most of the code. People own the roles below: they set direction, review the agents' work and decide when each gate passes. The phase order stays the same however many people take part.

| Role              | Owns                                                                                                                   | Key skills                                                               |
|-------------------|------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------|
| Engine engineer   | Indexer, language adapters, resolution, precise mode, store and compact storage, LLM context builders                  | tree-sitter, compilers and type systems, SQLite, Python performance      |
| Platform engineer | Test subsystem, job runner, sandbox, history, notes anchoring, MCP, notebook support, Jupyter extension, error tracing | Test frameworks in all four ecosystems, git internals, process isolation |
| Frontend engineer | Web app, ui-core library, graph views, inspector, accessibility, VS Code extension                                     | React, WebGL graph rendering, layout algorithms, UX                      |

Part-time support: a designer during phases 0 and 1 (Explorer layout and graph styling), and a technical writer in phase 6.

**Using AI agents during the build.** Adapters, golden fixtures and MCP tool wrappers are repetitive and well suited to agent help. Code-Ithax's own MCP server should be used on its own repo from phase 1 onward, which also tests it.

## Risks and mitigations

The biggest schedule risk is the test subsystem for JS and C++, because every framework and build setup behaves differently. Gate G2 checks every framework on a real sample project before phase 3 starts.

| Risk                                                                                   | Likelihood | Impact | Mitigation                                                                                                  | Phase |
|----------------------------------------------------------------------------------------|------------|--------|-------------------------------------------------------------------------------------------------------------|-------|
| Framework and build variety makes C++ and JS test adapters slip                        | High       | High   | Support the default setups first (CMake + GoogleTest, Vitest); document custom command hooks for the rest   | 2     |
| Heuristic call graphs feel wrong to users on dynamic code                              | High       | Medium | Show confidence clearly; ship Jedi upgrade in phase 1; coverage edges in phase 2                            | 1–2   |
| Incremental inbound-edge updates have subtle bugs                                      | Medium     | High   | Property test: incremental result must equal a full re-index after random edit sequences                    | 1     |
| tree-sitter, grammar pack or MCP SDK release breaks APIs                               | Medium     | Medium | Exact pins; upgrade only through golden tests; one owner per dependency                                     | All   |
| Note anchors land on the wrong code after refactors                                    | Medium     | High   | Anchor torture tests; prefer needs_review over a weak match                                                 | 3     |
| Graph views get slow on large repos                                                    | Medium     | Medium | Server-side aggregation; node caps per view; nightly benchmarks                                             | 1, 6  |
| Sandbox escape or unsafe agent runs                                                    | Low        | High   | Default "ask" policy; subprocess limits; security review in phase 6                                         | 0, 6  |
| Overlap with fast-moving tools (GitNexus and others)                                   | Medium     | Medium | Focus on the gap: coverage-backed test map, durable notes, per-symbol history                               | All   |
| Editor API changes break the VS Code or Jupyter extension                              | Medium     | Medium | Keep extensions thin; CI against VS Code Insiders and the next JupyterLab release; pin major versions       | 5     |
| Code from GitNexus (PolyForm Noncommercial) or NumbatUI (GPL-3.0) is copied by mistake | Low        | High   | Clean-room rules: work from docs and behaviour only; one short spec per adopted feature; license scan in CI | 1, 3  |
| LLM root-cause suggestions are wrong but sound confident                               | Medium     | Medium | Always labelled as suggestions; a cause is marked confirmed only after its check reproduces the error       | 4     |
