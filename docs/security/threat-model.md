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
| A web page calls the local API (CSRF, DNS rebinding) | Bind 127.0.0.1; Host must be loopback with our port; Origin must be our own (any other origin, `null` included, cannot change anything); token on every request | `api/app.py` | `test_bad_host_rejected`, `test_foreign_origin_rejected`, `test_token_required`, `test_a_foreign_origin_cannot_change_anything` |
| A page frames ours to trick clicks (clickjacking) | Every response sends `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'` and `nosniff` | `api/app.py` | `test_no_page_may_frame_ours` |
| Another local user reads the token | Discovery file in a 0700 runtime folder, file mode 0600 | `core/paths.py`, `cli.py` | manual (Phase 1 adds a test) |
| Token leaks from the URL (history, referrer) | `/launch?token=` moves it into an HttpOnly SameSite=Strict cookie and redirects | `api/app.py` | `test_launch_moves_token_into_cookie` |
| Opening a folder runs its code (conftest.py, vitest config, .pth files, build scripts) | Workspace trust: untrusted means structural indexing only; trust settings are read nearest first, so a folder marked untrusted inside a trusted one stays untrusted | `core/trust.py`, `Workspace.require_trust` | `test_untrusted_workspace_blocks_code_runs`, `test_a_folder_revoked_inside_a_trusted_one_stays_untrusted` |
| Code of an untrusted folder goes to a model (summaries, error explanations, call suggestions) | LLM requests need a trusted workspace, checked again when the job starts (ADR-18 addendum) | `services/core.py` | `tests/unit/test_llm.py::test_llm_requests_need_a_trusted_workspace` |
| Project code reads secrets from our environment | Child processes get an environment allowlist | `runner/limits.py` | `test_limits_env_allowlist` |
| The server starts a program chosen by a repository, a page or an agent (open in editor) | Only the CLI sets the command (`~/.codeithax/editor.json`); no shell; absolute `PATH` entries only; batch programs refuse cmd metacharacters; environment allow-list; home folder as working folder; only indexed files under the root (ADR-30) | `runner/editor.py`, `services/editor.py`, `core/editor_config.py` | `tests/unit/test_editor.py` |
| Runaway tests (fork bombs, memory) | Process-tree kill, RSS cap, timeouts; when a run ends every process carrying its `CODEITHAX_RUN_ID` marker is killed, so a double-forked daemon does not outlive it. Not a sandbox (ADR-24) | `runner/limits.py` | `tests/unit/test_core.py::test_limits_timeout_kills_tree`, `tests/unit/test_core.py::test_a_daemon_that_left_the_tree_does_not_outlive_the_run` |
| Reading git history runs a program the repository names (lazy fetch of a partial clone, `uploadpack`, `sshCommand`, a planted `git`), with no trust needed | libgit2 first; the `git` program fallback runs by absolute path from PATH's absolute entries, with no system or global config, every transport off (`GIT_ALLOW_PROTOCOL=none`, remote helpers included) and program-running settings off; `codeithax mcp` starts the server in the home folder; an older git refuses a partial clone, also one declared in an included config (ADR-38) | `history/source.py` | `tests/unit/test_history.py::test_reading_a_partial_clone_never_reaches_its_remote`, `tests/unit/test_history.py::test_a_promisor_remote_in_an_included_config_is_seen`, `tests/unit/test_history.py::test_a_git_program_in_the_workspace_is_never_run`, `tests/unit/test_history.py::test_the_git_program_runs_no_program_the_repository_names`, `tests/unit/test_core.py::test_the_mcp_proxy_starts_its_server_in_the_home_folder` |
| Two processes write one database | Owner lock per workspace; stdio MCP is a proxy | `services/workspaces.py` | `test_owner_lock_is_exclusive` |
| Secrets end up in logs or LLM prompts | Redaction filter on every log handler; the same patterns over every string of an LLM payload (summaries, error explanations, call suggestions), a keyword also inside a longer name (`AWS_SECRET_ACCESS_KEY`) | `core/logging.py`, `services/summaries.py`, `services/explain.py`, `services/call_suggest.py` | `test_logs_are_json_and_redacted`, `tests/unit/test_summaries.py::test_secrets_never_reach_the_summary_prompt` |
| An agent over MCP does something unexpected | Agent jobs are tagged `started_by=agent`; tools that run code follow the folder's agent policy (allow, ask by default, deny), set only by `codeithax policy`; under ask the user allows each call over REST, which no MCP tool reaches: the stdio proxy checks and percent-encodes every value it puts in a REST path (workspace, job and error ids), so an agent cannot steer a tool's request to the approvals or block-run routes; outcomes logged in `agent_activity` (ADR-37). A process holding the session token can still call REST directly: splitting the UI and agent tokens is a Phase 3 review item | `runner/jobs.py`, `core/policy.py`, `services/approvals.py`, `mcp/server.py` | `tests/integration/test_api.py::test_the_stdio_proxy_keeps_agent_values_out_of_the_route`, `test_mcp_tools_local`, `tests/unit/test_coverage_job.py::test_agent_test_runs_follow_the_folder_policy`, `tests/unit/test_policy.py` |
| An agent re-blesses a golden or weakens the schema to pass CI | A Claude review (ADR-26 addendum 2; it replaced Codex) reviews every PR against AGENTS.md "Code Review Rules" (goldens worked out from the fixture source); humans own `.github/` and `AGENTS.md` (ADR-26) | `AGENTS.md`, `.github/CODEOWNERS` | `tests/integration/test_ts_golden.py` |
| Malicious file crashes the parser | Adapters never raise; one bad file is logged and skipped; 2 MB file cap | `index/indexer.py` | Phase 1 fuzz test |

## Not covered yet

- File-system or network isolation for project code (needs OS sandboxing; out of scope for 1.0).
- Signed releases and dependency pinning audit (Phase 6, release hygiene).
- MCP approvals UI (the prompt; the policy and REST answers are in, ADR-37); separate UI and agent tokens (Phase 3).
