# Code-Ithax — System Architecture

Dec 8, 2026 · @Akshay

## Overview

Code-Ithax is one Python process on localhost. It holds an indexer, a test subsystem, notes and history, error tracing, project statistics, on-request LLM features, a job runner and one SQLite store. Four kinds of clients talk to it: the browser UI, the VS Code extension and the Jupyter extension through REST and WebSocket, and AI agents through MCP. All language-specific logic sits behind plug-in adapters, so adding a language or a test framework does not change the core.

![Code-Ithax components · clients, interfaces, subsystems, store](media/architecture-components.png)

Read top down: all four clients reach the same service layer, every subsystem writes to one SQLite store, and all user code runs in subprocesses outside the main process.

### Design principles

1. **One store, one truth.** SQLite holds the index, test links, notes and history. In-memory graphs are caches, rebuilt from SQLite.
2. **Stable symbol IDs everywhere.** Notes, history, coverage links and MCP responses all use the symbol ID, never line numbers.
3. **Evidence, not guesses.** Every edge stores which resolver made it and how confident it is. Better resolvers upgrade edges in place.
4. **Fast first, precise later.** Structural indexing is always on and fast. Precise indexing and coverage run as background jobs.
5. **Adapters at the edges.** Languages, test frameworks, coverage tools and editors are plug-ins with fixed interfaces.
6. **Never block the user.** Long work runs as jobs with progress events. The UI shows stale data with a badge instead of waiting.
7. **User code runs outside our process.** Tests and blocks always run in subprocesses, in the project's own environment, with limits.

## Tech stack

The backend is Python 3.12+ and the frontend is TypeScript with React. Versions are the latest known in December 2026 and must be pinned exactly at project start, because tree-sitter-language-pack and the MCP SDK release often.

| Layer | Choice | Version | Why |
| --- | --- | --- | --- |
| Runtime | Python | 3.12+ | Needed by current tree-sitter wheels and the MCP SDK |
| Parsing | tree-sitter (py-tree-sitter) | 0.25.2 | Fast, error-tolerant parser for all four languages; new Query and QueryCursor API |
| Grammars | tree-sitter-language-pack | 1.24.1 | Prebuilt grammars for Python, JS, TS, TSX, C++; pin exact version |
| Python precision | Jedi | latest | In-process goto and references for Python |
| Precise indexers | scip-python, scip-typescript, scip-clang | latest | Compiler-grade definitions and references; run as background jobs |
| Interactive lookup | clangd, pyright, typescript-language-server | latest | On-demand precise lookup for one symbol |
| Storage | SQLite (WAL mode, FTS5) | 3.45+ | Zero-ops, transactional, readable by UI and MCP at once |
| Graph algorithms | rustworkx (networkx as fallback) | latest | Paths, cycles, clustering on cached subgraphs |
| Web server | FastAPI + uvicorn | latest | REST, WebSocket, and mounts the MCP HTTP app |
| MCP | mcp (official SDK), MCPServer class | 2.3+, below 3 | Current protocol; stdio and Streamable HTTP |
| File watching | watchfiles | latest | Rust-backed, debounced events |
| Ignore rules | pathspec | latest | .gitignore matching |
| Git | pygit2 | latest | Fast history walks without shelling out; the `git` program for SHA-256 repositories, which libgit2 cannot open yet |
| Structural diff | difftastic (CLI) | latest | tree-sitter-based diffs per symbol |
| Python coverage | coverage.py (the project's own, started by our pytest plugin) | latest | Per-test contexts in one run (ADR-32 amendment 2) |
| Frontend | React + TypeScript + Vite | latest | Standard, fast build |
| Overview graph | none: SVG with our own layered layout (ADR-27) | n/a | The server aggregates and caps the graph |
| Focus graph | none: SVG columns with file boxes, and class boxes inside them, that fold in place (ADR-28, ADR-31) | n/a | Callers left, callees right; the call tree is a DOM tree |
| Layout | our own: layered for the Overview (ADR-27), columns by distance for the Focus graph (ADR-28) | n/a | No layout engine or worker |
| Code view | CodeMirror 6 | latest | Gutters for notes and coverage, read-only by default |
| State and data | TanStack Query + Zustand | latest | Server cache plus small client state |
| Packaging | uv / pipx; optional Tauri shell | latest | One-command install; desktop wrapper later |
| VS Code extension | TypeScript, VS Code Extension API (Testing, Comments, CodeLens, webviews), esbuild | latest | Native editor features; ships on the Marketplace and Open VSX |
| Jupyter extension | JupyterLab 4 frontend extension (TypeScript) + jupyter-server extension (Python) | 4.x | One package works in JupyterLab 4 and Notebook 7 |
| Notebook reading | Python's `json` | stdlib | Reads cells, cell IDs and kernel language (ADR-61); nbformat's validation is not needed |
| API client | openapi-typescript, generated from FastAPI's OpenAPI schema | latest | One typed client for the web app and both extensions |
| TypeScript monorepo | pnpm workspaces | latest | Shares the ui-core library across all front ends |
| LLM providers | MCP sampling and VS Code Language Model API (subscription); httpx client for hosted APIs (API key) and OpenAI-compatible local servers | latest | Summaries and error explanations on request, through a subscription, an API key or a local model |
| Secret storage | keyring | latest | Stores provider API keys in the OS keychain (or, when the user asks, in an owner-only file, ADR-96) |
| Graph clustering | networkx Louvain communities | latest | BSD license, fits MIT; GPL options (igraph, leidenalg) are avoided |
| Compact encodings | array module for covered lines (packed uint32, ADR-34; Roaring bitmaps later, when suspect scoring needs set operations); zstd (standard library in Python 3.14, zstandard package before that); array module for packed graphs | latest | Lossless, queryable storage for coverage, cold data and the graph cache |

**Avoid:** Kùzu (archived October 2025), GitHub stack-graphs (archived September 2025), PyCG (archived 2023, fails on Python 3.12+), and the old tree-sitter-languages package.

## Indexing pipeline and language adapters

The indexer turns source files into symbols and edges in eight steps. Steps 3 to 5 run per file in a process pool; steps 6 to 8 run once per batch in the main process.

1. **Discover.** List files with `git ls-files` (or a walk with pathspec). Apply include and exclude rules. Detect sub-projects from manifest files.
2. **Hash.** Compute a content hash per file. Skip files whose hash matches the stored one.
3. **Parse.** Parse each changed file with tree-sitter. Record syntax errors but keep going: tree-sitter returns a usable tree even for broken code.
4. **Extract.** Run the language's queries on the tree. Start from each grammar's tags.scm (definitions, calls, names), then add our own graph.scm per language for imports, variables, constants, decorators, inner blocks and test markers.
5. **Local resolve.** Inside the file, bind names to local definitions: parameters, locals, enclosing class (self or this), same-module names.
6. **Global resolve.** Use the import table to bind remaining names to symbols in other files. Fall back to a unique global name match with low confidence.
7. **Write.** In one transaction per batch: delete the file's old symbols and outgoing edges, insert new ones, then re-resolve inbound edges that pointed to names added or removed in this file.
8. **Aggregate and notify.** Update file-level and module-level edge counts for the overview graph. Send an index event over WebSocket.

### Language adapter interface

```python
class LanguageAdapter(Protocol):
    lang_id: str                      # "py", "js", "ts", "cpp"
    file_globs: list[str]             # ["*.py"], ["*.ts", "*.tsx"], ...

    def detect_projects(self, root: Path) -> list[SubProject]: ...
    def extract(self, path: str, tree: Tree, src: bytes) -> FileFacts: ...
    def build_import_table(self, facts: FileFacts, project: SubProject) -> ImportTable: ...
    def resolve(self, ref: UnresolvedRef, ctx: ResolveContext) -> list[EdgeCandidate]: ...
    def symbol_id(self, path: str, qualname: str, extra: str | None) -> str: ...
    def precise_indexers(self) -> list[PreciseIndexer]: ...   # Jedi, SCIP, LSP
```

FileFacts holds definitions, unresolved references, imports, blocks and test markers for one file. It has no database code, so adapters are easy to test with fixture files.

### Per-language notes

| Language | Import handling | Hard cases |
| --- | --- | --- |
| Python | import, from-import, relative imports, **init**.py packages, **all** | getattr, decorators that wrap, dynamic imports, monkey-patching |
| JavaScript | ES import and export, re-exports, require, dynamic import() | Callbacks, prototype methods, object spread, bundler aliases. Reads and writes are kept for top-level and imported names only; a name bound anywhere in a function (a block or a callback included) hides the top-level one in the whole function, so shadowing can miss an edge but not make a wrong one |
| TypeScript | As JavaScript, plus tsconfig paths, baseUrl and `extends`, workspace packages, type-only imports (every tsconfig.json in the workspace is read; a project reference to a config with another name, such as `tsconfig.lib.json`, is read for its folder when that folder has no tsconfig.json) | Overloads, generics, declaration merging, path aliases in workspaces |
| C++ | #include graph (include folders from compile\_commands.json when there is one), namespaces, classes, `using` declarations and directives, overloads told apart by argument count, locals and data members hiding outer functions (ADR-29); a call its file cannot bind is looked up in the files it includes, with the defaults their declarations give (ADR-41) | Templates, macros, argument-dependent lookup, namespace aliases, transitive `using` directives, overloads only another file without an include shows (their calls are low or left unbound); precise mode needs compile\_commands.json |
| Notebooks (.ipynb) | As Python, on code cells read in file order; %run and %load recorded as imports | Magics and shell lines, cells run out of order, names defined in one cell and used in another |

## Symbol resolution tiers

Edges come from five static resolvers of rising precision, plus four other kinds of evidence: routes, coverage, stack traces and LLM suggestions. A higher tier never adds a duplicate edge: it upgrades the existing edge's resolver and confidence, or removes an edge it proves wrong.

| Tier | Resolver | Runs | Languages | Confidence | Cost |
| --- | --- | --- | --- | --- | --- |
| 0 | naming (test name matches code name) | Always, after indexing | All | low | Very low |
| 1 | treesitter (scopes plus import table) | Always, on every save | All | low to medium | Low, per file |
| 2 | jedi | Background, Python files after save | Python | high | Medium, in process |
| 3 | scip (scip-python, scip-typescript, scip-clang) | Background job, on demand or nightly | All | high | High, whole project, minutes on large repos |
| 4 | lsp (clangd, pyright, tsserver) | On demand for one symbol, as an `lsp` job (ADR-72) | All | high | Medium per query, long-lived server (closed after 10 minutes unused) |
| — | route (a web client's request matched to the route it fits, ADR-90) | Always, after indexing | Requests in JavaScript and TypeScript; routes in Python and JavaScript | medium | Very low |
| — | coverage (per-test runtime data) | After a coverage job | All | high, but only for code that ran | High, one run per test for JS and C++ |
| — | runtime (stack traces; calls seen in a pytest coverage run, ADR-35) | Whenever an error is traced; after a coverage job | All (calls seen: Python) | high, for the calls the trace or run shows, while both files are unchanged | None extra for traces; a profile hook during the coverage run |
| — | llm (suggestion) | On request, for low-confidence calls | All | Suggestion only: shown dotted, never upgrades other edges, promoted only when runtime, coverage or a precise indexer agrees | Provider cost per request |

### Module names for the import tier

The import tier binds names through each language's module names. A Python module is its dotted name from its source root (`pkg.geometry`). A JavaScript or TypeScript module is its workspace path without the extension, with a leading slash so it never equals a package name (`/src/geometry`); an `index` file is its folder. A relative specifier (`./geometry.js`) is turned into that path by the adapter, and JavaScript and TypeScript files share one module space, so each can import the other. A bare specifier is mapped to a project module when the project says so (`index/js_config.py`): the nearest `tsconfig.json` or `jsconfig.json` (with `extends` to other workspace files followed) maps it through `paths`, the longest matching prefix first, then `baseUrl`; a `package.json` with a `name` (npm, Yarn and pnpm workspaces) maps the package and its subpaths to its entry and `src/` files. The mapping is read on full passes and kept in index.db meta, so a pass over a few files maps as the last full pass did, and a changed mapping decides every import again. The watcher runs a full pass when a `package.json`, a `tsconfig*.json` or `jsconfig.json`, a base config one of them extends or a config a project reference names under another name, or a C++ `compile_commands.json` changes; it learns the set of such configs on a thread of its own when it starts and after each config change. Among files that share a module name, TypeScript sources rank first, then JavaScript, then declarations (`.d.ts`, `.d.mts`, `.d.cts`). Any other specifier names a package: its references are external, so the name fallback never binds them to a project symbol with the same name. `export default` is recorded as a binding of the file's own module, so `import D from` follows it like a re-export.

### Upgrade rules

The Jedi tier runs as a `precise` job after each index pass, for the files the pass wrote. Each file is analysed outside the index lock and its answers are written under it, only if the file still has the content analysed. Jedi parses Python files as text in the server process. It finds modules and inspects compiled ones in a helper process of the server's own interpreter: doing that in the server process would swap the process-wide `sys.path` for Jedi's search path, which holds the workspace, while other server threads import. It imports compiled extension modules only from the server's own import path, never from the workspace. So the server never has the workspace on that path: it starts with `python -P`, and `__main__` drops a leading current-folder entry. A workspace that still overlaps the path (an entry inside it, or it inside an entry) is upgraded only once trusted (ADR-18). Jedi's one import function is also wrapped: it refuses any module that an import finder would load from the workspace (an editable install of the project into the server's environment, say), trusted or not. It asks every finder about the path the helper imports on, ignoring what the server has imported, because the helper is not given `PYTHONPATH`; it is given what picks the same user site (`PYTHONUSERBASE`, `PYTHONNOUSERSITE`), so it installs the same `.pth` finders. Jedi answers calls and reads (a read may land on a module-level variable). A precise answer replaces the ref's lower-tier evidence, so a confirmed call is still one site.


- Edge key is (source ID, target ID, kind). A new result with the same key updates resolver and confidence only if its tier is higher.
- The scip tier runs as a `scip` job on request (ADR-70): scip-python and scip-typescript over the whole workspace, their `index.scip` read with our own decoder, each call and read site placed on the occurrence of its name and recorded as Jedi's answers are. A lower tier never replaces a higher static tier's answer for a site.
- The lsp tier answers for one symbol on request (ADR-72): the language's server, kept running per workspace while it is used, is asked where each call and read inside the symbol goes, once it has checked the file; its answers are recorded as SCIP's are, and an answer the index holds no symbol for (an import a server stops at) is not looked at. A `pyright` job asks pyright or basedpyright the same about every Python file (ADR-93).
- When a precise indexer finishes for a file, low-confidence call edges from that file that it did not confirm are marked "disputed" and hidden by default. Only a call it looked at counts: one it could not place in the parse tree, or that made it give up, is not disputed. A change to the edge's evidence (the file indexed again, say) makes it active until the indexer looks again. An edge is disputed only when the indexer checked every site of it in that file and confirmed none. Every edge, reference and graph read in REST and MCP takes `include_disputed` to show them, marked `disputed`.
- Coverage edges never delete static edges. They add runtime evidence: a call that ran is shown as confirmed. The calls a pytest coverage run saw (ADR-35) are runtime evidence on `calls` edges, a new edge where the index had none; they are not extra sites.
- The UI and MCP can filter by minimum confidence.

## Graph data model and storage

Each workspace has two SQLite files in WAL mode under `~/.codeithax/workspaces/<key>/` (`core/paths.py`): `index.db`, the disposable code index rebuilt when `INDEX_SCHEMA_VERSION` changes, and `state.db`, user data with forward-only migrations. `state.db` is opened with `index.db` attached. Writes go through one writer connection, one transaction at a time; the indexer reads what it has just written there. The UI, MCP and CLI read through a second connection, so a read sees the last commit and never a file the indexer is half way through; `Store.snapshot()` keeps several reads of `index.db` (a symbol, its children, its edges) on one commit. Notes are also written as JSON files under `.codeithax/notes/` when the user enables git sharing (ADR-46: written on every change, read back by content hash before and after re-anchoring and on `POST /notes/sync`). Moving notes between machines is plain git push and pull through GitHub, GitLab or any remote; there is no sync server. Each note is its own JSON file, so merges rarely conflict. The same folder holds per-user settings that are not data about the code: `build.json` (ADR-36, set from the CLI), and `skip.json` and `tests.json` (skip patterns read by `IgnoreRules`, the test run time limit; `GET|PUT /ws/{ws}/settings`, ADR-71). `DELETE /ws/{ws}` closes a workspace and deletes `index.db` only; `?purge=true` deletes the folder.

### Symbol ID format

`<lang>:<relative path>:<qualified name>[#<overload tag>]`

- `py:src/shop/orders.py:OrderService.submit`
- `ts:web/src/cart.ts:Cart.addItem`
- `cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3` (the tag is a short hash of parameter types)
- Inner blocks: the parent ID plus a block path, e.g. `...OrderService.submit/if[2]/for[1]`
- Notebook cells: `py:notebooks/eda.ipynb:cell[3f2a9b1c]` (the cell's own ID); symbols inside add their name, e.g. `...cell[3f2a9b1c].load_data`

### Schema

The schema below uses readable text keys so it is easy to follow. On disk, repeated strings are stored once and referenced by number, as described in Compact storage.

```sql
CREATE TABLE files (
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, lang TEXT, subproject TEXT,
  content_hash TEXT, size INTEGER, loc_code INTEGER, loc_comment INTEGER, loc_blank INTEGER,
  is_test_file INTEGER, is_generated INTEGER, parse_errors INTEGER, indexed_at TEXT, state TEXT
);

CREATE TABLE symbols (
  id TEXT PRIMARY KEY,            -- stable symbol ID
  file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  kind TEXT,                      -- module|class|struct|function|method|variable|constant|import|test|block|cell
  name TEXT, qualname TEXT, parent_id TEXT,
  start_line INTEGER, end_line INTEGER, start_col INTEGER, end_col INTEGER,
  signature TEXT, docstring TEXT,
  body_hash TEXT,                 -- fingerprint for notes and history
  is_test INTEGER DEFAULT 0, visibility TEXT
);
CREATE VIRTUAL TABLE symbols_fts USING fts5(name, qualname, signature, docstring, content='symbols');

CREATE TABLE edges (
  src TEXT, dst TEXT, kind TEXT,  -- contains|imports|calls|references|reads|writes|inherits|overrides|tests|covers
  resolver TEXT, confidence TEXT, state TEXT DEFAULT 'active',  -- active|disputed
  evidence_file INTEGER, evidence_line INTEGER, count INTEGER DEFAULT 1,
  PRIMARY KEY (src, dst, kind)
);
CREATE INDEX edges_dst ON edges(dst, kind);

CREATE TABLE unresolved_refs (file_id INTEGER, src TEXT, name TEXT, kind TEXT, line INTEGER);
CREATE TABLE agg_edges (level TEXT, src TEXT, dst TEXT, kind TEXT, count INTEGER);
CREATE TABLE clusters (id TEXT PRIMARY KEY, subproject TEXT, name TEXT, folder TEXT,
  members TEXT, input_key TEXT);                   -- index.db (ADR-43); members: JSON list of file paths
CREATE TABLE entry_points (file_id INTEGER, sid INTEGER, ref_id INTEGER,  -- index.db (ADR-51): the
  kind TEXT, framework TEXT, detail TEXT, line INTEGER,   -- symbol, or the handler reference's target
  written TEXT, router TEXT, router_ref INTEGER);          -- a route without prefixes, and its router (ADR-92)
CREATE TABLE routers (file_id INTEGER, name TEXT, prefix TEXT);  -- index.db (ADR-92): made in the file
CREATE TABLE mounts (file_id INTEGER, router TEXT, router_ref INTEGER, parent TEXT, parent_ref INTEGER,
  prefix TEXT, replaces INTEGER);                  -- index.db (ADR-92): a router served below another

CREATE TABLE tests (
  id TEXT PRIMARY KEY, symbol_id TEXT, framework TEXT, runner_id TEXT,
  file TEXT, line INTEGER, params TEXT, subproject TEXT,
  state TEXT, collect_error TEXT  -- state: discovered|runnable|broken
);
CREATE TABLE test_runs (
  run_id TEXT, test_id TEXT, status TEXT, duration_ms INTEGER, message TEXT,
  stack TEXT, started_at TEXT, code_rev TEXT, PRIMARY KEY (run_id, test_id)
);
CREATE TABLE coverage_links (
  test_id TEXT, symbol_id TEXT, lines BLOB, line_ratio REAL, run_id TEXT,  -- lines: packed uint32 (ADR-34)
  file_hash BLOB,  -- content hash of the symbol's file when measured; another hash = stale
  PRIMARY KEY (test_id, symbol_id)
);
CREATE INDEX coverage_links_by_symbol ON coverage_links(symbol_id);  -- the tests covering a symbol
CREATE TABLE coverage_runs (test_id TEXT PRIMARY KEY, run_id TEXT NOT NULL);  -- last coverage run, rows or none
CREATE TABLE executable_lines (path TEXT PRIMARY KEY, lines BLOB NOT NULL, file_hash BLOB, run_id TEXT NOT NULL);  -- statements a test could reach (ADR-39)
CREATE TABLE observed_calls (  -- calls seen in a pytest coverage run (ADR-35)
  caller_path TEXT, caller_line INTEGER, caller_name TEXT, line INTEGER,
  callee_path TEXT, callee_line INTEGER, callee_name TEXT, caller_hash BLOB, callee_hash BLOB, run_id TEXT,
  PRIMARY KEY (caller_path, caller_line, caller_name, line, callee_path, callee_line, callee_name)
);

CREATE TABLE notes (
  id TEXT PRIMARY KEY, body TEXT, tags TEXT, status TEXT, author TEXT,
  created_at TEXT, updated_at TEXT,
  anchor_symbol TEXT, anchor_fingerprint TEXT, anchor_block TEXT,  -- ADR-49: JSON path, text, lines
  anchor_prefix TEXT, anchor_text TEXT, anchor_suffix TEXT,
  anchor_state TEXT,               -- attached|moved|needs_review
  anchor_peers TEXT,               -- JSON: the file's other symbols when placed, ID -> body hash (ADR-45 addenda)
  synced_hash TEXT                 -- SHA-256 of its .codeithax/notes file as last written or read (ADR-46)
);

CREATE TABLE symbol_history (
  symbol_id TEXT, rev TEXT, rev_time TEXT, author TEXT, message TEXT,
  change TEXT,                     -- added|modified|moved|renamed|deleted
  old_symbol_id TEXT, body_hash TEXT, lines_added INTEGER, lines_removed INTEGER
);
CREATE TABLE history_commits (rev TEXT PRIMARY KEY, parent TEXT, seq INTEGER,  -- ADR-38: read commits,
  rev_time TEXT, author TEXT, message TEXT, walked_at TEXT);  -- seq: place on the first-parent line

CREATE TABLE jobs (id TEXT PRIMARY KEY, type TEXT, state TEXT, progress REAL,
  created_at TEXT, finished_at TEXT, params TEXT, result TEXT, log TEXT);
CREATE TABLE errors (id TEXT PRIMARY KEY, source TEXT,     -- test|block|paste|mcp
  message TEXT, raw_trace BLOB, path_fingerprint TEXT, first_seen TEXT, last_seen TEXT, count INTEGER,
  lang TEXT, error_type TEXT, causes TEXT);           -- redacted (TRACE-11); causes: JSON (ADR-50)
CREATE TABLE error_frames (error_id TEXT, idx INTEGER, symbol_id TEXT, file TEXT, line INTEGER,
  is_library INTEGER, name TEXT, path TEXT);          -- path: the indexed file (ADR-50)
CREATE TABLE suspects (error_id TEXT, symbol_id TEXT, score REAL, reasons TEXT);  -- reasons: JSON
CREATE TABLE hypotheses (id TEXT PRIMARY KEY, error_id TEXT, text TEXT, check_spec TEXT,
  check_job_id TEXT, status TEXT);                    -- pending|confirmed|ruled_out

CREATE TABLE cluster_overrides (id TEXT PRIMARY KEY, subproject TEXT, name TEXT,  -- ADR-47: a user's
  pinned INTEGER, members TEXT, updated_at TEXT);  -- rename (name) or pin of a module cluster; members: JSON paths
CREATE TABLE bookmarks (id TEXT PRIMARY KEY, category TEXT, comment TEXT,  -- ADR-48: anchored as notes
  anchor_symbol TEXT, anchor_fingerprint BLOB, anchor_text TEXT, anchor_state TEXT, anchor_peers TEXT,
  created_at TEXT, updated_at TEXT);
CREATE TABLE node_styles (symbol_id TEXT PRIMARY KEY, label TEXT, color TEXT, tooltip TEXT);

CREATE TABLE stats_snapshots (
  rev TEXT, taken_at TEXT,
  scope TEXT, scope_key TEXT,     -- scope: workspace|subproject|language|folder
  metrics BLOB,                   -- zlib JSON (ADR-42): lines, files, symbols, tests, coverage
  PRIMARY KEY (rev, scope, scope_key)
);

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);  -- schema version, settings
```

### Caches

- An in-memory graph of call and import edges, held as packed integer arrays, is loaded per sub-project on first use and updated from index events. rustworkx runs the heavier algorithms on it.
- Overview data comes from agg\_edges, never from raw edges.
- Caches are disposable: they are rebuilt if the schema version or index generation changes.

### Compact storage

The index keeps code facts in compact, lossless encodings that queries read directly, without unpacking first. Every output (graph views, IDs in the API and MCP, exports, notes) is identical to what the readable schema would give.

| Data | Encoding | Why |
| --- | --- | --- |
| Names, paths, symbol IDs | Stored once in a strings table; other tables hold integer references | Edges and joins work on integers instead of long text keys |
| Edges | Integer pairs plus small codes for kind, resolver and confidence | Smaller tables and indexes; more of the graph fits in memory |
| In-memory graph | Packed integer arrays per sub-project (compressed sparse row) | Fast traversal with low memory use |
| Coverage | Covered lines per test and symbol, packed as little-endian uint32 (ADR-34); Roaring bitmaps when suspect scoring needs set operations | Lossless and dependency-free; small for per-symbol line sets |
| Source code | Not copied; read from disk when shown | Spans and hashes are enough for the index |
| Function bodies in history | Stored once per body hash | Unchanged functions across commits cost nothing |
| Raw traces, old history | zstd-compressed blobs | Rarely read, so the unpacking cost is acceptable |
| Stats snapshots | zlib-compressed JSON (ADR-42: zstd is not in the standard library before Python 3.14) | Small, read only for trends |

### Rules that keep outputs unchanged

- Integer IDs never leave the index. The API, MCP, exports, notes files and saved views always use the stable text symbol IDs, so shared files work on every machine.
- A symbol keeps its integer ID for as long as its text ID exists, so incremental updates never break edges that point at it.
- The read-only views behind query\_graph join integers back to text, so agents see readable rows.
- All compression is lossless. Code and names are never stored in a lossy form.
- Data read on every query is never stored as generic compressed blobs.
- The index stays rebuildable from source at any time (NFR-07).

## Test subsystem

The test subsystem discovers tests, runs them, and links them to code from two signals: static links right after indexing, and per-test coverage on demand. Each framework is an adapter with the same interface.

### Test adapter interface

```python
class TestAdapter(Protocol):
    framework: str                                    # "pytest", "vitest", "gtest", ...
    def detect(self, project: SubProject) -> bool: ...
    def discover(self, project: SubProject) -> list[TestCase]: ...
    def run(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> Iterator[TestResult]: ...  # ADR-32
    def run_with_coverage(self, project: SubProject, test: TestCase, opts: RunOptions) -> CoverageData | None: ...  # {file: [lines]}
    def batch_coverage(self, project: SubProject, tests: list[TestCase], opts: RunOptions) -> dict[str, CoverageData] | None: ...
```

Every framework Code-Ithax drives is in one registry (`services/testing.py`): pytest, in the Python environment found for the project, the JavaScript lane's Vitest, Jest and Mocha, and the C++ lane's GoogleTest, Catch2 and CTest (on a CMake sub-project of the workspace folder; each finds its build folder from `compile_commands.json`). The JavaScript frameworks are also looked for in the projects below the workspace folder (`services/node_projects.py`, ADR-88): each folder with a `package.json` is a place its framework runs in, test ids and files are named from the workspace folder, the outermost folder that uses a framework has its tests, and a folder whose packages are not installed is named in the job's result (`not_installed`) and not run (the tests found there before stay, and a run or coverage of one says that its packages are not installed). A discovery job asks each one's `detect` and discovers with every framework the project uses; a framework it no longer uses has its stored tests removed. A full run runs every used framework in turn; a run of chosen tests gives each framework only its own (a stored id starts with its framework). A framework that cannot discover or run at all (no runner, a broken config) fails a discovery or a full run, naming it, after the others are stored or have run; its earlier discovery stays. pytest without a Python environment is the exception: it is left out (its tests kept) when another framework is used, and the job fails with cause `environment` when none is. In a run of chosen tests, the chosen tests of a framework that cannot run (pytest without an environment included) are stored as `error` with the reason and the others still run. A cancelled discovery stops after the framework it was in and stores nothing from it, so every framework keeps its tests. Adapters are made afresh per job; before a run of chosen tests a JavaScript adapter is given the stored discovery (`remember`), so broken files stay out of the run and a `test.each` template never takes a sibling's result. The job result lists the frameworks used with their counts. A pytest test found before the index had its symbol still counts for test status: its node id names the symbol. A chosen test reaches its adapter with its stored parameters (a C++ test's executable). A C++ test counts for status as the innermost symbol around its reported line, its `TEST` macro (ADR-33 addendum).

### Per-framework commands

| Framework | Discover | Run and report | Per-test coverage |
| --- | --- | --- | --- |
| pytest | Our plugin (ADR-32) writes each collected item (node ID, file, line, parameters) as a JSON line | `pytest <node ids> --continue-on-collection-errors`; the same plugin writes each result as a JSON line, read while pytest runs | One run: our plugin starts the project's coverage.py (no pytest-cov needed) with a dynamic context per test (setup, call and teardown) and writes each test's lines per project file; import-time lines and test files are left out; under pytest-xdist each worker writes its own file and the adapter merges them (the merge is tested; CI has no xdist run) |
| unittest | Run through pytest, which collects unittest cases | Same as pytest | Same as pytest |
| Vitest | `vitest list --json=<file>` (file, line; a `test.each` set is one test with its template name; skipped tests are left out) | `vitest run --reporter=json --outputFile=<file> --includeTaskLocation -t <regex> <files>` | One run per test with `--coverage.provider=v8 --coverage.reporter=json --coverage.reportOnFailure` (without the last, a failing test writes no coverage) |
| Jest | No dry run: `jest --json --testLocationInResults --testNamePattern=(?!)` loads every test file and reports each test as pending, with its line (`test.each` rows expanded) | `jest --json --outputFile=<file> -t <regex> --runTestsByPath <files>` | One run per test with `--coverage --coverageProvider=v8 --coverageReporters=json` |
| Mocha | `mocha --dry-run --reporter json --reporter-option output=<file>` (full title and file; no line, so a test's line is where its file, parsed with tree-sitter, calls `it`, `test` or `specify` (or `xit`, `it.only`, `it.skip`...) with its own title as a literal, when it does so once) | `mocha --reporter json --reporter-option output=<file> --grep <regex> <files>` | One run per test under `c8 --reporter=json` (or `nyc --reporter=json` when the project has nyc and no c8) |
| GoogleTest | `--gtest_list_tests --gtest_output=json:<file>` (gives file and line) | `--gtest_filter=<Suite.Test> --gtest_output=json:<file>` | One process per test, own LLVM\_PROFILE\_FILE, then `llvm-profdata merge` and `llvm-cov export -format=lcov`; with a gcc build, `gcov --json-format --stdout` over fresh `.gcda` files |
| Catch2 3.7+ | `--list-tests --reporter json --verbosity high` | `<name> --reporter json::out=<file>` | Same as GoogleTest |
| CTest | `ctest -N --show-only=json-v1` | `ctest -R '^name$' --output-junit <file>` | Same as GoogleTest; each test is already a process |

The JavaScript runners (`tests_sub/js/`) are the project's own copies: the nearest `node_modules/<runner>` up to the workspace root, its `bin` entry started with `node` (never a `.bin` shim, which on Windows is a `.cmd` file whose cmd.exe would read `^ | % &` in a name filter). A project without a copy gets a clear error; Code-Ithax never installs or downloads one. `CI=true` is set. Each writes its report to a file in a scratch folder, never to stdout. A test ID is `file::outer > inner > name` (Mocha: `file::full title`), and a name filter is an anchored regex that accepts both separators the runners use (` > ` in Vitest 4 and later, a space elsewhere); a `test.each` template matches all its rows, which fold into one result. All three write Istanbul `coverage-final.json`; a line counts as covered when a statement starting on it ran. Where V8 coverage is put into that form line by line (c8, and Jest's v8 provider), every line is a statement and a whole range that ran counts, so a function's header counts when the module ran even if the function never did: a statement that starts inside a function the run never called is dropped (by line and column, so code that ran beside an uncalled callback on one line stays; a whole-line statement that starts inside one, as on the line where a callback ends before `.concat(...)`, stays when the line holds code outside it), and so is a line whose only code is such a function's header (with `export`, `default`, `async`, `static`, `get`, `set` or TypeScript's modifiers, as whole words), a blank line or a `//` comment line. Test files are dropped from a test's coverage (c8 covers the spec file that ran). A test that the runner did not report is an `error`, so a crashed run never reads as a pass. The adapters (`VitestAdapter`, `JestAdapter`, `MochaAdapter`) run these commands through `run_limited` with the project's `node_modules/.bin` folders first on PATH (up to the workspace root) and `cancelled` as the stop signal. A run streams its results: a small reporter per runner (`tests_sub/js/live/`; for Mocha, which takes one reporter, its own JSON reporter extended) appends a JSON line per finished test (and, for Vitest and Jest, one when a file ends) to a file named by `CODEITHAX_JS_LIVE`, which the adapter reads while the run goes. A file's results are given when that file ends, because a later line may still fold into one: a `test.each` without placeholders, or two tests with one name, give one ID several results (the worst wins), and a failed Mocha `after` hook folds into the test it ran after. Mocha gives no end line, but after the root-level tests of every file it runs each file's suites in turn, so a line from another file ends the file's results so far. The runner's JSON report, written when the run ends, gives what the lines cannot: the folded result of a `test.each` template, tests a hook kept from running, tests the runner gives no line for (Jest's skipped tests), files that failed to load. A run that crashes after some lines keeps them and gives the rest `error`. A full run (no tests given) discovers afresh first and expects those tests, so it too yields one result per test. A test file that fails to load is a broken test (`error` set): Jest reports it and carries on; Vitest and Mocha abort the whole listing, so the file their output names is left out (`--exclude`, `--ignore`) and the listing runs again; when that file is a source module a test file imports, the output names it again, and the next project file down its stack (the importing test file) is left out instead. Every later run and coverage run leaves the broken files out too. One test's coverage is `run_with_coverage(project, test, opts)`: None when the run wrote none or also ran another test; the test's own file and the other test files are never in it. `batch_coverage` returns None: the runners cannot tell tests apart in one coverage run, so each test gets its own. A test.each template never takes a discovered sibling test as one of its rows, and a Mocha hook failure is given to the tests of its suite that it kept from running; a failing `after each` or `after all` hook makes the test it ran after `error` (ADR-32's teardown rule), keeping the test's own failure first when it had one. The hook's title names a test but not where: an `after each` goes to the last test reported inside its suite with that name (an inherited `afterEach` names a nested suite's test; a test skipped by `this.skip()` in a `beforeEach` still has its `afterEach` run, and an `it.skip` test runs no hooks), and an `after all` to the last test that ran inside its suite, nested suites included (its title names the suite's last direct test, which may have run earlier, or not at all under a name filter), or, when no test of the suite ran (a `before` or `beforeEach` that skips, every test `it.skip`), to the last test listed in it, since the hook still runs; a test skipped before it started (`it.skip`, no duration in Mocha's output) never counts, while one that skipped itself (`this.skip()`) ran, and its `afterEach` hooks with it. Only the live lines show where a hook ran; from the report alone a title prefix cannot tell a nested suite from a later sibling (`S b` after `S`), so the later test takes the hook: right for a nested suite, wrong for such a sibling (a known limit of that fallback path; the live lines are exact). A named hook function (`"after each" hook: cleanup for "b"`), and a title with a newline in it, are read the same way. A root `after all` hook has no file in Mocha's output and is not given to a test. nyc runs with `--no-cache`, so a coverage run leaves nothing in the project. Mocha's `--ignore` reads a glob, so a broken file's name is escaped (`[` `]` `(` `)` `*` `?` in a character class; a leading `!` and the braces of a group that expands, `{a,b}` or `{1..2}`, as `?`; any other `!`, `{` or `}` is literal to Mocha and stays); when that `?` would also match another path in the project (in the file's name or a folder's), the broken file is not left out and the listing fails with its error, rather than the neighbour's tests going missing. A coverage run can select more than its one test (Vitest file filters match as substrings, Mocha adds the files to its rc file's `spec`, Jest name filters ignore case), so a coverage run whose report ran another test is flagged as not this test's alone.

The C++ reports and commands are in `tests_sub/cpp/formats.py`; the adapters that run them (`GoogleTestAdapter`, `Catch2Adapter`, `CTestAdapter` in `tests_sub/cpp/adapters.py`) work on a `cmake` sub-project whose build folder holds `compile_commands.json` and `CTestTestfile.cmake`. CTest lists every test and its command; an executable inside the project that a CTest test runs is a GoogleTest one when it answers `--gtest_list_tests` with a report (or cannot list but every CTest command for it passes `--gtest_*` options, unless it is a `#!` script: a wrapper's options say nothing of what it runs), and a Catch2 one when it answers `--list-tests --reporter json` (asked second: Catch2 refuses the GoogleTest options); the answer is kept per executable, size and time. An executable is left to `ctest` when its CTest tests run it in more than one way (working folders or environments), in a working folder outside the project (the project root itself is inside; ADR-18: only `ctest` starts it there, and it is not even probed), or with arguments that do more than pick tests: for GoogleTest anything but an exact `--gtest_filter`, `--gtest_also_run_disabled_tests`, `--gtest_color`, `--gtest_brief` and `--gtest_output` (so `--gtest_filter=Fast.*` or a custom `main`'s data path), for Catch2 any option but `--reporter`/`-r` and `--out`/`-o`, and a test spec with an unescaped tag, wildcard, exclusion or list (`[fast]`, `*`, `~`, `,`) (escaped test names are what `catch_discover_tests` passes; a positional data path of a custom `main` cannot be told from one). An executable is left to `ctest` as well when a CTest property changes how its test runs or is judged (`WILL_FAIL` when on by CMake's rules; `PASS_REGULAR_EXPRESSION`, `FAIL_REGULAR_EXPRESSION`, `FIXTURES_REQUIRED`, `ENVIRONMENT_MODIFICATION` when present; `DISABLED` on a test whose command names no `DISABLED_` test (`gtest_discover_tests` disables those itself, and an asked one still runs); `SKIP_RETURN_CODE` unless it is the 4 `catch_discover_tests` gives a Catch2 executable, which exits 4 when all it ran skipped and reports that itself; `TIMEOUT` and `REQUIRED_FILES` when present; `SKIP_REGULAR_EXPRESSION` unless it is the `\[  SKIPPED \]` that `gtest_discover_tests` gives a GoogleTest executable, which reports its skips itself). A probe's answer is kept per executable, size, time and the place it ran in. Where CTest runs each program is read again at every discovery, and before every run or coverage run, since stored tests run without one: only the executables a run needs are probed then (a coverage run first discovers the framework's tests, once per adapter, to know which sources are tests); a test whose executable CTest no longer runs that way is an `error` (no coverage), never run in the new place, and one whose probe was cut short by a limit says so. Their tests are listed and run by name, executable by executable, in the working folder and with the environment their CTest test gives them (`WORKING_DIRECTORY`, `ENVIRONMENT`), and every other CTest test runs through `ctest` (none to run: no `ctest` call, which would run them all). A probe cut short by the time or memory limit, or stopped, is not kept; probes and listings also run where CTest runs the program, and a run without a discovery first reads that from CTest. The adapters never build (the job builds first, ADR-36, below): an executable that is not built is left out, and one that cannot list its tests is one broken test. A run's results arrive when its executable ends. One test's coverage, `run_with_coverage(project, test, opts)` (also `coverage(...)`, the name the JS adapters had before ADR-32 amendment 2; they now use `run_with_coverage` only), runs it alone with `LLVM_PROFILE_FILE` in a scratch folder, then `llvm-profdata merge` and `llvm-cov export -format=lcov` against its executable, both run in the build folder (an export of 200 MB or more counts as cut short: no coverage rather than part of it); a gcc build writes its `.gcda` files under `GCOV_PREFIX` in the same scratch folder, read with `gcov --json-format` beside copies of their `.gcno` files, so a GoogleTest or Catch2 coverage run never writes to the project's build folder (a `ctest` run leaves CTest's own logs there); a CTest test's coverage is read against its program when that lies inside the project; None when neither was written or the report ran another test (Catch2 matches names without regard to case). Sources given relative to the build folder (`__FILE__`) are placed from there. Test sources are left out of coverage, except a plain CTest program's own (CTest does not say which of its sources are tests); a test framework compiled from sources inside the project (an amalgamated Catch2) is not. A stored test comes back to the adapters without its name (a chosen run, a coverage run), so they take it from the ID after the executable's `::` (`ctest::` for CTest). A test's ID is what it runs by (ADR-32): a GoogleTest test is `<executable>::Suite.Name` and a Catch2 test `<executable>::<name>`, with the executable relative to the project root (also kept in `params["executable"]`), so one test source built into two executables gives two tests; their file and line are where the test is defined (the executable when that source lies outside the root); a CTest test is `ctest::<name>`, placed at the `add_test` line its backtrace gives (`gtest_discover_tests` leaves none). GoogleTest tests are counted from the listing's suites, never its total; a filter is `Suite.Name` patterns joined by `:` with `--gtest_also_run_disabled_tests`, so an asked disabled test runs, and a disabled test that did not run is `skipped`. A Catch2 test is selected by its name with `\ , [ ] * ~ "` escaped (Catch2 ignores case there, so a run that must hold one test alone checks its report for others); Catch2's JSON holds no messages or durations, so a failure names where its failed assertions are (`file:line (section)`), and a test that skipped and failed nothing is `skipped`. CTest runs by an anchored, escaped `-R` and writes JUnit XML (`fail`, `disabled`, `notrun` and `<skipped>`). A GoogleTest failure's message is its first line after the `file:line` one. A wanted test that a report lacks is an `error`. Coverage is the lines with a non-zero count in LLVM's LCOV export or gcov's JSON (whose paths are relative to its working folder), inside the project root and without the test sources. The parsers are checked against reports from GoogleTest 1.14, Catch2 3.7.1 and CMake 3.28 (`tests/fixtures/cpp_tests`).

Before a job that may run C++ tests, the project is built once (WS-02, ADR-36, `tests_sub/cpp/build.py`): the user's own command for the workspace (`codeithax build set FOLDER -- PROGRAM ARGS`, kept in the workspace's data folder, written only by the CLI), or for a CMake project whose top `CMakeLists.txt` turns CTest on (`enable_testing()` or `include(CTest)`) `cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON` when the build folder the adapters read (the first of the root, then `build`, `build-*`, `cmake-build-*` and `out` sorted by name, with `compile_commands.json` and `CTestTestfile.cmake`) is missing or was not configured by CMake, then `cmake --build` that folder. A failed build fails the job once with the end of its output; the C++ frameworks keep their tests and are not run.

The project's environments are found without running anything (TEST-08). Python (`tests_sub/python_env.py`): a virtual environment in the project (`.venv`, `venv`, `env`), a uv project's `UV_PROJECT_ENVIRONMENT`, a Poetry project's environment in Poetry's folder (named from the project's name and a hash of its path, the newest Python first), the conda environment `environment.yml` names (in the `envs` folder of the conda install the server knows of or of the usual installs in the home folder), the conda or virtual environment the server runs in, then `python3` on PATH. JavaScript: the package manager from the nearest lockfile (`pnpm`, `yarn`, `npm`, `bun`) names the install command when a runner is missing, and a Yarn Plug'n'Play project (`.pnp.cjs`, no `node_modules`) is told to set `nodeLinker: node-modules`. C++: the build folder that holds `compile_commands.json`.

Known issues to handle: GoogleTest JSON listing with a filter leaves empty suites and a wrong total, so we skip empty suites and count ourselves. Catch2 JSON output was incomplete in early 3.x, so we support 3.7 or later, checked against 3.7.1's reports (the newest these build machines can fetch: GitHub is blocked here and distributions ship at most 3.7.1; a newer report that breaks the parser shows as a broken listing or `error` results, never a pass); an executable whose Catch2 has no JSON reporter fails the listing and stays a plain CTest test.

### Linking tests to code

1. **Static pass** (after every index pass and precise job, ADR-33). A test is a symbol marked as a test, a C++ test macro (`TEST(...)`), or the module of a JavaScript, TypeScript or C++ test file with none (JavaScript tests are anonymous); import edges are not followed. Follow its active call and reference edges one or two steps into non-test code. Add `tests` edges at the lowest confidence on the way.
2. **Naming pass.** Match `test_foo` to `foo`, `FooTest` and `TestFoo` to `Foo`, and `test_foo.py`, `foo_test.cpp` or `foo.test.ts` to the `foo` module, when one symbol or file in the language matches (a C++ header and its source count as one). Add low-confidence `tests` edges. Both passes are worked out again from the whole index, writing only what changed.
3. **Coverage pass** (on demand, as a `tests.coverage` job, ADR-34). Measure each test's coverage (a batch in one run where the framework can), give each line to the innermost symbol around it, and write `coverage_links`. `covers` edges (high, resolver coverage) from each still-discovered test's symbol, or its file's module, to each symbol it ran are worked out from those rows after every index pass, discovery and coverage job, writing only what changed. A row whose symbol's file has changed since it was measured is stale (its lines may have moved): it is served with `stale: true` and links nothing until the test is measured again.
4. **Cache.** Coverage for a test is reused until the test or any file it covered changes content hash.

**Status per symbol.** A code symbol is `failing` when a linked test's last result failed, `passing` when one passed and none failed, `not_run` otherwise, and untested with no link. A test class stands for its tests and a test module for its file's tests.

Caveat: Python code that runs at import time lands in no test context. We record it as "import-time" coverage, not linked to any single test.

### Running tests

- Tests run in subprocesses, in the project's own environment. We detect venv, uv, poetry and conda for Python; npm, pnpm and yarn for Node; the build folder for C++.
- C++ tests need a build. Code-Ithax runs the user's configured build command first, and shows build errors as a failed job.
- Results stream over WebSocket as each test finishes (`tests.result`), and are stored in test\_runs; a test's last result is the last row written.

## Notes, change tracking and block runner

These three features share one base: the symbol ID plus the body fingerprint. Both are computed by the indexer, so these subsystems only react to index events.

### Note anchoring

Each note stores four anchors. After every index of a file, the re-anchor step tries them in order and stops at the first match.

1. **Symbol ID.** If the symbol still exists, the note stays. Edits inside the body do not matter.
2. **Fingerprint.** If the ID is gone, look for a symbol with the same body hash anywhere in the workspace (a move): the one symbol of the note's language with it. If none, look for a high token similarity (0.8 or more, the symbol's own name set aside, texts of 16 tokens or more) among the old file's symbols that were not there when the note was placed (a rename). Built as ADR-45; similarity among symbols added in other files is not.
3. **Block path and text.** For notes on inner blocks, find the block in the placed symbol by its path (e.g. `if[2]/for[1]`), confirmed by the stored block text (0.8 token likeness). If the path changed, take the one block of the symbol that is as alike (an exact copy, or of 16 tokens or more). Built as ADR-49; prefix and suffix context are not used.
4. **Git rename data.** On commit, use `git diff -M` to follow file renames and update the path part of anchors.

If no step matches with confidence, the note's state becomes needs\_review. It is never deleted, and it is attached again when its symbol ID returns or the user moves it. The Notes screen has a queue for these. Step 4 is not built yet (ADR-45). Re-anchoring runs after every index pass that was not cancelled, the watcher's too, and publishes `note.anchor_changed`.

### Change tracking

- **Committed history.** A `history.walk` job walks commits with pygit2 along HEAD's first-parent line (newest first, each against its first parent, up to a limit; a commit read once is never read again, and one rewritten or reset away is forgotten; files the index ignores are left out). For each commit it re-parses only touched files on both sides, computes symbols and body hashes, and writes rows to symbol\_history: added, modified, moved, renamed or deleted. A symbol that leaves and one that appears in the same commit are paired by fingerprint (same body hash, the same tokens with their own names set aside, or tokens at least 0.8 alike), so a timeline survives a rename or a move; the timeline query follows `old_symbol_id` back. The walk runs no project code, so it needs no trust. libgit2 cannot open SHA-256 repositories yet; for those the walker reads the same facts through the `git` program's plumbing (`log`, `diff-tree`, `cat-file --batch`), with a filtered environment and no global configuration (ADR-38).
- **Live edits.** On request, each file under a prefix that HEAD holds or the index reads is compared with HEAD's blob by git blob id (no `git status`, which can run filters); a changed file's two versions are parsed and compared as the walker compares a commit, giving per-symbol uncommitted changes. Nothing is stored (ADR-54).
- **Diffs.** A symbol diff takes the symbol's text at two revisions (HEAD, HEAD~N or a commit id; or the working folder), found by its ID or the IDs its timeline had before, and diffs just those lines (difflib, unified). difftastic is not used for now (ADR-54).
- **Hotspots.** On request, a symbol's changes over the newest N walked commits (renames and moves counted toward its current ID) multiplied by its lines now give a hotspot score; branch count is not used yet (ADR-55).
- **Graph changes.** On request, only files that differ between two versions are parsed on both sides; their references and imports, keyed by source symbol, kind and target (resolved in the file or by a unique name in today's index), are compared, renamed symbols read under their new ID (ADR-56).
- **Impact.** For a diff, map changed lines to symbols, then walk callers (depth limit) and collect linked tests.

### Block runner

The block runner calls one function with user-supplied inputs. It shares the job runner and subprocess limits with tests.

| Language | How a block runs |
| --- | --- |
| Python | A small harness script, run with the project's interpreter, imports the module with importlib, builds arguments from JSON, calls the function, and returns the result, stdout, stderr and traceback as JSON. |
| JS / TS | Built (ADR-59): a harness module run by Node loads the file with `import()` (ES modules and CommonJS), calls the exported function or method with the JSON `args` (no keyword arguments) and writes the value, output and V8 stack as JSON. TypeScript `.ts`, `.mts` and `.cts` load through Node's own type stripping (Node 22.6 or later). In a project with Vitest or Jest (the nearest package.json or config file that names one), the block runs in that runner instead (ADR-64): a scratch test written beside the file for the run loads it with `import()`, so the runner's transform, path aliases and simulated DOM (jsdom or happy-dom) apply; this is how `.tsx`, `.jsx`, TypeScript that needs a transform and browser code run. There is no browser sandbox. |
| C++ | Built (ADR-63): a generated stub with its own `main` includes the block's source file, declares each argument with the parameter's type from the signature (which also picks the overload), calls the function or method and writes the value, or the exception's type and `what()`, as JSON. It is built with the file's compiler and flags from compile\_commands.json (else `c++` with `-std=c++17`), linking only what the call reaches, then run. Planned: linking against the project's built target, for blocks that call code in other files. |

Limits for every run: wall time (default 10 s) and memory (default 512 MB, the process tree's resident size polled by the job runner; ADR-57 addendum); no network by default on Linux (network namespace) is planned. A saved input set can be exported as a real test file (`POST /blocks/cases/{id}/export`): a pytest file for Python (ADR-57 addendum), and for JavaScript or TypeScript a Vitest or Jest test beside the block, for the runner it runs in (ADR-64 addendum).

## Project statistics

Project statistics need almost no new machinery. The indexer already parses every file and the test subsystem already tracks tests and coverage, so stats are SQL aggregates over existing tables, plus one snapshot table for trends.

### How each figure is computed

| Figure | Source | When |
| --- | --- | --- |
| Lines: code, comment, blank | Counted per file during extraction. Comment lines come from tree-sitter comment nodes, blank lines from the text, the rest is code. | Every index of a file |
| Language share | Sum of code lines and file count per language from the files table | On request |
| Symbol counts, largest files and functions | Symbols grouped by kind; size from start and end lines | On request |
| Test states | Discovery sets each test to discovered, runnable or broken, with the collection or build error | Every discovery |
| Last results and flaky tests | Latest test run per test; flaky means both pass and fail on the same code revision | On request |
| Coverage | Share of non-test functions with a tests or covers edge; line coverage from coverage links | After linking and coverage jobs |
| Health | Cycles from the cached graph, orphan code (no inbound edges and not an entry point), parse failures, notes needing review | On request, cached per index generation |

### Rules

- Test code and application code are reported separately. A file is test code if a test adapter claims it or it matches test path patterns.
- Generated and vendored files are excluded by default (ignore rules, size and line-length rules, "generated" header markers). Users can include them.
- Each file counts once, under its own language. Code embedded in strings, such as SQL, is not counted.

### Snapshots and trends

- A whole index pass that was not cancelled, at a HEAD commit with no snapshot yet, writes one row to
  stats\_snapshots in scope `workspace` (ADR-42). A test run or coverage run replaces the metrics of a
  commit that already has one, keeping the time it was first seen. Other scopes (per folder) are not
  taken yet.
- Planned, not built: a backfill job that computes snapshots for past commits (every Nth commit) with
  the history walker.
- Trend charts read only from stats\_snapshots, so they stay fast on large histories.

## API, frontend and MCP server

The UI and MCP share one service layer. REST handlers and MCP tools are thin wrappers that call the same Python functions, so both always return the same data.

### REST API (prefix /api/v1)

| Method and path | Purpose |
| --- | --- |
| GET /workspaces, POST /workspaces | List and add workspaces |
| POST /workspaces/{ws}/index | Start a full or precise index job |
| GET /ws/{ws}/tree?path= | Tree children for a folder, file or class |
| GET /ws/{ws}/symbols?q=&kind=&lang= | Full-text symbol search; kind and lang take comma-separated lists |
| GET /ws/{ws}/symbol?id= | Symbol detail: its source span, children, and its relations both ways (`callers` in, `callees` out) of every kind but `contains`, which its children stand for; `disputed` counts the calls left out as disputed (MCP `get_symbol`) |
| GET /ws/{ws}/symbol/edges?id=&dir=&kinds=&min_confidence= | A symbol's edges of some kinds, one way, each with the other symbol's kind and parent (MCP `symbol_edges`) |
| GET /ws/{ws}/symbol/docs?id=&limit= | The passages of the project's documents that name a symbol or a module's file (DOC-08, ADR-91); MCP `get_symbol_docs` |
| GET /ws/{ws}/references?id=&min_confidence=&kinds=&symbol_kinds=&langs=&test_states=&limit=&offset= | Reference sites with confidence, resolver, the using symbol's kind and the file's language; edge kinds, using-symbol kinds, languages and the using symbol's test status (failing, passing, not\_run, untested, as `/tests/status` gives it) filter before paging (MCP `find_references`) |
| GET /ws/{ws}/editor?id=\|path=, POST /ws/{ws}/editor/open?id=\|path= | Editor links for a symbol, or for a file the index knows (its first line), in VS Code and JetBrains, and running the user's editor command on either (ADR-30) |
| GET /settings/editor | The user's editor command, read only; `codeithax editor set` sets it (ADR-30; not in MCP) |
| GET /ws/{ws}/graph/modules?prefix=&level=folder\|file\|cluster&min_confidence=&limit=&cluster=&overlay= | The Overview's graph (MCP `module_graph`): folders, files or clusters and the uses between them, counted; `overlay` (cycles, unused or untested) adds how much of each node is marked, the links that are part of a cycle and the cycles themselves (VIEW-07, ADR-86) |
| GET /ws/{ws}/graph/focus?id=&hops=2&min_confidence=&limit=&kinds= | Neighbourhood graph: 1 to 3 hops both ways, capped at 2,000 nodes; each node names its `parent` (the class, namespace, function or module it is in) (MCP `focus_graph`) |
| GET /ws/{ws}/graph/export?view=focus\|modules&format=json\|graphml\|dot\|mermaid | The focus graph (`id`, `hops`, `kinds`) or module graph (`prefix`, `level`, `cluster`) as a file's `text`, with `filename`, `media_type`, node and edge counts and `truncated`; MCP `export_graph` (WS-03, ADR-67) |
| GET /ws/{ws}/graph/calltree/{id}?dir=out | Layered call tree |
| GET /ws/{ws}/tests, GET /ws/{ws}/tests/for?id=, GET /ws/{ws}/tests/links?test=, GET /ws/{ws}/tests/status | Tests with their last result (`last=` filters on it); tests linked to a symbol, with each link's best confidence and its types (`static`, `naming`, `coverage`); the symbols one test is linked to (from the test, its test class or its file's module; the inverse of `/tests/for`); status of every linked symbol (failing, passing, not\_run; the rest are untested) |
| POST /ws/{ws}/tests/discover | Discover tests with the project's interpreter, as a job (trusted workspaces) |
| POST /ws/{ws}/tests/run | Run tests by id, or all, as a job whose id is the run id |
| POST /ws/{ws}/tests/coverage, GET /ws/{ws}/tests/coverage?test= | Measure per-test coverage of tests by id, or all, as a `tests.coverage` job; one test's covered lines per symbol with the line ratio, from its last coverage run, with `measured` and each row's `stale` (ADR-34; `unknown_test` for a test never discovered) |
| POST /ws/{ws}/blocks/agent-run | An agent's block run (`symbol_id`, `inputs` or `case_id`, `timeout_s`, `max_rss_mb`, `approval_id`) under the agent policy, off (`policy_denied`) until the user turns `run_block` on for the folder (ADR-58): `started` with a `blocks.run` job ID, or `pending` with an approval ID; MCP `run_block` over stdio goes here |
| POST /ws/{ws}/notes/agent-add | An agent's note under the agent policy (ADR-37 addendum): `added` with the note, `pending` with an approval ID, or `policy_denied` / `not_approved` (403); MCP `add_note` over stdio goes here |
| POST /ws/{ws}/tests/agent-run | An agent's test run under the agent policy (ADR-37): `started` with a job ID, `pending` with an approval ID, or `policy_denied` / `not_approved` (403); MCP `run_tests` over stdio goes here |
| GET /ws/{ws}/approvals?state=&limit=, POST /ws/{ws}/approvals/{id}?decision=allow\|deny | Agent requests and the user's answer; `approval.requested` and `approval.decided` events; `conflict` when already answered (ADR-37). No MCP tool reaches these |
| GET /ws/{ws}/tests/unreached?prefix=&limit=&offset= | Lines no test reaches (TEST-07, ADR-39): per measured application file unchanged since, its statement lines no test's fresh coverage holds, under the innermost function, with `files`, `executable`, `reached` and `total` (MCP `untested_lines`) |
| GET /ws/{ws}/tests/map?prefix=&limit= | Test map (TEST-02, TEST-03): functions and methods of application code under a folder or file (at most `limit`, 1 to 1000, default 200, by path and line; untested ones kept), the discovered tests linked to them, and each link's best confidence and types (static, naming, coverage); `functions` counts them all and `truncated` says the limit cut symbols or tests |
| GET /ws/{ws}/tests/gaps?prefix=&limit=&offset= | Coverage gaps (TEST-07): functions and methods of application code under a folder or file that no discovered test is linked to, by path and line, with `functions`, `tested` and `total` (untested) (MCP `coverage_gaps`) |
| GET /ws/{ws}/tests/summary?prefix=&group_by= | Test stats (STATS-04, STATS-05): `tests` (counts by state: discovered, runnable, broken; by last result: passed, failed, skipped, error, none; and flaky, ADR-40), `functions`, `tested`, `function_share`, `measured_files`, `executable`, `reached`, `line_share` (a share is null when there is nothing to count); with `group_by` (framework, language or folder) also `groups`, each with its `tests` counts (MCP `get_test_stats`) |
| GET /ws/{ws}/tests/history?test=&limit= | One test's runs, newest first, each with status, duration, message, start time and `code_rev` (the indexed code it ran on), and `flaky` (TEST-06, ADR-40; MCP `get_test_history`). `GET /tests?last=flaky` lists flaky tests |
| POST /ws/{ws}/blocks/run | Run a Python, JavaScript, TypeScript or C++ function or method (`symbol_id`) with JSON `inputs` (`args`, `kwargs`, `init_args`, `init_kwargs`; only Python takes `kwargs`, ADR-59, ADR-63; a C++ build that fails is `status` `build_failed` with `build`, the compiler's output; one that misses other files' code is built again against the project's objects after the project's build, which runs under the build's limits, not the run's, with `linked`, ADR-66; a C++ crash is run again with the sanitizers, whose report is `error` with `sanitized`, ADR-68) or a saved `case_id`, under `timeout_s` (default 10) and `max_rss_mb` (default 512), as a `blocks.run` job; its result has `status` (returned, raised, timeout, memory, stopped, crashed), `value` (type, repr, json), `error` (phase, type, message, traceback, error_id), `stdout`, `stderr` (in a test runner, only the block's own: console calls and writes while it runs), `duration_ms`, and for JavaScript and TypeScript `node` and `runner` (`vitest`, `jest` or `node`, ADR-64) (RUN-01, RUN-03, ADR-57) |
| GET /ws/{ws}/blocks/cases?id=, POST /ws/{ws}/blocks/cases, DELETE /ws/{ws}/blocks/cases/{id} | A block's saved input cases: list, add (`symbol_id`, `name`, `inputs`), delete (RUN-02, ADR-57) |
| POST /ws/{ws}/blocks/cases/{id}/export | A case as a test file (`job_id` of a finished run of it to check its value or raised type, `path`, `write`): `path`, `text`, `written`; `conflict` when the file exists. Python: pytest; JavaScript and TypeScript: a `*.test<suffix>` file (the block's own dialect) for the project's Vitest or Jest, with `runner` (`null` for Python), refused (`bad_request`) when the block runs in Node (RUN-02, ADR-57 addendum, ADR-64 addendum) |
| GET /ws/{ws}/notes?id=&status=&state=&author=&tag=&prefix=, POST /ws/{ws}/notes, GET, PATCH, DELETE /ws/{ws}/notes/{id} | Notes on symbols: list (newest first, filtered), add (`symbol_id`, `body`, `tags`, `author`; a `symbol_id` that ends in a block path puts the note on that inner block, served as `block_path` and `block_lines`, ADR-49), read, edit (`body`, `tags`, `status`, or `symbol_id` to move it), delete (NOTE-01, NOTE-06, ADR-45; `id=` with a block path lists that block's notes, without one the symbol's and its blocks'; MCP `list_notes`, and `add_note` under the agent policy; each add, edit, status change and delete, the agent's too, publishes `note.updated` or `note.deleted`, a move `note.anchor_changed`) |
| GET /ws/{ws}/symbol/blocks?id= | A symbol's inner blocks in source order, each with its block path (`if[2]/for[1]`), kind and first and last line, read from the file now: what a note on a block can be put on (ADR-49 addendum) |
| GET, PUT /ws/{ws}/notes/sharing, POST /ws/{ws}/notes/sync | Git sharing of notes as `.codeithax/notes/<id>.json`: read or set the setting (`enabled`; turning it on syncs at once; `ignored`, there and true only when the repository's `.gitignore` files leave the folder out), and read a pull now, deleting notes whose files it removed (counts `read`, `written`, `deleted`, `skipped`, `missing`; `note.deleted` event; notes read from files publish `note.updated`) (NOTE-04, ADR-46) |
| POST /ws/{ws}/history/walk?limit=, GET /ws/{ws}/history?id=&limit= | Read commits not read before into per-symbol changes, as a `history.walk` job (no trust needed); one symbol's timeline, newest first, followed back past renames and moves, with `walked` (commits read so far) (ADR-38; MCP `walk_history`, `get_history`) |
| GET /ws/{ws}/history/graph?from_rev=&to_rev=&prefix=&limit= | Edges added and removed between two versions (`to_rev` "working": the working folder), with `files`, `total`, `truncated` (ADR-56; MCP `graph_changes`) |
| GET /ws/{ws}/history/hotspots?commits=&prefix=&limit= | Symbols scored by changes in the window times lines now, with churn and last change, and `walked` (ADR-55; MCP `hotspots`) |
| GET /ws/{ws}/history/uncommitted?prefix=&limit=, GET /ws/{ws}/history/diff?id=&from_rev=&to_rev= | Per-symbol changes in the working folder since HEAD (`head`, `files`, `total`, `truncated`, items); a symbol's text at two versions and their line diff (ADR-54; MCP `uncommitted_changes`, `diff_symbol`) |
| POST /ws/{ws}/impact | Impact for a symbol, a diff or the uncommitted changes |
| GET /ws/{ws}/jobs, GET /ws/{ws}/jobs/{id}, POST /ws/{ws}/jobs/{id}/cancel, POST /ws/{ws}/jobs/{id}/retry | Jobs, newest first; one job's status (`state`, `progress`, `result`, `attempt`); cancel a running job; start a failed or cancelled job again with what it was started with, as a new job whose `attempt` is one higher (`job_id`, `retry_of`; once per job, whose result then has `retried_by`; 409 `conflict` in any other state, on a second retry, or while a job of its type is running; NFR-06, ADR-62) |
| GET /ws/{ws}/stats?group\_by=&path=&rev= | Project statistics |
| GET /ws/{ws}/stats/trend?limit= | Stats snapshots, one per commit, oldest first: `app` and `tests` totals, `symbols`, `test_counts`, `functions`, `tested`, `function_share`, `line_share` (STATS-08, ADR-42; MCP `get_stats_trend`); a commit counted from the git history has null for everything about tests |
| GET /ws/{ws}/stats/health?prefix=&limit= | Health counts under a folder or file: `cycles` (import cycles between files), `unused` (functions and methods nothing uses; those only disputed calls reach apart, in `disputed` and `disputed_items`), `unreadable` (failed or parse errors), `notes_needing_review` (STATS-07, ADR-44; MCP `get_project_health`), `rules` (the folder rules, each with what breaks it; STATS-10, ADR-94) |
| POST /ws/{ws}/rules, DELETE /ws/{ws}/rules/{id} | Add or delete a folder rule in `.codeithax/rules.json` (STATS-10, ADR-94); one that is there already is a 409; `rules.changed` events |
| POST /ws/{ws}/errors, GET /ws/{ws}/errors, GET, DELETE /ws/{ws}/errors/{id} | Submit a trace `{trace, source}` (201; 400 when it holds no traceback): its frames mapped to symbols (`state` mapped, unmapped or library; `edge_from_caller`), secrets redacted, a repeat of the same path counted on the stored error (`repeated`, `count`); list errors last seen first, each with the failing test and run it was captured from (`test_id`, `run_id`, TRACE-01) and how that test ended last (`test_status`), `test_id=` for those its latest run raised (an error is kept once per path, with the test that raised it last); read one with its frames; delete one (TRACE-02, -03, -10, -11; ADR-50; MCP `trace_error`; `error.traced` events). POST also returns the top 5 `suspects` (TRACE-05, ADR-52). Hypotheses: see explain below |
| GET /ws/{ws}/errors/{id}/suspects | The error's suspects, highest score first (`limit` 1 to 50, default 20), each with its reasons: signal, value, weight, detail, and for coverage the failing tests that ran it (TRACE-05, ADR-52). `POST /errors` returns the first five as `suspects` |
| GET /ws/{ws}/errors/{id}/graph | The error's path on the graph (TRACE-04, ADR-53): `path` (symbol IDs, outermost first) and nodes with `role` path, caller, data or test, `step` and `line` on the path; edges with `on_path`, and `indexed` false (`resolver` "trace") for a call only the trace shows. `around` (0 to 20, default 5) neighbours of each role per path symbol, `min_confidence`, `include_disputed`; `truncated` when one was cut. MCP `error_graph` |
| POST /ws/{ws}/errors/{id}/explain, GET /ws/{ws}/errors/{id}/hypotheses | Explain an error with the LLM set by `codeithax llm`, as a cancellable `explain` job (`job_id`; `unsupported` with no route, `busy` 409 while the model works on another request); its hypotheses (`title`, `text`, `check`, `symbol_id`, `status` pending, `batch`, `author`, `route`, `suggestion` true), newest explanation first; `error.explained` events (TRACE-06, ADR-76) |
| GET /ws/{ws}/errors/{id}/context, POST /ws/{ws}/errors/{id}/agent-explain | For an agent that explains an error on its own plan (ADR-96): what the model of `explain` would get, with `how_to_answer`; and its hypotheses under the agent policy: `saved` with the `batch`, `pending` with an approval ID, or `policy_denied` / `not_approved` (403); MCP `get_error_context` and `save_explanation` over stdio go here |
| GET /ws/{ws}/errors/{id}/prompt, POST /ws/{ws}/errors/{id}/answer; GET /ws/{ws}/summaries/prompt?path=, POST /ws/{ws}/summaries/answer | For the model of the user's editor (ADR-97): the `system` and `user` text a model would get (needs trust), and its `answer` with the `model`'s name, stored as suggestions or as a draft (route `subscription`; an explanation with the `suspects` and a draft with the `source_hash` and `doc_hash` the prompt came with); not in MCP |
| POST /ws/{ws}/errors/{id}/hypotheses/{hid}/check | Run a hypothesis's check (body `inputs`, optional; else its stored `case`) as a `hypothesis.check` job: one block run of the suspect it blames; result `verdict` confirmed, ruled_out or inconclusive and the run; a deciding run sets the hypothesis's `status`, `check_status`, `check_job_id`, `checked_at` (start time; the check asked for last decides); `hypothesis.checked` events; needs trust (TRACE-06, ADR-77) |
| POST /ws/{ws}/symbol/suggest-calls?id=, GET /ws/{ws}/symbol/call-suggestions?id=&limit= | Ask the LLM set by `codeithax llm` which indexed function each of a symbol's low-confidence or unbound calls reaches, as a cancellable `suggest_calls` job (`job_id`; `unsupported` with no route, `bad_request` when no call has a candidate, `busy` while the model works on another request); the picks, only among each call's candidates, stored apart from edges in `call_suggestions` (state.db v19) and listed newest first with `suggestion: true` and `target_exists`; `calls.suggested` (TRACE-09, ADR-78) |
| GET /ws/{ws}/explore?q=&budget=&expand=&known= | A question in plain words to a reading path within a token budget: steps in reading order with whole source, an excerpt or one line, the links between them, and the same as one text (NAV-05, ADR-82) |
| GET /ws/{ws}/concepts?q=&status=, GET\|PUT\|DELETE /ws/{ws}/concept?term= | The project's own words, drafted from the code on request; one of them with its code and the words it works with; the user's decision on it, kept in `concepts` (state.db v20) (NAV-06, ADR-83) |
| GET /ws/{ws}/summaries/context?path= | What a summary of a folder (or the project, path `''`) is written from, read from the index: files and outline, most used symbols with docstrings and test status, links inside it and to and from other folders, test and line stats, the README it would replace (or `doc_is_link`), `source_hash` (DOC-02, ADR-73; MCP `get_summary_context`) |
| GET /ws/{ws}/summaries?path=&status=, GET /ws/{ws}/summaries/{id}, POST /ws/{ws}/summaries/{id}/accept, POST /ws/{ws}/summaries/{id}/discard | Summary drafts newest first, each with `stale` (DOC-05); one with its Markdown, the README as it is now and `doc_changed`; accept (body `markdown` for the user's edit, `force`) writes `<folder>/README.md` (`conflict` when the README changed since the draft, when already decided, or through a link); discard writes nothing; each publishes `summary.updated` (DOC-03, ADR-73) |
| POST /ws/{ws}/summaries/agent-save | An agent's draft under the agent policy (ADR-73): `saved` with the draft, `pending` with an approval ID, or `policy_denied` / `not_approved` (403); MCP `save_summary` over stdio goes here |
| POST /ws/{ws}/summaries | Write a summary of a folder (body `path`; '' for the project) with the LLM set by `codeithax llm`, as a cancellable `summary` job whose result names the draft; `unsupported` when no route or key is set up (DOC-01, DOC-04, DOC-07, ADR-75) |
| GET /llm | The LLM route summaries use (`api_key` with provider, or `local` with its loopback URL), model and whether a key is stored, never the key; `codeithax llm setup`, `llm set` and `llm key` set them (ADR-75, ADR-96; not in MCP) |
| GET /ws/{ws}/clusters, PATCH /ws/{ws}/clusters/{id}, GET /ws/{ws}/flows?kind=&prefix=&limit=&offset=, GET /ws/{ws}/flows/trace?entry=\|id=&depth=&min_confidence=&kinds=&limit= | Module clusters (ADR-43; MCP `list_clusters`), a user's rename or pin of one (ADR-47); entry points (main, cli, route, test) and execution flows from an entry point or through a symbol, with steps `covered` and calls `observed` (ADPT-02, ADR-51; MCP `list_entry_points`, `trace_flow`) |
| GET /ws/{ws}/bookmarks?id=&category=&state=&prefix=, POST /ws/{ws}/bookmarks, PATCH, DELETE /ws/{ws}/bookmarks/{id} | Bookmarks (ADPT-08, ADR-48): list (newest first, filtered, with every `categories` in use), add (`symbol_id`, `category`, `comment`), edit (`category`, `comment`; '' clears) or move (`symbol_id`, which ends a review), delete. Kept on their symbols as notes are; `bookmark.anchor_changed` events |
| GET /ws/{ws}/views, POST /ws/{ws}/views, DELETE /ws/{ws}/views/{id} | Named views of the Explorer and the Overview, one file each under `.codeithax/views` (VIEW-09, ADR-85); a taken name is a 409 unless `replace`; `view.changed` events |
| GET /ws/{ws}/node-styles, PUT, DELETE /ws/{ws}/node-styles?id= | Custom node labels (80 characters), colours (`#rrggbb`) and tooltips (2,000 characters) by symbol ID (ADPT-07, ADR-48); a PUT with none of them removes the style; `node_style.changed` events |
| POST /ws/{ws}/impact | Change detection (ADPT-03, ADR-51 addendum): body `symbol_id`, `diff` or `uncommitted` (the working folder against HEAD, read as `GET /history/uncommitted` reads it), `depth`, `min_confidence`, `include_disputed`, `limit`; changed symbols, callers (`via`), entry points affected and tests to run by tier (changed, coverage, static, naming, reachable), and the callers left out (`hidden`); a diff is `git diff --relative` run in the workspace folder; MCP `impact` |
| POST /ws/{ws}/query | Graph queries (ADR-51 addendum 2): body `sql`, `limit` (at most 1,000); one `SELECT` over `v_symbols`, `v_edges`, `v_files`, `v_entry_points` on a read-only connection, 2 s limit; `columns`, `rows`, `truncated`; MCP `query_graph` |

**WebSocket /api/v1/events** pushes: index.progress, index.file\_updated, job.progress, tests.result, note.anchor\_changed, note.updated, note.deleted, summary.updated, bookmark.anchor\_changed, node\_style.changed, error.traced, hypothesis.checked, calls.suggested, stats.updated. The UI invalidates cached queries based on these events.

Messages on the socket (ADR-19) are JSON objects told apart by `type`. The client starts with `{"type": "hello", "since": n}`; the server answers `hello` (API version, capabilities, current `seq`), then replays missed events or sends `resync`. A request is `{"type": "request", "id", "method", "params"}` and its answer `{"type": "response", "id", "result"}` or `{..., "error"}`. An event is sent as itself: `{"type": "<event name>", "seq", "workspace", "data", "at"}`, for example `job.created` or `index.updated`. The server needs a WebSocket library (`websockets`); `codeithax doctor` checks for it.

**API contract.** FastAPI publishes an OpenAPI schema. The TypeScript client used by the web app and both extensions is generated from it. Clients send their API version; the server rejects an incompatible major version with a clear upgrade message.

### Frontend

- **Shell:** React app with a left nav, the three-pane Explorer, and a command palette.
- **Tree pane:** a virtualised tree that loads children on expand.
- **Graph pane:** the Overview draws the server-capped module graph as SVG with a small layered layout on the main thread, and the call tree is a DOM tree (ADR-27). The Focus graph draws columns by distance with file boxes (ADR-28); the Test map chooses its layout in its own ADR.
- **Inspector:** CodeMirror 6 in read-only mode, with gutters for notes, coverage and test status.
- **State:** TanStack Query for server data, Zustand for selection, filters and layout.
- **Selection bus:** one selected symbol ID in shared state; every pane listens to it.

### MCP server

- Built with the official MCP Python SDK 2.x and its MCPServer class. The old FastMCP import path was removed in 2.0.
- **Two transports, one index.** Streamable HTTP is mounted inside the FastAPI app at /mcp, so agents and the UI share the same process and data. A `codeithax mcp` command starts a stdio server for agent clients that launch their own servers; it opens the same SQLite file and forwards run requests to the main process if it is running.
- **Approval.** Tools that run code, write notes, or save summary drafts or explanations check the folder's agent policy: allow, ask (the UI shows an approval prompt), or deny. Only `codeithax policy` sets it, in `~/.codeithax/policy.json`; under ask the request waits in state.db `approvals` until the user answers over REST, and the agent calls again with its `approval_id` (ADR-37). `run_tests`, `add_note`, `run_block`, `save_summary` (ADR-73) and `save_explanation` (ADR-96) are gated now; `run_block` is `deny` until the user sets it for a folder (ADR-58).
- **Resources and prompts.** `codeithax://schema` and per-workspace templates `codeithax://workspace/{workspace}/summary`, `/modules` and `/index-status`, JSON read through the tools' backend; prompts `explain_symbol`, `review_change` and `write_tests_for` fetch the symbol or the uncommitted changes first and name the tools to call next (ADR-69).
- **Limits.** Responses are paged to stay small. The SDK caps Streamable HTTP request bodies at 4 MiB, so large inputs (such as a diff for impact) are passed by reference when possible.

## Error tracing

Error tracing joins four things the index already holds: the stack trace (what happened), the graph (what surrounds it), per-test coverage (what ran in passing and failing tests) and history (what changed). An LLM can add explanations on request, but no suggestion counts until a check confirms it.

### Pipeline

1. **Intake.** Failing tests and block runs send their errors automatically: a test run stores each failing test's error with its test and run at the end of the run (built for tests, ADR-50 addendum 3; a block run's raised traceback is traced with source `block` when the run ends, ADR-57). Users paste traces in the Errors screen; agents send them with trace\_error.
2. **Parse.** One parser per format, in `codeithax.errors` (facts only, like the adapters): Python tracebacks (including chained exceptions; and pytest failure reports, long and short; built, ADR-50), Node and V8 stacks (built, ADR-50 addendum; frames in compiled JavaScript mapped to their TypeScript or other sources through source maps inside the workspace, ADR-50 addendum 4), C++ sanitizer reports and gdb or lldb backtraces (built, ADR-50 addendum 2; names as the tools print them, demangled; demangling a mangled name with llvm-cxxfilt to come).
3. **Map frames.** Each frame's file and line map to the innermost symbol whose span contains them; when that symbol is not the function the frame names, the file's one symbol of that name (a trace from an older version of the file). Paths from containers and CI are normalised to the workspace: a path under the root, else the longest indexed path the frame's path ends with. A bare file name (lldb prints only that) maps to the one indexed file of that name. Library frames (installed packages, the standard library, `<frozen ...>`, C and C++ system files outside the workspace, ADR-50 addendum 2) stay in the path, greyed out; a project file the index does not hold is unmapped. Notebook frames map through the cell line map. Built for Python (ADR-50).
4. **Build the path.** Consecutive project frames become path steps. A step that matches a call edge confirms it as runtime evidence; a step with no edge adds a new runtime edge. Drawn on the graph (built, ADR-53): `GET /errors/{id}/graph` joins the steps by their call edges or by a call only the trace shows, with the callers, data and tests beside them; each step whose frames match the indexed code is kept as runtime evidence (TRACE-08, ADR-53 addendum), and left-out frames break the path (`gaps`).
5. **Rank suspects.** Every symbol on the path, plus symbols that wrote data read at the failing line, gets a score with reasons (see below). Built, ADR-52: computed when asked, from the index, the tests' last results and the history as they are then, so the `suspects` table is not written.
6. **Explain, on request.** The LLM gets the redacted error message, the path, the code of the top suspects and their recent diffs. It returns hypotheses, each with a proposed check. Built (ADR-76): `POST /errors/{id}/explain` as an `explain` job through the route set with `codeithax llm`; the top five suspects with their reasons, code (80 lines) and latest change; up to eight hypotheses stored as suggestions in `hypotheses` (state.db v17), listed by `GET /errors/{id}/hypotheses`, each with a runnable `case` when the model gave one that the block runner takes. One LLM job runs at a time on the server (ADR-75 addendum).
7. **Confirm.** Each check runs as a block-runner case or a generated test through the job runner. A hypothesis is marked confirmed only when its check reproduces the error, and ruled out when it does not. Built (ADR-77): a hypothesis's case (inputs for the suspect it blames, from the model or the user) runs as one block run in a `hypothesis.check` job; confirmed when it raises the error's type, ruled out when it returns or raises another, unchanged when the run never reached the code. Suggested targets of low-confidence calls (TRACE-09, ADR-78) are kept apart in `call_suggestions` and never become edges.

### Suspect scoring

| Signal | Source | Effect on the score |
| --- | --- | --- |
| Pass and fail coverage | Per-test coverage links | Ochiai score (below): high for code that failing tests run and passing tests rarely run |
| Distance from the raise point | Error path | Symbols nearer the raising frame score higher |
| Recent change | Symbol history and uncommitted edits | Changed since the last passing run of the same tests scores higher |
| Data written on the path | Reads and writes edges | A symbol that wrote a variable read at the failing line scores higher |
| No tests | Test links | Untested symbols on the path get a small boost |

```latex
\text{Ochiai}(s) = \frac{f(s)}{\sqrt{F \cdot \left(f(s) + p(s)\right)}}
```

Here f(s) is the number of failing tests that ran symbol s, p(s) the number of passing tests that ran it, and F the total number of failing tests. Each suspect keeps the signals behind its score so the UI can show them as reasons. The weights are fixed for now (coverage 0.4, distance 0.25, recent change 0.15, data written 0.15, no tests 0.05; ADR-52); per-workspace weights come with the settings screen.

### Storage and display

- Errors and frames live in their own tables (see the schema). Suspects are computed on request and not stored (ADR-52); the `suspects` table stays unwritten. Repeated errors with the same path fingerprint are grouped.
- The focus graph draws the error path as a highlighted chain from the entry point to the raise point, with suspects ranked beside it.

## Features adopted from GitNexus and NumbatUI

Selected GitNexus and NumbatUI features are rebuilt from scratch in Python. They use the same index, store and service layer as every other feature, so no foreign runtime, database or GUI toolkit enters the product.

### Clean-room rules

- Engineers work from public documentation, READMEs and observed behaviour, never from the source code of GitNexus (PolyForm Noncommercial) or NumbatUI (GPL-3.0).
- Each adopted feature has a short spec in docs/clean-room/ that records where the idea came from.
- A license scan in CI blocks GPL and noncommercial code and dependencies.

### How each feature is built

| Feature | Limit in the original | Code-Ithax design |
| --- | --- | --- |
| Module clusters | Lives inside GitNexus's embedded graph database (LadybugDB, a community fork of the archived Kùzu) | Louvain community detection from networkx (BSD) on file-level edges, per sub-project, computed again only for a sub-project whose files, links or pins changed (ADR-43). Names are the folder most of the code is in and the file its links meet at; user renames and pins live in `state.db` and outlast an index rebuild (ADR-47). GPL options (igraph, leidenalg) are not used. |
| Execution flows | Static call paths | Entry-point detectors per language and framework; paths walked over call edges with depth limits; each step marked confirmed when a test's coverage ran it. Entry points are stored in `index.db` (`entry_points`); flows are walked on request, so they always match the index (ADR-51). |
| Change detection | Tests found by graph reachability | Diff to changed symbols, then callers and flows, then tests: coverage links first (kept when the change made them stale), static links second, tests of callers last (ADR-51 addendum) |
| Graph queries | Cypher on the embedded graph database | SQL over read-only views (`v_symbols`, `v_edges`, `v_files`, `v_entry_points`) on a read-only SQLite connection with an authorizer, a 2 s time limit and a 1,000-row cap (ADR-51 addendum 2); `POST /query`, MCP `query_graph` |
| Combined graph and code view | Qt desktop app; Python indexing disabled | A ui-core component: graph on one side, reference snippets on the other, in the browser, VS Code and JupyterLab |
| Node labels, colours, tooltips | Local to one desktop install | node\_styles table keyed by symbol ID (ADR-48); to be exported with saved views for sharing through git (not yet) |
| Bookmarks | Local to one desktop install | bookmarks table, re-anchored like notes when code moves (ADR-48) |

## LLM features (on request)

Code-Ithax uses an LLM only when the user asks: for a project README and module summaries, and for error explanations (see Error tracing). The steps below describe summaries; error explanations use the same provider adapter, redaction and review rules. It never generates text in the background.

1. **Context builder.** Reads the index for the chosen scope: folder outline, public symbols with signatures and docstrings, main call and import relationships, linked tests and project stats. It sends this structured context plus selected source excerpts, never the whole repository.
2. **Provider adapter.** Uses the route the user chose. Subscription: Code-Ithax asks the connected agent client to write the text through MCP sampling, or, inside VS Code, uses the editor's Language Model API, so the user's existing plan covers it. API key: calls a hosted provider directly, with the key kept in the operating system's keychain. Local model: calls Ollama, LM Studio or any OpenAI-compatible server on the machine. Subscription access depends on the client supporting it and on the provider's terms. Built (ADR-75): the API-key route (Anthropic, OpenAI; key in the OS keychain) and the local route (an OpenAI-compatible server on a loopback address), both set only from the CLI. A plan the user has with a coding agent is used from the agent (ADR-96): it reads the context and saves its text through MCP, and Code-Ithax never holds its sign-in. In VS Code, the extension sends the server's prompt to a model of the editor's (Copilot's, or one another extension adds) through its Language Model API and gives the answer back (ADR-97).
3. **Draft and review.** The output is a markdown draft, shown as a diff against the existing README or module doc. Nothing is written to the repo until the user accepts it.
4. **Staleness.** Each summary records the body hashes of the symbols it describes. When they change, the summary is marked stale. It is regenerated only on request. Steps 1, 3 and 4 are built (ADR-73): the context leaves source excerpts to the provider adapter, and drafts are of a folder or the project, written to its `README.md`.

Agents call get\_summary\_context to fetch the same context, write the text with their own model, then call save\_summary to store a draft for the user to review; get\_error\_context and save\_explanation do the same for a traced error (ADR-96). Generation runs as a job, so it can be cancelled.

## Editor and notebook integrations

The VS Code and Jupyter extensions are thin clients. They hold no index and run no parsers: all analysis stays in the Code-Ithax server, and the extensions show its results inside the editor. This keeps one engine and one source of truth.

### Shared pieces

- **Server discovery.** One server serves every workspace of a user. On start it writes `server.json` (port, token, version, process ID) to the user's runtime folder (`$XDG_RUNTIME_DIR/codeithax`, else `~/.codeithax/run`), readable only by the user. Extensions read it and check the API version that `/hello` gives (`api_version`, the same major version, ADR-60). If it is missing or stale (no answer with its token), they start `codeithax serve --headless --quiet`, the program named in the user's own settings, and open their folders on it.
- **Generated API client.** One TypeScript client, generated from the OpenAPI schema, used by every front end.
- **Shared UI library (ui-core).** Graph views, inspector tabs, test map and stats charts are React components with no app shell. The browser app, VS Code webviews and JupyterLab panels all mount them. `web/packages/ui-core/src` holds them (`views/`) with what they read from: the API client context (`api.tsx`), the open workspace (`workspace.ts`), live events (`live.ts`), the names of the cached answers and what makes each out of date (`queries.ts`) and the theme; the browser app (`web/packages/app`) keeps only its shell (top bar, rail, command palette, agent requests), its routes and the tests that render the whole app. A host gives the views an `ApiContext`, a TanStack Query client and a TanStack router (the views link and navigate by route; a webview uses a memory router), and may give a `RailContext` element for a view's own list (`views/chrome.ts`). ui-core imports nothing from a host (`views/boundary.test.ts`).
- **Selection sync.** Editors send the cursor position (file and line). The server maps it to a symbol ID, and open panels follow it.

### VS Code extension

| Part | Built with | Role |
| --- | --- | --- |
| Connection | Extension host (Node), discovery file, generated client (`web/packages/vscode`, ADR-60) | Finds or starts the server, checks its API version, holds the token, opens the workspace folders, and listens to the server's events (`/api/v1/events`) to keep notes, marks and lenses current |
| CodeLens, gutter, hovers | CodeLens, decoration and hover providers | Callers, callees, tests and open notes over each function, method and class, each peeking its places; hovers saying how a name was resolved; test status, open-note and unreached-line marks in the gutter |
| Tests | Testing API (TestController) | Shows Code-Ithax tests; runs go through the server's test subsystem |
| AI on the user's plan | Language Model API | Explain an error and Write a README draft, each a command: the server's prompt goes to the model picked, after VS Code's own consent, and the answer is kept and opened in the panel (ADR-97) |
| Notes | Comments API | Notes as comment threads on their block's or symbol's line; adding, editing, resolving and deleting go through the notes API, and the server's note events bring others' changes (ADR-60 addendum 3) |
| Panels | A webview hosting ui-core (`panel.ts`, `webview/`) | Graph with call tree and inspector, Tests with the Test map, Stats, and the screens they link to, on ui-core's shared routes; every API request and event socket passed by message to the extension host, which adds the token (`proxy.ts`), never by direct HTTP; follows the cursor (ADR-60 addendum 5) |
| Agents | VS Code's MCP server registration | Points VS Code's agent features at the Code-Ithax MCP server |
| Remote | Runs on the workspace side | In SSH, WSL, containers and Codespaces, the server runs where the code is |

Published to the VS Code Marketplace and to Open VSX, which serves Cursor, VSCodium and similar editors.

### Notebook support in the engine

- A NotebookAdapter (`lang/notebook`, ADR-61) reads .ipynb files as JSON. It builds a virtual Python file from the code cells in order; a cell's line `n` is virtual line `start_line + n - 1` of its `cell` symbol. The server shows a notebook as this file (`/source`) and reads it for notes, health and history.
- Magic and shell lines are replaced by blank placeholders before parsing, so line numbers stay correct (a cell magic other than `%%time` and its kind blanks its cell). `%run` and `%load` of a project file become import edges to its module.
- Each cell becomes a `cell` symbol, and definitions inside it become its children. A name defined in several cells resolves to the last definition above the use, else the first below it, with medium confidence, because cells can run out of order.
- Outputs and execution counts are not part of the virtual file, so re-running a notebook changes no symbol and creates no history entry.
- Cells are named by the nbformat cell ID (format 4.5 and later). Older notebooks name a cell by a fingerprint of its code, so notes follow an edited cell by likeness (ADR-45).

### Jupyter extension

- **One pip package (codeithax-jupyter) with two parts:** a Jupyter server extension (Python) and a JupyterLab frontend extension (TypeScript). The same frontend works in JupyterLab 4 and Notebook 7.
- The server extension (`jupyter/`, ADR-65) forwards `/codeithax/api/v1/*` requests, behind Jupyter's own login, from the Jupyter server to the Code-Ithax server, with the request's query, body and content type only. The browser stays on Jupyter's own origin, and the token never reaches page code. It finds the server through the discovery file, starts `codeithax serve --headless --quiet` (`c.CodeIthax.command`) when none answers, and refuses a server of another API major version; `/codeithax/hello` says which, and `/codeithax/workspace` opens Jupyter's root folder.
- The frontend adds a side panel (relations, tests, notes), a cell toolbar button, note markers on cells, and ui-core panels for the graph and stats.
- ui-core's screens run in a page of their own, `/codeithax/panel` (ADR-65 addendum 2), that the server extension serves behind Jupyter's login and JupyterLab frames, because JupyterLab ships React 18 and global styles of its own. The page (`web/packages/jupyterlab`) shares the VS Code panel's frame (`ui-core/src/panel/`), calls only `/codeithax/*`, and takes `show`/`follow` messages only from its parent frame on the same origin. The JupyterLab extension (`web/packages/jupyterlab-extension`, a prebuilt extension in the same pip package; ADR-65 addendum 3) frames it as a side panel that follows the active cell, a main-area graph that "Show in graph" on a cell opens beside the notebook, and opens it from note markers on cells. The first open of Jupyter's folder starts an index pass.
- If a notebook is outside every indexed workspace, the extension offers to index its folder.

## Incremental updates, performance and scale

The hardest part of incremental indexing is inbound edges: when file A changes, edges from other files that point into A may now be wrong. We solve this with a name index of unresolved and resolved references.

### Incremental update flow

1. watchfiles reports changes (`index/watcher.py`, on by default in `codeithax serve`, off with `--no-watch`). A batch is reported once no change arrived for 150 ms, and at most 800 ms after its first change. Paths ignored by `.gitignore` at any depth or `.codeithaxignore` are dropped. A folder that appears is walked and the indexed files under one that goes away are removed; editors' temporary files cost one index lookup. A changed ignore file or more than 500 paths fall back to a full pass, which still reads only files whose size or modification time changed. That pass runs as an index job (started by `system`), so it shows progress and can be cancelled; requests that arrive while one waits to start join it. If the OS refuses more watches (Linux's inotify limit), the workspace is scanned every second instead; the workspace's `watch` field and a `watch.state` event say so, and say so too if watching stops. Watching and parsing run no project code, so untrusted workspaces are watched too (ADR-18).
2. Files whose content hash did not change are dropped.
3. Changed files are parsed and extracted in the process pool.
4. In one write transaction: replace the files' symbols and outgoing edges; compute the set of names added and removed.
5. Look up references in other files that point to those names (via unresolved\_refs and edges.dst). Re-resolve only those. The import tier records, per reference, the files its answer was read from (`ref_deps`: the module the reference goes through and any module that re-exports the name on the way). After edits to existing files it re-decides only references in those files and references that depend on them. A file added or removed can change module names and packages, so then every import is decided again. Such a pass reads the import bindings of the files it reaches one at a time, and keeps each language's module table from the last pass until a file is added, removed, or changes its language or module symbol (`Store.layout_gen`), so a saved file costs no read of the whole index: about 0.02 s at a million lines (NFR-02).
6. Update agg\_edges for touched files and modules, re-anchor notes on touched symbols, mark linked coverage as stale.
7. Emit events. The UI refreshes only visible parts.

A branch switch or a large pull can change thousands of files at once. Above 500 changed files, the flow switches to a full pass, run as a job with progress.

### Performance tactics

- Parse in a process pool sized to CPU cores minus one (at most 8), started with spawn once more than 64 files need parsing in one pass, so a save never pays for it. Send file bytes, not trees, between processes; return plain FileFacts. If the pool breaks, parsing continues in the indexing process.
- Write 200 files per transaction: one commit per file was a third of the full-index time.
- Keep hot queries on indexed columns: edges(src, kind), edges(dst, kind), symbols(file\_id), symbols(parent\_id).
- Links every pass brings in line (tests, coverage, runtime calls) are read through partial indexes that hold only those rows, so the pass never scans every edge.
- Overview never touches raw edges. Focus queries walk one batched edge query per hop with a hop cap of 3 and a node cap; the cached in-memory graph can take over later.
- The UI never renders more than the limit for a view. Above it, the server returns clusters (by folder or by graph community) instead.

### Scale limits and fallbacks

| Situation | Behaviour |
| --- | --- |
| Over 20,000 files | Ask the user to pick sub-projects; index others lazily on first open |
| Generated or minified files | Skipped by size and line-length rules; user can override |
| Very large single files (over 2 MB) | Indexed for definitions only, no call extraction |
| Precise indexer runs out of time or memory | Job fails cleanly; structural edges stay in place |

## Security, packaging, decisions and risks

### Security

Code-Ithax runs other people's code (tests and blocks), so the local server is treated as a sensitive service.

- Bind to 127.0.0.1 only. Never 0.0.0.0, unless the user sets it and a warning is shown.
- A random session token is created at start. The UI gets it from the launch URL; HTTP MCP clients get it from `codeithax mcp-config`.
- Extensions find the server through a discovery file in the user's runtime folder, never in the repo, readable only by the user. VS Code webviews and JupyterLab pages never call the server directly: the VS Code extension host and the Jupyter server extension make the calls, so no extra browser origin is allowed.
- LLM provider keys live in the OS keychain, or, only when the user asks for it on a machine without one, in `~/.codeithax/keys.json` with mode 0600 (ADR-96); never in settings files or the index. LLM requests show the user what will be sent before the first call to a provider.
- Error text and logs are scanned for secrets (tokens, keys, passwords, connection strings) and redacted before they are stored or sent to an LLM.
- Check Host and Origin headers on every request to block DNS-rebinding attacks.
- Agent actions that run code or write data follow workspace policy (allow, ask, deny). The default is ask.
- Subprocesses get a clean environment with only the variables the project needs, plus time and memory limits.
- Never store secrets in the index. Files matching .env and similar patterns are skipped.

### Packaging

- **Main install:** `uv tool install code-ithax` or `pipx install code-ithax` once Code-Ithax is on PyPI (the PyPI name is `code-ithax`; the command and the import stay `codeithax`, so a one-off run is `uvx --from code-ithax codeithax`) (with the Phase 5 pre-releases). The Python wheel includes the built frontend. Until then, users build the wheel from a clone with `scripts/build_release.sh` and install it with `uv tool install dist/code_ithax-*.whl`, or install the wheel of a GitHub release. Installing straight from the git URL (`uv tool install git+https://…`) does not work: uv's git fetch speaks SHA-1 only and this repository uses SHA-256 object IDs. `scripts/release_prereqs.sh` (run first by `build_release.sh`) names a missing uv, pnpm, or a missing or too old Node before anything is built.
- **Release:** pushing a tag `vX.Y.Z` that matches `pyproject.toml`'s version runs `.github/workflows/release.yml`: `scripts/build_release.sh` builds the web app, then the wheel and sdist from the source tree (a wheel built from the sdist would have no web app, which is gitignored), and `scripts/check_wheel.py` refuses a build whose names or tag do not match the version, that lacks the web app, the block harness, the schemas or the licence, or that ships `.env` (or `.env.*`), `node_modules` or tests; a tag on a commit that is not on `main` is refused, so only reviewed code is released. The wheel is then installed into a fresh environment on Linux, macOS and Windows and runs `codeithax doctor` and `codeithax index`, and only then is it attached to a GitHub release (a pre-release while the version is 0.x). Publishing to PyPI comes with the extensions' pre-release builds (Phase 5); the package is ready for it (`docs/guides/release.md`): `hatch_build.py` gives PyPI the README with its relative links and images pointing at the release tag on GitHub (`scripts/pypi_readme.py`), `check_wheel.py` also refuses a description that is not Markdown or still has a relative link, or a wheel without the project links, and the `pypi` job of `release.yml` uploads the checked files through a PyPI trusted publisher after the owner approves the `pypi` environment's deployment, so no token is stored.
- **Commands:** `codeithax serve` (UI plus HTTP MCP), `codeithax mcp` (stdio), `codeithax index` (headless, for CI), `codeithax doctor` (checks Node, git, compilers, indexers).
- **Optional tools:** scip-python and scip-typescript through npm, scip-clang binary download, difftastic. `codeithax doctor` reports what is missing.
- **Extensions:** the VS Code extension on the VS Code Marketplace and Open VSX; the Jupyter extension as `pip install codeithax-jupyter`. Each checks the server's API version on connect.
- **License:** MIT. Bundled dependencies must use permissive licenses (MIT, BSD, Apache-2.0 or similar). GPL tools such as NumbatUI are never bundled; at most they run as separate, optional programs.
- **Later:** a Tauri desktop wrapper.

### Key decisions

| ID | Decision | Reason | Rejected options |
| --- | --- | --- | --- |
| ADR-01 | SQLite as the only store | Zero-ops, transactional, one file; enough for 1M lines | Kùzu (archived), Neo4j (server process), LadybugDB (possible later as a Cypher layer) |
| ADR-02 | tree-sitter for all structure; precise tools as upgrades | One fast pipeline for four languages | Per-language compiler APIs as the main path (four runtimes) |
| ADR-03 | Stable symbol IDs from path and qualified name | Notes, history and links survive edits | Line-based or database row IDs |
| ADR-04 | Resolver and confidence on every edge | Honest about dynamic languages; enables upgrades | Single "truth" graph |
| ADR-05 | Two graph libraries: Sigma.js and Cytoscape.js (replaced by ADR-27 for the Overview and call tree, and by ADR-28 and ADR-31 for the Focus graph) | WebGL scale for overview, nested boxes for focus | One library for all views |
| ADR-06 | Official MCP SDK 2.x | Current protocol, supported | Standalone fastmcp (version line unclear in 2026) |
| ADR-07 | Build, not fork | GitNexus is PolyForm Noncommercial and NumbatUI is GPL-3.0; chosen features are rewritten clean-room in Python and improved | Fork or wrap GitNexus, NumbatUI or Code-Graph-RAG |
| ADR-08 | Extensions are thin clients of the local server | One engine and one index; the same results in every front end | Indexing inside the editor process |
| ADR-09 | One shared ui-core library for all front ends | Each view is built once | A separate UI per editor |
| ADR-10 | MIT license; notes shared only through git | Simple adoption; teams already use GitHub or GitLab; no server to run | Apache-2.0, open core, commercial; a note sync server |
| ADR-11 | Lossless compact storage with integer keys inside the index | Smaller index, faster joins and traversal; outputs unchanged because text IDs are used outside the index | Text keys everywhere; generic compression of all data |
| ADR-12 | LLM output is a suggestion until a check confirms it | Keeps the graph and root-cause results grounded in evidence | Treating LLM answers as facts; no LLM at all |

### Technical risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Call resolution in Python and JS is wrong for dynamic code | Missing or false edges | Confidence levels, Jedi and SCIP upgrades, runtime coverage edges |
| C++ without compile\_commands.json | No precise mode, no coverage | Clear UI message; guide to enable CMake export or use Bear |
| Per-test coverage is slow for JS and C++ | Long jobs | Run as background job, cache by content hash, allow subset runs |
| tree-sitter grammar or API changes | Queries break on upgrade | Pin exact versions; golden-file tests for every query |
| Note anchors drift after big refactors | Notes on wrong code | Fingerprint plus text checks; needs\_review instead of guessing |
| VS Code or JupyterLab API changes break the extensions | Extension features stop working after an editor update | Keep extensions thin; test against VS Code Insiders and the next JupyterLab release in CI; pin the JupyterLab major version |
