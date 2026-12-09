# Working on Code-Ithax (for agents and people)

Code-Ithax is built mostly by AI agents, in phases with gates (see the Build Plan doc). These rules keep
that safe to review.

## The loop

1. Take one task. A task maps to requirement IDs (e.g. `IDX-02`, `NFR-07`) from the spec.
2. One task per pull request, about 400 changed lines or fewer (tests and fixtures excluded).
3. Name the requirement IDs in the PR title or body, and update `docs/traceability.md`.
4. End the PR body with a handoff note: what is done, what is not, what the next task needs to know.
5. `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest` must pass.

## Layering (enforced by ruff TID251 and review)

- Only `codeithax.store` runs SQL. Only `codeithax.services` is called by `api/` and `mcp/`.
- Adapters (`lang/`, `tests_sub/`, `precise/`) return facts and never import `api/`, `mcp/` or `store/`.
- Nothing writes to stdout except CLI output that a person asked for. Use `core.logging`.

## Hard rules

- **Goldens and fixtures need a human.** Files under `tests/fixtures/` and `*.expected.json` are owned by
  CODEOWNERS. Never re-bless a golden to make a test pass; explain the change and let a person approve it.
- **Clean room.** Do not copy code from other code-intelligence projects (GPL or otherwise). Read docs,
  not source, and never paste code from a repository whose licence is not on the allowlist.
- **Licences.** New dependencies must pass `scripts/check_licenses.py`. Exceptions are listed there with
  a reason (ADR-17).
- **Trust.** Anything that runs project code (tests, builds, env probing, block runs) must call
  `Workspace.require_trust` first (ADR-18).
- **Schema.** `index.db` is disposable: bump `INDEX_SCHEMA_VERSION` and it is rebuilt. `state.db` holds
  user data: add a forward-only migration to `STATE_MIGRATIONS`; it is backed up first.
- **Symbol IDs** are frozen at G0. Changing their format needs an ADR.

## Commands

```bash
uv sync                      # Python 3.12+; uv-managed Python recommended (SQLite >= 3.43)
uv run pytest                # all tests
uv run codeithax doctor      # environment check
uv run codeithax index PATH  # one-shot index, prints counts
uv run codeithax serve --open PATH
```
