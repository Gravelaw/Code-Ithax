# Pre-development assessment (2026-12-09)

Before Phase 0 started, seven independent reviewer agents assessed the spec, architecture, build plan,
mockups and design system, each from one role. Every reviewer returned **ready with conditions**; none
returned "not ready". This file records what they found and where each finding went. It is a summary,
not the reviewers' full text.

| Role | Verdict | Blocking findings |
|---|---|---|
| Principal solutions architect | Ready with conditions | Store split, edge evidence, process topology, ID collisions and encoding, licence allowlist, trust and threat model, two-way WebSocket |
| Principal engineer | Ready with conditions | Resolved references not stored (no re-resolution on rename or delete); no workspace-trust gate; symbol ID collisions; WAL and multi-process ownership |
| Planner | Ready with conditions | No agent workflow (task size, requirement IDs, handoff notes) |
| Designer | Ready with conditions | VIEW-06 edge styles conflict; call tree, test map, flows, error-path overlay, filter bar and block runner not designed |
| Frontend designer | Ready with conditions | None blocking; a set of build decisions (below) |
| Product owner | Ready with conditions | No success metrics; no early users before 1.0 |
| User journey | Ready with conditions | First-run states; MCP approvals queue |

## Where the findings went

**Fixed in Phase 0 (code and ADRs in this repository):**

- Two stores, disposable `index.db` and durable `state.db` with backup before migration: ADR-13.
- Edge evidence and a `refs` table, so edges are derived from stored references and incremental
  indexing equals a full re-index: ADR-14, ADR-22.
- One server per user, an owner lock per workspace, stdio MCP as a proxy, indexes outside the repo,
  WAL checkpoints: ADR-15 and its addendum.
- Symbol ID grammar with escaping and `~N` collisions: ADR-16.
- Licence allowlist with listed exceptions, checked in CI: ADR-17.
- Workspace trust and the threat model: ADR-18, `docs/security/threat-model.md`.
- Two-way WebSocket with hello, request/response and event `seq`/`since`: ADR-19.
- Per-language grammar wheels instead of a pack that downloads grammars at run time: ADR-20.
- Logging (JSON, never stdout) and shared error codes: ADR-23.
- Resource limits described as limits, not a sandbox: ADR-24.
- `codeithax doctor` checks the SQLite version and FTS5.
- Agent workflow: `AGENTS.md` (one task per PR, requirement IDs, handoff notes), CODEOWNERS,
  `docs/traceability.md` with a CI check, and role-review agents for protected files: ADR-25.

**Recorded for later phases:**

- Design gaps (VIEW-06, edge contrast of at least 3:1, first-run and empty states, call tree, test
  map, flows, error overlay, filter bar, block runner, MCP approvals queue, LLM send confirmation):
  `docs/design-backlog.md`.
- Frontend build decisions (token pipeline, Sigma for the project level and Cytoscape with ELK in a
  worker for file and function levels, a `DataPort` interface, React Aria components, TanStack Router,
  self-hosted fonts, Playwright performance suite): `docs/design-backlog.md`.
- Principal engineer, still open: Jedi in a worker process, import-linter for layering, benchmark gates
  on a dedicated runner, a formal C++ ID rule for declarations, definitions and specialisations.

**Not yet written back into the planning documents** (`docs/product/`): success metrics and early
design partners (product owner), the NFR-to-gate mapping and phase reordering (planner), the VIEW-06
decision, and the scope changes the product owner proposed.
