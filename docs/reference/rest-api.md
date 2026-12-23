<!-- Written by scripts/gen_reference.py from the code; do not edit by hand. -->

# REST API

The local server's routes, under `http://127.0.0.1:<port>`. Every call needs the session token
(`Authorization: Bearer <token>` or the UI's cookie) except `/launch` and `/api/v1/prove`; the full
schema is `web/packages/api-client/openapi.json` in the repository.

| Method | Path | What it does |
|---|---|---|
| GET | `/api/v1/hello` | Hello |
| GET | `/api/v1/llm` | The LLM route summaries use, as set by `codeithax llm` (never the key; ADR-75). |
| GET | `/api/v1/prove` | Show that this server holds the discovery file's token without anyone sending it: a client checks the answer before it sends the token, so a program that took a stale port never sees the token (security review, 2026-12). |
| POST | `/api/v1/sample` | Open the tutorial's sample project and index it. The first time it is copied to Code-Ithax's own folder; after that the copy is opened as it was left (NAV-08, ADR-99). |
| GET | `/api/v1/settings/editor` | The user's editor command, read only: `codeithax editor set` sets it (ADR-30). |
| GET | `/api/v1/ws` | List Ws |
| POST | `/api/v1/ws` | Open Ws |
| DELETE | `/api/v1/ws/{ws}` | Close the workspace and delete its index; with purge, its notes, test runs and settings too (ADR-71). |
| GET | `/api/v1/ws/{ws}` | Get Ws |
| GET | `/api/v1/ws/{ws}/approvals` | Agent requests waiting for, or given, the user's answer, newest first (ADR-37). |
| POST | `/api/v1/ws/{ws}/approvals/{approval_id}` | Allow or deny one pending agent request (decision=allow\|deny); conflict when already answered. No MCP tool reaches this (ADR-37). |
| POST | `/api/v1/ws/{ws}/blocks/agent-run` | An agent's block run under the folder's agent policy (ADR-58): off (policy_denied) until the user turns it on with `codeithax policy FOLDER ask --tool run_block`; then started, refused (not_approved), or pending until the user allows it. `codeithax mcp` sends run_block here. |
| GET | `/api/v1/ws/{ws}/blocks/cases` | A block's saved input cases, oldest first (RUN-02). |
| POST | `/api/v1/ws/{ws}/blocks/cases` | Add Block Case |
| DELETE | `/api/v1/ws/{ws}/blocks/cases/{case_id}` | Delete Block Case |
| POST | `/api/v1/ws/{ws}/blocks/cases/{case_id}/export` | A case as a pytest file (RUN-02, ADR-57 addendum): returned, and written into the project with write (never over a file: conflict). |
| GET | `/api/v1/ws/{ws}/blocks/params` | The parameters a function or method takes, and its class's constructor, each with its type and default as written, for a form (RUN-01). |
| POST | `/api/v1/ws/{ws}/blocks/run` | Call one Python, JavaScript, TypeScript or C++ function or method with JSON inputs, or a saved case's, as a blocks.run job (trusted workspaces only, RUN-01, RUN-03, RUN-04, ADR-59, ADR-63); the job's result has the value, output and traceback. |
| GET | `/api/v1/ws/{ws}/bookmarks` | Bookmarks, newest first, narrowed by symbol, category, anchor state (attached, moved, needs_review) and folder or file, with every category in use (ADPT-08). |
| POST | `/api/v1/ws/{ws}/bookmarks` | A bookmark on a symbol, kept on it through edits, moves and renames as a note is (ADR-48). |
| DELETE | `/api/v1/ws/{ws}/bookmarks/{mark_id}` | Delete Bookmark |
| PATCH | `/api/v1/ws/{ws}/bookmarks/{mark_id}` | Change a bookmark's category or comment, or move it to another symbol (which ends its review). |
| GET | `/api/v1/ws/{ws}/clusters` | Module clusters (ADPT-01) with a file under a path prefix, largest first, with their files. |
| PATCH | `/api/v1/ws/{ws}/clusters/{cluster_id}` | Rename a module cluster ('' gives back the computed name), or pin it so that it keeps its files when the clusters are computed again (ADPT-01, ADR-47). Kept in state.db. |
| DELETE | `/api/v1/ws/{ws}/concept` | Drop what was decided: a word of the code is a draft again. |
| GET | `/api/v1/ws/{ws}/concept` | One concept: its code, the most used first, and the concepts it works with. |
| PUT | `/api/v1/ws/{ws}/concept` | Approve a word with a meaning and other words for it, or hide it. A word the code lacks can be added. |
| GET | `/api/v1/ws/{ws}/concepts` | The project's own words, each with a meaning and the code behind it (NAV-06): approved ones first, then drafts found in the code. Hidden ones only with status=hidden. |
| GET | `/api/v1/ws/{ws}/definition` | What the name at a 1-based line and column refers to. |
| GET | `/api/v1/ws/{ws}/editor` | Where a symbol (id) or an indexed file (path, first line) is on disk, and links that open it in VS Code or a JetBrains IDE. Give one of id and path. |
| POST | `/api/v1/ws/{ws}/editor/open` | Run the user's editor command on a symbol (id) or an indexed file (path); 409 when none is set. |
| GET | `/api/v1/ws/{ws}/errors` | Traced errors, last seen first, with a count per repeated path (TRACE-10); with ``test_id`` those its latest run raised (TRACE-01). |
| POST | `/api/v1/ws/{ws}/errors` | Parse a pasted stack trace, map each frame to a symbol (or mark it library or unmapped), redact secrets and store it; the same exception through the same project frames counts as a repeat (TRACE-02, -03, -10, -11; ADR-50). 400 when the text holds no traceback. |
| DELETE | `/api/v1/ws/{ws}/errors/{error_id}` | Delete Error |
| GET | `/api/v1/ws/{ws}/errors/{error_id}` | One traced error with its trace and frames; each frame says whether the index has a call edge from the frame before it. |
| POST | `/api/v1/ws/{ws}/errors/{error_id}/agent-explain` | An agent's hypotheses about an error under the folder's agent policy (ADR-96): saved as suggestions, refused (policy_denied, not_approved), or pending until the user allows them; `codeithax mcp` sends save_explanation here. |
| POST | `/api/v1/ws/{ws}/errors/{error_id}/answer` | What the editor's model answered, stored as suggestions (ADR-97). |
| GET | `/api/v1/ws/{ws}/errors/{error_id}/context` | What an explanation of an error is written from (ADR-96): the redacted error, its path, the top suspects with their code and latest change, and how to answer; for an agent that explains it. |
| POST | `/api/v1/ws/{ws}/errors/{error_id}/explain` | Ask the LLM set by `codeithax llm` for hypotheses about an error's cause, as a cancellable ``explain`` job (TRACE-06, ADR-76). The model gets the redacted error, its path and the top suspects' code and latest change. ``unsupported`` when no LLM or key is set up; ``busy`` (409) while the model works on another request. |
| GET | `/api/v1/ws/{ws}/errors/{error_id}/graph` | An error's path on the graph (TRACE-04, ADR-53): its mapped symbols from where the trace enters the project to the one that raised it, joined by the index's call edges or, where the index has none, by a call only the trace shows; and up to ``around`` (0 to 20) callers, data and tests beside each path symbol. |
| GET | `/api/v1/ws/{ws}/errors/{error_id}/hypotheses` | An error's hypotheses from the LLM, newest explanation first. Each is a suggestion, pending until a check confirms or rules it out (TRACE-06, ADR-76). |
| POST | `/api/v1/ws/{ws}/errors/{error_id}/hypotheses/{hypothesis_id}/check` | Run a hypothesis's check as a block run of the suspect it blames: its stored case, or the given inputs (TRACE-06, ADR-77). A cancellable ``hypothesis.check`` job: the hypothesis becomes confirmed when the run raises the error's type, ruled_out when it returns or raises another, and stays as it was when the run never reached the code. Runs project code, so the workspace must be trusted. |
| GET | `/api/v1/ws/{ws}/errors/{error_id}/prompt` | The text that asks a model to explain an error, for the model of the user's editor (ADR-97); needs a trusted workspace, as every request to a model does. |
| GET | `/api/v1/ws/{ws}/errors/{error_id}/suspects` | The symbols likeliest to have caused an error, highest score first, each with the signals behind its score: pass and fail coverage, distance from the raising frame, recent change, data written and read at the raising line, no tests (TRACE-05, ADR-52). Computed when asked. |
| GET | `/api/v1/ws/{ws}/explore` | A question in plain words to a reading path through the code, in about ``budget`` tokens (300 to 20,000): the symbols that answer it, callers first, the best with their code (NAV-05). ``expand`` (repeated) names symbols to read whole; ``known`` those already seen, whose code is not sent. |
| GET | `/api/v1/ws/{ws}/files` | File Status |
| GET | `/api/v1/ws/{ws}/files/search` | Files whose path has every word of ``q`` in it, best first, each with the id that opens it. |
| GET | `/api/v1/ws/{ws}/flows` | Entry points of execution flows (ADPT-02, ADR-51): mains, CLI commands, HTTP routes and tests. |
| GET | `/api/v1/ws/{ws}/flows/trace` | The flow from an entry point (``entry``), or the flows through a symbol (``id``), each step marked covered when a test ran it and each call observed when a test run saw it. |
| GET | `/api/v1/ws/{ws}/graph/export` | The focus graph (``id``) or the module graph (``prefix``) as JSON, GraphML, DOT or Mermaid text (WS-03, ADR-67), with the file name and media type to save it under. |
| GET | `/api/v1/ws/{ws}/graph/focus` | Every symbol within ``hops`` (1 to 3) edges of a symbol, both ways, and the edges between them. |
| GET | `/api/v1/ws/{ws}/graph/modules` | Folders, files or module clusters under a path prefix and the dependencies between them; ``cluster`` keeps the files of one cluster, ``overlay`` (cycles, unused or untested) counts on each node what is marked of its total. |
| GET | `/api/v1/ws/{ws}/history` | One symbol's changes, newest first, followed back past renames and moves. |
| GET | `/api/v1/ws/{ws}/history/diff` | A symbol's text at two versions (HEAD, HEAD~N or a commit id; ``to_rev`` left out: the working folder) and the line diff between them (HIST-03, ADR-54). ``old_id`` (repeatable) adds IDs to look for: a rename or move not yet committed, as ``/history/uncommitted`` gives it. |
| GET | `/api/v1/ws/{ws}/history/graph` | Edges added and removed between two versions (HEAD, HEAD~N or a commit id; ``to_rev`` "working": the working folder) in files under ``prefix`` (HIST-06, ADR-56). Uses of names that nothing in the project has are counted in ``outside``, and listed with ``include_outside``. |
| GET | `/api/v1/ws/{ws}/history/hotspots` | Symbols under ``prefix`` scored by changes over the newest ``commits`` walked commits times their lines now (HIST-05, ADR-55). |
| GET | `/api/v1/ws/{ws}/history/uncommitted` | What the working folder changed against HEAD, per symbol, under ``prefix`` (HIST-02, ADR-54). |
| POST | `/api/v1/ws/{ws}/history/walk` | Read up to ``limit`` (1000) commits not read before, newest first, into per-symbol changes, as a history.walk job. It runs no project code, so the workspace need not be trusted. |
| POST | `/api/v1/ws/{ws}/impact` | What a symbol, a unified diff (new-side lines as indexed) or the uncommitted changes affect: changed symbols, callers, entry points and tests to run, coverage links first (ADPT-03). |
| POST | `/api/v1/ws/{ws}/index` | Index |
| GET | `/api/v1/ws/{ws}/jobs` | Jobs |
| GET | `/api/v1/ws/{ws}/jobs/{job_id}` | Job |
| POST | `/api/v1/ws/{ws}/jobs/{job_id}/cancel` | Cancel |
| POST | `/api/v1/ws/{ws}/jobs/{job_id}/retry` | Start a failed or cancelled job again with what it was started with: a new job whose attempt is one higher (409 for a job in any other state; ADR-62). |
| DELETE | `/api/v1/ws/{ws}/node-styles` | Delete Node Style |
| GET | `/api/v1/ws/{ws}/node-styles` | Every custom node label, colour and tooltip, by symbol ID (ADPT-07). |
| PUT | `/api/v1/ws/{ws}/node-styles` | Set a symbol's label, colour (#rrggbb) and tooltip; a style with none of them is removed. |
| GET | `/api/v1/ws/{ws}/notes` | Notes, newest first, narrowed by symbol, status (open, resolved), anchor state (attached, moved, needs_review), author, tag and folder or file (NOTE-06). `limit` and `offset` give one page; `limit=0` gives only `total`, which always counts every match. |
| POST | `/api/v1/ws/{ws}/notes` | A new open note on a symbol (NOTE-01), anchored by its ID, fingerprint and text (NOTE-02). |
| POST | `/api/v1/ws/{ws}/notes/agent-add` | An agent's note under the folder's agent policy (ADR-37 addendum): added, refused (policy_denied, not_approved), or pending until the user allows it; `codeithax mcp` sends add_note here. |
| GET | `/api/v1/ws/{ws}/notes/sharing` | Whether notes are shared through git as `.codeithax/notes/<id>.json` files (NOTE-04). |
| PUT | `/api/v1/ws/{ws}/notes/sharing` | Turn sharing through git on (the files are written and read at once) or off (they stay). |
| POST | `/api/v1/ws/{ws}/notes/sync` | Read and write `.codeithax/notes` now, as after a pull (ADR-46). |
| DELETE | `/api/v1/ws/{ws}/notes/{note_id}` | Delete Note |
| GET | `/api/v1/ws/{ws}/notes/{note_id}` | Get Note |
| PATCH | `/api/v1/ws/{ws}/notes/{note_id}` | Change a note's text, tags or status, or move it to another symbol (which ends its review). |
| GET | `/api/v1/ws/{ws}/outline` | Outline |
| POST | `/api/v1/ws/{ws}/precise` | Upgrade Python call edges with Jedi (high confidence) as a background job. |
| POST | `/api/v1/ws/{ws}/precise/lsp` | Ask the language server (pyright, typescript-language-server, clangd) where the calls and reads inside one symbol go, and upgrade or dispute those edges, as an ``lsp`` job (ADR-72; trusted workspaces only). |
| POST | `/api/v1/ws/{ws}/precise/pyright` | Check every Python call and read with pyright or basedpyright, and upgrade or dispute those edges, as a ``pyright`` job (ADR-93; trusted workspaces only). |
| POST | `/api/v1/ws/{ws}/precise/scip` | Run the SCIP indexers (py, ts; comma-separated, default all) and upgrade or dispute edges with their answers, as a ``scip`` job (ADR-70; trusted workspaces only). |
| POST | `/api/v1/ws/{ws}/query` | One read-only SELECT over the documented views of the index (v_symbols, v_edges, v_files, v_entry_points), at most 1,000 rows and 2 seconds. |
| GET | `/api/v1/ws/{ws}/references` | Every place that uses a symbol, at min_confidence or above. kinds (edge kinds), symbol_kinds (the using symbol's kind), langs (the file's language) and test_states (the using symbol's test status: failing, passing, not_run, untested) are comma-separated filters; uses on disputed edges only with include_disputed. |
| POST | `/api/v1/ws/{ws}/rules` | Add a folder rule to `.codeithax/rules.json` (STATS-10): what a folder may not use, or all it may use. 409 when it is there already, or when the file cannot be read. `GET /stats/health` checks them. |
| DELETE | `/api/v1/ws/{ws}/rules/{rule_id}` | Delete Rule |
| GET | `/api/v1/ws/{ws}/settings` | Get Ws Settings |
| PUT | `/api/v1/ws/{ws}/settings` | Set skip patterns (a full index pass follows) and the test run time limit; commands stay CLI-only. |
| GET | `/api/v1/ws/{ws}/source` | Lines of an indexed file; start and end are 1-based and inclusive. |
| GET | `/api/v1/ws/{ws}/start-here` | The reading order a folder's README (the project's for path '') gives: the indexed files and folders it links to, in order (VIEW-01, ADR-80); for a project whose README gives none, the files its programs start in and those most others import, each with why (ADR-89). |
| GET | `/api/v1/ws/{ws}/stats` | Line counts, language share, symbol counts by kind, and the largest files and functions. |
| GET | `/api/v1/ws/{ws}/stats/health` | Health counts under a folder or file (STATS-07): import cycles between files, functions and methods nothing in the project uses, files that failed to index or parsed with errors, and notes waiting for review; and what breaks each folder rule (STATS-10); each with its first ``limit`` items. |
| GET | `/api/v1/ws/{ws}/stats/trend` | Stats snapshots, one per commit, oldest first: application and test totals, symbols, test counts and coverage shares, taken when an index pass first sees a commit and after each test or coverage run (STATS-08). Reading the git history adds commits from before the first index, with null for everything about tests; ``uncounted`` is true while that was not done. |
| GET | `/api/v1/ws/{ws}/summaries` | Summary drafts and their outcomes, newest first, each with ``stale`` (DOC-05). |
| POST | `/api/v1/ws/{ws}/summaries` | Write a summary of a folder (path '' for the project) with the LLM set by `codeithax llm`, as a cancellable ``summary`` job whose result names the draft (DOC-01, DOC-04, DOC-07; ADR-75). ``unsupported`` when no LLM or key is set up; ``busy`` (409) while the model works on another request (one LLM job at a time on the server); the same folder again gets the running job. |
| POST | `/api/v1/ws/{ws}/summaries/agent-save` | An agent's summary draft under the folder's agent policy (ADR-73): saved, refused (policy_denied, not_approved), or pending until the user allows it; `codeithax mcp` sends save_summary here. A saved draft is still written to the repository only when the user accepts it. |
| POST | `/api/v1/ws/{ws}/summaries/answer` | The summary the editor's model wrote, kept as a draft for review (ADR-97). |
| GET | `/api/v1/ws/{ws}/summaries/context` | What a summary of a folder (or the project, path '') is written from, read from the index: outline, most used symbols, links, tests, stats and the README it would replace (DOC-02). |
| GET | `/api/v1/ws/{ws}/summaries/prompt` | The text that asks a model for a summary of a folder (path '' for the project), for the model of the user's editor (ADR-97); needs a trusted workspace. |
| GET | `/api/v1/ws/{ws}/summaries/{summary_id}` | One summary with its markdown and the README as it is now, for review as a diff (DOC-03). |
| POST | `/api/v1/ws/{ws}/summaries/{summary_id}/accept` | Write a draft, or the user's edit of it, to its README and mark it accepted (DOC-03); conflict when the README changed since the draft was saved, unless ``force``. |
| POST | `/api/v1/ws/{ws}/summaries/{summary_id}/discard` | Mark a draft discarded; nothing is written. |
| GET | `/api/v1/ws/{ws}/symbol` | A symbol with its children, callers and callees; disputed calls only with include_disputed. |
| GET | `/api/v1/ws/{ws}/symbol/blocks` | A symbol's inner blocks (if, for, while, do, try, with, match, switch) in source order, each with its block path (as in `<symbol id>/if[2]/for[1]`), kind and lines, read from the file now (ADR-49). |
| GET | `/api/v1/ws/{ws}/symbol/call-suggestions` | A symbol's suggested call targets from the LLM, newest answer first; each a suggestion, kept apart from the edges (TRACE-09). |
| GET | `/api/v1/ws/{ws}/symbol/calls` | Callers (dir=in) or callees (dir=out) of a symbol, to a depth of at most 5. |
| GET | `/api/v1/ws/{ws}/symbol/docs` | The passages of the project's documents (Markdown, reStructuredText) that name a symbol, or link to its file for a module: only where the name can mean nothing else (DOC-08, ADR-91). |
| GET | `/api/v1/ws/{ws}/symbol/edges` | Edges |
| POST | `/api/v1/ws/{ws}/symbol/suggest-calls` | Ask the LLM set by `codeithax llm` which function each of a symbol's low-confidence or unresolved calls reaches, as a cancellable ``suggest_calls`` job (TRACE-09, ADR-78). The model gets the symbol's redacted code and the indexed candidates of each call's name; its picks are stored as suggestions and never change the graph. ``unsupported`` with no LLM set up; ``bad_request`` when no call has a target to choose; ``busy`` while the model works on another request. |
| GET | `/api/v1/ws/{ws}/symbols` | Symbol search. ``kind`` and ``lang`` may repeat, and each value may be a comma-separated list. |
| GET | `/api/v1/ws/{ws}/tests` | Discovered tests with their last result; last=passed\|failed\|skipped\|error\|none filters on it, and last=flaky keeps tests that passed and failed on the same code (TEST-06). |
| POST | `/api/v1/ws/{ws}/tests/agent-run` | An agent's test run under the folder's agent policy (ADR-37): started, refused (policy_denied, not_approved), or pending until the user allows it; `codeithax mcp` sends run_tests here. |
| GET | `/api/v1/ws/{ws}/tests/coverage` | The lines one test ran in each symbol, from its last coverage run; unknown_test (404) when no such test was discovered, empty items when it was never measured. |
| POST | `/api/v1/ws/{ws}/tests/coverage` | Measure per-test coverage of tests by id, or of every test, as a tests.coverage job. |
| POST | `/api/v1/ws/{ws}/tests/discover` | Find the project's tests with its own interpreter, as a job (trusted workspaces only). |
| GET | `/api/v1/ws/{ws}/tests/for` | Discovered tests linked to a symbol, statically or by name, with each link's best confidence. |
| GET | `/api/v1/ws/{ws}/tests/gaps` | Coverage gaps: functions and methods under a folder or file that no discovered test is linked to (statically, by name or by coverage), with how many functions there are and how many are tested. |
| GET | `/api/v1/ws/{ws}/tests/history` | One test's runs, newest first, each with the code it ran on, and whether the test is flaky: passed and failed on the same code (TEST-06). |
| GET | `/api/v1/ws/{ws}/tests/links` | Code symbols one discovered test is linked to (from its symbol, its test class or its file's module), with each link's best confidence: the inverse of /tests/for. |
| GET | `/api/v1/ws/{ws}/tests/map` | The Test map: functions and methods of application code under a folder or file (at most ``limit``, by path and line), the discovered tests linked to them, and each link's best confidence and types. Untested functions are listed with no link. |
| POST | `/api/v1/ws/{ws}/tests/run` | Run tests by id, or every test without ids, as a job; results stream as tests.result events. |
| GET | `/api/v1/ws/{ws}/tests/status` | Test status of each code symbol a test is linked to: failing, passing or not_run. A symbol left out has no linked test (untested). |
| GET | `/api/v1/ws/{ws}/tests/summary` | Test stats under a folder or file (STATS-04, STATS-05): tests by state, last result and flaky (also per framework, language or folder with group_by), the share of functions a test is linked to, and the share of measured statement lines some test reaches. |
| GET | `/api/v1/ws/{ws}/tests/unreached` | Lines no test reaches (TEST-07, ADR-39): statement lines of each measured application file under a folder or file that no test's fresh coverage holds, grouped by the function around them. |
| GET | `/api/v1/ws/{ws}/views` | The named views saved in the project as `.codeithax/views/<id>.json` files (VIEW-09). |
| POST | `/api/v1/ws/{ws}/views` | Save what a screen shows under a name; 409 when the name is taken, unless `replace` is set. |
| DELETE | `/api/v1/ws/{ws}/views/{view_id}` | Delete View |
| GET | `/launch` | The UI is opened with ?token=…; move it into a cookie and drop it from the URL. ``next`` is the app's page to open (an editor's "Show in graph", ADR-60 addendum): a path on this server only, so the redirect can never leave it. |
