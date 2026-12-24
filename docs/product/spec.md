# Code-Ithax — Product Specification

Dec 8, 2026 · @Akshay

## Overview

Code-Ithax is a local-first tool that indexes a codebase and shows how its parts connect: files, modules, classes, functions, variables, constants, imports, calls and tests. Users see these as a graph and as a tree, attach notes to code blocks, follow each function's change history, run tests and single blocks, see which tests cover which code, trace errors to likely root causes, and track project statistics. The same features work inside VS Code and Jupyter, and AI agents get them through an MCP server. An LLM is used only on request, for summaries and error explanations.

**Problem.** Current tools cover parts of this. [GitNexus](https://github.com/abhigyanpatwari/GitNexus), [CodeGraphContext](https://github.com/yashraj4/CodeGraphContext) and [Code-Graph-RAG](https://github.com/vitali87/code-graph-rag) build a code graph and expose it over MCP. None links tests to code with per-test coverage and a run button. None keeps notes attached to code after edits. Code-Ithax closes these gaps in one product.

### Goals

| ID | Goal |
| --- | --- |
| G1 | Show structure and relationships for Python, JavaScript, TypeScript and C++ repositories as a graph and as a tree. |
| G2 | Map every test to the code it exercises, using static links and per-test coverage. |
| G3 | Let users attach notes to symbols and blocks. Notes survive edits, moves and renames. |
| G4 | Track how each symbol changes over time, from git history and from live edits. |
| G5 | Run tests and single code blocks from the UI, with results shown on the graph. |
| G6 | Give agents every read feature and the safe write features through MCP. |
| G7 | Show project statistics: size, language mix, symbol counts and test health, with trends over time. |
| G8 | Bring the same features into VS Code and Jupyter, so users get them where they already work. |
| G9 | Trace an error along its actual path on the graph to a ranked list of likely root causes, each with a way to confirm it. |

### Non-goals

- Code-Ithax is not a code editor. It works alongside editors through its VS Code and Jupyter extensions, and opens files in the user's editor.
- It is not a hosted service. Teams share notes through git, not a server.
- It does not promise sound call graphs for Python or JavaScript. It reports confidence instead.
- It does not support languages beyond the four above in version 1.0.

## Users and use cases

Code-Ithax serves seven kinds of users. Developers, learners and agents are the primary users; the others use the same views for review and planning.

| User | Main need | Most used features |
| --- | --- | --- |
| Developer new to a codebase | Learn what calls what, and where to start | Overview graph, tree, symbol search, notes |
| Learner new to programming or to a language | Understand how real code in that language is put together, one symbol at a time | Reading mode, call tree, graph File level with kind tags, notes as a study log, block runner |
| Maintainer or reviewer | Know what a change breaks and which tests to run | Impact view, change history, test map |
| Test engineer | Find untested code and weak tests | Coverage gaps, test-to-code map, test runner |
| Tech lead or architect | See module boundaries, cycles and hotspots | Module graph, dependency rules, hotspot view |
| AI coding agent | Get precise, small answers instead of reading whole files | MCP tools: search, callers, tests, impact, notes, error tracing |
| Data scientist using notebooks | See which project code a notebook depends on, and keep notes on cells | Jupyter extension, cell notes, relations panel, test status of called code |

### Core use cases

1. **UC-01 Explore a repository.** Open a folder, index it, and browse modules, files and symbols as a tree and as a graph.
2. **UC-02 Trace a function.** Select a function and see its callers, callees, references, imports and the variables and constants it uses.
3. **UC-03 Find tests for code.** Select a function and see every test that covers it, with link type and last result.
4. **UC-04 Find code for a test.** Select a test and see every function it exercises.
5. **UC-05 Run tests.** Run one test, a group, or all tests linked to a symbol. Results show on the graph.
6. **UC-06 Run a block.** Run a single function with user-supplied inputs and see output, return value and errors.
7. **UC-07 Annotate code.** Add a note to a function, class or inner block. The note stays attached after edits.
8. **UC-08 Review history.** See how a function changed across commits and live edits, with structural diffs.
9. **UC-09 Assess impact.** Given a symbol or a diff, list affected callers and the tests to run.
10. **UC-10 Agent workflow.** An agent asks for symbols, relationships, tests and notes through MCP, runs tests with user approval, and writes notes back.
11. **UC-11 Trace an error.** Paste a stack trace or pick a failing test, see the error path on the graph with a ranked list of likely causes, and run a check to confirm one.
12. **UC-12 Check project health.** See language mix, size, test states, coverage and trends for the workspace or a folder.
13. **UC-13 Work in the editor or a notebook.** See callers, tests and notes in VS Code or JupyterLab without leaving the editor.
14. **UC-14 Generate docs.** Ask for a README or module summary, review the draft, and accept it into the repo.

## Scope

Version 1.0 supports four languages, eight test tools and three operating systems. Every language gets a fast structural graph; precise resolution is an opt-in layer per language.

| Language | Structural parser | Precise resolver (opt-in) | Test frameworks | Per-test coverage source | Project detection |
| --- | --- | --- | --- | --- | --- |
| Python | tree-sitter | Jedi (fast), scip-python (full) | pytest, unittest | coverage.py dynamic contexts | pyproject.toml, setup.cfg, venv, uv, poetry |
| JavaScript | tree-sitter | scip-typescript | Jest, Vitest, Mocha | V8 coverage, one snapshot per test | package.json, npm, pnpm, yarn |
| TypeScript | tree-sitter | scip-typescript | Jest, Vitest, Mocha | V8 coverage, one snapshot per test | tsconfig.json (paths, project references), workspaces |
| C++ | tree-sitter | scip-clang or clangd (needs compile\_commands.json) | GoogleTest, Catch2 3.7+, CTest | LLVM source-based coverage; gcov and gcovr as fallback | CMakeLists.txt, Makefile with Bear |

**C.** Plain C sources (.c) are read by the C++ parser and indexed as C++, like the .h headers they share (ADR-74). A C name that is a C++ keyword (`new`, `class`) is a parse error in that spot only. C functions cannot run as blocks.

**Notebooks.** Jupyter notebooks (.ipynb) are indexed as Python. Each code cell is parsed by the Python adapter and becomes a symbol. Notebooks are not test targets.

**Editors.** VS Code and editors that install extensions from Open VSX (such as Cursor and VSCodium), JupyterLab 4 and Jupyter Notebook 7.

**Platforms.** Linux and macOS are fully supported. Windows is supported, except C++ precise mode, which runs through WSL or Docker because scip-clang has no native Windows build.

**Repository size.** Target is up to 1 million lines of code or 20,000 source files in one workspace. Monorepos are split into sub-projects by their manifest files.

**Out of scope for 1.0.** Other languages, remote repositories without a local clone, multi-user live editing of notes.

## Functional requirements

Requirements are grouped by feature area. Priority: **Must** = needed for 1.0, **Should** = planned for 1.0 if time allows, **Could** = after 1.0.

### Indexing (IDX)

| ID | Requirement | Priority |
| --- | --- | --- |
| IDX-01 | Index a local folder. Respect .gitignore and skip node\_modules, build folders and vendored code by default. | Must |
| IDX-02 | Extract modules, files, classes, structs, functions, methods, variables, constants, imports, decorators and tests. | Must |
| IDX-03 | Extract edges: contains, imports, calls, references, reads, writes, inherits, overrides, tests, covers. | Must |
| IDX-04 | Give every symbol a stable ID based on language, path and qualified name, never on line numbers. | Must |
| IDX-05 | Store a resolver name and a confidence level on every edge. | Must |
| IDX-06 | Re-index changed files within 1 second of save, using file watching and content hashes. | Must |
| IDX-07 | Run precise indexers (Jedi, SCIP, clangd) as background jobs that upgrade existing edges in place. | Must |
| IDX-08 | Detect sub-projects in a monorepo and let users include or exclude each one. | Must |
| IDX-09 | Show index status per file: fresh, stale, failed or skipped, with the parser error. | Must |
| IDX-10 | Link a web client's request to the server code that answers it: a JavaScript or TypeScript call with a path (`api.GET("/users/{id}")`, `fetch("/users")`) to the handler of the route it fits, and to nothing when two handlers fit. | Should |

### Graph and tree views (VIEW)

| ID | Requirement | Priority |
| --- | --- | --- |
| VIEW-01 | Overview graph at folder (package) or file level, aggregated on the server. | Must |
| VIEW-02 | Focus graph: N-hop neighbourhood of a selected symbol, with callers, callees, references and tests. | Must |
| VIEW-03 | Tree view: project, folder, file, class, function, inner block. Virtualised for large trees. | Must |
| VIEW-04 | Expand and collapse nodes by file, class and module. | Must |
| VIEW-05 | Filter by edge kind, symbol kind, language, confidence and test status. | Must |
| VIEW-06 | Tell edges apart without colour: the sort of link by line style (the exact kind in words on hover and in the table), confidence by colour together with line weight and a filled or hollow head, as in the edge table under "Zoom levels and edges". | Must |
| VIEW-07 | Show cycles, orphan code and untested functions as overlays. | Must |
| VIEW-08 | Call tree view: a layered tree of calls from or to one symbol. | Must |
| VIEW-09 | Save and share named views (filters, layout, selection) as files in the repo. | Must |

### Search and navigation (NAV)

| ID | Requirement | Priority |
| --- | --- | --- |
| NAV-01 | Full-text symbol search by name, qualified name, kind and language. | Must |
| NAV-02 | Go to definition and find references from any code view. | Must |
| NAV-03 | Open a symbol in the user's editor (VS Code, JetBrains, or a custom command). | Must |
| NAV-04 | Breadcrumbs and back/forward history inside the app. | Must |
| NAV-05 | Ask a question in plain words and get a reading path: the symbols that answer it in reading order, the best with their code, within a token budget the reader sets. The same answer serves people and agents. | Must |
| NAV-06 | A glossary of the project's own words, drafted from its names and docstrings, each with a meaning, the code behind it and the words it works with. The user approves, corrects, adds or hides them; approved ones help answer questions. | Must |
| NAV-07 | Answers to agents cost few tokens: compact, never over about 4,000 tokens at once, with what was cut available on request; and a small set of tools for clients that load every tool description. | Must |
| NAV-08 | Help inside the app for someone new to it: what each screen is for and what its words mean, where the words are and in one list, by mouse, keyboard and touch; and a short tutorial on a sample project. None of it stays in the way once read. | Must |

### Tests (TEST)

| ID | Requirement | Priority |
| --- | --- | --- |
| TEST-01 | Discover tests for every supported framework, with file, line and parameters. | Must |
| TEST-02 | Link tests to code statically: calls, imports and naming rules. | Must |
| TEST-03 | Link tests to code dynamically from per-test coverage, at function and line level. | Must |
| TEST-04 | Run one test, a group, all tests for a symbol, or all tests affected by a change. | Must |
| TEST-05 | Stream results live: status, duration, output, failure message and stack trace. | Must |
| TEST-06 | Keep run history per test and show flaky tests (mixed results on the same code). | Should |
| TEST-07 | Show coverage gaps: functions with no linked test, and lines no test reaches. | Must |
| TEST-08 | Run tests in the project's own environment, never in Code-Ithax's interpreter. | Must |

### Notes (NOTE)

| ID | Requirement | Priority |
| --- | --- | --- |
| NOTE-01 | Add, edit and delete notes on a symbol or an inner block. Markdown text, tags and a status (open, resolved). | Must |
| NOTE-02 | Keep notes attached after edits, moves and renames, using symbol ID, body fingerprint and text context. | Must |
| NOTE-03 | Mark a note "needs review" when its anchor cannot be found with confidence. Never delete it silently. | Must |
| NOTE-04 | Store notes locally and optionally in the repo (.codeithax/notes) so teams share them through git (GitHub, GitLab or any git remote). There is no sync server. | Must |
| NOTE-05 | Show note markers on graph nodes, tree rows and code lines. | Must |
| NOTE-06 | Search and filter notes by tag, author, status and symbol. | Must |
| NOTE-07 | Keep personal notes in a separate private git repository, outside the project repo. | Should |

### Change tracking (HIST)

| ID | Requirement | Priority |
| --- | --- | --- |
| HIST-01 | Build a per-symbol timeline from git history: commits that changed the symbol, author, date, message. | Must |
| HIST-02 | Record live edits since the last commit as uncommitted changes per symbol. | Must |
| HIST-03 | Show a structural diff of a symbol between any two versions. | Must |
| HIST-04 | Detect renames and moves across commits and keep one timeline. | Should |
| HIST-05 | Show hotspots: change frequency multiplied by size or complexity. | Should |
| HIST-06 | Show graph changes: edges added or removed between two commits. | Should |

### Block runner (RUN)

| ID | Requirement | Priority |
| --- | --- | --- |
| RUN-01 | Run a single function or method with user-supplied arguments and show return value, output and errors. | Must |
| RUN-02 | Save input sets per function as named cases, and turn a case into a real test file. | Should |
| RUN-03 | Apply a time limit and a memory limit to every run. | Must |
| RUN-04 | For C++, generate a test stub, build it against the target and run it. | Should |

### Project statistics (STATS)

| ID | Requirement | Priority |
| --- | --- | --- |
| STATS-01 | Show the language breakdown: share of files and of code lines per language, for the workspace and each sub-project. | Must |
| STATS-02 | Count lines per file as code, comment and blank, using the parse tree. Group by language, sub-project, folder and file. | Must |
| STATS-03 | Count symbols by kind (modules, classes, functions, methods, variables, constants). List the largest files and functions. | Must |
| STATS-04 | Count tests by state: discovered, runnable, broken (collection or build error). Count by last result: passed, failed, skipped, flaky, not run. Group by framework, language and folder. | Must |
| STATS-05 | Show test coverage: share of functions with at least one test link, and line coverage where per-test data exists. | Must |
| STATS-06 | Report application code and test code separately. Exclude generated and vendored code by default. | Must |
| STATS-07 | Show health counts: dependency cycles, orphan code, files that failed to parse, notes needing review. | Should |
| STATS-08 | Save a stats snapshot per commit and show trends over time. | Should |
| STATS-09 | Export stats as JSON and CSV, and produce them headless in CI with `codeithax stats`. | Could |
| STATS-10 | Folder rules: say which folders may use which, in a file the team shares; show what breaks a rule after every index pass, and fail a CI job that breaks one. | Could |

### VS Code extension (VSC)

| ID | Requirement | Priority |
| --- | --- | --- |
| VSC-01 | Connect to the local Code-Ithax server for the open folder, and start it if it is not running. | Must |
| VSC-02 | Show CodeLens above each function and class: callers, callees, linked tests and notes. | Must |
| VSC-03 | Show coverage, test results and note markers in the gutter. | Must |
| VSC-04 | Show tests in VS Code's Testing view, using Code-Ithax discovery, runs and test-to-code links. | Must |
| VSC-05 | Show notes as comment threads on code lines, kept in sync with Code-Ithax notes. | Must |
| VSC-06 | Open the graph, call tree, test map and project stats in editor panels that follow the cursor. | Must |
| VSC-07 | Commands: show in graph, run tests for symbol, run block, show history, show impact of current changes. | Must |
| VSC-08 | Sidebar views: symbol tree, tests for the current symbol, notes, history. | Should |
| VSC-09 | Register the Code-Ithax MCP server with VS Code's agent features, so its chat agents can use the tools. | Should |
| VSC-10 | Work in remote setups (SSH, WSL, dev containers, Codespaces) by running next to the code. | Should |
| VSC-11 | Give notebooks opened in VS Code the same cell features as the Jupyter extension. | Should |
| VSC-12 | Index unsaved editor changes as a temporary overlay. | Could |

### Notebooks and Jupyter extension (NB)

| ID | Requirement | Priority |
| --- | --- | --- |
| NB-01 | Index .ipynb notebooks: code cells as symbols, definitions inside cells, and calls from cells into project code. | Must |
| NB-02 | Handle IPython magics and shell lines (%, %%, !) without breaking parsing. | Must |
| NB-03 | Anchor notes to cells by cell ID, and to symbols inside cells. | Must |
| NB-04 | Extension for JupyterLab 4 and Notebook 7: a side panel with relations, tests and notes for the selected cell or symbol. | Must |
| NB-05 | Cell toolbar button "Show in graph"; graph and stats panels inside JupyterLab. | Must |
| NB-06 | Show which project functions a cell calls, with their test status. | Should |
| NB-07 | Track change history per cell, ignoring outputs and execution counts. | Should |
| NB-08 | Turn a cell that calls a project function into a saved block-runner case. | Could |

### Generated documentation (DOC)

| ID | Requirement | Priority |
| --- | --- | --- |
| DOC-01 | Generate a project README and per-module summaries with an LLM, only when the user asks. | Should |
| DOC-02 | Build each summary from the index (structure, key symbols, relationships, tests, stats), so the text matches the code. | Must |
| DOC-03 | Show the draft for review. Write it to the repo only after the user accepts it. | Must |
| DOC-04 | Send code to an LLM provider only when the user starts a generation and has set up a provider. | Must |
| DOC-05 | Mark a summary as stale when its module changes; regenerate only on request. | Should |
| DOC-06 | Let agents fetch the same context and save summaries through MCP tools. | Should |
| DOC-07 | Reach an LLM in three ways: an existing subscription (through the user's coding agent, which reads the context and saves its text over MCP, or VS Code's Language Model API), a provider API key, or a local model (Ollama, LM Studio or any OpenAI-compatible server). | Must |
| DOC-08 | Show where the project's own documents (decision records, guides, READMEs) name a symbol or a file, with the passage, so a reader sees why the code is as it is. Only where the name can mean nothing else. | Should |

### Features adopted from GitNexus and NumbatUI (ADPT)

These features exist in GitNexus or NumbatUI. Code-Ithax rewrites them from scratch in Python, from public documentation and observed behaviour. No code is copied and neither tool is wrapped. Each one improves on a limit of the original.

| ID | Feature | Origin | Improvement in Code-Ithax | Priority |
| --- | --- | --- | --- | --- |
| ADPT-01 | Module clusters: group files into communities for the overview graph | GitNexus | Clusters are named from folder and file names, updated incrementally, and can be renamed or pinned by the user | Must |
| ADPT-02 | Execution flows: paths from entry points (main, CLI commands, HTTP routes, tests) through the call graph | GitNexus | Entry points detected per framework (FastAPI, Flask, Django, Express); flows confirmed by coverage; C++ included | Must |
| ADPT-03 | Change detection: symbols and flows affected by a diff | GitNexus | Tests to run come from coverage links, not only graph reachability | Must |
| ADPT-04 | Free-form graph queries for agents | GitNexus | Read-only queries over documented views, with row and time limits | Should |
| ADPT-05 | Rename preview: every place a symbol is used, as a patch | GitNexus | Preview only, using precise resolvers where available; the user applies it in their editor | Could |
| ADPT-06 | Combined graph and code view: a selected node shows each reference as a code snippet beside the graph | NumbatUI (from Sourcetrail) | Runs in the browser, VS Code and JupyterLab; supports Python, which NumbatUI disables | Must |
| ADPT-07 | Custom node labels, colours and tooltips | NumbatUI | Tied to stable symbol IDs; saved per workspace and shareable through git | Should |
| ADPT-08 | Bookmarks with categories and comments | NumbatUI (from Sourcetrail) | Survive edits and renames through the same anchoring as notes | Should |

### Error tracing (TRACE)

An error's stack trace shows the path the code actually took; the graph shows what surrounds that path. Code-Ithax lays the trace over the graph and ranks likely causes. The result is a short list of suspects with reasons, not a single certain answer.

| ID | Requirement | Priority |
| --- | --- | --- |
| TRACE-01 | Capture errors from failing tests and block runs automatically, with their full stack traces. | Must |
| TRACE-02 | Accept a pasted stack trace or log excerpt: Python tracebacks, Node and V8 stacks, C++ sanitizer and debugger backtraces. Also accept them through MCP. | Must |
| TRACE-03 | Map each frame to a symbol and line. Mark library frames and frames that cannot be mapped. | Must |
| TRACE-04 | Draw the error path on the graph, from the entry point to the function that raised the error, with the surrounding callers, data and tests. | Must |
| TRACE-05 | Rank suspect symbols by pass and fail coverage, recent changes, variable writes on the path and missing tests. Show the reasons for each suspect. | Must |
| TRACE-06 | On request, use the chosen LLM route to explain the error and suggest causes. Label all LLM output as suggestions. | Should |
| TRACE-07 | Turn each suggested cause into a block-runner case or a test, run it, and mark the cause confirmed or ruled out. | Should |
| TRACE-08 | Use stack traces as runtime evidence for call edges, raising the confidence of edges they prove. | Should |
| TRACE-09 | Let the LLM propose targets for low-confidence calls. Store them as separate suggestion edges; never upgrade other edges from them. | Could |
| TRACE-10 | Group repeated errors with the same path into one entry in an Errors list, with a count and the last time seen. | Could |
| TRACE-11 | Redact secrets (tokens, keys, passwords) found in error text and logs before any LLM call. | Must |

### Workspace and settings (WS)

| ID | Requirement | Priority |
| --- | --- | --- |
| WS-01 | Manage several workspaces, each with its own index and settings. | Must |
| WS-02 | Configure per workspace: include and exclude paths, interpreters, test commands, build commands. Exclude paths (skip lines; a `!` line takes back a path an ignore file left out, as include paths) and the test run time limit are settings; the build command is set from the CLI; interpreters come from environment detection and test commands from the framework adapters (ADR-71). | Must |
| WS-03 | Export the graph as JSON, GraphML, DOT and Mermaid. | Should |

## UI specification

The UI is a browser app served from localhost. Its main screen, the Explorer, has three panes: tree on the left, graph in the centre, inspector on the right. All other screens open from a left navigation bar.

### Screens

| Screen | Purpose | Key elements |
| --- | --- | --- |
| Workspaces | Open, add and remove workspaces | Folder picker, index status, last indexed time, sub-project toggles |
| Explorer | Main working screen | Tree pane, graph pane, inspector pane, search bar, filter bar |
| Reading mode | Read one symbol for a long time with nothing else on screen | Code in a centred column, coverage marks beside each line, notes in the margin; opened with R, closed with Esc |
| Project Stats | Size, language mix and test health at a glance | Language share chart, lines by language and folder, symbol counts, test state counts, coverage percentage, health counts, trend charts per commit |
| Tests | All tests in one list | Grouped by framework and file, status badges, run buttons, coverage gap list |
| Errors | Trace an error to its likely root cause | Error list, paste-a-trace box, error path drawn on the graph, ranked suspects with reasons, LLM explanation on request, run-a-check buttons |
| Changes | What changed and what it affects | Uncommitted symbols, recent commits, impact list, tests to run |
| Notes | All notes in one list | Filters by tag, status, author; jump to anchor; "needs review" queue |
| Jobs | Background work | Index jobs, precise-mode jobs, coverage jobs, test runs; progress and logs |
| Settings | Per-workspace configuration | Paths, interpreters, test commands, build commands, MCP access rules |

### Graph pane modes

- **Overview.** Modules or files as nodes, aggregated edges with counts. Built for whole-repo views.
- **Focus.** One symbol and its neighbours up to N hops. Files and classes are boxes that contain their members and can collapse.
- **Call tree.** A layered tree of calls into or out of one symbol.
- **Test map.** Tests on one side, application symbols on the other, coverage edges between them. It is the Tests screen's Map view, not a mode of the Explorer's graph pane, so a test picked on it runs from the Tests inspector beside it.
- **Error path.** The chain from a stack trace, drawn over the focus graph, with ranked suspects beside it.
- **Flows.** Execution flows from an entry point (main, CLI command, route, test) through the call graph. Read one function at a time, in the order the calls are written, with Next and Back.
- **Graph and code.** The selected node's references shown as code snippets beside the graph.

### Zoom levels and edges

Zooming the graph changes what a node is (semantic zoom). The user goes in by clicking a node, pressing +, or scrolling, and comes back with −, Esc or the location bar. Neighbours stay in view at every level, so the user keeps their place.

| Level | Nodes | Edges |
| --- | --- | --- |
| Project | Files, grouped in folder boxes. Libraries in a dashed box at the edge. | One edge per pair of files, with the number of calls on it. Width grows with the count. |
| File | The selected file opens in place: its functions, classes, methods, constants and variables, each with a kind tag (fn, class, const, var). Other files stay as boxes that show only the symbols this file uses. | Symbol to symbol. An edge that leaves the file box is a call or read into another file. |
| Function | One function with its callers, callees, values it reads and tests that cover it. Every card names its file. | Callee cards show the exact call: line number and arguments passed. |

Edges are told apart by line style, never by colour alone. This is the one edge-style table; the design
system's `GraphEdge` component and the `graph` tokens implement it.

| Line | Edge kinds |
| --- | --- |
| solid | calls, inherits, overrides, imports, library use |
| dotted | reads, writes, references |
| dashed | tests, covers |
| not drawn: nesting in file and class boxes shows it | contains |

| How sure | Colour | Line and head |
| --- | --- | --- |
| Confirmed (high: read from the code, precise, coverage, runtime) | green | thick, filled head |
| Likely (medium: heuristic, resolved through imports) | blue | thin, filled head |
| Guess (low: only the name matches, LLM suggestion) | orange | thin, hollow head; hovering explains the evidence |

- Every edge ends in the same arrowhead, outside the box it points to. Nothing is written on a line; a key under the graph names what is in it.
- Each colour meets 4.5:1 on every ground, so a guess is never drawn fainter. Edges with no confidence (Project level, Overview) use the `edge` colour.
- Hovering any edge names it in words, and says when it is not sure ("compute\_total calls apply\_discount at line 121 · likely"). What found a link is said in plain words when hovering its label in a list or table.

### Inspector tabs (for the selected symbol)

| Tab | Content |
| --- | --- |
| Code | Source with highlights, note markers in the gutter, covered lines shaded |
| Relations | Callers, callees, references, imports, used variables and constants; each with confidence |
| Tests | Linked tests with link type (static, naming, coverage), last result, run buttons |
| Notes | Notes on this symbol and its inner blocks; add note |
| History | Timeline of commits and live edits; structural diff between two points |
| Run | Input editor for arguments, saved cases, output console |

### Interaction rules

- A click shows the thing itself, code first: a file, function, test, note or bookmark shows its code, with facts and forms beside or under it (owner, 2026-12-24).
- The user stays where they are: what is picked in a list shows beside the list, with one button that opens it in the Explorer.
- The same click does the same thing on every screen. A file in Files always opens its code; narrowing a list to a folder is a control of its own.
- What looks like a link or a button does something. The folders and the file in the path at the top open what they name.
- Each screen opens on its most useful answer, with the rarer controls one step away.
- The words on the screens are ones a newcomer knows: function or class, file, where it starts, the last commit, likely, a guess. The API, the command line and these docs keep the exact terms (symbol, entry point, HEAD, confidence).
- Selecting a symbol anywhere (tree, graph, search, test list) selects it everywhere.
- Test results mark graph nodes with a small status dot and a label: pass, fail, not run. Status colours are muted and appear only where state matters.
- Every list has keyboard navigation. Every action has a command palette entry.
- Two themes with equal care: Paper (light) and Ink (dark). The app follows the OS setting. Colour is never the only signal: status also uses icons and labels.
- The user never loses their place: a location bar, back and forward, a trail of visited symbols and pins. A workspace reopens where it was left.
- Core shortcuts: ⌘K command palette, J and K for the next and previous symbol, R for Reading mode, G for the graph, Esc to step back.
- Background work never opens a pop-up. Jobs show quiet progress in the status line and in the Jobs screen.

### Visual design

Users read code here for hours. The UI must keep strain low and focus high, and it must feel like a precise tool, not a marketing page. The mockups on the design canvas (page "v2 · Calm workbench") show these rules.

| Area | Rule |
| --- | --- |
| Colour | Warm, low-saturation neutrals. One accent colour, used only for selection and focus. No neon, glow, gradient or glass effects. |
| Grounds | No pure black or pure white backgrounds. Paper ground #F7F6F3, Ink ground #1B1B1D. |
| Chrome | Content leads. Few borders, soft dividers, a dimmer sidebar, text navigation with few icons. |
| Type | Interface text 13 px, labels 12.5 px, meta text 12 px; nothing below 12 px. Reading text (notes, summaries) 15 px with 1.6 line height and at most 75 characters per line. Code 13.5 px. Numbers use tabular figures. |
| Disclosure | Each view opens with the summary and what needs attention. Detail (relations, evidence, history) opens on request. The focus graph opens at depth 1. |
| Motion | Only to show a change of state or place: 240 ms or less, and 350 ms for the boxes of a graph going to new places. Nothing moves after a key press but a graph. Off when the OS or Settings asks for reduced motion. |
| Charts | One measure per axis, thin marks, direct labels, a table view for every chart. Category colours pass a colour-blind check. |

### Where the views appear

The same views appear in three places: the browser app, VS Code panels and JupyterLab panels. All three use one shared component library, so a view built once works in all of them.

## MCP server

The MCP server gives agents the same index the UI uses, through 52 tools, 4 resources and 3 prompts. It runs over stdio for local agent clients and over Streamable HTTP inside the main app. Tool names follow the style agents already know from [Sourcegraph's MCP server](https://sourcegraph.com/docs/api/mcp).

### Tools

| Tool | Inputs | Returns | Side effect |
| --- | --- | --- | --- |
| explore | question, budget (tokens), expand? (IDs), known? (IDs) | One text within the budget: the symbols that answer the question in reading order, callers first, with whole source, an excerpt or one line each, the links between them, and further matches by ID (ADR-82) | None |
| concepts | term?, query? | Text: the project's own words, one line each, approved meanings first and drafts marked; with a term, its code by symbol ID and the concepts it works with (ADR-83) | None |
| more | handle | The next part of a list that was cut from an answer (ADR-84) | None |
| search\_symbols | query, kind? (list), lang? (list), limit, offset | Symbol IDs, signatures, locations | None |
| get\_symbol | symbol\_id | Source, docstring, span, kind, note count, index freshness | None |
| file\_outline | path | Symbols in the file as a tree | None |
| module\_graph | path\_prefix, level (folder or file), min\_confidence, limit | Aggregated nodes (files, symbols, links leaving the prefix) and edges with counts | None |
| go\_to\_definition | path, line, column (1-based) | What the name there refers to: target symbol and location, confidence and how it was resolved; or the symbol's own definition, or the enclosing symbol | None |
| find\_references | symbol\_id, min\_confidence, kinds?, limit, offset | Reference sites (user, file, line, kind) with confidence and resolver, and the total | None |
| get\_callers | symbol\_id, depth (1 to 5), min\_confidence, limit | Caller nodes with their depth, and edges with resolver and confidence | None |
| get\_callees | symbol\_id, depth (1 to 5), min\_confidence, limit | Callee nodes with their depth, and edges with resolver and confidence | None |
| focus\_graph | symbol\_id, hops (1 to 3), min\_confidence, limit (at most 2,000), kinds? | Nodes within that many edges either way, each with its hop, and edges with kind, confidence and resolver | None |
| get\_tests\_for | symbol\_id | Tests with link type and last result | None |
| list\_tests | last?, limit, offset | Discovered tests with their last result | None |
| get\_code\_for\_test | test\_id | Linked symbols with link type, and covered symbols and lines (measured, stale) | None |
| impact | symbol\_id, uncommitted (the working folder's changes) or diff text (unified, new side as indexed), depth, min\_confidence, limit | Changed symbols, callers that reach them, entry points affected, and tests to run: changed tests, then coverage (stale marked), then static and naming links, then tests of callers; also `removed` (deleted code a test covered), `unread` (merge diffs, changed files that could not be read) and `truncated` (ADR-51 addendum) | None |
| coverage\_gaps | path\_prefix?, limit, offset | Functions and methods with no test link, with how many there are and how many are tested | None |
| untested\_lines | path\_prefix?, limit, offset | Per measured file, the statement lines no test reaches, under the function around them, with statement and reached counts (ADR-39) | None |
| get\_history | symbol\_id, limit | Commits and live edits for the symbol | None |
| diff\_symbol | symbol\_id, from\_rev (default HEAD), to\_rev (default the working folder), old\_ids? | The symbol's text at both versions (found by its ID or the IDs its timeline had before) and a unified line diff of just its lines (ADR-54) | None |
| graph\_changes | from\_rev, to\_rev (or `working`), path\_prefix?, limit | Edges (calls, imports, inherits, reads, writes, references) added and removed between the two versions, with each target's ID when known (ADR-56) | None |
| hotspots | commits (window), path\_prefix?, limit | Symbols scored by their changes in the window (renames and moves included) times their lines now, with churn and last change (ADR-55) | None |
| uncommitted\_changes | path\_prefix?, limit | Symbols the working folder added, modified, deleted, renamed or moved since HEAD, with lines added and removed (ADR-54) | None |
| list\_notes | symbol\_id? or tag? | Notes with anchor state | None |
| add\_note | symbol\_id, body, tags?, approval\_id? | state `added` with the note, or `pending` with an approval ID | Writes a note under the folder's agent policy (allow, ask, deny; ADR-37 addendum). block\_path not yet |
| run\_tests | test\_ids or symbol\_id (neither: every test), with\_coverage, approval\_id? | Job ID, or a pending request with its approval ID to call again with once the user allows it; results by job\_status | Runs code. Follows the folder's agent policy: allow, ask (default) or deny, set with `codeithax policy` (ADR-37) |
| job\_status | job\_id | Progress and results | None |
| get\_project\_stats | group\_by (language, subproject, folder or file), path\_prefix?, include\_tests?, include\_generated?, limit? | Line counts (application and test code apart), language share, symbol counts by kind, largest files and functions; later test state counts and coverage percentage | None |
| get\_summary\_context | path (a folder, or '' for the project) | Outline, key symbols with signatures, docstrings and test status, main relationships, tests and stats, and the README it would replace, for writing a summary (ADR-73) | None |
| save\_summary | path, markdown text, approval\_id? | state `saved` with the draft, or `pending` with an approval ID; the user reviews the draft and accepting it writes the folder's README.md | Writes a draft under the folder's agent policy (allow, ask, deny; ADR-73) |
| list\_entry\_points | kind?, path\_prefix?, limit, offset | Entry points (main, CLI command, HTTP route, test) with framework, detail and where each is declared (ADR-51) | None |
| trace\_flow | entry\_id or symbol\_id, depth (1 to 5), min\_confidence, kinds?, limit | The flow from an entry point, or the flows through a symbol from each entry point that reaches it; steps marked covered, calls observed (ADR-51) | None |
| query\_graph | one SQL `SELECT` over the documented views (`v_symbols`, `v_edges`, `v_files`, `v_entry_points`), limit | Columns and rows, at most 1,000 rows and 2 s, `truncated` (ADR-51 addendum 2) | None |
| trace\_error | stack trace text, or test run or block run ID | Mapped error path, ranked suspects with reasons, linked tests and recent changes | Stores the error |
| get\_error\_context | error\_id | The redacted error, its path and the top five suspects with reasons, code and latest change, and how to answer (ADR-96) | None |
| save\_explanation | error\_id, hypotheses (1 to 8: title, why, symbol\_id, check, case?), approval\_id? | state `saved` with the batch, or `pending` with an approval ID; shown beside the error as suggestions to check | Stores suggestions under the folder's agent policy (allow, ask, deny; ADR-96) |

A run\_block tool (run a function with given arguments) is off by default. Users turn it on per workspace.

### Resources and prompts

- **Resources:** codeithax://schema, and for each workspace (by id) codeithax://workspace/{workspace}/summary, codeithax://workspace/{workspace}/modules and codeithax://workspace/{workspace}/index-status (ADR-69). Module clusters are the tool `list_clusters` instead of a `codeithax://clusters` resource (ADR-47), and entry points of flows the tool `list_entry_points` instead of `codeithax://flows` (ADR-51).
- **Prompts:** explain\_symbol, review\_change, write\_tests\_for; each fetches the facts it is about first (ADR-69).

### Rules for every tool

- Return compact JSON with stable IDs and line ranges, never whole files unless asked. Leave null fields out, and write a list of objects as a table (ADR-84).
- Page all lists. Cap graph depth at 5. Cap an answer at about 4,000 tokens: `more` sends what was cut.
- Include index freshness, so an agent knows when results may be out of date.
- Report confidence and resolver on every edge.
- Tools that run code or write notes or summary drafts need explicit approval, set per workspace. Recording an error with trace\_error needs none.

## Non-functional requirements

The numbers below are design targets, measured on a laptop with 8 cores and 16 GB RAM. They will be checked by benchmark tests in CI.

| ID | Area | Requirement |
| --- | --- | --- |
| NFR-01 | Initial index speed | 100,000 lines of code indexed in under 60 seconds in structural mode. |
| NFR-02 | Incremental update | A saved file is re-indexed and visible in the UI in under 1 second. |
| NFR-03 | Query speed | Symbol search under 50 ms. Focus graph (2 hops) under 200 ms. Project stats under 300 ms. |
| NFR-04 | UI rendering | The Overview shows a server-aggregated graph of at most 2,000 folders or files (200 by default) and stays smooth (above 30 frames per second) at that cap; a larger project is read by drilling into folders or typing a folder path (ADR-27). Focus graph limited to 2,000 visible nodes. |
| NFR-05 | Memory | Under 1.5 GB for a 1 million line repository. |
| NFR-06 | Reliability | A parser error in one file never stops indexing of other files. Crashed jobs can be retried. |
| NFR-07 | Data safety | The index can always be rebuilt from source. Notes are never lost: they are backed up before migrations. |
| NFR-08 | Security | Server binds to 127.0.0.1 only. UI and HTTP MCP require a session token. Origin and Host headers are checked. |
| NFR-09 | Privacy | No code or telemetry leaves the machine by default. Code goes to an LLM provider only when the user starts a summary, an error explanation or a request for call targets (TRACE-09). Telemetry is opt-in and anonymous. |
| NFR-10 | Compatibility | Python 3.12+ runtime. Latest two versions of Chrome, Firefox, Safari and Edge. |
| NFR-11 | Accessibility | WCAG 2.1 AA for all screens except the graph canvas, which has a list-based alternative. |
| NFR-12 | Install | One command install (pipx or uv tool). First index without any config for standard projects. |
| NFR-13 | Extensions | VS Code stable releases from the last 6 months; JupyterLab 4.x and Notebook 7.x. Each extension adds under 200 ms to editor start-up and does no indexing in the editor process. |
| NFR-14 | Index size | Index on disk smaller than half the size of the indexed source, not counting coverage and history. All storage encodings are lossless. |
| NFR-15 | UI response | Local UI actions (select, switch tab, expand, move with the keyboard) respond in under 100 ms. A view shows content or a skeleton in under 1 second. Work over 10 seconds runs in the background with progress in the status line. |
| NFR-16 | Visual comfort | All text meets 4.5:1 contrast in both themes; control borders, graph edges, chart marks and focus rings meet 3:1. Focus is always visible. Colour is never the only signal (selection, coverage, status, edge confidence). Dark-theme body text stays at or below APCA Lc 90 to limit glare. No pure black or white grounds. Motion follows the reduced-motion setting. |

## Data concepts and glossary

Every feature is built on one idea: a symbol with a stable ID, connected to other symbols by typed edges.

| Term | Meaning |
| --- | --- |
| Workspace | A local folder that Code-Ithax indexes, with its own settings and index. |
| Sub-project | A part of a workspace with its own manifest (pyproject.toml, package.json, tsconfig.json, CMakeLists.txt). |
| Symbol | A named code element: module, file, class, struct, function, method, variable, constant, import, test, notebook cell. |
| Block | An unnamed part inside a symbol, such as an if, loop or try. Used for notes and coverage. |
| Symbol ID | A stable key, e.g. py:src/shop/orders.py:OrderService.submit. C++ adds an overload tag. |
| Edge | A typed link between two symbols: contains, imports, calls, references, reads, writes, inherits, overrides, tests, covers. |
| Resolver | The method that produced an edge: treesitter, jedi, scip, lsp, coverage, naming, runtime (from stack traces), llm (suggestion only). |
| Confidence | How sure the edge is: low, medium, high. Precise and coverage edges are high. |
| Test case | One runnable test, with framework, runner ID, file and line. |
| Test link | A tests or covers edge from a test case to a symbol. |
| Fingerprint | A hash of a symbol's normalised body and signature, used to find it after a move or rename. |
| Anchor | Where a note points: symbol ID, fingerprint, block path and a text snippet. |
| Revision | A commit, or the working tree for uncommitted changes. |
| Job | Background work with progress: index, precise index, coverage map, test run, block run, error check, LLM summary. |
| Test state | Where a test stands: discovered (found), runnable (collects and its environment works), or broken (fails to collect or build). Separate from its last result: passed, failed, skipped, flaky or not run. |
| Cell | A code cell in a Jupyter notebook. Indexed as a symbol whose ID uses the notebook path and the cell's own ID. |
| Error path | The chain of symbols from a stack trace, from the entry point to where the error was raised, drawn on the graph. |
| Suspect | A symbol ranked as a likely cause of an error, with a score and the reasons behind it. |

## Assumptions, decisions and open questions

### Assumptions

- Users have git installed and work in a git repository. Non-git folders get every feature except history.
- Users can install Node.js when they want precise mode for Python or TypeScript, because scip-python and scip-typescript ship through npm.
- C++ precise mode and C++ per-test coverage need a working build and compile\_commands.json.

### Decisions

| Topic | Decision |
| --- | --- |
| License | MIT. Code may be borrowed only from MIT, Apache-2.0 or BSD projects. GitNexus (PolyForm Noncommercial) and NumbatUI (GPL-3.0) stay reference-only. |
| Sharing notes between machines | Through git only: the team's GitHub or GitLab repository, or any other git remote. Team notes live in the project repo; personal notes can live in a separate private repo. No sync server. |
| LLM-written summaries | A project README and module summaries, generated only when the user asks. Nothing is generated by default. Agents can produce summaries through MCP tools. |
| VS Code and Jupyter extensions | Included in 1.0 (VSC and NB requirements). |
| GitNexus and NumbatUI features | Chosen features are rewritten from scratch in Python, never wrapped or copied, and improved where the original stack limited them (ADPT requirements). |
| JavaScript in the block runner | Node only. Browser code runs against a simulated DOM. No browser sandbox. |
| LLM access | Three routes, chosen by the user: an existing subscription (through the user's coding agent or editor), a provider API key, or a local model. |
| Distribution | Installed with uv or pip (pipx) on Windows, macOS and Linux. No native installers in 1.0. |

### Sources

- [GitNexus](https://github.com/abhigyanpatwari/GitNexus) · [CodeGraphContext](https://github.com/yashraj4/CodeGraphContext) · [Code-Graph-RAG](https://github.com/vitali87/code-graph-rag) · [NumbatUI](https://github.com/quarkslab/NumbatUI)
- [Sourcegraph MCP docs](https://sourcegraph.com/docs/api/mcp) · [MCP Python SDK releases](https://github.com/modelcontextprotocol/python-sdk/releases)
- [coverage.py contexts](https://coverage.readthedocs.io/en/latest/contexts.html) · [pytest-cov contexts](https://pytest-cov.readthedocs.io/en/latest/contexts.html) · [Clang source-based coverage](https://clang.llvm.org/docs/SourceBasedCodeCoverage.html)
