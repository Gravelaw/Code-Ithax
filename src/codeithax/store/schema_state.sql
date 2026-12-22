-- state.db: durable user data (ADR-13). Never deleted by the tool; backed up
-- before every migration. Rows refer to symbols by their text symbol ID, so an
-- index rebuild cannot orphan them.

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY,
  body TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'open',            -- open|resolved
  visibility TEXT NOT NULL DEFAULT 'shared',      -- shared|private
  author TEXT, author_kind TEXT NOT NULL DEFAULT 'human',  -- human|agent
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  anchor_symbol TEXT, anchor_fingerprint TEXT, anchor_block_path TEXT,
  anchor_prefix TEXT, anchor_text TEXT, anchor_suffix TEXT,
  anchor_state TEXT NOT NULL DEFAULT 'attached', -- attached|moved|needs_review
  anchor_peers TEXT,                             -- JSON IDs of the file's other symbols when placed (ADR-45)
  synced_hash TEXT,                              -- hash of its .codeithax/notes file, last written or read (ADR-46)
  anchor_block TEXT,                             -- JSON path, text, start, end: a note on an inner block (ADR-49)
  format_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS note_replies (
  id TEXT PRIMARY KEY, note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  body TEXT NOT NULL, author TEXT, author_kind TEXT NOT NULL DEFAULT 'human', created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookmarks (                         -- ADR-48: anchored as notes are (ADR-45)
  id TEXT PRIMARY KEY, category TEXT, comment TEXT,              -- category, comment NULL: none
  anchor_symbol TEXT NOT NULL, anchor_fingerprint BLOB, anchor_text TEXT NOT NULL DEFAULT '',
  anchor_state TEXT NOT NULL DEFAULT 'attached', anchor_peers TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concepts (                          -- ADR-83: what the user decided about a word
  key TEXT PRIMARY KEY, term TEXT NOT NULL,                      -- key: the stems of the term's words
  status TEXT NOT NULL, meaning TEXT NOT NULL,                   -- approved|hidden
  aliases TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL   -- aliases: JSON list of other words for it
);
CREATE TABLE IF NOT EXISTS node_styles (symbol_id TEXT PRIMARY KEY, label TEXT, color TEXT, tooltip TEXT);
CREATE TABLE IF NOT EXISTS saved_views (id TEXT PRIMARY KEY, name TEXT NOT NULL, spec TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cluster_pins (cluster_key TEXT PRIMARY KEY, name TEXT NOT NULL);  -- never written; cluster_overrides holds renames and pins
CREATE TABLE IF NOT EXISTS cluster_overrides (                   -- ADR-47: a user's rename or pin of a module cluster
  id TEXT PRIMARY KEY, subproject TEXT NOT NULL, name TEXT,      -- name NULL: not renamed
  pinned INTEGER NOT NULL DEFAULT 0, members TEXT NOT NULL,      -- members: JSON list of file paths
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS block_cases (
  id TEXT PRIMARY KEY, symbol_id TEXT NOT NULL, name TEXT NOT NULL, inputs TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tests (
  id TEXT PRIMARY KEY, symbol_id TEXT, framework TEXT NOT NULL, runner_id TEXT NOT NULL,
  file TEXT, line INTEGER, params TEXT, subproject TEXT,
  state TEXT NOT NULL DEFAULT 'discovered',      -- discovered|runnable|broken
  collect_error TEXT
);
CREATE TABLE IF NOT EXISTS test_runs (
  run_id TEXT NOT NULL, test_id TEXT NOT NULL, status TEXT NOT NULL, duration_ms INTEGER,
  message TEXT, stack BLOB, started_at TEXT NOT NULL, code_rev TEXT,
  PRIMARY KEY (run_id, test_id)
);
CREATE INDEX IF NOT EXISTS test_runs_by_test ON test_runs(test_id);  -- last result per test (by rowid)
-- Covered lines per (test, symbol), packed little-endian uint32 (ADR-34).
CREATE TABLE IF NOT EXISTS coverage_links (
  test_id TEXT NOT NULL, symbol_id TEXT NOT NULL, lines BLOB NOT NULL, line_ratio REAL,
  run_id TEXT NOT NULL, file_hash BLOB,
  PRIMARY KEY (test_id, symbol_id)
);
CREATE INDEX IF NOT EXISTS coverage_links_by_symbol ON coverage_links(symbol_id);  -- tests covering one symbol
-- Each test's last coverage run, also when it ran no indexed symbol (ADR-34 addendum 4).
CREATE TABLE IF NOT EXISTS coverage_runs (test_id TEXT PRIMARY KEY, run_id TEXT NOT NULL);
-- The statement lines of each project file as the last coverage run's tool counted them (ADR-39): what a
-- test could reach. Fresh while file_hash is the index's content hash of the file.
CREATE TABLE IF NOT EXISTS executable_lines (
  path TEXT PRIMARY KEY, lines BLOB NOT NULL, file_hash BLOB, run_id TEXT NOT NULL
);
-- Calls seen between project functions during test runs (ADR-35): each side a code object (file, first
-- line, name), with the content hash of each file when they ran; mapped to symbols on every pass.
CREATE TABLE IF NOT EXISTS observed_calls (
  caller_path TEXT NOT NULL, caller_line INTEGER NOT NULL, caller_name TEXT NOT NULL, line INTEGER NOT NULL,
  callee_path TEXT NOT NULL, callee_line INTEGER NOT NULL, callee_name TEXT NOT NULL,
  caller_hash BLOB, callee_hash BLOB, run_id TEXT NOT NULL,
  PRIMARY KEY (caller_path, caller_line, caller_name, line, callee_path, callee_line, callee_name)
);

CREATE TABLE IF NOT EXISTS symbol_history (
  symbol_id TEXT NOT NULL, rev TEXT NOT NULL, rev_time TEXT, author TEXT, message TEXT,
  change TEXT NOT NULL,                          -- added|modified|moved|renamed|deleted
  old_symbol_id TEXT, body_hash BLOB, lines_added INTEGER, lines_removed INTEGER,
  PRIMARY KEY (symbol_id, rev)
);
CREATE INDEX IF NOT EXISTS symbol_history_by_rev ON symbol_history(rev);
-- The commits the history walker has read (ADR-38): a commit read once is never read again. seq is the
-- commit's place on HEAD's first-parent line (0: the root commit) and orders every timeline.
CREATE TABLE IF NOT EXISTS history_commits (
  rev TEXT PRIMARY KEY, parent TEXT, seq INTEGER NOT NULL, rev_time TEXT NOT NULL, author TEXT, message TEXT,
  walked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bodies (body_hash BLOB PRIMARY KEY, body BLOB NOT NULL) WITHOUT ROWID;  -- zstd

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, state TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0,
  detail TEXT, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
  params TEXT NOT NULL DEFAULT '{}', result TEXT, log BLOB,
  started_by TEXT NOT NULL DEFAULT 'user',       -- user|agent:<client name>|system
  attempt INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, client TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending',         -- pending|allowed|denied|expired
  created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT
);
CREATE TABLE IF NOT EXISTS agent_activity (
  id INTEGER PRIMARY KEY, client TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT,
  outcome TEXT NOT NULL, at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS errors (
  id TEXT PRIMARY KEY, source TEXT NOT NULL,     -- test|block|paste|mcp
  message TEXT, raw_trace BLOB, path_fingerprint TEXT,
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 1,
  lang TEXT, error_type TEXT, causes TEXT,        -- causes: JSON list of "Type: message" (ADR-50)
  test_id TEXT, run_id TEXT                       -- the failing test and run it came from (TRACE-01)
);
CREATE INDEX IF NOT EXISTS errors_by_path ON errors(path_fingerprint);
CREATE TABLE IF NOT EXISTS error_frames (
  error_id TEXT NOT NULL REFERENCES errors(id) ON DELETE CASCADE, idx INTEGER NOT NULL,
  symbol_id TEXT, file TEXT, line INTEGER, is_library INTEGER NOT NULL DEFAULT 0,
  name TEXT, path TEXT,                          -- the function the trace names; the indexed file (ADR-50)
  PRIMARY KEY (error_id, idx)
);
CREATE TABLE IF NOT EXISTS suspects (
  error_id TEXT NOT NULL REFERENCES errors(id) ON DELETE CASCADE, symbol_id TEXT NOT NULL,
  score REAL NOT NULL, reasons TEXT NOT NULL,
  PRIMARY KEY (error_id, symbol_id)
);
CREATE TABLE IF NOT EXISTS hypotheses (
  id TEXT PRIMARY KEY, error_id TEXT NOT NULL REFERENCES errors(id) ON DELETE CASCADE,
  text TEXT NOT NULL, check_spec TEXT, check_job_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending',         -- pending|confirmed|ruled_out
  batch TEXT, title TEXT, symbol_id TEXT,         -- one explanation's id; the suspect it names (ADR-76)
  author TEXT, route TEXT, created_at TEXT,       -- the model and LLM route that suggested it
  check_case TEXT,                                -- JSON {symbol_id, inputs}: a block run that tests it (ADR-77)
  check_status TEXT, checked_at TEXT              -- the deciding check's run status and when it was asked
);
CREATE INDEX IF NOT EXISTS hypotheses_by_error ON hypotheses(error_id, created_at);

-- The LLM's suggested targets of a symbol's low-confidence or unresolved calls (ADR-78). Never edges:
-- nothing here changes an edge or its confidence. Symbols by their text ID, so a rebuild keeps them.
CREATE TABLE IF NOT EXISTS call_suggestions (
  id TEXT PRIMARY KEY, src TEXT NOT NULL,        -- the calling symbol
  name TEXT NOT NULL, line INTEGER,              -- the call as written, and where
  target TEXT NOT NULL, why TEXT,                -- the symbol the model picked from the candidates shown
  batch TEXT NOT NULL, author TEXT, route TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS call_suggestions_by_src ON call_suggestions(src, created_at);

CREATE TABLE IF NOT EXISTS summaries (
  id TEXT PRIMARY KEY, target TEXT NOT NULL, kind TEXT NOT NULL,   -- symbol|module|readme
  draft TEXT, status TEXT NOT NULL DEFAULT 'draft',                -- draft|accepted|discarded
  source_hash TEXT, route TEXT, created_at TEXT NOT NULL, decided_at TEXT,
  author TEXT,                                   -- who wrote the draft: the user, or the agent's client (ADR-73)
  doc_hash TEXT                                  -- sha256 of the doc file when the draft was saved; NULL: none
);
CREATE INDEX IF NOT EXISTS summaries_by_target ON summaries(target, created_at);

CREATE TABLE IF NOT EXISTS stats_snapshots (
  rev TEXT NOT NULL, taken_at TEXT NOT NULL, scope TEXT NOT NULL, scope_key TEXT NOT NULL,
  metrics BLOB NOT NULL,                         -- zlib-compressed JSON (ADR-42)
  PRIMARY KEY (rev, scope, scope_key)
);
CREATE INDEX IF NOT EXISTS stats_snapshots_by_time ON stats_snapshots(scope, scope_key, taken_at);  -- trends
