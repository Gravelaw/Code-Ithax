-- index.db: the disposable index (ADR-13). Safe to delete; rebuilt from source.
-- Repeated text lives once in strs; other tables hold integer keys (ADR-11).
-- Integer keys never leave this file: the API, MCP and notes use text symbol IDs.

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS strs (
  id INTEGER PRIMARY KEY,
  s  TEXT NOT NULL UNIQUE
);

-- Small code tables so read-only views can show words, not numbers.
CREATE TABLE IF NOT EXISTS codes (
  domain TEXT NOT NULL, code INTEGER NOT NULL, name TEXT NOT NULL,
  PRIMARY KEY (domain, code)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  path_sid INTEGER NOT NULL UNIQUE REFERENCES strs(id),
  lang TEXT NOT NULL,
  subproject_sid INTEGER REFERENCES strs(id),
  content_hash BLOB NOT NULL,                    -- hash of the content last indexed; empty = never indexed
  size INTEGER NOT NULL,
  loc_code INTEGER NOT NULL DEFAULT 0,
  loc_comment INTEGER NOT NULL DEFAULT 0,
  loc_blank INTEGER NOT NULL DEFAULT 0,
  is_test_file INTEGER NOT NULL DEFAULT 0,
  is_generated INTEGER NOT NULL DEFAULT 0,
  parse_errors INTEGER NOT NULL DEFAULT 0,
  mtime_ns INTEGER NOT NULL DEFAULT 0,           -- modification time when last read (0 = unknown); fresh vs stale
  indexed_at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'indexed',         -- indexed|failed|skipped
  error TEXT                                     -- first parser error, or why the file failed or was skipped
);

-- A symbol's integer key is the strs id of its text ID, so it stays the same
-- for as long as the text ID exists (rule "keeps its integer ID").
CREATE TABLE IF NOT EXISTS symbols (
  sid INTEGER PRIMARY KEY REFERENCES strs(id),
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  kind INTEGER NOT NULL,                         -- codes(domain='symbol_kind')
  name_sid INTEGER NOT NULL REFERENCES strs(id),
  qualname_sid INTEGER NOT NULL REFERENCES strs(id),
  parent_sid INTEGER,
  start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
  start_col INTEGER NOT NULL, end_col INTEGER NOT NULL,
  signature TEXT,
  docstring TEXT,
  body_hash BLOB,                                -- fingerprint for notes and history
  is_test INTEGER NOT NULL DEFAULT 0,
  getter INTEGER NOT NULL DEFAULT 0,             -- a property: it runs where it is read (ADR-87)
  setter INTEGER NOT NULL DEFAULT 0,             -- what sets or deletes a property (`@size.setter`)
  visibility TEXT,
  least INTEGER,                                 -- C++ functions: arguments needed by this declaration's
  most INTEGER                                   -- defaults, and the most taken (NULL: variadic)
);
CREATE INDEX IF NOT EXISTS symbols_file ON symbols(file_id);
CREATE INDEX IF NOT EXISTS symbols_parent ON symbols(parent_sid);
CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name_sid);
CREATE INDEX IF NOT EXISTS symbols_qualname ON symbols(qualname_sid);  -- C++ containers and overloads by name

-- Full-text search over names. Fed by the store layer on every write. `words` holds the parts of the name
-- split at underscores and case changes (total_area, TotalArea -> "total area"), so a search for one
-- part finds the whole identifier. The column order is tied to the bm25() weights in
-- Store.search_symbols: reordering the columns changes the ranking.
CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
  name, qualname, signature, docstring, words,
  content='', contentless_delete=1, tokenize="unicode61 tokenchars '_'"
);

-- One row per logical edge, with its effective confidence (ADR-14).
CREATE TABLE IF NOT EXISTS edges (
  id INTEGER PRIMARY KEY,
  src INTEGER NOT NULL,                          -- symbols.sid
  dst INTEGER NOT NULL,                          -- symbols.sid (or strs id of an unresolved target)
  kind INTEGER NOT NULL,                         -- codes(domain='edge_kind')
  confidence INTEGER NOT NULL,                   -- codes(domain='confidence'), highest evidence
  resolver INTEGER NOT NULL,                     -- codes(domain='resolver'), of the best evidence
  state INTEGER NOT NULL DEFAULT 0,              -- 0 active, 1 disputed
  site_count INTEGER NOT NULL DEFAULT 1,
  UNIQUE (src, dst, kind)
);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst, kind);

-- Every piece of evidence for an edge (ADR-14). Re-indexing a file removes only
-- the evidence its own structural pass produced.
CREATE TABLE IF NOT EXISTS edge_evidence (
  edge_id INTEGER NOT NULL REFERENCES edges(id) ON DELETE CASCADE,
  resolver INTEGER NOT NULL,
  confidence INTEGER NOT NULL,
  file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  line INTEGER, col INTEGER,
  args TEXT,                                     -- call arguments as written, for the Function zoom
  file_hash BLOB,                                -- content hash the evidence was recorded against
  ref_id INTEGER REFERENCES refs(id) ON DELETE CASCADE,  -- set when the evidence comes from a ref
  recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS edge_evidence_edge ON edge_evidence(edge_id);
CREATE INDEX IF NOT EXISTS edge_evidence_file ON edge_evidence(file_id, resolver);
CREATE INDEX IF NOT EXISTS edge_evidence_ref ON edge_evidence(ref_id);
-- Every pass brings the test, coverage and runtime links in line (Store._link_tests). These partial
-- indexes hold only those few rows, so that costs no scan of every edge, and nothing on other writes.
CREATE INDEX IF NOT EXISTS edges_tests ON edges(kind) WHERE kind = 9;     -- EdgeKind.TESTS
CREATE INDEX IF NOT EXISTS edges_covers ON edges(kind) WHERE kind = 10;   -- EdgeKind.COVERS
CREATE INDEX IF NOT EXISTS edge_evidence_route ON edge_evidence(edge_id) WHERE resolver = 7;    -- Resolver.ROUTE
CREATE INDEX IF NOT EXISTS edge_evidence_runtime ON edge_evidence(edge_id) WHERE resolver = 6;  -- Resolver.RUNTIME

-- LLM-suggested edges never change confidence (ADR-12). Kept apart.
CREATE TABLE IF NOT EXISTS edge_suggestions (
  src INTEGER NOT NULL, dst INTEGER NOT NULL, kind INTEGER NOT NULL,
  rationale TEXT, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  PRIMARY KEY (src, dst, kind)
) WITHOUT ROWID;

-- Every reference, resolved or not (principal-engineer review, gap 1). Edges are derived
-- from refs, so when a target is renamed or deleted its inbound refs go back to unresolved
-- and are re-resolved, instead of leaving stale or missing edges.
CREATE TABLE IF NOT EXISTS refs (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  src INTEGER NOT NULL,                          -- symbols.sid of the referring symbol
  name_sid INTEGER NOT NULL,                     -- the name as written (last part)
  qualifier TEXT,                                -- e.g. "self", "os.path", import alias chain
  kind INTEGER NOT NULL,
  line INTEGER, col INTEGER, args TEXT,
  dst INTEGER,                                   -- resolved target sid, NULL while unresolved
  how TEXT,                                      -- local|import|name|precise: how dst was found;
                                                 -- external: names an import whose target is not indexed;
                                                 -- hidden: a local binding hides the name (no name guess);
                                                 -- receiver: what a method is called on, by an imported name
                                                 -- that is no variable of the project (not a read, no guess);
                                                 -- request: a web request's method (`api.GET`), no guess
  lookup TEXT,                                   -- C++ calls the file left: scopes to look in (JSON)
  nargs INTEGER,                                 -- and their argument count
  hidden INTEGER NOT NULL DEFAULT 0              -- how goes back to 'hidden' (1) or 'receiver' (2) or 'request' (3) when dst is lost
);
CREATE INDEX IF NOT EXISTS refs_name ON refs(name_sid);
CREATE INDEX IF NOT EXISTS refs_dst ON refs(dst);
CREATE INDEX IF NOT EXISTS refs_file ON refs(file_id);
CREATE INDEX IF NOT EXISTS refs_how ON refs(how);   -- the import tier reads refs by how on every pass
CREATE INDEX IF NOT EXISTS refs_open ON refs(name_sid) WHERE dst IS NULL AND how IS NULL AND kind <> 2;  -- not IMPORTS
CREATE INDEX IF NOT EXISTS refs_lookup ON refs(file_id) WHERE lookup IS NOT NULL;  -- C++ calls only
CREATE INDEX IF NOT EXISTS refs_src ON refs(src, kind);  -- the C++ scope tier asks whether a class has a base

-- Namespace scopes ("" for the file) where a C++ file has a `using` declaration or directive. The C++
-- scope tier binds nothing through a scope that a file other than the referring one does this in.
CREATE TABLE IF NOT EXISTS cpp_usings (
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  scope TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS cpp_usings_file ON cpp_usings(file_id);

-- The files an import-tier answer was read from: the module a reference goes through, and each module
-- that re-exports the name on the way. When files change but none is added or removed, only refs in
-- those files and refs that depend on them are decided again (NFR-01). A full pass rewrites them all.
CREATE TABLE IF NOT EXISTS ref_deps (
  ref_id INTEGER NOT NULL REFERENCES refs(id) ON DELETE CASCADE,
  file_id INTEGER NOT NULL,                       -- no foreign key, on purpose: a pass that removes a file
                                                 -- decides every import again and rewrites all rows, so
                                                 -- a reused files.id never meets a stale row
  PRIMARY KEY (ref_id, file_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ref_deps_file ON ref_deps(file_id);

-- Names a file's import statements bind (file scope). Read by the import resolution tier.
CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY,                        -- insertion order; breaks ties between imports on one line
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  alias TEXT NOT NULL,                           -- local name the import binds
  module TEXT NOT NULL,                          -- absolute dotted module
  name TEXT,                                     -- imported name for "from m import name", else NULL
  line INTEGER
);
CREATE INDEX IF NOT EXISTS imports_file ON imports(file_id);

CREATE TABLE IF NOT EXISTS agg_edges (
  level TEXT NOT NULL, src_sid INTEGER NOT NULL, dst_sid INTEGER NOT NULL, kind INTEGER NOT NULL,
  count INTEGER NOT NULL,
  PRIMARY KEY (level, src_sid, dst_sid, kind)
) WITHOUT ROWID;

-- Module clusters (ADPT-01, ADR-43): files grouped by Louvain communities, per sub-project ('' for
-- none). members is a JSON list of file paths; input_key digests the files and links they came from.
CREATE TABLE IF NOT EXISTS clusters (
  id TEXT PRIMARY KEY,
  subproject TEXT NOT NULL,
  name TEXT NOT NULL,
  folder TEXT NOT NULL,
  members TEXT NOT NULL,
  input_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS clusters_subproject ON clusters(subproject);

-- Entry points of execution flows (ADPT-02, ADR-51): a main, CLI command or HTTP route that a file
-- declares. The entry is sid, a symbol of the file, or else the symbol its handler reference ref_id is
-- bound to (a Django URL or Express route naming a function elsewhere), read through refs.dst so that it
-- follows the binding. Tests are entry points too, read from symbols.is_test. Flows themselves are walked
-- over the call edges on request, not stored.
CREATE TABLE IF NOT EXISTS entry_points (
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  sid INTEGER,
  ref_id INTEGER REFERENCES refs(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                            -- main|cli|route
  framework TEXT NOT NULL,                       -- fastapi|flask|django|click|typer|express|'' (a main)
  detail TEXT NOT NULL,                          -- "GET /users/{id}", a command name, "__main__"
  line INTEGER NOT NULL,
  written TEXT,                                  -- a route without any prefix; every pass works out detail from it
  router TEXT,                                   -- a route: its router, made in this file (routers.name)
  router_ref INTEGER                             -- or the refs.id that leads to it
);
CREATE INDEX IF NOT EXISTS entry_points_file ON entry_points(file_id);
CREATE INDEX IF NOT EXISTS entry_points_sid ON entry_points(sid);
CREATE INDEX IF NOT EXISTS entry_points_ref ON entry_points(ref_id);

-- Routers a file makes, each with the prefix it is made with, and where one is served below another, which may be
-- in another file (ADR-92). Every pass works out the paths of the routes from them (store/routes.py).
CREATE TABLE IF NOT EXISTS routers (
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  prefix TEXT NOT NULL,
  PRIMARY KEY (file_id, name)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS mounts (
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  router TEXT, router_ref INTEGER,               -- as in entry_points
  parent TEXT, parent_ref INTEGER,               -- what serves it; neither: the site itself, or not known
  prefix TEXT,                                   -- NULL: not given
  replaces INTEGER NOT NULL                      -- 1: prefix stands for the router's own one (Flask)
);
CREATE INDEX IF NOT EXISTS mounts_file ON mounts(file_id);

-- The HTTP request a call makes, `api.GET("/users/{id}")` (ADR-90). Every pass matches them to the routes of
-- entry_points (store/routes.py).
CREATE TABLE IF NOT EXISTS requests (
  ref_id INTEGER PRIMARY KEY REFERENCES refs(id) ON DELETE CASCADE,
  method TEXT NOT NULL,                          -- '' when the code does not say
  path TEXT NOT NULL                             -- {} for a part the code fills in
);

-- Read-only views with text keys, for query_graph and debugging.
CREATE VIEW IF NOT EXISTS v_symbols AS
  SELECT s_id.s AS id, k.name AS kind, n.s AS name, q.s AS qualname, p.s AS parent_id,
         fp.s AS path, f.lang, sy.start_line, sy.end_line, sy.signature, sy.is_test
  FROM symbols sy
  JOIN strs s_id ON s_id.id = sy.sid
  JOIN strs n ON n.id = sy.name_sid
  JOIN strs q ON q.id = sy.qualname_sid
  LEFT JOIN strs p ON p.id = sy.parent_sid
  JOIN files f ON f.id = sy.file_id
  JOIN strs fp ON fp.id = f.path_sid
  JOIN codes k ON k.domain = 'symbol_kind' AND k.code = sy.kind;

CREATE VIEW IF NOT EXISTS v_edges AS
  SELECT a.s AS src, b.s AS dst, k.name AS kind, c.name AS confidence, r.name AS resolver,
         CASE e.state WHEN 1 THEN 'disputed' ELSE 'active' END AS state, e.site_count
  FROM edges e
  JOIN strs a ON a.id = e.src
  JOIN strs b ON b.id = e.dst
  JOIN codes k ON k.domain = 'edge_kind' AND k.code = e.kind
  JOIN codes c ON c.domain = 'confidence' AND c.code = e.confidence
  JOIN codes r ON r.domain = 'resolver' AND r.code = e.resolver;

CREATE VIEW IF NOT EXISTS v_files AS
  SELECT fp.s AS path, f.lang, sp.s AS subproject, f.size, f.loc_code, f.loc_comment, f.loc_blank,
         f.is_test_file, f.is_generated, f.state
  FROM files f
  JOIN strs fp ON fp.id = f.path_sid
  LEFT JOIN strs sp ON sp.id = f.subproject_sid;

-- Entry points (ADR-51): those files declare, bound through their handler reference, and every test.
CREATE VIEW IF NOT EXISTS v_entry_points AS
  SELECT si.s AS id, e.kind, e.framework, e.detail, dp.s AS declared_path, e.line AS declared_line
  FROM (SELECT COALESCE(ep.sid, r.dst) AS sid, ep.kind, ep.framework, ep.detail, ep.file_id, ep.line
        FROM entry_points ep LEFT JOIN refs r ON r.id = ep.ref_id
        UNION ALL
        SELECT sy.sid, 'test', '', '', sy.file_id, sy.start_line FROM symbols sy
        WHERE sy.is_test = 1 AND sy.kind IN (4, 5, 9)) e  -- function, method, test (core.models.SymbolKind)
  JOIN symbols sy ON sy.sid = e.sid AND (e.framework <> 'argparse' OR sy.kind IN (2, 4, 5))  -- no constant
  JOIN strs si ON si.id = sy.sid
  JOIN files df ON df.id = e.file_id
  JOIN strs dp ON dp.id = df.path_sid;
