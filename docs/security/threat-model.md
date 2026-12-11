# Threat model (Phase 0)

Code-Ithax runs on a developer's machine, reads their code, and can run their tests. The main risks are
other software on the same machine or web pages in the browser reaching the server, and repository
content running code the user did not expect.

## Assets

- Source code and notes (`state.db`), the session token, LLM API keys (keychain, Phase 5).
- The ability to run project code (tests, builds, block runs).

## Trust boundaries and controls

| Threat | Control | Where | Test |
|---|---|---|---|
| A web page calls the local API (CSRF, DNS rebinding) | Bind 127.0.0.1; Host must be loopback with our port; Origin must be our own; token on every request | `api/app.py` | `test_bad_host_rejected`, `test_foreign_origin_rejected`, `test_token_required` |
| Another local user reads the token | Discovery file in a 0700 runtime folder, file mode 0600 | `core/paths.py`, `cli.py` | manual (Phase 1 adds a test) |
| Token leaks from the URL (history, referrer) | `/launch?token=` moves it into an HttpOnly SameSite=Strict cookie and redirects | `api/app.py` | `test_launch_moves_token_into_cookie` |
| Opening a folder runs its code (conftest.py, vitest config, .pth files, build scripts) | Workspace trust: untrusted means structural indexing only | `core/trust.py`, `Workspace.require_trust` | `test_untrusted_workspace_blocks_code_runs` |
| Project code reads secrets from our environment | Child processes get an environment allowlist | `runner/limits.py` | `test_limits_env_allowlist` |
| The server starts a program chosen by a repository, a page or an agent (open in editor) | Only the CLI sets the command (`~/.codeithax/editor.json`); no shell; absolute `PATH` entries only; batch programs refuse cmd metacharacters; environment allow-list; home folder as working folder; only indexed files under the root (ADR-30) | `runner/editor.py`, `services/editor.py`, `core/editor_config.py` | `tests/unit/test_editor.py` |
| Runaway tests (fork bombs, memory) | Process-tree kill, RSS cap, timeouts. Not a sandbox (ADR-24) | `runner/limits.py` | `test_limits_timeout_kills_tree` |
| Two processes write one database | Owner lock per workspace; stdio MCP is a proxy | `services/workspaces.py` | `test_owner_lock_is_exclusive` |
| Secrets end up in logs or LLM prompts | Redaction filter on every log handler; same patterns for LLM payloads (Phase 5) | `core/logging.py` | `test_logs_are_json_and_redacted` |
| An agent over MCP does something unexpected | Agent jobs are tagged `started_by=agent`; tools that run code follow the folder's agent policy (allow, ask by default, deny), set only by `codeithax policy`; under ask the user allows each call over REST, which no MCP tool reaches; outcomes logged in `agent_activity` (ADR-37). A process holding the session token can still call REST directly: splitting the UI and agent tokens is a Phase 3 review item | `runner/jobs.py`, `core/policy.py`, `services/approvals.py` | `test_mcp_tools_local`, `tests/unit/test_coverage_job.py::test_agent_test_runs_follow_the_folder_policy`, `tests/unit/test_policy.py` |
| An agent re-blesses a golden or weakens the schema to pass CI | Codex (or a Claude review standing in when Codex is unavailable) reviews every PR against AGENTS.md "Code Review Rules" (goldens worked out from the fixture source); humans own `.github/` and `AGENTS.md` (ADR-26) | `AGENTS.md`, `.github/CODEOWNERS` | `tests/integration/test_ts_golden.py` |
| Malicious file crashes the parser | Adapters never raise; one bad file is logged and skipped; 2 MB file cap | `index/indexer.py` | Phase 1 fuzz test |

## Not covered yet

- File-system or network isolation for project code (needs OS sandboxing; out of scope for 1.0).
- Signed releases and dependency pinning audit (Phase 6, release hygiene).
- MCP approvals UI (the prompt; the policy and REST answers are in, ADR-37); separate UI and agent tokens (Phase 3).
