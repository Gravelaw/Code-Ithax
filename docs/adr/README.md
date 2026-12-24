# Architecture decision records

ADR-1 to ADR-12 are in the Architecture doc. Decisions made from Phase 0 on live in this folder.
A new decision gets the next number; a decision that replaces an earlier one says which, and the
earlier one gets a "Replaced by" line. Changes here are reviewed against the ADR
checks in AGENTS.md "Code Review Rules" (ADR-26).

| ADR | Decision | File |
|---|---|---|
| 13 | Two stores: disposable index, durable state | [0013](0013-phase-0-foundation-decisions.md#adr-13-two-stores-disposable-index-durable-state) |
| 14 | Edge evidence, not one resolver per edge | [0013](0013-phase-0-foundation-decisions.md#adr-14-edge-evidence-not-one-resolver-per-edge) |
| 15 | One server per user, workspaces routed by ID (with owner-process addendum) | [0013](0013-phase-0-foundation-decisions.md#adr-15-one-server-per-user-workspaces-routed-by-id) |
| 16 | Symbol ID collisions and transport | [0013](0013-phase-0-foundation-decisions.md#adr-16-symbol-id-collisions-and-transport) |
| 17 | Dependency licence policy | [0013](0013-phase-0-foundation-decisions.md#adr-17-dependency-license-policy) |
| 18 | Trusted workspaces and the threat model | [0013](0013-phase-0-foundation-decisions.md#adr-18-trusted-workspaces-and-the-threat-model) |
| 19 | Two-way messages on the WebSocket | [0013](0013-phase-0-foundation-decisions.md#adr-19-two-way-messages-on-the-websocket) |
| 20 | Parser packages: official per-language grammar wheels | [0013](0013-phase-0-foundation-decisions.md#adr-20-parser-packages-official-per-language-grammar-wheels) |
| 21 | Test harness runs inside the user's environment without installing into it | [0013](0013-phase-0-foundation-decisions.md#adr-21-test-harness-runs-inside-the-users-environment-without-installing-into-it) |
| 22 | References are stored; edges are derived from them | [0013](0013-phase-0-foundation-decisions.md#adr-22-references-are-stored-edges-are-derived-from-them) |
| 23 | Logging and error codes | [0013](0013-phase-0-foundation-decisions.md#adr-23-logging-and-error-codes) |
| 24 | Resource limits, not a sandbox | [0013](0013-phase-0-foundation-decisions.md#adr-24-resource-limits-not-a-sandbox) |
| 25 | Role-review agents approve protected files (replaced by ADR-26) | [0013](0013-phase-0-foundation-decisions.md#adr-25-role-review-agents-approve-protected-files) |
| 26 | Codex reviews pull requests; the role-review agents are removed (addendum: a Claude review stands in when Codex is unavailable; addendum 2: a Claude review is the standing review, as Codex cannot read SHA-256 repositories) | [0013](0013-phase-0-foundation-decisions.md#adr-26-codex-reviews-pull-requests-the-role-review-agents-are-removed) |
| 27 | Overview and call tree draw SVG from server-aggregated graphs (replaces ADR-05 for those views) | [0013](0013-phase-0-foundation-decisions.md#adr-27-overview-and-call-tree-draw-svg-from-server-aggregated-graphs-graph-libraries-wait-for-the-focus-graph) |
| 28 | The Focus graph draws its own column layout in SVG; no graph library | [0013](0013-phase-0-foundation-decisions.md#adr-28-the-focus-graph-draws-its-own-column-layout-in-svg-no-graph-library) |
| 29 | C++ symbols: overload tags, declarations and includes (two addenda, 2026-12-11) | [0013](0013-phase-0-foundation-decisions.md#adr-29-c-symbols-overload-tags-declarations-and-includes) |
| 30 | Open in editor: links for VS Code and JetBrains, and the user's own command run without a shell | [0013](0013-phase-0-foundation-decisions.md#adr-30-open-in-editor-links-for-vs-code-and-jetbrains-and-the-users-own-command-run-without-a-shell) |
| 31 | The Focus graph folds file and class boxes in place (narrows ADR-28) | [0013](0013-phase-0-foundation-decisions.md#adr-31-the-focus-graph-folds-file-and-class-boxes-in-place) |
| 32 | pytest runs in the project's interpreter with our own plugin; test adapters are synchronous (addendum: registry; amendment 2: coverage) | [0013](0013-phase-0-foundation-decisions.md#adr-32-pytest-runs-in-the-projects-interpreter-with-our-own-plugin-test-adapters-are-synchronous) |
| 33 | Tests link to code from the index on every pass; test status per symbol | [0013](0013-phase-0-foundation-decisions.md#adr-33-tests-link-to-code-from-the-index-on-every-pass-test-status-per-symbol) |
| 34 | Per-test coverage is a job; lines are stored per test and symbol | [0013](0013-phase-0-foundation-decisions.md#adr-34-per-test-coverage-is-a-job-lines-are-stored-per-test-and-symbol) |
| 35 | Calls seen during pytest coverage runs confirm call edges | [0013](0013-phase-0-foundation-decisions.md#adr-35-calls-seen-during-pytest-coverage-runs-confirm-call-edges) |
| 36 | The project is built before its C++ tests, with the user's own command or CMake's | [0013](0013-phase-0-foundation-decisions.md#adr-36-the-project-is-built-before-its-c-tests-with-the-users-own-command-or-cmakes) |
| 37 | Agents run tests under a per-folder policy the user sets; under ask, the user allows each call | [0013](0013-phase-0-foundation-decisions.md#adr-37-agents-run-tests-under-a-per-folder-policy-the-user-sets-under-ask-the-user-allows-each-call) |
| 38 | Symbol history comes from a pygit2 walk that pairs renames and moves by fingerprint | [0013](0013-phase-0-foundation-decisions.md#adr-38-symbol-history-comes-from-a-pygit2-walk-that-pairs-renames-and-moves-by-fingerprint) |
| 39 | Lines no test reaches come from the coverage tool's own statements | [0013](0013-phase-0-foundation-decisions.md#adr-39-lines-no-test-reaches-come-from-the-coverage-tools-own-statements) |
| 40 | A flaky test passed and failed on the same indexed code | [0013](0013-phase-0-foundation-decisions.md#adr-40-a-flaky-test-passed-and-failed-on-the-same-indexed-code) |
| 41 | C++ calls follow `using` and are looked up in the files a file includes | [0013](0013-phase-0-foundation-decisions.md#adr-41-c-calls-follow-using-and-are-looked-up-in-the-files-a-file-includes) |
| 42 | Stats snapshots are kept per commit, taken by index passes and test runs | [0013](0013-phase-0-foundation-decisions.md#adr-42-stats-snapshots-are-kept-per-commit-taken-by-index-passes-and-test-runs) |
| 43 | Module clusters are Louvain communities of a sub-project's file graph, kept by overlap | [0013](0013-phase-0-foundation-decisions.md#adr-43-module-clusters-are-louvain-communities-of-a-sub-projects-file-graph-kept-by-overlap) |
| 44 | Health counts: what counts as an import cycle and as unused code | [0013](0013-phase-0-foundation-decisions.md#adr-44-health-counts-what-counts-as-an-import-cycle-and-as-unused-code) |
| 45 | Notes on symbols are kept on them by ID, fingerprint and text likeness after every pass | [0013](0013-phase-0-foundation-decisions.md#adr-45-notes-on-symbols-are-kept-on-them-by-id-fingerprint-and-text-likeness-after-every-pass) |
| 46 | Notes are shared through git as one JSON file each, synced by content hash | [0013](0013-phase-0-foundation-decisions.md#adr-46-notes-are-shared-through-git-as-one-json-file-each-synced-by-content-hash) |
| 47 | Users rename and pin module clusters; both are kept in state.db by their files | [0013](0013-phase-0-foundation-decisions.md#adr-47-users-rename-and-pin-module-clusters-both-are-kept-in-statedb-by-their-files) |
| 48 | Bookmarks are anchored as notes are; node styles are keyed by symbol ID alone | [0013](0013-phase-0-foundation-decisions.md#adr-48-bookmarks-are-anchored-as-notes-are-node-styles-are-keyed-by-symbol-id-alone) |
| 49 | Notes on inner blocks are found by block path, confirmed by the block's text | [0013](0013-phase-0-foundation-decisions.md#adr-49-notes-on-inner-blocks-are-found-by-block-path-confirmed-by-the-blocks-text) |
| 50 | Pasted stack traces are mapped to symbols by path and line, and grouped by their project frames | [0013](0013-phase-0-foundation-decisions.md#adr-50-pasted-stack-traces-are-mapped-to-symbols-by-path-and-line-and-grouped-by-their-project-frames) |
| 51 | Entry points are index facts; execution flows are walked over call edges on request | [0013](0013-phase-0-foundation-decisions.md#adr-51-entry-points-are-index-facts-execution-flows-are-walked-over-call-edges-on-request) |
| 52 | Suspects of an error are ranked on request from coverage, distance, changes, writes and tests | [0013](0013-phase-0-foundation-decisions.md#adr-52-suspects-of-an-error-are-ranked-on-request-from-coverage-distance-changes-writes-and-tests) |
| 53 | An error's path is drawn from its frames, joined by call edges or by calls only the trace shows | [0013](0013-phase-0-foundation-decisions.md#adr-53-an-errors-path-is-drawn-from-its-frames-joined-by-call-edges-or-by-calls-only-the-trace-shows) |
| 54 | Uncommitted changes and symbol diffs are computed on request from git objects and the files | [0013](0013-phase-0-foundation-decisions.md#adr-54-uncommitted-changes-and-symbol-diffs-are-computed-on-request-from-git-objects-and-the-files) |
| 55 | Hotspots score a symbol's changes in a window of walked commits times its size now | [0013](0013-phase-0-foundation-decisions.md#adr-55-hotspots-score-a-symbols-changes-in-a-window-of-walked-commits-times-its-size-now) |
| 56 | Graph changes between two versions are computed on request from the files that differ | [0013](0013-phase-0-foundation-decisions.md#adr-56-graph-changes-between-two-versions-are-computed-on-request-from-the-files-that-differ) |
| 57 | A Python block runs in the project's interpreter through a harness script, as a limited job | [0013](0013-phase-0-foundation-decisions.md#adr-57-a-python-block-runs-in-the-projects-interpreter-through-a-harness-script-as-a-limited-job) |
| 58 | Agents run blocks over MCP only once the user turns run_block on for a folder | [0013](0013-phase-0-foundation-decisions.md#adr-58-agents-run-blocks-over-mcp-only-once-the-user-turns-run_block-on-for-a-folder) |
| 59 | JavaScript and TypeScript blocks run in Node through a harness module | [0013](0013-phase-0-foundation-decisions.md#adr-59-javascript-and-typescript-blocks-run-in-node-through-a-harness-module) |
| 60 | The VS Code extension is a thin client in the web workspace that finds or starts one server | [0013](0013-phase-0-foundation-decisions.md#adr-60-the-vs-code-extension-is-a-thin-client-in-the-web-workspace-that-finds-or-starts-one-server) |
| 61 | Notebooks are indexed as Python through a virtual file of their code cells | [0013](0013-phase-0-foundation-decisions.md#adr-61-notebooks-are-indexed-as-python-through-a-virtual-file-of-their-code-cells) |
| 62 | A failed or cancelled job is retried as a new job through the start it came from | [0013](0013-phase-0-foundation-decisions.md#adr-62-a-failed-or-cancelled-job-is-retried-as-a-new-job-through-the-start-it-came-from) |
| 63 | A C++ block runs as a generated stub built from its own file with the file's flags | [0013](0013-phase-0-foundation-decisions.md#adr-63-a-c-block-runs-as-a-generated-stub-built-from-its-own-file-with-the-files-flags) |
| 64 | A JavaScript or TypeScript block runs in the project's Vitest or Jest when it has one | [0013](0013-phase-0-foundation-decisions.md#adr-64-a-javascript-or-typescript-block-runs-in-the-projects-vitest-or-jest-when-it-has-one) |
| 65 | The Jupyter server extension forwards the page's API calls to the local server | [0013](0013-phase-0-foundation-decisions.md#adr-65-the-jupyter-server-extension-forwards-the-pages-api-calls-to-the-local-server) |
| 66 | A C++ block that calls other files links against the project's built objects | [0013](0013-phase-0-foundation-decisions.md#adr-66-a-c-block-that-calls-other-files-links-against-the-projects-built-objects) |
| 67 | The focus and module graphs are exported as JSON, GraphML, DOT and Mermaid text | [0013](0013-phase-0-foundation-decisions.md#adr-67-the-focus-and-module-graphs-are-exported-as-json-graphml-dot-and-mermaid-text) |
| 68 | A C++ block that crashes is run again built with the sanitizers, and their report is its error | [0013](0013-phase-0-foundation-decisions.md#adr-68-a-c-block-that-crashes-is-run-again-built-with-the-sanitizers-and-their-report-is-its-error) |
| 69 | MCP resources and prompts carry the workspace id in the URI and fetch their facts first | [0013](0013-phase-0-foundation-decisions.md#adr-69-mcp-resources-and-prompts-carry-the-workspace-id-in-the-uri-and-fetch-their-facts-first) |
| 70 | SCIP indexers upgrade and dispute edges as a job, read with our own decoder | [0013](0013-phase-0-foundation-decisions.md#adr-70-scip-indexers-upgrade-and-dispute-edges-as-a-job-read-with-our-own-decoder) |
| 71 | Workspace settings over HTTP hold no command; forgetting a workspace keeps its user data | [0013](0013-phase-0-foundation-decisions.md#adr-71-workspace-settings-over-http-hold-no-command-forgetting-a-workspace-keeps-its-user-data) |
| 72 | A language server answers for one symbol's calls on request, and is kept running while used | [0013](0013-phase-0-foundation-decisions.md#adr-72-a-language-server-answers-for-one-symbols-calls-on-request-and-is-kept-running-while-used) |
| 73 | A summary is written from the index's facts, stored as a draft and written to a README only when accepted | [0013](0013-phase-0-foundation-decisions.md#adr-73-a-summary-is-written-from-the-indexs-facts-stored-as-a-draft-and-written-to-a-readme-only-when-accepted) |
| 74 | Plain C files are read by the C++ adapter and indexed as C++ | [0013](0013-phase-0-foundation-decisions.md#adr-74-plain-c-files-are-read-by-the-c-adapter-and-indexed-as-c) |
| 75 | Summaries are written by the LLM route set from the CLI, with the API key in the OS keychain | [0013](0013-phase-0-foundation-decisions.md#adr-75-summaries-are-written-by-the-llm-route-set-from-the-cli-with-the-api-key-in-the-os-keychain) |
| 76 | Error explanations are hypotheses from the user's LLM route, stored as suggestions | [0013](0013-phase-0-foundation-decisions.md#adr-76-error-explanations-are-hypotheses-from-the-users-llm-route-stored-as-suggestions) |
| 77 | A hypothesis is checked by running its case as a block, and only a run that reaches the code decides | [0013](0013-phase-0-foundation-decisions.md#adr-77-a-hypothesis-is-checked-by-running-its-case-as-a-block-and-only-a-run-that-reaches-the-code-decides) |
| 78 | A low-confidence call's suggested target is the LLM's pick among the indexed candidates, kept apart from edges | [0013](0013-phase-0-foundation-decisions.md#adr-78-a-low-confidence-calls-suggested-target-is-the-llms-pick-among-the-indexed-candidates-kept-apart-from-edges) |
| 79 | The docs site is built from `docs/` with MkDocs 1.x and Material 9.x, its reference pages written from the code | [0013](0013-phase-0-foundation-decisions.md#adr-79-the-docs-site-is-built-from-docs-with-mkdocs-1x-and-material-9x-its-reference-pages-written-from-the-code) |
| 80 | Start here: the reading order a folder's README gives | [0013](0013-phase-0-foundation-decisions.md#adr-80-start-here-the-reading-order-a-folders-readme-gives) |
| 81 | Jedi runs in a worker process of its own | [0013](0013-phase-0-foundation-decisions.md#adr-81-jedi-runs-in-a-worker-process-of-its-own) |
| 82 | Explore: a question in plain words is answered by a small ranked walk, within a token budget | [0013](0013-phase-0-foundation-decisions.md#adr-82-explore-a-question-in-plain-words-is-answered-by-a-small-ranked-walk-within-a-token-budget) |
| 83 | Concepts are drafted from names and docstrings, and only a person's decisions are stored | [0013](0013-phase-0-foundation-decisions.md#adr-83-concepts-are-drafted-from-names-and-docstrings-and-only-a-persons-decisions-are-stored) |
| 84 | Agents get lean answers, and what was cut on request | [0013](0013-phase-0-foundation-decisions.md#adr-84-agents-get-lean-answers-and-what-was-cut-on-request) |
| 85 | Named views are files in the project | [0013](0013-phase-0-foundation-decisions.md#adr-85-named-views-are-files-in-the-project) |
| 86 | Overlays mark the Overview's boxes with counts from the health and test facts | [0013](0013-phase-0-foundation-decisions.md#adr-86-overlays-mark-the-overviews-boxes-with-counts-from-the-health-and-test-facts) |
| 87 | A function handed on by name is a step of a flow | [0013](0013-phase-0-foundation-decisions.md#adr-87-a-function-handed-on-by-name-is-a-step-of-a-flow) |
| 88 | JavaScript tests of projects below the workspace folder | [0013](0013-phase-0-foundation-decisions.md#adr-88-javascript-tests-of-projects-below-the-workspace-folder) |
| 89 | Start here falls back to the places the code gives | [0013](0013-phase-0-foundation-decisions.md#adr-89-start-here-falls-back-to-the-places-the-code-gives) |
| 90 | A web client's request is a call to the handler of its route | [0013](0013-phase-0-foundation-decisions.md#adr-90-a-web-clients-request-is-a-call-to-the-handler-of-its-route) |
| 91 | Documents that name a symbol are listed with it | [0013](0013-phase-0-foundation-decisions.md#adr-91-documents-that-name-a-symbol-are-listed-with-it) |
| 92 | A route has the prefixes that other files give its router | [0013](0013-phase-0-foundation-decisions.md#adr-92-a-route-has-the-prefixes-that-other-files-give-its-router) |
| 93 | Pyright checks every Python call on request, through the language server | [0013](0013-phase-0-foundation-decisions.md#adr-93-pyright-checks-every-python-call-on-request-through-the-language-server) |
| 94 | Folder rules say which folders may use which, checked against the index | [0013](0013-phase-0-foundation-decisions.md#adr-94-folder-rules-say-which-folders-may-use-which-checked-against-the-index) |
| 96 | A coding agent's plan is used from the agent, and API keys are set up by answering questions | [0013](0013-phase-0-foundation-decisions.md#adr-96-a-coding-agents-plan-is-used-from-the-agent-and-api-keys-are-set-up-by-answering-questions) |
| 97 | In VS Code, the editor's own models write explanations and summaries | [0013](0013-phase-0-foundation-decisions.md#adr-97-in-vs-code-the-editors-own-models-write-explanations-and-summaries) |
| 98 | Motion shows where things went, from tokens, and never after a key press | [0013](0013-phase-0-foundation-decisions.md#adr-98-motion-shows-where-things-went-from-tokens-and-never-after-a-key-press) |
| 99 | The tutorial is done in the app itself, on the person's own copy of a sample project | [0013](0013-phase-0-foundation-decisions.md#adr-99-the-tutorial-is-done-in-the-app-itself-on-the-persons-own-copy-of-a-sample-project) |
| 100 | An arrow's colour says how sure a link is, and every arrow has the same head | [0013](0013-phase-0-foundation-decisions.md#adr-100-an-arrows-colour-says-how-sure-a-link-is-and-every-arrow-has-the-same-head) |
