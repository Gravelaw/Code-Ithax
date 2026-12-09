# Traceability

Each row links a requirement ID to the code and tests that cover it. `scripts/check_traceability.py`
fails CI when a row names a test that does not exist. Status: done, partial, planned.

NFR IDs are the spec's. Rows marked `P0-` are Phase 0 items not yet mapped to a spec ID; mapping them
(and filling the gaps the planner listed, e.g. IDX-08/09, VIEW-05/07/09) is the first Phase 1 task.

| Requirement | Status | Code | Tests |
|---|---|---|---|
| P0-01 Parse Python files into symbols | partial | `lang/python/adapter.py` | `tests/integration/test_python_golden.py::test_py_small_golden` |
| P0-02 Incremental re-index by content hash | done | `index/indexer.py` | `tests/unit/test_store.py::test_unchanged_files_are_skipped` |
| P0-03 Edges carry resolver and confidence | done | `store/repo.py` | `tests/unit/test_store.py::test_search_get_and_edges` |
| P0-04 Incremental equals full index | done | `store/repo.py` | `tests/unit/test_store.py::test_incremental_equals_full` |
| P0-05 Respect .gitignore | done | `index/indexer.py` | `tests/unit/test_store.py::test_gitignore_respected` |
| P0-06 Stable symbol IDs with escaping | done | `core/ids.py` | `tests/unit/test_ids.py` |
| P0-07 Symbol search by name and docstring | done | `store/repo.py` | `tests/unit/test_store.py::test_docstring_search` |
| P0-08 Agents can search and read symbols | partial | `mcp/server.py` | `tests/integration/test_api.py::test_mcp_tools_local` |
| P0-09 REST with problem-details errors | done | `api/app.py` | `tests/integration/test_api.py::test_errors_are_problem_details` |
| P0-10 WebSocket hello, requests, events with seq/since | done | `api/app.py`, `core/events.py` | `tests/integration/test_api.py::test_websocket_hello_request_and_events` |
| NFR-07 Notes never lost on upgrade | partial | `store/db.py` | `tests/unit/test_store.py::test_state_migration_backs_up_first` |
| NFR-08 Local-only, authenticated API | done | `api/app.py` | `tests/integration/test_api.py::test_token_required` |
| NFR-16 Workspace trust before running code | done | `core/trust.py` | `tests/unit/test_core.py::test_untrusted_workspace_blocks_code_runs` |
| P0-11 Doctor checks the environment | done | `cli.py` | `tests/unit/test_core.py::test_doctor_and_cli` |
