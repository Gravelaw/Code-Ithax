# Traceability

Each row links a requirement ID to the code and tests that cover it. `scripts/check_traceability.py`
fails CI when a row names a test that does not exist. Status: done, partial, planned.

IDs are the spec's (`docs/product/spec.md`). A row whose ID says `(arch)` covers architecture work
that has no requirement ID of its own; the section it comes from is named. Requirements not listed have
no code yet.

| Requirement | Status | Code | Tests |
|---|---|---|---|
| IDX-02 Extract symbols (Python so far), including definitions inside every clause of try, if, for, while and match | partial | `lang/python/adapter.py` | `tests/integration/test_python_golden.py::test_py_small_golden`, `tests/unit/test_integrity.py::test_definitions_in_every_clause_are_extracted` |
| IDX-06 Re-index saved files within 1 s (file watcher, `.gitignore` at any depth); unchanged files skipped by size, time and hash; a cancelled run removes nothing; reads during a run see the last commit | partial (no progress job for branch switches yet) | `index/watcher.py`, `index/ignore.py`, `index/indexer.py`, `services/core.py`, `store/repo.py`, `store/db.py` | `tests/unit/test_store.py::test_unchanged_files_are_skipped`, `tests/unit/test_integrity.py::test_cancelled_index_keeps_files_it_did_not_reach`, `tests/unit/test_integrity.py::test_rollback_forgets_interned_strings`, `tests/unit/test_incremental.py`, `tests/unit/test_reads.py`, `tests/unit/test_watcher.py` |
| NFR-01 Index speed: full index linear in file count, one changed file refreshes only its edges (benchmark script; no CI budget yet) | partial | `store/repo.py`, `index/indexer.py`, `scripts/bench_index.py` | `tests/unit/test_incremental.py::test_one_changed_file_refreshes_only_its_edges`, `tests/unit/test_incremental.py::test_unchanged_files_are_not_read_again` |
| IDX-05 Resolver and confidence on every edge | done | `store/repo.py` | `tests/unit/test_store.py::test_search_get_and_edges` |
| IDX-03 Edges (contains, calls, inherits, imports) resolved through imports, correct after incremental updates | partial | `store/repo.py`, `index/resolver.py` | `tests/unit/test_store.py::test_incremental_equals_full`, `tests/unit/test_imports.py::test_every_import_form_resolves` |
| IDX-09 Index status per file: fresh, stale, failed or skipped, with the parser error | done | `index/indexer.py`, `services/core.py`, `api/app.py`, `mcp/server.py` | `tests/unit/test_file_status.py`, `tests/integration/test_api.py::test_file_status` |
| IDX-01 Index a folder, respecting .gitignore and skipping build folders | partial | `index/indexer.py` | `tests/unit/test_store.py::test_gitignore_respected` |
| IDX-04 Stable symbol IDs | done | `core/ids.py` | `tests/unit/test_ids.py` |
| NAV-01 Symbol search by name, qualified name, kind and language (service, REST, WebSocket, MCP; Explorer search with kind and language facets) | done | `store/repo.py`, `services/core.py`, `api/app.py`, `mcp/server.py`, `web/packages/app/src/screens/explorer/SymbolSearch.tsx` | `tests/unit/test_store.py::test_docstring_search`, `tests/unit/test_search.py`, `tests/integration/test_api.py::test_search_symbol_and_edges`, `web/packages/app/src/screens/explorer/Explorer.test.tsx` (Vitest) |
| NAV-02 Go to definition and find references: inspector Code tab shows the symbol's source (REST `/source`, WebSocket and MCP `file_source`), Relations lists callers, callees and references with confidence and resolver, each opening that symbol | partial | `services/core.py`, `api/app.py`, `mcp/server.py`, `web/packages/app/src/screens/explorer/SymbolInspector.tsx` | `tests/unit/test_source.py`, `tests/integration/test_api.py::test_source_and_typed_schema`, `web/packages/app/src/screens/explorer/Explorer.test.tsx` (Vitest) |
| (arch) Typed REST responses, so the generated TypeScript client is typed (architecture: API contract) | done | `api/models.py`, `api/app.py` | `tests/integration/test_api.py::test_source_and_typed_schema` |
| (arch) MCP tools for agents (spec: MCP tools section) | partial | `mcp/server.py` | `tests/integration/test_api.py::test_mcp_tools_local` |
| (arch) REST API with problem-details errors (ADR-23) | done | `api/app.py` | `tests/integration/test_api.py::test_errors_are_problem_details` |
| (arch) Job runner: jobs never left queued or running after a stop (build plan, Phase 0) | done | `runner/jobs.py`, `services/workspaces.py` | `tests/unit/test_integrity.py::test_shutdown_records_jobs_that_never_started`, `tests/unit/test_integrity.py::test_jobs_left_by_a_stopped_server_are_marked_failed` |
| (arch) WebSocket protocol (ADR-19) | done | `api/app.py`, `core/events.py` | `tests/integration/test_api.py::test_websocket_hello_request_and_events` |
| (arch) Frontend workspace (architecture: Frontend; G0): pnpm workspace, tokens.css from tokens.json, API client generated from OpenAPI, server serves the built app with deep links. Three-pane shell next | partial | `web/`, `api/app.py`, `scripts/export_openapi.py`, `scripts/check_web.sh` | `tests/integration/test_api.py::test_serves_web_app_with_deep_links`, `tests/unit/test_openapi.py::test_committed_openapi_schema_is_current`, `tests/unit/test_licenses.py::test_web_licence_policy` |
| (arch) Frontend shell (architecture: Frontend; G0): three panes, Paper/Ink/system theme, command palette, routes with deep links, sign-in and offline states | partial | `web/packages/app/src/shell/`, `web/packages/app/src/router.tsx`, `web/packages/app/src/theme.ts` | `web/packages/app/src/App.test.tsx` (Vitest, `scripts/check_web.sh`) |
| VIEW-03 Tree view: folder, file, class, function in the Explorer rail; symbols load when a file opens (virtualised large trees and inner blocks still to do) | partial | `web/packages/app/src/screens/explorer/FileTree.tsx` | `web/packages/app/src/screens/explorer/Explorer.test.tsx` (Vitest) |
| NFR-07 Notes never lost on upgrade | partial | `store/db.py` | `tests/unit/test_store.py::test_state_migration_backs_up_first` |
| NFR-08 Local-only, authenticated API | done | `api/app.py` | `tests/integration/test_api.py::test_token_required` |
| NFR-08 Security: workspace trust before running code (ADR-18) | done | `core/trust.py` | `tests/unit/test_core.py::test_untrusted_workspace_blocks_code_runs` |
| NFR-10 Compatibility: doctor checks Python and SQLite | done | `cli.py` | `tests/unit/test_core.py::test_doctor_and_cli` |
| NFR-16 Visual comfort: design tokens meet 4.5:1 for text and 3:1 for controls, edges, chart marks and focus ring (tokens v2; UI comes with the shell) | partial | `design/system/tokens.json`, `scripts/check_tokens.py` | `tests/unit/test_tokens.py::test_tokens_meet_contrast_rules` |
