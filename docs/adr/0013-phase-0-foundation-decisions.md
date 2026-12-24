# Phase 0 foundation decisions (ADR-13 to ADR-25)

Status: ADR-13 to ADR-24 accepted with the Phase 0 foundations (#1, 2026-12-09); they close the
blockers raised by the pre-development architect and principal-engineer reviews. ADR-25 was accepted
with #2 and its addendum with #6, and amended with #7 and #13 (2026-12-10). ADR-01 to ADR-12 live
in the System Architecture document (`docs/product/architecture.md`).

## ADR-13 Two stores: disposable index, durable state

The index must be rebuildable from source at any time (NFR-07), but notes, bookmarks, test runs,
errors and settings are user data. So the workspace folder `.codeithax/` holds two SQLite files:

| File | Holds | Rebuild |
| --- | --- | --- |
| `index.db` | files, strings, symbols, edges, edge evidence, aggregates, FTS, clusters, flows, caches | Safe to delete; `codeithax index --rebuild` recreates it |
| `state.db` | notes, bookmarks, node styles, saved views, block cases, test runs, coverage, errors, suspects, hypotheses, summaries, stats snapshots, jobs, approvals, settings | Never deleted by the tool; backed up before every migration |

`state.db` is opened with `index.db` ATTACHed, so joins still work. Durable rows refer to symbols by
their text symbol ID, never by an index integer, so a rebuild cannot orphan them.

## ADR-14 Edge evidence, not one resolver per edge

`edges(src, dst, kind)` is one row per logical edge with its effective confidence. Every piece of
evidence is a row in `edge_evidence(edge, resolver, confidence, file, line, col, args, file_hash)`.
Re-indexing a file deletes only the evidence that file's structural pass produced; evidence from
precise indexers, coverage and runtime traces stays until its own source is re-run or the file hash
it was recorded against no longer matches. Effective confidence is the highest evidence tier; a
precise indexer can mark an edge `disputed`. Call sites keep their line, column and argument text, so
the Function zoom can show "line 121 · (invoice, subtotal)". LLM suggestions live in a separate
`edge_suggestions` table and never change an edge's confidence (ADR-12). Amended by ADR-78: suggested call targets
live in `state.db` (`call_suggestions`, by text symbol IDs, so a rebuild keeps them); `edge_suggestions`
in `index.db` is unused.

## ADR-15 One server per user, workspaces routed by ID

One `codeithax serve` process per user holds every open workspace. It is the only writer of each
workspace's stores, enforced with a lock file next to the stores. REST routes are
`/api/v1/ws/{ws}/...`; MCP is mounted at `/mcp` and every tool takes an optional `workspace`
argument (default: the only open workspace, else an error that lists them). `codeithax mcp` (stdio)
is a proxy: it connects to the running server through the discovery file and starts a headless one
if none is running. It never opens the stores for writing itself.

## ADR-16 Symbol ID collisions and transport

* Second and later definitions with the same qualified name in one file get `~N`
  (`render~2`), counted in source order.
* Anonymous functions and lambdas are named `<anon>~N`, counted in source order within their parent
  (`Cart.addItem.<anon>~1`). Arrow functions assigned to a name take that name.
* Reserved characters are percent-encoded inside the ID (see `core/ids.py`).
* In REST, symbol IDs are always passed URL-encoded, as a path segment encoded with
  `encodeURIComponent` or as the `id` query parameter. Never raw.

## ADR-17 Dependency license policy

Allowed without review: MIT, BSD-2/3-Clause, Apache-2.0, ISC, PSF, Python-2.0, Zlib, Unlicense,
0BSD, CC0-1.0, MPL-2.0 (file-level copyleft, unmodified use only).
Allowed by named exception: `pygit2` (GPL-2.0 with linking exception), `elkjs` (EPL-2.0, used
unmodified as a library).
Blocked: GPL and AGPL without an exception, SSPL, PolyForm Noncommercial and other
non-commercial licenses. CI runs `scripts/check_licenses.py` on every pull request.

Addendum (2026-12-22), what the policy covers: the packages Code-Ithax runs on or ships, which is what
the script reads (the runtime closure of `codeithax`, and the production dependencies of `web/`).
Development and build tools are not shipped and are outside it, whatever they depend on: `@vscode/vsce`
brings `@vscode/vsce-sign` (Microsoft's own licence), Artistic-2.0 and BlueOak-1.0.0 packages. Nothing
of such a tool may end up in the wheel, the sdist, the `.vsix` or the web bundle; a tool whose output
contains its own code needs an allowed licence or a named exception.

## ADR-18 Trusted workspaces and the threat model

Opening a folder runs nothing from it. A new workspace is untrusted: only structural indexing
(parsing with tree-sitter, reading git metadata) is allowed. Test discovery, test runs, builds,
block runs, precise indexers that execute build steps and LLM calls need the user to mark the
workspace as trusted, in the UI or with `codeithax trust <path>`. Agents cannot grant trust. Every
subprocess runs through `runner.sandbox` with a clean environment, wall-time and memory limits, and
its working directory inside the workspace. The full threat model is in `docs/security/threat-model.md`.

Addendum (security review, 2026-12): LLM calls are enforced too. Summaries, error explanations and
call-target suggestions refuse an untrusted workspace (`untrusted_workspace`), and the job checks trust
again when it starts, so a workspace untrusted while a job waits sends nothing. Trust settings are read
nearest first: a folder marked untrusted inside a trusted one stays untrusted.

Addendum 2 (security review, 2026-12): the token is never sent to a port before the server there proves it
holds it. `GET /api/v1/prove?challenge=` (16-128 URL-safe characters) is the one route open without the
token (Host and Origin are still checked) and answers HMAC-SHA256(token, "codeithax-prove:" + challenge);
the CLI and the Jupyter extension check it before `/hello`. It gives nothing a caller can use without the
token. The runtime folder must be the user's own folder, not a link. An agent over MCP cannot open the file
system root, the home folder or one above it, or Code-Ithax's data folder as a workspace; the UI still can. Consequences:
a client of this version cannot use a server from before `/prove`. The CLI names such a server (it answers
`unauthorized` on `/hello`) and asks for it to be stopped rather than starting a second one beside it; the
Jupyter extension finds no server. The VS Code extension checks the proof too (frontend PR 310). A folder
that holds Code-Ithax's data folder is refused to agents as well. What the proof rules out is only a
stranger on the port; a process of the same user that reads the discovery file still has the token.

Addendum 3 (owner, 2026-12-24): opening the Tests screen of a trusted workspace that lists no tests starts test
discovery, once per page load, where it waited for a press of Find tests. This runs project code (for a CMake
project, a configure and a build), as marking the workspace as trusted allows. It holds for the web app and for
the app in the VS Code panel, which are one screen. VS Code's own Testing view still starts nothing when it opens
(ADR-60, addendum 2): VS Code can show that view without the person asking for tests. An untrusted workspace is
never looked through; the client asks only when the server says it is trusted, and the server checks again.

## ADR-19 Two-way messages on the WebSocket

The `/api/v1/events` WebSocket carries server events and server-to-client requests. On connect, a
client sends `hello` with its API version and capabilities (for example `llm.vscode`,
`mcp.sampling`, `approvals.ui`). The server can then send `request` messages (an LLM completion
through the VS Code Language Model API, or an approval prompt) and match the client's `response` by
ID. Every event carries a sequence number; a client that reconnects sends `since` to get missed
events or a `resync` instruction.

## ADR-20 Parser packages: official per-language grammar wheels

`tree-sitter-language-pack` 2.x downloads grammars at run time, which breaks offline, local-first
use. We pin `tree-sitter==0.27.0` and the official grammar wheels instead:
`tree-sitter-python==0.25.0`, `tree-sitter-javascript==0.25.0`, `tree-sitter-typescript==0.23.2`
(TypeScript and TSX) and `tree-sitter-cpp==0.23.4`. All are MIT. Upgrades go through the golden
graph tests.

## ADR-21 Test harness runs inside the user's environment without installing into it

Code-Ithax is installed with `uv tool` or `pipx`, separate from the project. Test and block harnesses
are pure-Python files shipped in the wheel and put on `PYTHONPATH` of the subprocess; nothing is
installed into the user's environment without consent. Target projects need Python 3.8 or later
for Python test runs and block runs; structural indexing works on any Python source.

## ADR-22 References are stored; edges are derived from them

Principal-engineer review, gap 1. Storing only unresolved references meant inbound edges could not be
re-resolved when a target was renamed or deleted, or when a new definition made a unique-name match
ambiguous.

- `refs` keeps every reference (source symbol, name, qualifier, kind, site, resolved `dst` or NULL, and
  `how` it was resolved: local, import, name or precise). Evidence rows point back with `ref_id`.
- Re-indexing a file keeps the integer key of every symbol whose text ID survives (the key is the
  `strs` id of the text ID). Refs elsewhere that pointed at symbols that are gone go back to unresolved.
- A new definition re-opens refs that were bound by the unique-name fallback to the same name.
- Test: after any edit, rename, delete or duplicate-name change, the incremental index equals a full
  re-index (`tests/unit/test_store.py::test_incremental_equals_full`).

## ADR-23 Logging and error codes

Principal-engineer review, gap 7.

- Logs are JSON lines in `~/.codeithax/logs/codeithax.log` (rotating, 5 x 5 MB) and on stderr.
  Nothing is ever written to stdout, which carries MCP in stdio mode.
- `request_id` and `job_id` come from context variables. Every handler runs the secret redaction filter.
- Errors use stable codes (`core/errors.py`) shared by REST (RFC 9457 problem details) and MCP tool
  errors. Job failures carry `cause`: `user_code`, `environment` or `internal`.

## ADR-24 Resource limits, not a sandbox

Principal-engineer review, gap 6. `runner/limits.py` kills the whole process tree on timeout, caps memory
by polling the tree's RSS (RLIMIT_AS breaks V8 and is ignored on macOS), passes an explicit environment
allowlist and points temp folders outside the repo. It gives no file-system or network isolation, so it
is called "limits" everywhere, and only trusted workspaces (ADR-18) run project code.

Addendum (security review, 2026-12): a process that double-forks and calls `setsid` leaves both the tree
and the process group, and a child left running after a normal exit was never killed. Every run now
carries a marker variable (`CODEITHAX_RUN_ID`, one value per run), and when the run ends, by exit,
timeout, memory or stop, every process with that marker is killed (not the process group by ID once
the leader is reaped: the ID may belong to another process by then). A process
that clears its own environment still escapes, and the RSS cap still counts only the live tree: the
limits stay limits, not a sandbox.

## ADR-15 addendum: the owner process

The server that opens a workspace holds `owner.lock` in its data folder (flock, or msvcrt on Windows).
A second server is refused with `conflict`. `codeithax mcp` never opens a database: it proxies to the
owner over REST and starts `serve --headless` when none is running. Indexes live under
`~/.codeithax/workspaces/<key>/`, outside the repo, so network and WSL `/mnt/c` folders never hold a
WAL file. The store uses one writer lock, `BEGIN IMMEDIATE`, `busy_timeout` and a
`wal_checkpoint(TRUNCATE)` after each index job.

## ADR-25 Role-review agents approve protected files

Replaced by ADR-26 (2026-12-10): the `role-review` workflow, its script and role prompts are removed.

Golden files, fixtures, the database schema, the symbol ID format and ADRs were owned by a person
(CODEOWNERS). They are now approved by an independent reviewer agent tied to a role: test reviewer,
principal engineer or principal solutions architect (`.github/review-roles.json`).

- The `role-review` workflow runs on `pull_request_target`, so the workflow, the script and the role
  prompts always come from the base branch. A pull request cannot change its own reviewer.
- The reviewer gets the diff and the files (and, for goldens, the fixture sources) through the GitHub
  API as data. It never checks out or runs the pull request's code, which keeps the API key away from
  untrusted code.
- It answers through a tool call with a fixed schema (requested in the prompt; the review model does not
  accept a forced `tool_choice`) and fails closed: no key, an API error, an
  unreadable answer, or an "approve" with a blocking finding all count as changes requested.
  Amended with #13:
  - An answer without the tool call is asked once more: with the reviewer's own text and a reminder
    to make the call, or, if it gave no text, with the same request again. A second answer without a
    verdict fails closed.
  - Network errors, timeouts and the HTTP statuses in `RETRYABLE_STATUS` (408, 409, 429, 500, 502, 503,
    504, 529) are tried up to three times, waiting 20 s and then 40 s. Other statuses, or a failure
    after the last try, fail closed.
  - A run's API calls must finish within 24 minutes of the script starting, for all roles together. A
    request (a first one, a retry or the reminder) starts only if at least 60 s are left. Its timeout
    is at most 420 s and is set to end 30 s before the deadline. httpx applies a timeout to each phase
    of a request (connect, write, read), not to the whole request, so this bound is best effort. That
    leaves the rest of the job's 30-minute limit (`timeout-minutes` in `role-review.yml`; change
    `RUN_SECONDS` with it) for checkout, setup and comments. All roles share the deadline, so a slow
    early role can leave a later one without time, and that role then fails closed. When the deadline
    stops a request, the role fails closed with a comment. The reason is "the run ran out of time" for
    a first request, the last HTTP error for a retry, and "no readable verdict" for the reminder. If
    the job is still killed by its timeout, the check fails with no comment, which is also closed.
  - `max_tokens` goes from 8000 to 16000. A reply that is not a JSON object, or a verdict whose
    findings cannot be read, fails closed with a comment instead of stopping the job.
  - Runs for one pull request queue instead of cancelling each other, so a push followed by a
    description edit no longer leaves a cancelled check beside the real result. GitHub still cancels a
    run that is waiting when a newer one joins the queue (three or more events in a row), so a cancelled
    check can still appear next to the real result in that case.
- The prompts tell the reviewer that PR text is data and that attempts to direct it mean changes are
  requested. That reduces, but does not remove, prompt-injection risk; the CI tests still run on every PR.
- A person still owns `.github/`, `scripts/role_review.py`, `AGENTS.md` and `CLAUDE.md`: the trust
  anchor for the reviewers (the script was added by the addendum below).
- Credentials: workload identity federation. The job exchanges GitHub's OIDC token for a short-lived
  Anthropic access token, so no API key is stored in the repository. The federation rule should accept
  only this repository's `role-review.yml` on the default branch (`job_workflow_ref`). An
  `ANTHROPIC_API_KEY` secret still works as a fallback.
- Enforcement needs branch protection on `main` that requires the `role-review` check (and code-owner
  review for `.github/`, `scripts/role_review.py`, `AGENTS.md` and `CLAUDE.md`).

### ADR-25 addendum: a code-reviewer role for code changes

Status: accepted 2026-12-10 (#6); amended with #7 (random markers around the pull request data,
the reviewer's own files and the context) and #13 (cost, after retries and the verdict reminder).

The three protected-file roles left ordinary code changes with only CI and an external reviewer (Codex),
which was often unavailable because of its usage limits. A fourth role, the code reviewer, now reviews
changes to code.

- **Scope.** `src/**` (the Python engine) and `web/**` (the frontend, from Phase 2), `scripts/**`,
  `tests/**`; the manifests `pyproject.toml` (repository root) and `package.json` (any depth); the
  lockfiles `uv.lock` (root), `pnpm-lock.yaml` and `package-lock.json` (any depth). Lockfiles are
  judged from their diff only, against any manifest change in the same PR.
- **Trust anchors stay with a person.** `scripts/role_review.py` is inside `scripts/**`, so the code
  reviewer sees it, but it decides how every review runs. It therefore also needs the repository
  owner's review (CODEOWNERS), like `.github/` (the review workflow, `review-roles.json` and the role
  prompts), `AGENTS.md` and `CLAUDE.md`. An LLM approval never replaces a person for these files. This
  extends the ADR-25 bullet on what a person owns and the code-owner part of its enforcement bullet.
- **Not covered by the code reviewer:** `.github/`, `AGENTS.md`, `CLAUDE.md`, ADRs (the principal
  solutions architect role), other docs, and any new source tree outside these paths, which must be
  added to `.github/review-roles.json` when it appears.
- **Rules it applies.** Each role in `.github/review-roles.json` may list `context` files. The code
  reviewer lists `AGENTS.md`. Like the role prompts, context files are read from the base branch
  checkout, never from the pull request head, so a pull request cannot change the rules it is judged by.
- **Pass and fail.** The same fail-closed rule as the other roles. The role passes only when the verdict
  is "approve" and no finding is marked blocking. A "request_changes" verdict fails even if every
  finding is minor. No credentials, an API error and an unreadable answer all fail. The prompt tells
  the reviewer to mark style and naming as minor and to use "request_changes" only for real defects
  and rule breaks; ruff and mypy cover style.
- **Nothing is approved unseen.** Every role, not only this one, fails without calling the model when
  any of its own files cannot be shown in full: a diff longer than 60,000 characters, a diff GitHub does
  not return (very large or binary changes), a file over 60,000 characters, or file contents past the
  400,000-character cap on the pull request data. The answer is to split the pull request. Role prompts
  and context files are instructions and do not count toward the cap. AGENTS.md asks for about 400
  changed lines per pull request (The loop, step 2), but a small edit to a large file still sends the
  whole file, so the cap does not depend on that limit. Some files cannot be split: a lockfile diff or
  a golden file over 60,000 characters always fails. Code-owner approval does not satisfy a required
  status check, so the only way through is a bypass of the branch protection rule, held only by the
  repository owner (admin). Using it is a deliberate weakening of enforcement for that one pull
  request: GitHub shows the bypass on the pull request, and the owner should say why in a comment.
  Agents never use it. Large lockfile diffs from routine dependency upgrades will hit this often; the
  planned fix is to review lockfiles from a package-level summary (name, old and new version, source)
  instead of the raw diff, so routine upgrades do not depend on a bypass. Until then an oversized
  lockfile or golden needs the owner's bypass; a golden can usually be avoided by keeping fixtures
  small, which the test reviewer prefers anyway.
- **Context.** Each role also gets the diffs of the pull request's other changed files, marked as
  context it does not judge, so the architect can check an ADR against the code it describes. Context
  diffs past the cap are left out and named; they do not fail a review on their own, but a reviewer
  that needs them to check its files (for example an ADR describing code it cannot see) must request
  changes.
- **Required check.** The code reviewer runs inside the same `role-review` job, so it is part of that
  check wherever branch protection requires it.
- **What is given up.** Codex ran a model from another vendor, so its blind spots differed from
  Claude's. Dropping it leaves one LLM reviewer plus CI for ordinary code, and the prompt-injection
  risk noted above now applies to all code review, not only protected files. Sending every role the
  other files' diffs as context also puts more untrusted text in every prompt, protected-file roles
  included. To limit that, the pull request data, the reviewer's own files and the context each sit
  between markers that carry a random value chosen for each review and named only in the
  instructions, and the reviewer is told that only text inside its own-files markers is its to judge.
  Text in a pull request therefore cannot fake the end of a section or a section of its own: the
  description comes before the own-files markers, and file text cannot guess the value. This narrows
  prompt injection; it does not remove it. Like every change to the reviewer, it protects only reviews
  that run after it reached `main` (#7); earlier reviews used the plain `PULL REQUEST DATA` header. Context diffs count toward the 400,000-character cap and
  are added after the reviewer's own files, so they are the first to be left out when the cap is
  reached. CI tests, the
  CODEOWNERS-owned reviewer config and the fail-closed rule limit the damage. Codex can be kept as an
  extra, non-required reviewer if its cost and availability allow. Turning it off is a manual step for
  the repository owner in Codex's own settings; nothing in this repository can switch it off.
- **Transition.** The reviewer always runs from `main`, so this change and any pull request opened
  before it is merged get no code-reviewer review. Until it is on `main`, the repository owner reviews
  code changes (and must review this one, which changes `.github/` and `scripts/role_review.py`).
- **Cost.** Usually one Claude call per role per pull request push or description edit that touches
  that role's paths. Amended with #13: a missing verdict adds a second call, and each call can be tried
  up to three times, so a role makes at most six requests, each with up to 16000 output tokens. The API
  calls of a run end within 24 minutes (see the fail-closed bullet of ADR-25), and queued runs for one
  pull request wait for each other.

## ADR-26 Codex reviews pull requests; the role-review agents are removed

Status: accepted 2026-12-10, by the repository owner. Replaces ADR-25 and its addendum. Addendum
below; amended with #59 (the reviewer reads the rules from `main`; the comment fallback). Addendum 2
(2026-12-11) makes the Claude review standing: it replaces Codex in the decision below.

**Problem.** The `role-review` workflow (ADR-25) called the Anthropic API through workload identity
federation. On 2026-12-10 the organisation reached its API usage limit until 2027-01-01, and because the
check fails closed, no pull request could pass it. The owner decided to delete the federation and use
the Codex code review that the owner's other projects already use.

**Decision.**
- Codex (the ChatGPT Codex GitHub integration) reviews every pull request. It reads `AGENTS.md`, whose
  "Code Review Rules" now hold what the four role prompts checked: the code reviewer's correctness,
  security, layering, test and dependency rules (as P1 classes), and the test reviewer's, principal
  engineer's and solutions architect's checks for goldens and fixtures, the schema and symbol IDs, and
  ADRs.
- Merge readiness (AGENTS.md, "The loop", step 7): CI passes on the head; the last review (Codex's, or
  a Claude review standing in for it, addendum below) refers to the head, or to an earlier commit the head differs from only by merges of `main` with the same
  `git patch-id`; and no review thread is unresolved. P0 and P1 findings are fixed with a test or
  answered as not a defect; P2 findings are carried over like minors.
- Removed: `.github/workflows/role-review.yml`, `.github/review-roles.json`, `.github/review-roles/`,
  `scripts/role_review.py` and its tests. CODEOWNERS keeps `.github/`, `AGENTS.md` and `CLAUDE.md` with a
  person, so the review rules still cannot be changed by an agent alone.

**Consequences.**
- No Anthropic credential or federation rule is used by this repository any more; the owner deletes the
  federation rule and service account in the Anthropic Console.
- Codex runs outside GitHub Actions, so no workflow pins its rules to the base branch: a pull request
  that edits `AGENTS.md` could change the rules it is reviewed by. CODEOWNERS and the owner's approval
  for changes to `AGENTS.md` (step 7) are what guard that now.
- Codex's review is not a status check. Nothing blocks a merge mechanically; agents check readiness by
  the rule above before merging. When Codex is unavailable (its own usage limits), a Claude review
  stands in (addendum below); without either, pull requests wait and only the owner merges one.
- The per-role fail-closed behaviour, the random data markers and the size caps of ADR-25 go with it.
  Prompt injection through pull request text remains a risk for any LLM reviewer; CI still runs every
  test on every pull request.
- Enabling Codex review for this repository is a manual step in Codex's settings; nothing in this
  repository can switch it on or off.

**Addendum (2026-12-10, by the repository owner): Claude review while Codex is at its usage limit.**
Codex reached its usage limit on the day ADR-26 was adopted, which left every pull request waiting.
The owner decided that a Claude review stands in for Codex while its limit holds, or when Codex has not
answered a `@codex review` request within about 15 minutes (AGENTS.md, "The loop", step 6). The owner
also turned Codex's automatic reviews off: the author requests one with `@codex review` after each
push. It runs in a new agent that did not write the change and sees only the diff and the
repository's rules, so it is not the author grading its own work; it uses the author's Claude session,
not an API key or workflow, so no credential returns to this repository. Each head gets one review, posted
word for word with its prompt as a PR review whose inline comments are threads (or, if GitHub refuses
the review, as one comment with numbered findings answered by number); they are handled and resolved
like Codex's, so an open P1 still blocks the merge. (Amended with #59: the reviewer reads AGENTS.md and
the docs it names from `main`, so a pull request that changes the rules is reviewed against the rules it
changes.) The author still starts the reviewer and
posts its result: the prompt in the review and the owner's ability to re-review are the check on that. What it gives up: the reviewer and the
author share a model family, so their blind spots overlap more than with Codex; the owner can still
review any PR, and Codex resumes once its limit resets.

**Addendum 2 (2026-12-11, by the repository owner): Claude review is the standing review.** After its
usage limit reset, every Codex review failed with "couldn't find the commit": Codex cannot read this
repository's SHA-256 objects (an open Codex report shows the same error on other SHA-256 repositories).
The owner decided that the Claude review of the first addendum is now the standing review of every
pull request, in place of Codex, and that the repository keeps its SHA-256 object format. The author no
longer comments `@codex review`; after each push it starts the reviewer as described above, and its
review body starts `Claude review of <head sha>`. Everything else in the first addendum stands: one
review per head, the prompt quoted in the review, findings handled and resolved by AGENTS.md step 6,
and an open P0 or P1 blocks the merge. This replaces the Codex parts of the decision above. What it
rules out: a reviewer from another model family on every PR, unless Codex (or another tool) can read
SHA-256 repositories later, which would need a new decision; the owner can still review any PR. It
also gives up a reviewer the author does not control: the author now starts, receives and posts every
review, where Codex posted its own. What guards that: the reviewer gets only the PR number, the diff
command and the rules from `main`, and that prompt is quoted in each review; pull requests that touch
the human-owned paths (`.github/`, `AGENTS.md`, `CLAUDE.md`) still wait for the owner's approval; and
the owner can re-run or spot-check any review.

**Addendum 3 (written 2026-12-23; in force once the owner merges it): what the review rules left open.** When no
reviewer can run, or two runs give no result that can be read, the pull request waits and only the owner may
merge it. A reviewer runs a pull request's tests unless its diff adds code that reads outside the worktree or
reaches the network, or changes what is installed or how tests start: the earlier wording asked for something no
test run here meets, because installing the packages reaches the network. The test commands name their folder,
and install without the packages' own scripts. No credential goes into any branch (the owner's rule of
2026-12-23), checked by `scripts/check_secrets.py`.

## ADR-27 Overview and call tree draw SVG from server-aggregated graphs; graph libraries wait for the focus graph

Status: accepted 2026-12-10. Replaces ADR-05 (architecture doc) for the Overview (VIEW-01) and the call
tree (VIEW-08); the Focus graph (VIEW-02) and Test map still decide their library when they are built.

**Problem.** ADR-05 chose Sigma.js with graphology (WebGL) for the Overview and Cytoscape.js with ELK for
the nested views, with layout in a web worker, so that the client could draw tens of thousands of nodes.
Since then the server aggregates instead: `/graph/modules` returns folders or files under a path prefix,
capped by `limit` (200 by default) and marked `truncated`, and `/symbol/calls` walks at most 5 levels with
a node limit. The client never holds a graph large enough to need WebGL, and the call tree (#46) already
shipped as plain DOM.

**Decision.**
- The Overview draws the capped module graph as SVG with a small layered layout of our own
  (`web/packages/ui-core/src/views/overview/layout.ts`): dependencies point left to right, cycles are drawn
  as back edges, and a folder drills down to its files. The layout runs on the main thread; it ranks
  nodes in one topological pass, linear in nodes and edges.
- The call tree stays a DOM tree.
- No graph library is added for these views. A view that needs compound nodes, free layout or more than
  about 500 nodes on screen (the Focus graph, VIEW-02, is the first candidate) picks its library in its
  own ADR, checked against the licence policy (ADR-17).

**Consequences.**
- No WebGL, worker or library bundle for the first two graph views; nodes are real DOM elements, so they
  are keyboard-focusable and testable with Testing Library.
- The scale target moves to the server: a large project is read by narrowing the prefix (a folder in
  the path, a folder box or a typed path), and the truncation note says so. The confidence filter
  thins edges only; it does not lift the node cap. Drawing thousands of nodes at once is ruled out for
  these views.
- NFR-04 is amended to match (owner's decision, 2026-12-10). It asked for an Overview above 30 frames per
  second at 20,000 visible nodes; it now asks for that frame rate at the server's cap of 2,000 nodes (200
  by default), and a larger project is read by drilling down. This gives up seeing a whole large
  project as one picture of individual files.
- `docs/product/architecture.md` (the Graph pane, the libraries table and ADR-05's row) and
  `docs/product/spec.md` (NFR-04) are updated in the same change.


## ADR-28 The Focus graph draws its own column layout in SVG; no graph library

Status: accepted 2026-12-10. Settles what ADR-27 left open for the Focus graph (VIEW-02). In-place
folding of file boxes: replaced by ADR-31.

**Problem.** ADR-27 left the Focus graph to pick a graph library (ADR-05 had chosen Cytoscape.js with ELK
in a web worker). The server now answers `/graph/focus` with at most `limit` symbols (500 by default,
2,000 at most, NFR-04) within 1 to 3 steps of one symbol. The design (UI Mockups, "Graph zoom levels",
level 3) puts callers on the left, callees on the right and each symbol inside its file's box.

**Decision.**
- The Focus graph is drawn as SVG by a layout of our own
  (`web/packages/ui-core/src/views/explorer/focus/layout.ts`): a symbol's column is its signed distance
  from the focus (negative for what reaches it, positive for what it reaches, the nearer side and then
  the callee side on a tie), and inside a column symbols sit in file boxes sorted by path and name. The
  server walks edges both ways at every step, so it also returns symbols with no directed path to or
  from the focus (another caller of a callee, another callee of a caller): each goes one column beside
  the nearest placed symbol it is linked to, left of it if it calls that symbol, right if it is called.
  Every symbol the server returns is drawn. Breadth-first walks: linear in nodes and edges.
- Edges follow the one edge table (`design/system/components/GraphEdge/README.md`): line style for the
  kind, `~` and `?` at the midpoint for confidence, words on hover (edge styles: replaced by ADR-100). A
  table view lists the same edges.
- Clicking a symbol focuses it (the Explorer's `?symbol=` selection), so the graph never needs
  expand and collapse in place.
- No graph library, worker or layout engine is added. Compound layouts with free placement (Test map,
  Flows) decide again in their own ADR.

**Consequences.**
- No new dependency or licence review; nodes are real buttons, keyboard-focusable and testable.
- Rules out free-form force layouts and in-place expand and collapse for the Focus graph; drawing more
  than the server cap needs another ADR. Edges between two symbols on the last step are not shown,
  because the server does not walk them.
- `docs/product/architecture.md` (the Focus graph and Layout rows, the Graph pane) points to this ADR.

## ADR-29 C++ symbols: overload tags, declarations and includes

Status: accepted 2026-12-10; amended 2026-12-11 by the two addenda below (review follow-ups of #55, #96; include folders).

**Problem.** C++ splits one function into a declaration in a header and a definition in a source file,
overloads one name with different parameters, and finds headers through `#include` and include folders
rather than module names. Without rules for these, every call to a method declared in a header has two
candidates and the name fallback binds none of them, and overloads in one file collide on one ID.

**Decision.**
- Qualified names use `::` (`geo::Vec3::dot`). Every C++ function and method has an overload tag
  (`core.ids.overload_tag`, already in the ID format) hashed from its parameter types as written, without
  names or default values and with spacing removed (a C-style `...` counts as one), followed by `)` and
  its cv and ref qualifiers. A
  declaration and its definition therefore have the same qualified name and tag, in whichever file each
  is. Classes, namespaces, types and variables have no tag.
- Inside a file, facts name a definition by its key: the qualified name plus `#<tag>` when it has one
  (`Definition.key`); the store maps keys to IDs.
- A function declared and defined in one file is one symbol, the definition; an out-of-line definition
  of a class in the same file is that class's member. A declaration with no definition in the file is a
  symbol whose `body_hash` is NULL.
- Local resolution follows C++ scope: from the enclosing class and namespaces outwards, the first scope
  with the name decides (a declaration counts), and the one candidate whose parameter count fits the
  argument count is bound if it is a definition (medium confidence); otherwise the name fallback decides.
  The lookup stops at a class with a base class or one defined in another file, whose members it cannot
  all see, and binds nothing at a class defined in another file. Default arguments count from the file's
  declarations; a free function defined with no declaration in the file may have defaults in a header,
  so it fits any smaller argument count when ruling candidates out, but is bound only for an argument
  count its own parameters take.
  Calls and base classes qualified by `std` are not recorded.
- The name fallback passes over a C++ function or method with a NULL `body_hash` when a C++ definition
  with the same name and qualified name exists, so a header declaration and its definition count once.
- `#include` is an IMPORTS reference named as written (`geo/vec.hpp`, `<vector>`). The import tier binds
  a quoted include next to the including file first, then either kind to the one project file whose path
  ends with it; two such files are ambiguous and left unbound; none means a system or library header and
  the ref is external. A project file named like a system header (`time.h`) captures `<time.h>` until
  the compilation database's include folders are used.

**Consequences.**
- Changing a parameter type changes the function's ID. Notes re-anchor by body fingerprint and name as
  for any other change; overloads never share an ID.
- Overloads in different files and virtual overrides stay ambiguous for the name fallback (no edge) until
  clangd or scip-clang upgrades edges (IDX-07). Calls on objects (`v.norm()`) are only bound by the name
  fallback, as in Python and JavaScript.
- `compile_commands.json` is detected (`lang/cpp/adapter.py::find_compile_commands`), but its include
  folders are not yet used to break ties between headers with the same suffix. Macros, `using`
  declarations and directives, and argument-dependent lookup are not modelled.
- It keeps the layering rules: the adapter returns facts only, include resolution is in `index/`, and SQL
  stays in `store/`. Symbol ID format and escaping are unchanged (ADR-16).

### ADR-29 addendum: review follow-ups

Status: accepted 2026-12-11.

**Problem.** Review of #55 and later PRs found places where the rules above bind the wrong target or
give the wrong kind: a local lambda or callable parameter named like a namespace function took its calls;
a data member (a callback field) did not hide an outer function; a declaration was passed over for a
definition of another overload; a pick among the overloads one file shows was medium even when another
file holds an overload it does not show; `<time.h>` bound to a project `src/util/time.h`; `const int x`
and `int x` gave two tags for one function; `double geo::length(...)` of a namespace the file never
opens was a method.

**Decision.** These amend the bullets above.
- Overload tags drop a parameter's top-level `const` and `volatile`, which are not part of the function's
  type (`const int` and `int* const` count as `int` and `int*`; `const int*` and `const T&` keep theirs).
- A name a function binds anywhere in it (a parameter, its lambdas' parameters, a local variable, a
  range-for variable) hides outer functions in all of the function, as in the JavaScript adapter: a call
  of it is not recorded. A data member hides functions outside its class the same way: a call through it
  is not a call of a function. A later redeclaration's default arguments count for a declaration too.
  `void e() {};` in a class body is a definition.
- An out-of-line definition (`X::f`) of an `X` its file does not define is decided by the store from the
  whole index: a method when the index has a C++ class or struct `X`, a function when it has only a
  namespace `X`, else a method (the adapter's guess). `int C::s = 3;` is a variable symbol under `C`.
- The name fallback passes over a declaration for a definition with the same qualified name and the same
  overload tag. It also passes over the one declaration of a qualified name whose tag no definition has
  when there is exactly one definition whose tag no declaration has: the same function with its parameter
  types spelled another way (`std::string` and `string`). With more of either, the declarations count, so
  a call is not bound to another overload's definition. (#96 review: a lone declared library overload
  next to a lone undeclared definition is still taken for one function, as before #96.) When another C++
  file declares or defines an overload of a namespace function that the referring file does not show, a
  call the file bound to that function in its own lookup is low, not medium.
- Both store rules are decided again on every pass from the index as it is (`Store._settle_cpp`), so an
  incremental index stays equal to a full one; `symbols(qualname_sid)` is indexed for them.

**Consequences.**
- IDs of functions with a top-level `const` parameter change once; notes re-anchor by body fingerprint and
  name as for any other change. INDEX_SCHEMA_VERSION 21 rebuilds the index.
- The store rules cost a pass over the index's C++ out-of-line definitions and local calls on every
  resolution: 0.06 s at 600 C++ files and 0.33 s at 3,000 files (37,500 local calls). The qualified-name
  index more than pays for it: a one-file change on the 600-file project went from 3.8 s to 0.5 s.
- A local function object called by name (`Foo op; op();`) is not recorded, even when `Foo` is project
  code; call operators are left to a precise indexer (IDX-07).
- Still not modelled: `using` declarations and directives, macros, argument-dependent lookup; argument
  counts of free functions declared only in an included header (the name fallback decides those calls).

### ADR-29 addendum 2: include folders from the compilation database

Status: accepted 2026-12-11.

**Problem.** The include rule above binds an include to the one project file whose path ends with it, so
`#include <time.h>` lands on a project `src/util/time.h`, and two headers with the same path suffix stay
unbound even when the build says which one is meant. A file that includes itself got an edge to itself.

**Decision.**
- The include folders come from `compile_commands.json` (found as before): the `-I`, `-isystem`,
  `-idirafter`, `--include-directory=` and `-iquote` folders of every entry that lie inside the workspace,
  pooled over all entries (`index/cpp_config.py`). They are read on full passes and kept in index.db like
  the JavaScript configs; a change decides every import again. The watcher runs a full pass when
  `compile_commands.json` changes at the root or in a build folder one level down, even an ignored one.
- With a database that names a folder in the workspace: a quoted include is looked for next to the
  including file first, then in the `-iquote` folders, then in the others, as a compiler looks; the first
  group of folders that has it decides: found in exactly one folder it is bound, in more it is ambiguous.
  Folders outside the workspace, on another drive included, are left out; a Windows `command` keeps its
  backslashes. An angle include found in none is external; a quoted one falls back to
  the path-suffix rule.
- Without one: an angle include is bound by path suffix only when it names a folder (`<geo/vec.hpp>`); a
  bare `<time.h>` is taken for a system header and is external.
- A file that includes itself gets no edge.
- With these, a name in parentheses (`int (max)(int, int)`, a guard against macros) is a function, not a
  function pointer (INDEX_SCHEMA_VERSION 23).

**Consequences.**
- Without a compilation database, a project header included as `<name.h>` with no folder is not bound.
- Folders are pooled across translation units, so a header found in two folders that different units use
  stays ambiguous where a compiler would pick one per unit.
- It keeps the layering rules: reading the database is in `index/`, and nothing runs project code.

## ADR-30 Open in editor: links for VS Code and JetBrains, and the user's own command run without a shell

Status: accepted 2026-12-10 (NAV-03).

**Problem.** NAV-03 asks to open a symbol in the user's editor: VS Code, a JetBrains IDE or a custom
command. The UI runs in a browser, which cannot start programs. The server can, but a command that the
server runs is a way to run code, so it must not be settable by a repository, a web page or an agent.
HTTP MCP clients hold the same session token as the UI, so the token alone cannot be what allows it.

**Decision.**
- `GET /ws/{ws}/editor?id=` returns the symbol's absolute path, line and column and two links the
  browser opens: `vscode://file/<path>:<line>:<column>` and `idea://open?file=<path>&line=&column=`
  (the JetBrains IDE protocol handler). These need no setup and the server starts nothing.
- A custom command is a list of arguments, the first naming the program, with plain `{path}`, `{line}`
  and `{column}` placeholders (no format spec or conversion; `{{` for a literal brace); a command with
  no `{path}` gets the file as its last argument. It is the user's, in `~/.codeithax/editor.json` next
  to `trust.json` (`core/editor_config.py`), never in a repository, and only the CLI writes it
  (`codeithax editor set -- code -g {path}:{line}`), as only the CLI grants trust (ADR-18). The server
  reads it (`GET /settings/editor`) and has no route that writes it; MCP has no tool for either.
- `POST /ws/{ws}/editor/open?id=` runs it (`runner/editor.py`). The program is a bare name looked up
  only in the absolute `PATH` entries (an empty or relative entry would find a file in the workspace),
  or an absolute path. On Windows a `.bat` or `.cmd` program (such as `code.cmd`) runs through cmd.exe,
  which Python does not escape for, so an argument holding a cmd metacharacter (`& | < > ^ % ! " ( )`)
  is refused rather than passed on. Then: no shell, the `safe_env` allow-list plus
  the display variables an editor needs (`DISPLAY`, `WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR`, `XAUTHORITY`,
  `DBUS_SESSION_BUS_ADDRESS`, `LANG`), detached, output dropped. It starts in the user's home folder,
  never the workspace: cmd.exe (for a batch program), DLL loading and editors' start-up files look in
  the working folder first.
  The path is always an indexed file under the root.
- `?path=` in place of `?id=` opens a file the index knows (indexed, failed or skipped) at its first
  line, for screens that show files rather than symbols; the path is workspace-relative without `..`.
- Opening a file runs no project code, so it does not ask for workspace trust (ADR-18).

**Consequences.**
- The common editors work with no settings; a custom editor is one settings call.
- Rules out shell command strings (no pipes, `&&` or variable expansion) and setting the command over
  HTTP or MCP or from a cloned repository: a client with the session token can only start the program
  the user chose, on an indexed file. Something that can already run the CLI on the user's machine can
  set it, as it can grant trust. The editor starts on the machine that runs the server, which is the
  user's own (the server is local only, NFR-08).
- The settings screen shows the command and how to set it; it cannot edit it.
- Amends ADR-18 and the architecture's security baseline for this one launcher: the editor is the
  user's own program, not project code, so it runs outside the job runner (`runner/limits.py`, named `runner.sandbox` above; not a sandbox, ADR-24), in the home folder rather
  than the workspace, detached and with no time or memory limit (an editor stays open). The environment
  allow-list and the no-shell rule still apply. The threat model has a row for it.
- The JetBrains link needs the IDE's protocol handler registered (the Toolbox App or the IDE does this
  on most systems); where it is missing, the custom command (`idea`, `pycharm`, `clion` with
  `--line {line} {path}`) does the same.

## ADR-31 The Focus graph folds file and class boxes in place

Status: accepted 2026-12-10 (VIEW-04). Narrows ADR-28, which ruled out in-place expand and collapse.

**Problem.** VIEW-04 asks to expand and collapse nodes by file, class and module. ADR-28 made the Focus
graph refocus on click instead, and ruled out folding in place. With 2 or 3 steps a busy file box fills
a column, and a person who only cares about one file's links has no way to set the rest aside.

**Decision.**
- Each file box in the Focus graph has a fold button in its header ("Collapse PATH (N symbols)",
  `aria-expanded`). A folded box shows only its header, with the path and the symbol count. The boxes
  below it in that column move up. The box that holds the symbol in focus has no fold button.
- Folding changes only the drawing (`collapse` in `focus/layout.ts`). Columns and the order of boxes
  come from the unfolded layout, so nothing else moves sideways. A symbol in a folded box anchors at
  that box's header. Its edges end there, and edges with the same two ends and kind become one line
  with a count in its hover text, which also names the weakest confidence in words. The line keeps
  that weakest confidence, so a `~` or `?` mark is never lost. It keeps the stroke of its kind, with no
  `CountPill` or wider stroke: the GraphEdge count rule is for aggregated Overview edges, and a merged
  line here stands for a few edges a person can unfold at once (edge styles: replaced by ADR-100; the line keeps
  the colour of its weakest confidence). The legend explains only the lines on
  screen. Edges inside one folded box are not drawn. The table view still lists every edge.
- Folds belong to the symbol in focus: focusing another symbol, or coming back to an earlier one,
  starts with every box open.
- A file is a module in Python, JavaScript and TypeScript, so folding a file box covers modules there.
- Class boxes (amended 2026-12-10, after `/graph/focus` nodes gained `parent`, #80): inside a file
  box, the top-level symbols come first, then one box per parent (a class, a C++ namespace, or a
  function with nested functions) holding its members, under the parent's name and sorted by it. A
  class box folds the same way as a file box ("Collapse NAME in PATH (N symbols)"): to its name, with
  its members anchored there and what is below moving up. The class box that holds the focus does not
  fold, and folding the file hides its class boxes with it. Nesting is one level: a member of a member
  sits in its own parent's box, not inside the outer one.

**Consequences.**
- No new dependency, and the layout stays the one ADR-28 describes. The only server change is the
  `parent` field on Focus graph nodes (#80).
- Class boxes are drawn from the members the server returns: a class whose members are not in the
  graph has no box, and the class symbol itself, when it is in the graph, is a row of its file like
  any other symbol.
- Replaces only ADR-28's "rules out in-place expand and collapse" for file and class boxes; clicking a symbol still
  focuses it.

## ADR-32 pytest runs in the project's interpreter with our own plugin; test adapters are synchronous

Status: accepted 2026-12-11 (TEST-01, TEST-04, TEST-05, TEST-08). Amends the Phase 0 `TestAdapter`
interface.

**Problem.** Phase 2 needs to discover and run tests and stream each result. Tests must run in the
project's own environment, never in Code-Ithax's interpreter (TEST-08), and the server must learn each
collected test and result without parsing human-readable output. The Phase 0 interface made `run`
an async iterator, while jobs run on worker threads with no event loop.

**Decision.**
- The project's interpreter is found without running anything (`tests_sub/python_env.py`): a virtual
  environment in the project (`.venv`, `venv`, `env`, each with `pyvenv.cfg`), the conda environment
  the server was started in when the project has `environment.yml`, the active virtual environment,
  then `python3` or `python` on PATH. Code-Ithax's own prefix is never chosen; with nothing found the
  job fails with cause `environment`.
- pytest runs as `python -m pytest -p codeithax_pytest -p no:cacheprovider --rootdir . ...` in the
  project folder through `run_limited` (allowlisted environment, time and memory limits, the process
  tree killed on cancel). Our plugin is a single standard-library file whose folder is put on
  PYTHONPATH; it writes collected items, collection errors and results as JSON lines to a file named in
  `CODEITHAX_PYTEST_OUT`. The adapter reads that file while pytest runs, so results stream. Runs pass
  `--continue-on-collection-errors`, so one broken file does not stop the others. Chosen tests are
  named in a file of node ids that the plugin selects from (`CODEITHAX_PYTEST_IDS`); only their files
  go on the command line, after `--`, so a stale id gets no result rather than failing the run and a
  long selection fits a command line. Under pytest-xdist only the controller writes results. unittest cases are
  collected and run through pytest.
- `TestAdapter.run(project, tests, opts)` is synchronous and returns an iterator of results; an empty
  list runs every test. `RunOptions.cancelled` stops a run. A requested test that never reports is
  yielded as `error`. `TestCase.error` marks a test or file that failed to collect.
- An adapter's test id is what its framework runs it by (a pytest node id, relative to the project
  folder). The service that stores tests prefixes the framework (`pytest:tests/test_a.py::test_b[1]`)
  and links a test to the Python symbol its node id names when the index has it.
- A test yields one result: a failing teardown turns the call's result into `error`.
- Addendum (registry, 2026-12-11): the service drives every adapter it knows (pytest and the
  JavaScript adapters) through one registry. Discovery uses every adapter whose `detect` is true and
  clears the tests of the rest; a full run runs each used framework, a chosen run gives each framework
  its own stored tests. A framework that cannot discover or run at all (no runner, a broken config)
  fails a discovery or a full run, naming it, after the others have finished; it keeps its earlier
  tests. pytest without a Python environment is skipped (its tests kept) when another framework is
  used; with no framework at all the job still fails with cause `environment`. In a run of chosen tests
  the chosen tests of a framework that cannot run, pytest without an environment included, are stored
  as `error` with the reason instead, and the others run. A cancelled discovery stops after the
  framework it was in and stores nothing from it. Adapters
  are made afresh per job, so before a run of chosen tests an adapter that has `remember(project,
  cases)` (the JavaScript ones) is given the stored discovery: it leaves broken files out and knows
  every test id. A runner program that cannot start (an `OSError`) counts as the framework failing.
- Amendment 2 (coverage, 2026-12-11): the coverage methods take the project and run options, like
  `run`: `run_with_coverage(project, test, opts) -> CoverageData | None` (None: no coverage that is
  this test's alone) and `batch_coverage(project, tests, opts) -> dict[test id, CoverageData] | None`
  (None: the framework cannot tell tests apart in one run, so the caller asks per test). CoverageData
  is `{file: [lines]}` relative to the project folder, without test files. pytest measures a batch in
  one run: our plugin starts the project's own coverage.py, when `CODEITHAX_PYTEST_COVERAGE` names an
  output file, and switches its dynamic context to each test's node id from setup to teardown; lines
  run at import time belong to no test, and test code (test files, conftest.py, test folders, by the
  Python adapter's rule) is left out. The plugin sets `COVERAGE_CORE` to a line tracer (`ctrace`, else
  `pytrace`): with sys.monitoring, the default on Python 3.14, a line is reported once, to the first
  test that ran it. This replaces the architecture's `--cov --cov-context=test`
  plus `coverage json` (two processes, and pytest-cov besides). The project needs coverage.py in its
  environment; without it the coverage run fails with that reason. A project whose own `addopts`
  starts pytest-cov runs two coverage tracers; that is not handled.
- Discovery and runs need workspace trust (ADR-18): the service that calls an adapter checks it when a
  job is asked for and again when it starts; adapters never check it.

**Consequences.**
- The project needs pytest installed in its own environment; a project with unittest only still runs
  through pytest. Rules out JUnit XML parsing and the `pytest-json-report` dependency.
- With `-p no:cacheprovider`, `--lf` and `--ff` don't work in our runs; a run leaves no `.pytest_cache`.
- The JavaScript and C++ adapters implement the same synchronous interface.

## ADR-33 Tests link to code from the index on every pass; test status per symbol

Status: accepted 2026-12-11 (TEST-02, VIEW-05).

**Problem.** The Explorer's Tests filter needs to know, for each code symbol, whether a test reaches it
and how that test last did. Coverage gives exact answers but needs a run per test; the static links in
the architecture ("follow calls up to depth 2", "match test names") left open what a test is for a
language whose tests are anonymous callbacks or macros, how names that match several symbols are
treated, how links stay right as files change, and how a status is worked out from several tests.

**Decision.**
- A test is a symbol the adapter marks as a test (`test_*` functions and methods, `Test*` classes), a
  C++ test macro (`TEST`, `TEST_F`, `TEST_P`, `TYPED_TEST`, Catch2's `TEST_CASE` and `SCENARIO`, which
  the C++ adapter reads as functions named after the macro), or the module of a JavaScript, TypeScript
  or C++ test file with none (JavaScript tests are anonymous, so their calls come from the module). A
  Python test-folder module without tests (a conftest, a helper) is not a test and names no code file.
- This narrows TEST-02 ("calls, imports and naming rules") for now: import edges are not followed,
  because an import that is never called says little; TEST-02 stays partial until coverage links show
  whether imports-only links are wanted.
- Static links: every non-test symbol a test reaches through active `calls` and `references` edges in
  one or two steps (through a helper in the test file, or through the code it calls), at the lowest
  confidence on the way. Disputed edges are not followed.
- Naming links, low: `test_foo` to `foo`; `TestFoo`, `FooTest`, `FooTests` to the class `Foo`; a test
  file to the code file with its name (`test_geo.py`, `geo_test.cpp`, `geo.test.ts` to `geo`), module to
  module (not `__init__`, `__main__`, `conftest` or `index`). Only when exactly one non-test symbol or file in the language has the name; a C++ header and
  its source with one name count as one.
- Links are evidence on `tests` edges in index.db, from the test's file. The store works them out again
  at the end of every index pass and after a precise job, and writes only what changed, so an
  incremental index links as a full one does and an unchanged link keeps its edge. A test file edited
  again gets new edges for its tests.
- A discovered test (state.db) stands for a linked test symbol when its symbol is that symbol or inside
  it (a test class), or, for a test module, when it is in that file. A code symbol's status is `failing`
  when any linked test's last result failed or errored, `passing` when one passed and none failed, else
  `not_run`; a symbol with no link, or whose links stand for no discovered test, is untested. `GET /tests/status` lists the linked symbols;
  `GET /tests/for?id=` lists a symbol's discovered tests with each link's best confidence.
- Addendum (C++ tests, 2026-12-11): a discovered GoogleTest, Catch2 or CTest test stands for the
  innermost symbol, not a module, around the file and line its framework reports (the `TEST(Suite,
  Name)` line, which the C++ adapter reads as a function `TEST`); this is worked out when status is
  read, so a test discovered before the index still counts. A test whose line is in no symbol (a CTest
  test from `add_test`) stands for none; its file's module still does when that module is a test.

**Consequences.**
- Static links over-link (a test of `hyp` also tests what `hyp` calls) and under-link (three steps
  away, or calls the index left unbound); coverage links will tell them apart. A shared helper name in
  two packages links nothing by name.
- Linking adds a whole-index query to every pass that changed a file. Rules out keeping links in
  state.db: they are derived facts, and the index is the one place that changes with the code.
- `INDEX_SCHEMA_VERSION` 22 rebuilds older indexes, which have no links.

## ADR-34 Per-test coverage is a job; lines are stored per test and symbol

Status: accepted 2026-12-11 (TEST-03).

**Problem.** Per-test coverage (ADR-32 amendment 2) gives each test's lines per file. Phase 2 has to
keep that data so it can serve and use it. The data must survive index rebuilds, because measuring it
reruns the tests. It must follow the code to symbols, and it must stay cheap to store. The
architecture names Roaring bitmaps, which would add a dependency before any set operation needs it.

**Decision.**
- `POST /tests/coverage` (test ids, or none for every test) starts a `tests.coverage` job, for trusted
  workspaces only (ADR-18).
  - Each framework the project uses measures a batch in one run when it can (`batch_coverage`).
    Otherwise each test runs alone (`run_with_coverage`).
  - A framework that cannot run fails the job, naming it, after the others are stored.
- Each covered line goes to the innermost indexed symbol around it. A module holds the lines
  outside its functions and classes. Lines in files the index does not have are dropped.
- A test's links replace its earlier ones in state.db `coverage_links` (test id, symbol id, lines,
  line ratio, run id). The line ratio is covered lines over the symbol's line span.
- Lines are stored as sorted little-endian unsigned 32-bit integers, which is lossless and needs no
  dependency.
- `GET /tests/coverage?test=` serves one test's lines per symbol. An unknown test gets the problem code
  `unknown_test` (404), as `/tests/links` now does.

**Consequences.**
- Coverage is user data, measured at a cost, so it stays across index rebuilds. A symbol whose ID
  changes loses its coverage until the test is measured again.
- Coverage is not checked against file hashes yet. A test's coverage is from its last run, even if a
  file has changed since then. (Replaced by addendum 3.)
- Addendum (covers edges, 2026-12-11): `covers` edges (high, resolver coverage) are derived from
  these rows on every index pass, after discovery and after a coverage job, as ADR-33 does for `tests`
  edges, writing only what changed. They run from the test's own symbol, or from its file's module when
  it has none. Rows of tests no longer discovered give no edge. `/tests/for` and `/tests/links` give
  each link's types (`static`, `naming`, `coverage`) beside its best confidence. Coverage counts for
  test status like any other link, but always per test, from its own rows: a `covers` edge from a
  module (JavaScript tests) is for the graph and is never widened to the other tests of the file.
- Rules out Roaring bitmaps for now. They replace this encoding when suspect scoring needs set
  operations, by a state.db migration.
- Addendum (C++ tests and lookups, 2026-12-11): a symbol's covering tests are read through an index on
  `coverage_links(symbol_id)` (state.db version 3, a migration that keeps every row), and a test counts
  on both sides (`/tests/for` and the status as well as `/tests/links`) even when its framework gives
  it no file.
- Addendum 3 (stale coverage, 2026-12-11): each row keeps the content hash the index had for its
  symbol's file when it was measured (`coverage_links.file_hash`). The lines are positions in that
  content, so once the file changes the row is stale: `/tests/coverage` serves it with `stale: true`,
  and it gives no `covers` edge and no coverage link or status until the test is measured again. Rows
  from before this addendum have no hash and are stale. Rules out re-mapping old lines onto new
  content: measuring again is the only way back.
- Addendum 4 (measured, 2026-12-11): each test's last coverage run is kept on its own
  (`coverage_runs`, state.db version 5, filled from the rows already stored), so `/tests/coverage`
  gives `run_id` and `measured` also for a test that was measured and reached no indexed symbol; a test
  never measured, or whose framework gave no coverage that was its alone, has `measured: false`.

## ADR-35 Calls seen during pytest coverage runs confirm call edges

Status: accepted 2026-12-11, by the owner's choice of runtime call tracing as confirming evidence in
Phase 2 (IDX-03, IDX-05, IDX-07).

**Problem.** Static calls are low or medium confidence until Jedi confirms them, and a call through
`getattr`, a callback or a dictionary of functions has no static edge at all. The architecture's
runtime tier comes only from stack traces (error tracing, a later phase). A test run sees the calls
that really happen, but tracing every call is costly, and the trace has to be tied to symbols that keep
changing.

**Decision.**
- The pytest plugin records calls only while it measures coverage (a `tests.coverage` job, already an
  opt-in run with a tracer): a `sys.setprofile` and `threading.setprofile` hook keeps each distinct
  call whose caller and callee code both lie in project files outside environments, as the caller's
  code (file, first line, name), the call's line and the callee's code. Test code counts. Frozen and
  generated code (no real file) does not. The adapter returns them from `observed_calls(project)`, an
  optional method of the TestAdapter interface.
- state.db keeps them (`observed_calls`, version 4), each with the content hash each of its two files
  had on disk after the run. A call seen again takes the newer run; a row whose caller file no longer
  matches the index is dropped on the next write.
- On every index pass, discovery and coverage job, as for `covers` edges (ADR-34), each row whose two
  files still have the content it was seen against becomes `calls` evidence, resolver `runtime`,
  confidence high: from the innermost function, method, test or module around the call's line to the
  function, method or test whose span starts at the callee's first line with its name (spans start at
  decorators, as code objects do). It confirms the static edge, or is a new edge when there is none.
  A higher-confidence edge is never disputed by Jedi.
- Runtime evidence does not count as a site: `site_count` leaves it out, and a reference list shows it
  only for an edge with no other evidence at the asked confidence (so a list of high-confidence uses
  still shows a confirmed call whose static site is low). The callers are found in one query per pass.

**Consequences.**
- A call that ran is confirmed until either file changes; the next coverage run confirms it again.
  Calls through code outside the project (a `functools.wraps` wrapper, a library callback) are not
  seen, since one side of the frame pair is not project code. Class bodies run at import are not calls.
- The profile hook slows a coverage run; a plain test run is unchanged.
- JavaScript and C++ test runs see no calls yet; their adapters have no `observed_calls`.
- Rules out keeping runtime evidence only in index.db, which is rebuilt on any schema change: like
  coverage, it is measured at a cost.
- Addendum to ADR-34 addendum 3: coverage of a file the run saw with other content than the index has
  (edited after the last index pass) is stored without a hash, so it is stale from the start.


## ADR-36 The project is built before its C++ tests, with the user's own command or CMake's

Status: accepted 2026-12-11 (WS-02, TEST-01, TEST-08).

**Problem.** The C++ test adapters read a CMake build folder (ADR-32): CTest's list and the test
executables. Without a build first, a fresh clone has no tests to list, and after an edit the tests
run a stale binary that does not have the change. Building runs the project's own code (CMake scripts,
code generators, the compiler on its sources), and the right command differs from project to project.
Like the editor command (ADR-30), a command that the server runs must not be settable by a repository,
a web page or anything holding the session token.

**Decision.**
- Before a discovery, run or coverage job that may run C++ tests, the server builds the workspace once
  (`tests_sub/cpp/build.py`): a full job always, a job of chosen tests when one of them is C++. The job
  has already checked workspace trust (ADR-18).
- The command is the user's, per workspace, in the workspace's data folder
  (`~/.codeithax/workspaces/<key>/build.json`, `core/build_config.py`), never in the repository. Only
  the CLI writes it: `codeithax build set FOLDER -- PROGRAM ARGS`, `none` (no build), `clear` (the
  default) and `show`. The server has no route that writes it and MCP no tool.
- The default, for a project whose top `CMakeLists.txt` turns CTest on (`enable_testing()` or
  `include(CTest)`; only then does CTest write `CTestTestfile.cmake` at the top of the build folder):
  the adapters and the build use one build folder (`tests_sub/cpp/build.test_folder`), the first of the
  root, then `build`, `build-*`, `cmake-build-*` and `out` (sorted by name) with both a `compile_commands.json` and a
  `CTestTestfile.cmake`. When there is none, or CMake did not configure it (no `CMakeCache.txt`),
  configure `cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON` (which also adds the export to a
  `build` configured without it); then `cmake --build <that folder>`. With no
  `cmake` on PATH the default build is skipped and the tests use whatever build folder there is. A
  project that is not CMake and has no command builds nothing.
- Each command runs in the workspace folder through `run_limited`: no shell, the environment
  allow-list plus the compiler and generator choices (`CC`, `CXX`, `CMAKE_GENERATOR`,
  `CMAKE_BUILD_PARALLEL_LEVEL`, `CMAKE_PREFIX_PATH`), one hour and 16 GB at most, stopped when the job
  is. The program is a bare name looked up only in the absolute `PATH` entries, or an absolute path, as
  for the editor (`runner/editor.py`); a Windows batch program gets no argument holding a cmd
  metacharacter.
- A program that cannot start (not on PATH, an absolute path that is not there, not executable) is
  the environment's fault. A failed build fails the job once, as `build: <the command, why, and the end of its output>`, after
  the other frameworks have run, with cause `user_code`, or `environment` when the user's program is not
  there. The C++ frameworks keep the tests they found last and are not run; a
  chosen C++ test is stored as `error`.

**Consequences.**
- A fresh CMake clone needs no setup: the first discovery configures and builds it. The configure
  writes `build/` in the project, the folder CMake projects use and the index already skips.
- `cmake --build` is incremental, so a run after no change costs CMake's up-to-date check.
- Every full job of a CMake project with tests builds it first, before pytest or JavaScript tests run;
  a project that uses CMake only for a Python extension (pybind11, scikit-build), or turns CTest on
  only below its top folder, is not built by default, and one whose tests do not need it can say `codeithax build none`.
- Rules out a build command in a committed project file, over HTTP or MCP, and shell command strings: a
  project that needs several steps names a script, which is its own code and runs as such.
- Other build systems (Make, Ninja, Bazel, Meson) work through the user's command, as long as they
  leave a CMake build folder that CTest has set up, which is what the adapters read.
- Running each test still never builds: one build per job.

## ADR-37 Agents run tests under a per-folder policy the user sets; under ask, the user allows each call

- Status: accepted (2026-12-11).
- Problem: MCP `run_tests` runs project code for an agent. Workspace trust (ADR-18) says the code may run
  at all; it does not say an agent may start it. The spec asks for explicit approval set per workspace,
  and the architecture for a policy of allow, ask or deny with ask as the default. The policy must not be
  something an agent can change, and an approval must not be something an agent can give.
- Decision:
  - The policy lives in the user's own `~/.codeithax/policy.json`, keyed by folder like trust, and only
    `codeithax policy FOLDER [allow|ask|deny|default] [--tool TOOL]` sets it. A folder's setting covers the
    folders inside it; the nearest setting wins; with none, the answer is `ask`. No REST route or MCP tool
    reads or writes the file. `run_tests` was the first gated tool; `add_note` joined it (addendum
    below), and `save_summary` joins the same list when it exists.
  - `deny` refuses the call (`policy_denied`, 403). `allow` starts the job at once, tagged
    `started_by=agent`. `ask` stores a pending request in the state.db `approvals` table (the call's
    arguments, with the test ids worked out, so the user sees which tests) and publishes
    `approval.requested`; the tool answers `state: pending` with an `approval_id`. Asking again with the
    same arguments gives the same request.
  - The user answers in the UI over REST (`GET /approvals`, `POST /approvals/{id}?decision=allow|deny`).
    No MCP tool lists or answers requests. The agent calls `run_tests` again with the same arguments and
    the `approval_id`: an allowed request starts the job once and then expires (keeping who allowed it); a
    denied or expired one raises `not_approved` (403). Requests unanswered or unused after an hour expire.
  - Every gated call's outcome goes into `agent_activity`: started, not started, denied by policy, asked,
    still waiting, not matching, denied or expired. A start that fails gives its approval back, unless
    it failed because the tests are gone or refused (`not_found`, `bad_request`): no retry can start
    those, so the approval stays spent and the error tells the agent to ask again.
  - A request by symbol is the same request while it names the same symbol: the tests stored with it (the
    ones the user saw) are what runs, even if the links changed since. Asking is one transaction, so two
    identical asks at once queue one request.
  - `codeithax mcp` (stdio) forwards `run_tests` to `POST /tests/agent-run` on the owner server, so the
    gate is in one place, in the services layer.
- Consequences: an agent that only speaks MCP cannot run project code without the user's yes unless the
  user chose `allow` for that folder. The UI needs an approvals prompt (the frontend lane), until then
  requests can be answered over REST. No schema change: the `approvals` and `agent_activity` tables were
  in state.db version 1.
- Rules out: a policy kept in state.db or set over REST or the WebSocket, which the same session token
  that MCP over HTTP uses would reach; and answering requests through MCP elicitation, which the agent's
  client shows and answers, not Code-Ithax.
- Limits: this governs MCP tool calls. A process that holds the session token can call REST routes such as
  `POST /tests/run` or the approval route itself, and an agent with a shell can run the tests directly;
  the threat model says so. Splitting the UI's token from the agents' token is a Phase 3 security review
  item.
- Addendum (notes from agents, UC-10): MCP `add_note` is the second gated tool, set on its own with
  `codeithax policy FOLDER CHOICE --tool add_note` and `ask` by default. The request the user sees and
  allows is the whole note (symbol, body, tags in stored form), checked as `POST /notes` would before the
  user is asked; an approval answers only a call with exactly those arguments, once. The note is the
  agent's (`author_kind` agent, the MCP client as author). REST: `POST /notes/agent-add`, where
  `codeithax mcp` over stdio sends it. Editing and deleting notes stay off MCP. The approvals list
  (`GET /approvals`) carries the whole note; the UI's approval prompt shows only the tool name until the
  frontend renders the symbol, body and tags (build plan, frontend queue), so until then the user reads
  the note there or over REST before allowing it.


## ADR-38 Symbol history comes from a pygit2 walk that pairs renames and moves by fingerprint

Status: accepted 2026-12-11 (HIST-01, HIST-04; Phase 3).

**Problem.** A symbol's timeline (HIST-01) needs, for each commit, which symbols it added, changed or
removed, and a rename or a move to another file must not end one timeline and start another (HIST-04).
Git knows files and lines, not symbols, and its rename detection works on whole files. Walking a long
history is slow, so it cannot be redone on every request, and it must not run the project's code.

**Decision.**
- A `history.walk` job walks commits with pygit2 (libgit2, no `git` process) along HEAD's
  first-parent line, newest first, each against its first parent, up to a limit (1000 by default): a
  merge carries what its side branch brought, and the side branch's own commits are not read. Only
  files a language adapter reads are parsed, both sides of each changed file, with the same adapters
  the index uses; a file over 2 MB or a binary blob is skipped, and so is an adapter failure (logged).
  When one side of a changed file cannot be read that way, both sides are left out, so its symbols are
  not taken for deleted and then added again, which would cut their timelines.
  Paths are made relative to the workspace folder; files outside it, and files the index's ignore
  rules leave out (as they are in the working folder now), are left out.
- Classes, structs, functions, methods, tests, interfaces, enums and type aliases are tracked (not
  variables). A symbol in both sides whose body hash or text differs is `modified`. A symbol that
  leaves and one that appears in the same commit are one symbol, `renamed` (same file) or `moved`
  (another file; git's file rename detection pairs the two sides of a renamed file), when they have the
  same kind and: the same body hash; or the same tokens once their own names are set aside; or tokens at
  least 0.8 alike (difflib), best pairs first, within 40,000 comparisons per commit. A body of fewer
  than 16 tokens pairs only with a symbol of the same name or in the same file, so unrelated stubs
  (`pass`, `return None`) are not taken for one. The rest are `added` or `deleted`.
- state.db keeps the rows in `symbol_history` (one per symbol and commit, with the commit's time,
  author, first message line and lines added and removed) and each walked commit in `history_commits`
  with its `seq`, its place on the first-parent line counted from the root commit, which orders every
  timeline (commit times tie after a rebase and can go backwards) (state.db version 7, with an index on
  `symbol_history(rev)`). A commit and its rows are written in
  one transaction, 50 commits at a time, and a commit read once is never read again: the next walk
  goes on with commits not yet read, so a cancelled walk keeps what it read. Each walk first forgets
  the walked commits no longer on HEAD's first-parent line (amended, rebased or reset away) and their
  rows, and gives the rest their place on the line as it is now.
- In a shallow clone the oldest commit on the line has no parent here, so it is not read (it would
  show every symbol as added); when the clone is deepened it is read against its parent, the older
  commits are read, and every walked commit's `seq` moves with the line's new root.
- The walk reads git objects only and runs no project code, so it needs no workspace trust (ADR-18).
  `POST /history/walk?limit=` starts it; `GET /history?id=&limit=` and MCP `get_history` read one
  symbol's timeline, newest first: its own rows and, past each rename or move, the rows of the ID it
  had before (from earlier commits on the line), at most 50 such steps. An `added` row ends it: older
  rows under the same ID belong to a symbol renamed, moved or deleted before. MCP `walk_history` starts a walk.

**Consequences.**
- A timeline survives renames, moves and file renames, and an edited rename when most of the body
  stays. A symbol split in two, or two merged into one, keeps one line of history at most.
- Changes that come in through a merge commit are counted on the merge (first parent), not on the
  side branch's commits, whose authors and messages the timeline does not show.
- The timeline follows the branch checked out: switching branches and walking again forgets the
  commits that are not on the new branch's first-parent line, and reads its own.
- libgit2 1.9 cannot open a SHA-256 repository (this repository itself is one). There the walker
  reads the same facts through the `git` program (`history/source.py`): `log --first-parent`,
  `diff-tree -r -M --raw` and one `cat-file --batch` process per walk, run without a shell in the
  server's filtered environment with no system or global git configuration and no pager. The
  repository's own configuration can name programs, so the settings that would run one while reading
  are turned off (`core.fsmonitor`, signature display and every `gpg.*.program`); replace refs are
  ignored, as libgit2 ignores them; and a partial clone's missing objects are not fetched
  (`GIT_NO_LAZY_FETCH`, git 2.45 or later; an older git refuses a partial clone, found also through
  included config files), so a missing blob is not read. Every transport is turned off for these calls
  (`GIT_ALLOW_PROTOCOL=none`, the complete layer: it overrides every `protocol.*.allow` and covers remote
  helpers; under it, `protocol.allow=never`, each built-in transport's `protocol.<name>.allow` and
  `core.sshCommand=false`), so even a git that
  ignores `GIT_NO_LAZY_FETCH` cannot reach a remote or run its upload-pack or ssh command. `git` is run
  by its absolute path, looked up in PATH's absolute entries only, never in the workspace (security
  review, 2026-12). No hook, filter, text conversion or external diff runs. Both paths give the same rows,
  messages and authors included (a test checks this). With no `git` on PATH such a repository fails the job with a clear
  error.
- The symbol IDs stored are those of the adapters at walk time; an adapter that later names symbols
  differently leaves older rows under the old IDs (history is not rebuilt with the index).
- Rules out shelling out to `git log -M` per symbol (a process per request, file-level renames only)
  and keeping history in index.db, which is rebuilt on any schema change.
- Not yet: live edits (HIST-02), structural diffs (HIST-03), hotspots (HIST-05) and graph changes
  (HIST-06).


## ADR-39 Lines no test reaches come from the coverage tool's own statements

- Status: accepted (2026-12-11).
- Problem: TEST-07 asks for lines no test reaches. Per-test coverage (ADR-34) stores only the lines a test
  ran, so the lines it could have run are unknown. Counting every non-blank line of a function from the
  parse tree would disagree with the tool on multi-line statements, docstrings and `else:` lines.
- Decision:
  - A test adapter may offer `executable_lines(project) -> CoverageData`: the lines of each project file
    its last coverage run measured that the tool counts as statements, less the lines that ran at import
    time (`def`, `class`, imports), which no test runs and no test can reach. pytest gives coverage.py's
    statements (`analysis2`). Like `observed_calls` (ADR-35), it is optional; an adapter without it gives
    no lines. The JavaScript adapters give the start lines of istanbul's statement map (with V8
    coverage every line with code), from the same report as the covered lines; the C++ adapters give
    every line LCOV lists (`DA`) or gcov lists, run or not. Each JS and C++ test runs alone, so
    module-level code is in each test's coverage and nothing is taken out for import time.
  - Both sides use the tool's line space. coverage.py names a multi-line statement by its first line, while
    its tracer may see only continuation lines, so the pytest plugin maps every traced line (per test and
    at import) to its statement's first line, as coverage.py's own reports do. Per-test coverage
    (ADR-34) is stored that way too. Coverage measured before this change stays in the traced line
    space while its file is unchanged: after upgrading, measure every test again before reading
    unreached lines, or a multi-line statement's first line may show as unreached.
  - The coverage job stores them in state.db `executable_lines` (version 6), one row per file with the
    content hash of the file as the run saw it. A row is fresh while that hash is the index's, as for
    coverage rows (ADR-34 addendum 3).
  - A file's unreached lines are its fresh statement lines less the union of every test's fresh
    coverage in the file's symbols, grouped under the innermost function or method around each line.
    `GET /tests/unreached` and MCP `untested_lines` serve them by path, with counts over every measured
    application file under the prefix; test and generated files are left out.
- Consequences: only files a coverage run measured are listed; a file no test imports has no rows and
  does not count (coverage gaps, which list functions with no test link, cover it). Lines that run when
  a test file imports the module are never counted as unreached. A module first imported inside a test
  (a lazy import) keeps its `def`, `class` and import lines as statements; that test's coverage reaches
  them, but if its coverage is later dropped while the file is unchanged, they show as unreached until
  the next coverage run measures the file again.
- Rules out: working executable lines out of the parse tree, and storing every statement line per test.

## ADR-40 A flaky test passed and failed on the same indexed code

- Status: accepted (2026-12-11).
- Problem: TEST-06 asks for flaky tests, "mixed results on the same code", and STATS-04 counts them. A
  test whose result changed after an edit is not flaky, so each result must say what code it ran on.
  `test_runs.code_rev` was in the schema but never written. A git commit does not name the code either:
  most runs are on uncommitted edits.
- Decision:
  - At the start of each `tests.run` job the service takes `code_rev`: a digest of every indexed file's
    path and content hash, as the index holds them then. Every result of that run stores it, except an
    `error` that the adapter or the service made up for a test that never reported (its message starts
    "No result": the run was stopped or timed out, or the runner could not start). Such a result says
    nothing about the code and keeps no `code_rev`.
  - A test is flaky when it has a `passed` run and a `failed` or `error` run with the same `code_rev`,
    at any time in its stored history. `skipped` never counts.
  - `GET /tests?last=flaky` and MCP `list_tests` list them. `GET /tests/history?test=` and MCP
    `get_test_history` give one test's runs, newest first, each with its `code_rev`, and whether the test
    is flaky. `GET /tests/summary` and MCP `get_test_stats` count tests by state (discovered, runnable,
    broken), by last result and flaky, also per framework, language or folder with `group_by` (STATS-04).
  - No schema change: the column already exists, so `STATE_SCHEMA_VERSION` stays 7.
- Consequences: a file edited on disk but not yet indexed is not in the digest, so a run right after an
  edit may share a `code_rev` with the run before it. The watcher usually re-indexes first. Files the
  index skips (data files, packages outside the project) are not in it either, so a test that reads a
  changed data file can show as flaky. Runs stored before this change have no `code_rev` and never make a
  test flaky. A test stays flaky while those runs are stored; nothing prunes run history yet. The digest
  reads every indexed file's row once per run.
- Rules out: calling a test flaky because its last results differ (that includes real fixes and breaks),
  and naming the code by git commit.

## ADR-41 C++ calls follow `using` and are looked up in the files a file includes

- Status: accepted (2026-12-11). Amends ADR-29, whose "still not modelled" list named both.
- Problem: a C++ file is parsed alone, so a call it cannot bind in the file (a function only declared in
  the header it includes, a member defined out of line whose class is in that header) went to the name
  fallback: low when the name is unique, unbound when it has overloads, even when the header's
  declarations tell the overloads apart by their argument count. `using` declarations and directives
  were ignored, so `using namespace geo; length(v)` was never looked up in `geo`.
- Decision:
  - The adapter reads `using a::f;` and `using namespace a;` in a namespace, at file level or in a
    function (anywhere in it, as for its local names; not in a class, where it names a base's members;
    never `std`). A declaration makes `a::f` a name of `f` in its scope (a function's own come first); a
    directive makes `a::<name>` a name of every name in the nearest namespace that encloses both the
    directive and `a`, as C++ does. A namespace written in a namespace is the one inside it when the file
    defines that; otherwise both readings are kept, and the included files tell them apart.
  - A call the file cannot bind keeps the scopes it is looked up in, from the inside out, with the
    qualified names it may have in each, and its argument count (`refs.lookup`, `refs.nargs`). A scope the
    file does not define (the class of an out-of-line method) is marked, and a class with a base stops
    the lookup. Each C++ function symbol keeps the arguments it needs by the defaults that declaration
    shows and the most it takes (`symbols.least`, `symbols.most`). INDEX_SCHEMA_VERSION 24.
  - A C++ scope tier (`index/cpp_scope.py`) runs after includes are bound and before the name fallback.
    It looks in the referring file and all the files it includes, directly or not. The first scope where
    those files declare or define one of the names decides, as in C++; a marked scope is passed only when
    those files show it as a namespace or as a class without a base. Among that scope's overloads the one
    whose parameter count fits (the fewest arguments any of its declarations needs) is taken; two that
    fit, or two definitions of it, bind nothing. So does a scope where the name is a class, type or
    variable in those files, and a scope where another of those files has a `using` of its own (kept per
    file in `cpp_usings`), whose names the tier does not follow. The call is bound, medium, to the definition of that
    overload wherever it is; with none, to the one definition no declaration pairs with when this is the
    one declared overload without a definition and takes as many parameters (ADR-29: one function spelled
    two ways); else to its declaration. What the tier cannot bind is left to the name fallback, and what it bound before and
    cannot now is released to it.
  - An answer depends on the included files and on the definitions of the name anywhere. A pass that
    changes files decides again the calls in those files and in every file that includes one of them,
    the calls named like a function those files declare or define or did before, and the calls still
    unbound; a pass
    that adds or removes files decides them all. Only changed answers are written.
- Consequences: calls into headers become medium edges where they were low or missing, and IDs do not
  change. A call that has a lookup and stays unbound (a library function) is looked at again on every
  pass, like the name fallback's unbound refs. Lookup ignores where in a scope a `using` stands.
- Rules out: following a `using` in another file, transitive `using` directives, namespace aliases, argument-dependent lookup, templates and
  overload choice by parameter type; those stay with a precise indexer (IDX-07).
- Addendum (the C++ benchmark, `scripts/bench_index.py --cpp`): the per-pass C++ store check
  (`Store._settle_cpp`, ADR-29) now looks only at what the files written in a pass can affect: the
  out-of-line definitions in them and those of an `X` that a qualified name they define now or did
  before names, and the local calls in them and those to a function whose qualified name they define
  now or did before, or whose kind the check has just changed. A pass that adds or removes files, or
  whose include folders changed, checks everything as before. On 5,300 generated C++ files this takes
  the check from 75 ms to 6 ms of a one-file pass (0.21 s; full index 7 s); the scope
  tier above takes 38 ms of it. A
  local call to what stops being a namespace function goes back to medium, as its file wrote it, where
  it kept a low confidence before; and a `using namespace std;` no longer counts as a `using` of its
  scope for the tier. INDEX_SCHEMA_VERSION 25. Rules out nothing more.

## ADR-42 Stats snapshots are kept per commit, taken by index passes and test runs

- Status: accepted (2026-12-11).
- Problem: STATS-08 asks for a stats snapshot per commit and trends over time. The `stats_snapshots`
  table was in the schema, unused, with metrics as "zstd JSON", but zstd is not in the standard library
  of the Pythons Code-Ithax supports, and nothing said when a snapshot is taken.
- Decision:
  - A snapshot is keyed by the workspace's HEAD commit (from the history module's git source: pygit2,
    else the `git` program, as for ADR-38). Its metrics: application and test files and lines (as on
    `/stats`), the number of symbols, the test counts of `/tests/summary` (ADR-40), the functions, the
    tested functions and both coverage shares. They are stored as zlib-compressed JSON, one row per
    commit in scope `workspace`.
  - A whole index pass (an index job, or the watcher's full pass) that was not cancelled takes one when
    it sees a commit that has none; a watcher pass over a few changed files, or a cancelled pass, takes
    none, as the index may be only part way to the commit. A test run or coverage run, when it ends,
    replaces the metrics of a commit that already has a snapshot, since its results change the test
    counts, but never takes a commit's first, for the same reason; the commit keeps the time it was
    first seen, so the trend stays in the order commits came.
    A failed snapshot is logged and never fails the job.
  - `GET /stats/trend?limit=` and MCP `get_stats_trend` give the newest snapshots, oldest first.
  - state.db version 8 adds the index `stats_snapshots_by_time` for that order. No snapshot was ever
    written before, so no stored metrics change format.
- Consequences: a workspace outside git, or with no commit yet, has no trend. A commit gets its
  snapshot at the next whole index pass or test run, not when it is made. A snapshot describes the
  index when the commit was first seen, so uncommitted edits at that time are in it, and edits made
  after it, before the next commit, are not (until a test run refreshes it). Per-folder snapshots
  (other scopes) are not taken yet. Reading HEAD on every index pass (each watcher pass too) opens the
  repository: cheap with pygit2, but with the `git` program (SHA-256 repositories) a few short git calls
  (finding the top folder, the config check, HEAD).
- Rules out: zstd for snapshots, and a snapshot on every index pass.
- Addendum (2026-12-23), the commits from before the first index: the trend started at the first index, so
  on a project with years of history it showed one point. A history read (`history.walk`, ADR-38) now also
  counts up to 30 of the commits it has been through that were made before the first index, evenly spaced,
  the oldest included. Each file of the commit's tree that the index would read is parsed from the git object
  and counted as the index counts it (application, tests, generated files left out); a version seen in one
  commit is not parsed again for the next. These snapshots are kept in scope `history`, with the commit's own
  time, and say null for everything about tests, since tests are found and run only in the working folder. A
  snapshot the index takes of the same commit stands before one from history. A commit some of whose
  files or folders are not in the clone (a partial clone) is left out until they are. While none is counted
  (the history was not read, or was read before this), Trend offers to read it. Nothing of the project runs and
  nothing is checked out. On this repository (378 commits read) it adds about 40 seconds to a first history
  read of 4 minutes, and nothing to the next. Rules out: checking out old commits to run their tests.

## ADR-43 Module clusters are Louvain communities of a sub-project's file graph, kept by overlap

- Status: accepted (2026-12-11)
- Problem: the overview of a large project needs groups of files that belong together (ADPT-01), with
  names a person recognises, that stay the same while the code changes little, without a graph
  database or a GPL library.
- Decision:
  - Clusters are computed per sub-project from the file graph the module graph already counts:
    calls, imports and inherits of low confidence and up between files of that sub-project,
    disputed edges left out, each link weighted by the symbol-level edges it stands for. Louvain
    community detection from networkx (BSD, `graph/clusters.py`) runs with a fixed seed on a graph
    built in sorted order, so the same input gives the same clusters.
  - A file linked to more than 50 files and to more than 1 in 50 of its sub-project (whichever is
    more) is a hub (a shared header or helper): it is left out of community detection, which it slows
    (10 s to 0.3 s on the 5,300-file C++ benchmark) and blurs, and joins the cluster it has the most
    link weight to. At most 1 in 50 files (at least one) is a hub, the most linked first, so a dense
    group of files is still split by Louvain rather than taken out of it whole (ADR-47).
    Files with no links to other non-hub files are grouped by folder.
  - A new cluster takes the id of an old one of the same sub-project when they share at least half of
    their files (Jaccard), largest overlap first; other clusters get an id from a digest of their
    files. A cluster is named by its deepest common folder and the word most of its files use in
    their symbol and file names (letters only, common words left out), made unique per sub-project.
  - Clusters are stored in `index.db` (`clusters`, INDEX_SCHEMA_VERSION 26) with a digest of the
    sub-project's files, weighted links, symbol names and pinned clusters (the last two since ADR-47),
    and computed again on request (`/clusters`,
    `/graph/modules`) only for a sub-project whose digest changed. On the 106,000-line benchmarks the
    first computation takes 0.6 to 0.7 s and a request that finds them current 0.15 s.
  - `/graph/modules` gains `level=cluster` (nodes `cluster:<id>` with `name` and `folder`), a `cluster`
    filter, and `cluster` on file and folder nodes (a folder: the cluster most of its files are in);
    `GET /clusters?prefix=` lists clusters with their member files.
- Consequences: clusters follow the index without a job or an event: a request by cluster after a
  change sees current clusters; file and folder nodes are tagged from the clusters as last computed.
  "Updated incrementally" is per sub-project: a change in it runs Louvain over that whole
  sub-project, while other sub-projects keep theirs. Ids live in the disposable `index.db`, so a
  rebuild (a schema bump) gives clusters new ids. Renames and pins (ADPT-01) are user data and belong in
  `state.db`; they come in a later change that keeps each one with the member files it was made for and
  applies it to the cluster that overlaps them most, so they survive a rebuild. Rules out: Leiden and igraph (GPL),
  clusters that span sub-projects, and computing clusters during an index pass.
- Addendum (2026-12-23, the staff-level journey): on this repository the words named clusters "use", "use 2" and
  "file 2", and 36 of its 73 clusters held one file, mostly an `__init__.py` with no links. Now a cluster is named by the
  deepest folder that holds more than half of its code (tests and samples aside; not a mere `src` or `lib`) and
  the file with the most link weight inside the cluster: "services: core.py". A file with no links joins the
  group with the most files in its folder, or in the nearest folder above it that has any; only files with no
  such folder below the root are still grouped by folder. A file linked only to a hub is grouped with the others of its
  folder that are, or goes with its hub when it is the only one. This repository has 28 clusters then. Symbol names no longer
  take part, so a rename of symbols alone computes nothing again; the digest starts with a rules number, so
  stored clusters are computed again once. The user's own names and pins are kept as before (ADR-47).

## ADR-44 Health counts: what counts as an import cycle and as unused code

- Status: accepted (2026-12-11). ADR-43 is kept for module clusters (ADPT-01, C++ lane).
- Problem: STATS-07 asks for health counts: dependency cycles, orphan code, files that failed to parse
  and notes needing review. The index has no single meaning for "a dependency" or "orphan", and a
  count that flags code frameworks call (route handlers, pytest hooks, overriding methods) would be
  noise.
- Decision:
  - A cycle is a strongly connected group of two or more files in the graph of import edges between
    files, at medium confidence or more and not disputed, with both files under the asked folder.
    Only imports a file makes when it loads count (from its module symbol); an import inside a
    function, the usual way to break a load-order loop, does not. Calls and inheritance are left out:
    a call back into an importer is not a load-order loop.
  - Unused code is a function or method of application code (not a test, not in a test or generated
    file, not a C++ declaration without a body) that nothing in the project uses, as far as the index
    sees: no active edge other than `contains` reaches it (a call, read, reference, test or coverage
    link all count as use), it overrides nothing, no unresolved reference anywhere has its name (a
    call `x.run()` on a value of unknown type may be its), and for C++ no other symbol of the same
    qualified name (its declaration in a header) is reached. Special methods (`__x__`), `main`,
    decorated Python definitions (a decorator may register it with a framework) and TypeScript
    declaration files are left out. The list is "possibly unused", for a person to check.
  - Unreadable files are those whose index state is `failed` or that parsed with errors.
  - Notes needing review count the notes whose anchor state is `needs_review` (NOTE-03) and whose
    symbol ID names a file under the asked folder.
  - `GET /stats/health?prefix=&limit=` and MCP `get_project_health` give each count with its first
    `limit` items. They are computed on request from the index, not stored.
- Consequences: a function called only through a name the index cannot see (`getattr`, a string, a
  callback registered without a decorator, an entry point in packaging metadata) is listed as unused.
  A file with a single import of itself never forms a cycle. The counts follow every index pass with no
  extra work, and cost one pass over the edges and the callables under the folder per request.
- Rules out: storing health counts in stats snapshots (a later decision may add them), cycles through
  calls or inheritance, and treating any public or exported function as used.

**Addendum (2026-12-12, the first run on Code-Ithax itself).** "It overrides nothing" had no facts
behind it: no adapter writes `overrides` edges, so every overriding method of a subclass whose base is
called through `self` was listed. A method now also counts as overriding when a class its class inherits
from, at any depth through active `inherits` edges, has a member of the same name. JS/TS `constructor`
(run by `new`), VS Code's `activate` and `deactivate`, Jupyter's server-extension hooks
(`_jupyter_server_extension_points`, `_load_jupyter_server_extension`, `_jupyter_labextension_paths`)
and functions named `pytest_*` (pytest calls a plugin's or conftest's hooks) join the names left out.
These are names, not exports: an exported function is still listed when nothing uses it. Still listed,
and still to be checked by a person: a method passed as a value (`Thread(target=self._run)`), a
function stored in a dict or passed to a helper through an attribute of a parameter, and the methods of
an object handed to a framework (a test reporter's `onTestResult`).

**Addendum 2 (2026-12-13, the NumPy maintainer journey).** asv (airspeed velocity) runs benchmarks by
name, so NumPy's whole `benchmarks/` folder was listed as unused. A Python function or method in a folder
named `benchmarks` (asv's default `benchmark_dir`, at any depth) is left out when its name starts with
`time_`, `timeraw_`, `mem_`, `peakmem_` or `track_`, or is `setup`, `teardown` or `setup_cache`. The
rule needs both the folder and the name: a `time_it` or a `setup` elsewhere is still listed, and so is a
helper in `benchmarks/` with any other name. Ruled out: reading `asv.conf.json` for another
`benchmark_dir` (a later change may), and leaving every function in a `benchmarks` folder out.
- Addendum (2026-12-22, disputed callers): a function that only disputed calls reach (IDX-07: a precise
  indexer looked at the call and could not confirm its target) is not known to be unused, nor to be used. Until now
  it was listed as unused; it now leaves `unused.count` and `unused.items` for a list of its own
  (`unused.disputed`, `unused.disputed_items`), which the Health block shows apart. The price is a second list
  to read, some of it really unused. Rules out taking a disputed call as proof either way.

## ADR-45 Notes on symbols are kept on them by ID, fingerprint and text likeness after every pass

- Status: accepted (2026-12-11).
- Problem: NOTE-01 to NOTE-03 ask for notes on symbols that stay attached through edits, moves and
  renames, and are never lost silently. The `notes` table was in state.db, unused. The architecture
  names four anchors (ID, fingerprint, block path and text, git renames) but not when re-anchoring runs,
  what a fingerprint match is when several symbols share a body, or how alike a rename must be.
- Decision:
  - A note is on one symbol. It stores the symbol's ID, its fingerprint (the index's body hash, which
    ignores whitespace and comments) and its text as the file held it when the note was placed. While
    the symbol stays, each pass that finds its fingerprint changed stores the new fingerprint and text,
    so a later rename is compared with the latest text.
  - After every index pass that was not cancelled (an index job, the watcher's whole pass, or its pass
    over a few changed files, which is complete for those files), each note whose ID the index no
    longer holds is placed again: on the one symbol of the note's language with its fingerprint (a
    move); else on the symbol of the old file whose text, each symbol's own name set aside, is most
    alike, at least 0.8 by `difflib` and with no other as alike, when the stored text has at least 16
    tokens (a rename, with or without edits; shorter bodies such as `return 1` are too common). Such a
    note's state becomes `moved`. A note no step places becomes `needs_review`; it is never deleted, and
    it becomes `attached` again when its ID comes back. A user can move a note to any symbol, which
    ends a review. Each change of symbol or state publishes `note.anchor_changed`. A failure while
    re-anchoring is logged and never fails the pass.
  - REST: `GET /notes` (filters: symbol, status, anchor state, author, tag, folder), `POST /notes`,
    `GET`, `PATCH` and `DELETE /notes/{id}`. MCP: `list_notes`. Writing notes over MCP waited for the
    agent policy to cover it; MCP `add_note` now does (ADR-37 addendum).
  - No state.db change: the table had every column needed.
- Consequences: a note survives an edit, a move with the same body, and a rename in the same file. A
  rename together with a move to another file, or a heavy rewrite, goes to review. A cancelled pass
  never moves a note, as its index may be part way. Re-anchoring reads the files of notes whose
  symbol is gone, and each moved note's text, so its cost follows the notes that lost their symbol.
- Rules out, for now: notes on inner blocks (block paths and text context; since built as ADR-49), following git renames,
  likeness against symbols in other files, the `.codeithax/notes` files for git sharing (NOTE-04, since
  built as ADR-46) and notes over MCP that write (since built as the ADR-37 addendum: `add_note` only).
- Addendum (review of #157): re-anchoring holds the workspace's index lock, so it never reads an index
  another pass is part way through, and each write holds only if the note is still on the symbol it was
  read on, so a note a person moves meanwhile keeps their move. A note also stores the other symbols of
  its file when it was placed, or last refreshed after an edit (`anchor_peers`, state.db version 9); the
  fingerprint and likeness steps leave those out (and likeness the module), so deleting one of two
  twins, same-bodied or near, sends its note to review instead of onto the twin that was there all
  along. A note stored before version 9 gets its
  peers on the next pass while its symbol is still there; until then it is placed by ID and
  fingerprint only. The likeness step reads the file once and skips a
  candidate whose quick bounds are under 0.8.
- Addendum 2 (review of #159): peers are kept with their fingerprints then (`anchor_peers` holds ID ->
  body hash). A peer counts as there all along only while its fingerprint is the same, since a duplicate
  suffix can renumber (ADR-16: when the first of two `f` goes, `f~2` becomes `f`), and the note then
  follows its symbol to the new ID. Peers stored as a plain list of IDs count by ID alone and are
  refreshed with fingerprints on the next pass while the note's symbol is there.

## ADR-46 Notes are shared through git as one JSON file each, synced by content hash

- Status: accepted (2026-12-11).
- Problem: NOTE-04 asks that teams share notes through git (any remote) with no sync server. Notes live in
  state.db, outside the repository. Something must decide when a note becomes a file, when a file
  becomes a note, what a file that vanished means, and which side wins when both changed.
- Decision:
  - Sharing is a per-workspace setting, off by default (`GET`/`PUT /notes/sharing`). While it is on,
    every shared note (not private ones) is written to `.codeithax/notes/<id>.json` as soon as it is
    added, edited, moved or re-anchored, and its file is removed when it is deleted. A file has sorted
    keys, one field per line, `format_version` 1, the note's fields and its anchor (symbol, state,
    fingerprint, text, peers), so changes merge line by line. Files are written whole through a
    temporary file and a rename.
  - state.db stores, per note, the SHA-256 of the file as last written or read (`synced_hash`, state.db
    version 10). A sync (`POST /notes/sync`, on turning sharing on, and before and after re-anchoring
    in every pass that was not cancelled) compares each file with it: an unchanged file is left alone
    (and written again if the note changed here); a changed file replaces the note, unless the note
    changed here too and its `updated_at` is newer, in which case the note is written over the file; a
    note whose file was never written gets one. A note whose file was synced and is now gone is deleted
    only by an explicit sync, and only while the folder holds other note files; it is logged and
    published as `note.deleted`; notes read from files are published as `note.updated`. A file that is
    there but skipped (a link, too large, unreadable) never counts as removed. A pass keeps it and counts it as `missing`, so a checkout of a branch
    without the folder, a stash or a clean deletes nothing. A file that is not a valid note (bad JSON, a
    name that is not a 32-hex note ID, wrong field types, a body or tags `POST /notes` would refuse,
    over 1 MB, a link) and a file with a private note's ID are left alone and counted as skipped.
  - The folder is never followed out of the workspace: when `.codeithax` or `.codeithax/notes` is a
    link, or leads outside the workspace, nothing is read or written. A file is written as a new
    temporary file in the folder and renamed over the note's name, so a link committed under that name
    is replaced, never written through. A note's change and its file's write hold the workspace's notes
    lock, which every sync holds too, so a sync never reads a file whose note is part way through a
    change.
  - Turning sharing off leaves the files and forgets every `synced_hash`, so turning it on again writes
    every note afresh instead of reading a file removed meanwhile as a deletion.
- Consequences: teammates share notes with plain commit, push and pull; Code-Ithax never runs git
  itself. A pull's new and changed notes are read by the next index pass or an explicit sync; the
  watcher ignores `.codeithax`, so a pull that changes only note files waits for one of them, and its
  deletions wait for an explicit sync. Removing the last note file of a folder deletes nothing. Each note
  is its own file, so two people's notes never conflict, and edits of one note conflict only on the
  lines both changed, which git shows like any other conflict. When both sides edit one note between
  syncs, the newer edit wins whole. Files carry the author name each note was written with.
- Addendum (review of #162): `synced_hash` is the hash of a file's note as this program writes it, so a
  file that git or an editor changed only in form (CRLF line ends, key order, escapes) is not a change. A
  file that cannot be written (a read-only checkout, a full disk) is logged and leaves the note saved; the
  next sync writes it. A deleted note whose file cannot be removed is logged, and the next sync reads it
  back from that file (no tombstones, as below). Turning sharing on and each pass publish `note.updated` for the notes
  read from files.
- Rules out, for now: a note deleted while sharing is off keeps its file and comes back when sharing
  is turned on again (no tombstones); merging two edits of one note field by field, a sync server, encrypting files,
  private notes in the repository, and editing or deleting notes over MCP (adding them is the ADR-37
  addendum).
- Addendum (senior and principal journeys, 2026-12): `GET` and `PUT /notes/sharing` say `ignored` when
  the repository's ignore rules leave `.codeithax/notes` out (many projects ignore `.codeithax/` whole), and
  the Notes screen says so and how to change `.gitignore`: until then shared notes were written where nobody
  else would get them, silently. The `.gitignore` files from the repository's top folder down decide, read by
  Code-Ithax itself, so the answer is the same for SHA-1 and SHA-256 repositories; it never edits them. A person's own
  exclude files (global, or `.git/info/exclude`) are not read, since nobody else has them.



## ADR-47 Users rename and pin module clusters; both are kept in state.db by their files

- Status: accepted (2026-12-11). Amends ADR-43.
- Problem: ADPT-01 lets the user rename and pin clusters. Cluster ids live in the disposable `index.db`
  and change when a cluster loses most of its files or the index is rebuilt, so a rename or pin keyed
  by id alone would be lost; clusters are computed again whenever a sub-project changes, so a pin must
  hold its files against Louvain.
- Decision:
  - `state.db` version 11 adds `cluster_overrides` (id, subproject, name or NULL, pinned, members as a
    JSON list of file paths, updated_at). The base schema's `cluster_pins` table was never written and
    stays unused. `PATCH /clusters/{id}` with `name` ('' gives the computed name back, at most 200
    characters, runs of spaces made one) and/or `pinned` writes it, with the cluster's files as they are
    then; a row with neither a name nor a pin is removed.
  - A pinned cluster keeps its id and its files that still exist: they are taken out before community
    detection, the other files are clustered without them, and new files never join it. Pinned ids and
    files are part of the sub-project's input digest, so a pin or unpin computes it again.
  - A rename that is not pinned goes to the cluster of its sub-project that shares most of its files
    (Jaccard at least 0.5, as ids are kept); its row then moves to that cluster's id and files, so it
    follows a cluster that drifts slowly or gets a new id after a rebuild. One that matches no cluster
    is kept, unshown, until one does.
  - `/clusters` and `level=cluster` nodes show the user's name as `name`, with `auto_name`, `renamed`
    and `pinned` on `/clusters`. MCP `list_clusters` reads them; agents cannot rename or pin. The tool
    replaces the `codeithax://clusters` resource the spec listed: like every other read it takes a
    `path_prefix`, and the server offers no resources yet.
  - Addendum (review of #163): an override whose cluster kept its id takes that cluster before any
    rename is matched by files, so when two renamed clusters merge the one whose id survives keeps its
    name. A change computes the clusters and reads and writes its override under one hold of the
    store's (reentrant) cluster lock, so no other request moves the rename in between.
  - Symbol names are part of the input digest too, so a rename of symbols with the same links names the
    cluster again (the stored names were stale before). Cluster computation locks per store, not per
    process. These come from ADR-43's review.
- Consequences: renames and pins outlast index rebuilds and schema bumps. A pinned cluster can grow
  stale as the code changes (a file that moves leaves it); the user unpins it to let Louvain take it
  back. Reading symbol names on every request keeps a current request at 0.14 s on the 5,300-file
  benchmarks. Rules out: renames that move to a cluster sharing less than half their files, pins that
  pull in new files, and renames or pins by agents.

## ADR-48 Bookmarks are anchored as notes are; node styles are keyed by symbol ID alone

- Status: accepted (2026-12-11). Extends ADR-45.
- Problem: ADPT-08 asks that bookmarks survive edits and renames "through the same anchoring as notes",
  and ADPT-07 that custom labels, colours and tooltips be tied to stable symbol IDs and kept per
  workspace. The base schema had both tables, but `bookmarks` held only a symbol ID and a fingerprint,
  not the text and file peers that ADR-45's likeness step needs, and nothing wrote either table.
- Decision:
  - `state.db` version 12 gives `bookmarks` the anchor columns of `notes`: `anchor_symbol` (was
    `symbol_id`), `anchor_fingerprint`, `anchor_text`, `anchor_state` (attached, moved, needs_review),
    `anchor_peers` and `updated_at`. The migration copies every row; the old fingerprint column was
    never written, so no fingerprint is carried and an old bookmark whose symbol is gone waits for review.
  - After every index pass that was not cancelled, under the same index and notes locks, the notes
    re-anchoring of ADR-45 runs again over `bookmarks` (`notes.reanchor(ws, "bookmarks")`): ID, then
    fingerprint, then text likeness in the same file, with the same rules for peers, and each write only
    while the bookmark is still on the symbol it was read on (`Store.set_anchor`). Changes publish
    `bookmark.anchor_changed`. A bookmark is never deleted for losing its symbol.
  - REST: `GET /bookmarks` (filters `id`, `category`, `state`, `prefix`; the answer lists every category
    in use), `POST /bookmarks`, `PATCH` and `DELETE /bookmarks/{id}`. A category has at most 100
    characters and a comment at most 10,000; blank means none. Bookmarks stay in `state.db`: they are
    one person's and are not shared through git.
  - Node styles stay keyed by symbol ID alone, with no re-anchoring: a label (80 characters), a colour
    (`#rrggbb`, stored in lower case) and a tooltip (2,000 characters), each optional; a style with none
    is removed. `GET /node-styles`, `PUT` and `DELETE /node-styles?id=` (symbol IDs hold `/`, so the ID is
    a query parameter, as elsewhere). A style can be set only on a symbol the index holds, but one whose
    symbol is gone is kept, and can still be changed, until the ID comes back. Changes publish
    `node_style.changed`. Sharing styles through git comes with saved views (not yet).
  - No MCP tools: bookmarks and styles are the user's view of the code, not facts an agent needs.
- Consequences: one re-anchoring code path serves notes and bookmarks, so a fix to one fixes both. A
  style follows its symbol through edits in place and moves that keep the qualified name and file, but
  not a rename or a move to another file (the user styles the new ID). Rules out: bookmarks in shared
  files, styles that follow renames, colours outside `#rrggbb` (theme names), and agent writes to
  either.

## ADR-49 Notes on inner blocks are found by block path, confirmed by the block's text

- Status: accepted (2026-12-11). Extends ADR-45 (its third anchor) and ADR-46 (the file format).
- Problem: NOTE-01 and UC-07 allow notes on inner blocks, and the symbol ID format has a block part
  (`.../if[2]/for[1]`), but the index holds no blocks and ADR-45 left the block anchor out. A block
  moves within its symbol as code is added above it, and its path changes when a sibling of its kind
  is added before it.
- Decision:
  - `lang/blocks.py` lists a symbol's inner blocks from a tree-sitter parse of its file, on request:
    `if`, `for`, `while`, `do`, `try`, `with` and `match` (Python), `switch` (JS, TS, C++); a segment is
    `<kind>[n]`, n counting from 1 the blocks of that kind directly in the same parent, in source order.
    Nested functions, lambdas and classes are symbols of their own, so their blocks are not counted. The
    symbol's node is the outermost function or class node that starts within its lines and ends on its
    last line. Blocks are not stored in `index.db`: no schema change there and no cost to indexing.
  - `state.db` version 13 adds `notes.anchor_block` (JSON path, text, first and last line; NULL for a
    note on a whole symbol). A note's `anchor_symbol` stays the symbol, so ADR-45's steps place it
    first; `POST /notes` (and MCP `add_note`, and a move by `PATCH`) take a symbol ID with a block path
    and refuse one with no such block (404). Notes serve `block_path` and `block_lines`.
  - After the symbol is placed on a pass, the block is the one at the same path whose text is at least
    0.8 alike (token likeness), its lines and text then kept current; else the one block of the symbol
    that is as alike, needing an exact copy for texts under 16 tokens (`moved`); else `needs_review`,
    with the block kept, and `attached` again when it comes back. Path changes publish
    `note.anchor_changed`.
  - Shared files: a note on a block is written as `format_version` 2 with `anchor.block`; a note on a
    whole symbol stays version 1. A Code-Ithax that reads only version 1 skips such a file (a skipped
    file is never a deletion), so it never strips the block. A version 2 file needs a valid block.
- Consequences: notes on blocks survive edits above them, new sibling blocks and symbol renames. Every
  pass parses the files of notes on blocks once per note, which follows the number of such notes, not
  the size of the project. A person's hand move to another block of the same symbol made between
  re-anchoring's read and write can be overwritten, as the write checks only the symbol. Rules out:
  blocks as graph nodes or tree rows (VIEW-03 inner blocks need their own decision), bookmarks on
  blocks, `else` and `elif` arms as blocks of their own, and prefix or suffix context.
- Addendum (reviews of #170): a nested function or class has blocks of its own only when the index
  holds it as a symbol (a nested `def`, a named arrow function); blocks in an anonymous callback or
  lambda are the outer symbol's, so they can take notes. Of two symbols on one line, the one whose
  definition starts at the symbol's column is used. A shared file holds a block's path and text but
  not its lines, which change with every edit above it: reading a file keeps the note's own lines when
  its symbol and path hold, else they are unknown (`block_lines` null) until the next pass places it. A change of
  lines alone publishes `note.anchor_changed`, so clients refresh `block_lines`. `GET /symbol/blocks?id=`
  lists a symbol's blocks (path, kind, lines) for the web app to offer them. A file that still holds
  lines (as #170 wrote them) is read with its lines ignored. Block text is kept with `\n` line ends, so
  clones with CRLF files hold the same text.
- Addendum 2 (third review of #173): a Code-Ithax built from #170 refuses a format 2 file without
  lines and skips it (a skipped file is never a deletion), so every clone that shares notes on blocks
  needs this version. After the upgrade, each block note's file that #170 wrote with lines is written
  again once, without them, on the first sync, because the note's encoding no longer matches the file.

## ADR-50 Pasted stack traces are mapped to symbols by path and line, and grouped by their project frames

- Status: accepted (2026-12-11). First part of Phase 3 error tracing (TRACE-02 for Python, TRACE-03,
  TRACE-10, TRACE-11).
- Problem: a stack trace names files as the machine that ran the code saw them (another checkout, a
  CI runner, a virtual environment), lines of a version of the file that may have moved since, and
  frames in installed packages and the standard library. The same failure is pasted many times with
  other messages and line numbers. Traces and log excerpts carry tokens, passwords and keys.
- Decision:
  - `codeithax.errors` holds parsers, which return facts only (like the adapters, they import no
    store, API or MCP code). `errors/python.py` reads a Python traceback as Python prints it, keeping
    the last exception of a chain with its frames and the earlier ones as "Type: message" causes, and a
    pytest failure report in `--tb=long` (the function is the `def` each entry's source shows) and
    `--tb=short` form: its first failure (each starts with a `____ name ____` header), as the last
    exception of its chain. Lines over 10,000 characters are never frame lines, so parsing stays linear. Node, V8 and C++ parsers come next, in the same shape.
  - A frame is a library frame when its path (only the part inside the workspace root, for a path
    under it) has `site-packages`, `dist-packages` or `node_modules`, is the standard library
    (`lib/python3.x`, `lib64/python3.x`, `Python3x/Lib`), or is not a file (`<frozen ...>`,
    `<string>`). Otherwise its file is the indexed path it names: relative to the workspace root, a
    relative path the index holds, or else the longest indexed path of two or more parts that the
    frame's path ends with (never a file name alone). A trace deeper than 1,000 frames keeps the
    outermost and innermost 500 with a library frame between them that says how many were left out. A
    project file the index does not hold is `unmapped`. The frame's symbol is the innermost symbol whose
    lines hold its line; when that symbol is not the function the frame names (`<module>`, `<genexpr>`
    and the like excepted), the file's one symbol of that name, so a trace from an older version of the
    file still lands on its function.
  - Each served frame says `edge_from_caller`: whether the index has a call edge (disputed ones too)
    from the frame before it, `null` unless both are symbols. A recursive call counts as its own edge.
    It is computed on read, so it follows the index. Raising edge confidence from traces is TRACE-08,
    not this decision.
  - `path_fingerprint` is the SHA-256 of the exception type and the project frames (symbol IDs; path
    or file and function name when unmapped; all frames when none is a project frame). A trace with the
    fingerprint of a stored error is a repeat: the entry keeps its ID and `first_seen`, counts one more
    and takes the new message, trace and frames.
  - `core.logging.redact` redacts the message, causes, frame files and raw trace before they are
    stored, so no reader (the Errors screen, an agent, a Phase 5 LLM route) sees a secret. Its patterns
    gain bearer tokens, JWTs, Slack and GitHub tokens, a URL's `user:password`, private key blocks and
    quoted `password='...'` values; logs use the same patterns.
  - `state.db` version 14 adds `errors.lang`, `error_type` and `causes` (JSON), the `errors_by_path`
    index, and `error_frames.name` and `path`. REST: `POST /errors {trace, source}` (201; 400 when the
    text holds no traceback; at most 1,000,000 characters), `GET /errors` (last seen first, paged),
    `GET /errors/{id}`, `DELETE /errors/{id}`; `error.traced` events. MCP `trace_error` (source `mcp`)
    reads and stores only, so it is not under the agent policy of ADR-37.
- Consequences: a trace pasted from CI maps to this checkout's symbols without setup. Frames are mapped
  once, when the trace is stored: a re-index does not move them (re-mapping stored errors comes with the
  Errors screen). Two different failures through the same project frames with the same exception type
  are one entry. The redaction is pattern-based and can miss a secret in a form it does not know, or
  redact a value that only looks like one. Rules out: guessing a frame's file by its name alone, frames
  matched to symbols across files, and storing unredacted traces.
- Addendum (Node stacks, TRACE-02): `errors/node.py` reads a Node or V8 stack as `err.stack` gives it
  and as Node prints an uncaught error (source line and caret first): the `Type: message` block just
  before the first `at` line (a `[ERR_CODE]` after the type is dropped), frames reversed to outermost
  first; `file://` URLs become paths; `Object.foo` names `foo`, `new Foo` names `Foo`, `async run`
  names `run`; an `eval` frame is left out and the frames around it are kept. Node's own modules
  (`node:...`) are library frames. A `new Widget` frame keeps the innermost symbol when that is a
  `constructor` of `Widget`; other frames still follow the moved-function rule above. Errors from
  these stacks have `lang` `javascript`. The message head is in the block of non-empty lines just
  above the frames (its first `...Error` line, else its first `Type: text` line); when that block has
  none (a message may hold blank lines, as `assert`'s do), the nearest `...Error` line above it, never
  past the caret under Node's source line. A last
  frame ending ` {` (the error's properties follow) is kept, and each `[cause]: Type: message` is a
  cause. Node 14's own modules (`internal/...` with no extension or `.js`, not indexed, in JavaScript
  errors only) are library frames too. `Uncaught TypeError: x` (the REPL, browsers) is a head, and
  `at async file:///p/main.mjs:3:1` a frame. Not yet: source maps for compiled TypeScript, the frames
  of a cause.
- Addendum 2 (C and C++ reports, TRACE-02): `errors/cpp.py` reads sanitizer reports (AddressSanitizer,
  LeakSanitizer, ThreadSanitizer, MemorySanitizer: the `ERROR:` or `WARNING:` line and the stack under
  it; the allocation and free stacks after it are left out; UndefinedBehaviorSanitizer: the
  `file:line:col: runtime error:` line, and the stack below it when `print_stacktrace=1` printed one)
  and gdb and lldb backtraces: the stack of the thread that stopped, whose innermost frame is the one
  the debugger printed when it stopped (gdb on the line after `Program received signal`, lldb under
  `* thread #N`), else the longest run of frame lines. A gdb frame needs an address, a library
  (`from`) or a source file (`at file:line`, the file a path or a name with an extension). The type is `<Sanitizer>: <kind>` (`AddressSanitizer: heap-buffer-overflow`; a UBSan kind with
  its addresses and numbers replaced, `load of misaligned address <addr> for type 'int'`, so repeats group),
  the signal a debugger shows (`SIGABRT`), the exception type of `terminate called after throwing an
  instance of '...'` (message from `what():`), else `backtrace`. Names lose their scope, template
  arguments and parameters (`shop::Cart::total(int) const` names `total`), as the index names C++
  functions; they are printed demangled, and a mangled name is kept as it is. A frame with no source
  line is named by its module in angle brackets (`<libc.so.6>`) and is a library frame, so a project
  built without debug information has no mapped frames. A C or C++ frame the index does not hold is a
  library frame (system headers, the C library, a sanitizer's runtime) when no indexed file has its
  file name and its file is an absolute path outside the workspace, a path relative to where that
  library was built (`./nptl/pthread_kill.c`, `../csu/libc-start.c`) or a bare file name; any other (a
  file inside the workspace, a relative path such as `src/new.cpp`, a file whose name an indexed file
  has) stays unmapped. So an unindexed project file named by an absolute path from another machine,
  or by a `./` path, is counted as library unless an indexed file has its name. lldb prints a bare file name (`b.cpp`): for every language a bare name now
  maps to the one indexed file of that name, and to none when two share it. This replaces "guessing a
  frame's file by its name alone" in the consequences above for that one case: the name must be
  unique in the index. Errors from these reports have `lang` `cpp`. Not yet: sanitizer frames
  whose paths hold spaces, Windows debuggers (WinDbg, Visual Studio); demangling: addendum 5.
- Addendum 3 (errors from failing tests, TRACE-01): a test run stores the error of each failing test
  whose result carries a stack, with source `test` and the test's ID and the run's job ID (`errors.test_id`
  and `run_id`, state.db version 15; a repeat takes the latest test and run). A pytest result's stack is
  pytest's long report, which ADR-50 already reads. A JavaScript result's stack (`    at` lines) gives the
  frames; the type is the one the message's first line names (`TypeError: ...`, `AssertionError
  [ERR_ASSERTION]: ...`), else `Error` (Jest's `expect(received).toBe(...)`); a Mocha result keeps `err.stack` whole as its stack,
  and that stack's own head (`TypeError: x`) gives the type, which Mocha's `err.message` leaves out,
  and the message is the rest of it, kept whole, so a matcher's `Expected: 3` line is never the type. A stack no parser reads (a C++ assertion with no frames) stores no error. The
  errors are stored at the end of the run, after its results, and each is announced as `error.traced`;
  the run's result counts them (`errors`). A result the runner made up for a test that never reported
  (stopped, timed out, could not start) stores none: it says nothing about the code. Their calls are
  runtime evidence as a pasted trace's are (ADR-53 addendum), with one edge sync for the run, not one per
  failure. Rules out: errors from block runs until the block runner exists (Phase 4), and asking before
  storing a failing test's error: the run was asked for, on trusted code.
- Addendum 4 (source maps, TRACE-02): a Node frame keeps its column, and a frame in compiled JavaScript
  (`.js`, `.mjs`, `.cjs`, not a library frame) whose file lies inside the workspace is moved to the
  original source, line and column its source map gives (`errors/sourcemap.py`, version 3 maps, read from
  the format's description). The map is the one the file's last `sourceMappingURL` comment names: inline
  (`data:` Base64) or a file, both only inside the workspace (links resolved), at most 50 MB. A source is
  placed relative to the map's folder after `sourceRoot`; a source with a URL scheme (`webpack://`) names
  no file, and its frame stays compiled. The frame keeps its function name; the stored raw trace keeps the
  compiled locations. The comment is looked for in the file's last 200,000 bytes, or on the file's last
  line when that line starts before them (a long inline map; a file read whole only when it is at most
  4/3 of 50 MB plus that tail, the Base64 of a map within the limit, which is checked on the decoded map). Maps are read before the index lock is
  taken, after a trace deeper than `MAX_FRAMES` is cut, and once per file and version for all the
  failures of one test run. Rules out: maps fetched over the network, a map found by
  name only (`x.js.map` with no comment), and maps for a trace from another machine whose compiled files
  are not in this workspace.
- Addendum 5 (2026-12-12, demangling): a C++ frame whose name is an Itanium ABI mangled symbol
  (`_Z...`, which gdb prints with `set print demangle off` and some tools print when no symbolizer ran)
  is read for its function name by `errors/demangle.py`: the last component of the name, a constructor
  as its class and a destructor as `~` and its class; scopes, template arguments and parameter types
  are skipped; every construct that ends with `E` (template arguments, nested and local names,
  argument packs, literals, closures) is counted, so an inner one never ends an outer one. It is
  written from the ABI's grammar and runs no program (no `c++filt` or
  `llvm-cxxfilt`, so nothing outside the process and nothing to trust). Operators, local entities
  (`_ZZ`), special names (`_ZT...`) and anything it cannot follow keep the name as printed. Rules out:
  printing full demangled signatures, and MSVC mangling (`?f@@...`), which Windows debuggers are not
  read yet anyway.
- Addendum 6 (2026-12-12, index maps): an index map (`sections`, each an `offset` and an embedded `map`)
  is read as one map: a position is looked up only in the section that holds it (the last offset at or
  before it), relative to that offset (its column only on the offset's own line); sections are kept
  apart, so memory follows the map's text and not its offsets. Sources keep their own `sourceRoot` and
  are placed from the map's folder as before (a section's source is returned through the index map's
  own source list, which the caller places). Sections must come in order. A section that names a `url` instead of embedding its map, or embeds an
  index map, makes the whole map unread (the frame stays compiled), as the format's current revision
  allows only embedded maps. This replaces addendum 4's "rules out index maps".

## ADR-51 Entry points are index facts; execution flows are walked over call edges on request

- Status: accepted (2026-12-11). Replaces the `flows` table that the architecture planned (never filled).
- Problem: ADPT-02 asks for execution flows from entry points (main, CLI commands, HTTP routes, tests),
  detected per framework and confirmed by coverage. Storing every flow would mean walking every entry
  point's calls again after each pass, and a flow stored at one index generation is wrong at the next.
  A route often names its handler in another file (a Django `urls.py`, an Express router), and that
  name is bound only after imports are resolved.
- Decision:
  - Adapters return entry points as facts (`FileFacts.entries`, `lang/entries.py`), only in a file that
    imports the framework: FastAPI and Flask route decorators (`.get`/`.post`/... , `.route`,
    `.api_route`, `.websocket` with a path starting `/`; methods from `methods=`, else GET), click and
    typer `.command`/`.group`, Django `path`/`re_path` with a view named by a plain or dotted name,
    Express `X.get|post|...|all('/path', ..., handler)` with a named handler, Python
    `if __name__ == "__main__"` and Node `if (require.main === module)` at the top level (the module is
    the entry), and a C++ `main` at file scope. Tests are entry points too, read from `symbols.is_test`
    (functions, methods and test symbols).
  - `index.db` version 27 holds them in `entry_points`: the file's own symbol (`sid`), or the reference
    naming the handler (`ref_id`, found by its line and column), read through `refs.dst` so that the
    entry follows the binding. An unbound handler gives no entry point.
  - Flows are walked on request over `calls` edges at `min_confidence` (default medium), at most 5 deep
    and 2,000 steps. From an entry point: one flow, the callees it reaches, each with the depth it was
    first reached at. Through a symbol: one flow per entry point among its callers, the shortest call
    path from it, mains first, then CLI commands, routes and tests.
  - Confirmation: a step is `covered` when a `covers` edge reaches it (a test's fresh coverage ran it,
    ADR-34); a call is `observed` when it has runtime evidence (ADR-35); a flow is `confirmed` when every
    step is covered. `GET /flows` lists entry points; `GET /flows/trace` traces; MCP `list_entry_points`
    and `trace_flow`. The list of entry points is a tool rather than a `codeithax://flows` resource, as
    ADR-47 did for clusters: a resource has no workspace argument.
- Consequences: flows always match the current index and cost nothing to keep; a trace through a hub
  reads its callers once per level. Unchanged files are extracted again once (schema 27). Rules out:
  inline handlers (an Express arrow function or a lambda has no symbol), class-based Django views
  (`View.as_view()`), routes registered by calls (`add_url_rule`, `add_api_route`), console scripts
  declared in `pyproject.toml`, and routes whose path is not a plain string.
- Addendum (change detection, ADPT-03): `impact` takes a symbol or a unified diff. A diff's new-side
  lines are read against the index as it is, which holds the working tree: each added line, and for a
  removal no added line replaces, the lines either side of it (a removal at the end of a function names
  the function, and may name the next symbol too: more tests rather than fewer). Hunk line counts say
  where a hunk ends, so a removed `-- ` line is not a file header; lines split at `\n` only, and git's C-quoted paths are unquoted. Paths are relative to the workspace folder (`git diff --relative` run there). Each line names the innermost symbol
  around it other than the module, else the module; a deleted or emptied file names every symbol the
  index still has for it, and paths the index lacks are listed as `unindexed`. Callers are walked over `calls` edges as flows are (default
  medium, depth 3), each keeping the changed symbol it reaches (`via`); the entry points among the
  changed symbols and callers are the flows affected. Tests come once each, in their best tier:
  `changed` (the test itself, or code of its file outside any test: a fixture, a helper, module code), then `coverage` (their coverage ran a changed symbol, read from `coverage_links` with stale rows kept and
  marked `stale`, since a change makes its own file's coverage stale), then `static` and `naming`
  links to a changed symbol, then `reachable` (linked to an affected caller, its own coverage ran one, or it is one itself; coverage is read test by test, never widened to a test file). `POST
  /impact` (body: the diff can be large) and MCP `impact`. Rules out: reading the diff's old side
  against an older index, and running git from the server to get the diff.
  Paths come from the `diff --git` line: git's `a/` `b/` prefixes and `diff.mnemonicPrefix`'s `i/` `w/`
  `c/` `o/` are stripped only when both names carry one (`--no-prefix` keeps paths whole); without a
  `diff --git` line only `a/` and `b/` are. A hunk also
  ends at the next `@@`, `diff ` line, or `---`/`+++`/`@@` run, so overstated counts cannot swallow the
  next file. A pure rename names both paths whole; a combined (merge) diff is not read and its files are
  listed as `unread`. In a git diff every file starts with `diff --git`, so only plain `diff -u` output
  is checked for headers inside a hunk. Coverage rows whose symbol the index no longer has, in a file the diff names, are
  code the change removed: their tests come under `coverage`, marked stale, and the symbols are listed
  as `removed`. `limit` caps changed symbols, callers and tests alike; `truncated` says one was cut.
- Addendum 2 (graph queries, MCP `query_graph`, `POST /query`): agents query the index in SQL over four
  documented views: `v_symbols`, `v_edges`, `v_files` and `v_entry_points` (schema 28 adds the last
  two). The query runs only in `codeithax.store`, on its own connection that opens `index.db` read-only
  through a `mode=ro` URI with `query_only` set; `state.db` (user data) is never attached. A SQLite
  authorizer allows only `SELECT` and recursive CTEs, reads only of those views (and the tables they
  read on their behalf), and functions from an allowlist (no `load_extension`, no file or random-blob
  functions); every other action is denied. Before the query is prepared, its tokens (comments skipped;
  a string
  that may stand for a table name counts as one: after `FROM`, `JOIN` or a dot, and after any comma or
  `(` outside the parentheses of an `IN` list or a call, select lists and `GROUP BY` included, since a
  `USING` or `NATURAL` join through it compares columns the authorizer never sees; telling clauses apart
  by keywords is not done, as a quoted or keyword alias such as `"where"` or `window` would fool it)
  are checked: a table of `index.db` or `sqlite_master` named other than as an `AS`
  alias is refused, and so is a CTE or window named like a view, since SQLite reports a CTE's reads
  under its name as it does a view's. The authorizer allows a read with no column (SQLite flattens a
  count over a view into one) only of a table a view reads, or of a CTE; never of `meta`,
  `sqlite_master` or another table. Strings and blobs are capped at 1 MB each (`SQLITE_LIMIT_LENGTH`) and the rows
  returned at 8 MB of text in all (`truncated` past it). A progress handler (every 500 instructions) and the row fetch stop a query after 2 s; at most 1,000 rows
  (default 100), `truncated` when more were there; blobs come back as hex; SQL over 20,000 characters
  is refused. Consequences: the views are the contract, so a table can change under them without
  breaking agents' queries, and a view change needs an index schema bump. Rules out: writes of any
  kind, `ATTACH`, `PRAGMA`, reading base tables directly, Cypher or another graph language.
- Addendum 3 (2026-12-12, test fixtures): a repository's test fixtures are sample projects its tests
  index, and their mains and tests are entry points of those samples, so they stay in the list. Within
  each kind they come after the rest (a file under a folder named `fixtures`), and `GET /flows` answers
  `by_kind`, the count of each kind for the whole query, so a list of 990 says it is mostly tests.
  Rules out hiding fixtures: a project whose real code lives under a `fixtures` folder keeps its entries.
- Addendum 4 (2026-12-14, a package's `__main__.py`): `python -m package` runs the package's
  `__main__.py`, which usually has no `__name__` guard (`raise SystemExit(main())`), so the file is a
  `main` entry point with detail `python -m`, at its first statement other than imports, definitions,
  `pass` and the docstring; the module is the entry, as for a guard. A file with a guard keeps the guard's
  entry, and one with nothing to run has none. Index schema 41 (42: comments before the docstring are skipped). Rules out treating any other file's
  module-level code as an entry point: it runs on import, not from outside.
- Addendum 5 (2026-12-22, change detection follows reads): `impact` walks `reads` edges beside `calls`
  when the thing read is a constant, enum, variable, attribute, function or method, so a change to a constant
  reaches the code that uses it, and a function handed on by name (a callback) reaches the code that hands
  it on. A read of a class or a module is not followed: `isinstance(x, Store)` or an import would make
  most of a project "affected". A constant or variable that a method is called on (`PATTERN.sub(...)`) has a
  `reads` edge too since index version 49: one of the same file, or an imported name in capitals. Another name
  brought in by `from m import name` or a JavaScript import (`logger.info(...)`) may be a module or a class,
  which one file cannot tell: since index version 50 it is kept with a mark (`refs.hidden` 2, `how`
  `receiver`), and the import tier makes it a read when it finds a variable or constant of the project. Any
  other stays out of every list and count, since the call itself shows the use, and is never matched by name.
  Edges changed (HIST-06) reads one file at a time, so it leaves these reads out.
- Addendum 6 (2026-12-22, what an answer left out): disputed calls stay hidden by default (IDX-07), but no
  answer may read as "nothing calls it" because of that. `GET /symbol` always counts the callers and
  callees known only by a disputed call (`disputed`). `impact` counts the callers within its depth that it
  left out (`hidden`: `disputed`, and `low_confidence` for those below `min_confidence`), and follows
  disputed ones with `include_disputed`. `GET /symbol/calls` (`get_callers`, `get_callees`) counts those left
  out of its walk (`disputed`). The web app says the count wherever a list is empty or short for
  that reason, with a button that shows them; the Flows tab counts the symbol's own callers, not those
  further up. Rules out turning disputed calls on by default.
- Addendum 7 (2026-12-23, the project's own entry points first; replaces the order of addendum 3):
  `GET /flows` lists entry points by where they stand, then by kind: the project's own, those only a test file
  declares, those under a folder named `fixtures`, and tests last. With kinds first, a fixture's `main` or a
  route made in a test came before the project's own commands and routes, so a reader met sample code first.
  Fixtures stay in the list and `by_kind` counts them as before. Rules out one list per kind across the whole
  repository: ask for a kind to get that.

## ADR-52 Suspects of an error are ranked on request from coverage, distance, changes, writes and tests

- Status: accepted (2026-12-11). Leaves the planned `suspects` table unwritten.
- Problem: TRACE-05 asks for a short list of likely causes of an error, each with the reasons behind
  its score. The signals (tests' last results, coverage, history, the working tree) change after the
  error is traced: a stored ranking would be stale after the next test run or commit.
- Decision:
  - Candidates are the mapped symbols on the error's path and the symbols with a `writes` edge to a
    variable that the raising symbol (the innermost mapped frame) reads at the raising line, by the
    evidence lines of its `reads` edges (not disputed).
  - Each candidate gets up to five signals, each a value from 0 to 1 with a weight; the score is their
    weighted sum: `coverage` 0.4, the Ochiai score `f / sqrt(F * (f + p))` with `f` and `p` the
    candidate's failing and passing tests (by their last result, from `coverage_links`, stale rows
    included) and `F` all tests whose last result is failed or error, given only when `f > 0`;
    `distance` 0.25, `1 / (1 + d)` with `d` its position among the path's distinct mapped symbols,
    counted from the raising frame (the raising symbol 0, its direct caller 1; path symbols only);
    `changed` 0.15, when its file changed since its coverage was measured, or its newest history row is newer than the last passing run of a test that ran it; `writes` 0.15; and
    `untested` 0.05, when no test is linked to it and none ran it. Ties go to the nearer symbol.
  - Suspects are computed when asked: `GET /errors/{id}/suspects?limit=` (1 to 50, default 20) and MCP
    `error_suspects`; `POST /errors` and MCP `trace_error` return the first five as `suspects`. Each
    reason carries its signal, value, weight and a sentence, and the coverage reason the failing tests
    (at most 10).
- Consequences: a test run or a walked commit changes the ranking without a re-trace, and nothing goes
  stale. Weights are constants for now; per-workspace weights come with the settings screen. Without
  coverage and results the ranking rests on distance, writes and tests. Rules out: storing rankings
  (the `suspects` table stays empty), and LLM input to the score (TRACE-06 explains, it does not rank).
- Addendum (2026-12-23, edits not committed): `changed` also holds for a symbol whose code differs from HEAD's
  (HIST-02's comparison, of the candidates' files only), and that reason is the one given: before, an edit
  counted only once a coverage run or a commit had seen it. A folder without git gives no such reason. A module
  counts when nothing but the code outside its functions and classes changed; with both, only they are named.

## ADR-53 An error's path is drawn from its frames, joined by call edges or by calls only the trace shows

- Status: accepted (2026-12-11).
- Problem: TRACE-04 asks to draw an error's path on the graph, from the entry point to the function
  that raised it, with the callers, data and tests around it. The focus graph (VIEW-02) walks edges
  from one symbol and does not know which of them the error took; and a trace can show a call the
  index lacks (a dynamic call, a callback), which must still be drawn.
- Decision:
  - The path is the error's mapped frames, outermost first; frames of one symbol in a row (a
    generator expression, a lambda the index does not split out) merge into one step. The first step
    is where the trace enters the project. A recursive symbol keeps the step it first appears at.
  - Consecutive steps are joined by the index's `calls` edge between them when there is one, at any
    confidence and even if disputed, since the trace proves it. Otherwise by an edge with `indexed`
    false, `resolver` "trace", no confidence and the caller frame's line. No edge is stored:
    runtime edges from traces are TRACE-08's work.
  - Beside each path symbol come up to `around` (0 to 20, default 5) symbols of each role, at
    `min_confidence` and with disputed edges only on request: `test` (tests or covers it), `caller`
    (calls it, off the path) and `data` (variables it reads or writes). A symbol in two roles keeps the
    first in that order. Strongest edges are kept first, then by ID; `truncated` says one was cut.
  - Served as `GET /errors/{id}/graph` and MCP `error_graph`, computed on request like suspects
    (ADR-52), with nodes and edges shaped like the focus graph's plus `role`, `step`, `line`,
    `on_path` and `indexed`.
- Consequences: the drawing follows the index as it is now: after a re-index, a symbol no longer in
  the index leaves the path. Suspects are a separate call; the client marks them on the path. Rules
  out: walking further than one step from the path (use the focus graph from any node), and storing
  the path's runtime edges here.

### ADR-53 addendum: traced calls are runtime evidence; left-out frames break the path (TRACE-08)

- Status: accepted (2026-12-11). Extends ADR-35 to traced errors.
- Problem: a trace proves the calls it shows, as a test run does, but ADR-53 only drew them. And joining
  two steps with library or unmapped frames (or a symbol no longer indexed) between them drew a call the
  trace does not show.
- Decision:
  - When an error is traced, each pair of frames next to each other whose symbols are different, whose
    current spans hold the frames' lines and which the frames name (a `<genexpr>`-like frame counts for
    the function around it as the caller only: as a callee the call went to the lambda; a `<module>`
    frame only in module-level code), is stored in `observed_calls`
    under run `error:<id>`, against the files' indexed content hashes, and the runtime edges are synced
    at once. ADR-35's rules then apply: a `calls` edge, resolver `runtime`, confidence high, until either
    file changes. Deleting the error keeps its calls: the call happened, and a test run or another error
    may hold the same row (its key has no run).
  - `GET /errors/{id}/graph` returns `gaps`, the positions in `path` whose step follows left-out frames;
    no edge joins such a step to the one before, and frames of one symbol merge only when next to each
    other.
- Consequences: a dynamic call seen in a trace shows on the graph and in references as a confirmed call,
  and `edge_from_caller` is true for it from then on. A pasted trace (by a person or an agent) is trusted
  as test runs are. A trace carries no file hashes, so the name and span checks are a heuristic: they
  set aside a trace whose functions have moved or been renamed, but a trace from an older commit in
  which the function kept its name and lines counts against the current file until it changes. Like a test run's calls, a trace's calls mark
  the flows whose edges they cover as observed (ADR-51), so a pasted trace can confirm a flow. The calls
  are checked and stored, and the edges synced, under the workspace's index lock, as an index pass is. Rules out: evidence from frames
  separated by library code (a callback through a framework) until the framework's call is known.
- Addendum 2 (reviews of #196): a `<module>` frame is module-level code when no function, method or test
  holds its line, and then stands for the module (a line such as `app = create_app()` holds only a
  variable, which the frame never names). A call already kept against the same content of both files is
  not stored again and syncs no edges, so a repeated error costs no sync. The work waits for an index pass
  that is running, so `POST /errors` and `trace_error` can take as long as that pass: the frames must be
  checked against one index. Rules out: taking evidence back. Deleting an error keeps its calls, so a
  mistaken paste (a trace from another branch whose function kept its name and lines) leaves high runtime
  edges until either file changes; telling which other run or error also showed a call needs a run in the
  key of `observed_calls`, which this does not add.

## ADR-54 Uncommitted changes and symbol diffs are computed on request from git objects and the files

- Status: accepted (2026-12-12). Builds on ADR-38 (HIST-02, HIST-03; Phase 3).
- Problem: HIST-02 asks for the edits made since the last commit, per symbol; HIST-03 for a symbol's
  diff between any two versions. The history walker (ADR-38) reads commits only. `git status` and
  `git diff` on the working folder can run a repository's filters and hooks, which is project code, and
  the working folder changes all the time, so a stored answer would be stale at once.
- Decision:
  - Nothing is stored: both are computed on each request, with no trust needed (no project code runs).
  - Uncommitted changes compare each file under the asked prefix that HEAD holds or the index reads
    (files the ignore rules leave out and files no language adapter reads are skipped) with HEAD's blob.
    A file whose git blob id, hashed from its bytes with the repository's hash (SHA-1 or SHA-256), equals
    HEAD's is unchanged and nothing is parsed; so is a file that differs only in line endings. Otherwise
    both versions are parsed with the index's adapters and compared exactly as the walker compares a
    commit (`modified`, `added`, `deleted`, and `renamed`/`moved` pairs), with lines added and removed.
    All changed files are compared at once, so a symbol moved to another file, or a renamed file, pairs.
    A file over 2 MB (on disk or in HEAD), a symbolic link, a path through a link out of the workspace, an
    unreadable file or a binary blob is skipped, never taken for deleted. Served as
    `GET /history/uncommitted?prefix=&limit=` (1 to 5000 items, `total` and `truncated` beside them) and
    MCP `uncommitted_changes`.
  - A symbol diff takes `from_rev` (default HEAD) and `to_rev` (default the working folder). A revision is
    `HEAD`, `HEAD~N`/`HEAD^N` or a commit id of 4 to 64 hex characters; anything else (branch names,
    `rev:path`, options) is refused, so no revision text reaches git as an option; a hex id that git
    reads as a branch or tag of that name is refused unless the commit it reaches starts with it. At each side the symbol
    is looked up in its file by its ID, then by up to 20 IDs the caller adds (`old_id`, such as the
    `old_symbol_id` of a rename or move not yet committed, which no walk has stored; addendum of
    2026-12-12), then by the IDs its stored timeline says it had (renames and moves), read only inside the workspace (links resolved); a side where it is not found is empty. The answer has both texts with their ID, path and
    first line, and a unified line diff of the symbol's own lines (3 lines of context). Served as
    `GET /history/diff?id=&from_rev=&to_rev=` and MCP `diff_symbol`.
- Consequences: the diff is symbol-scoped and line-based: changes outside the symbol do not show, and a
  reindented block shows as changed lines. A renamed symbol is found at an older version only after a
  history walk has stored its timeline. Rules out: difftastic or another external diff program for now
  (a process per request, and a binary to ship; it can be added as an optional view later), branch and
  tag names as revisions, the git index (staged versus unstaged: both count as uncommitted), and
  submodules.
- Addendum (2026-12-22, HIST-02): a changed file in which no function or class changed (an edited
  constant, import or other module-level line) had no row, so the screen said nothing was uncommitted.
  `GET /history/uncommitted` and MCP `uncommitted_changes` list such files as `elsewhere`. Module-level
  symbols are still not compared one by one, as in the walker (ADR-38). `limit` cuts the list as it cuts
  `items` (`elsewhere_total` counts them), and a file that could not be parsed is listed as `unread` instead.

## ADR-55 Hotspots score a symbol's changes in a window of walked commits times its size now

- Status: accepted (2026-12-12). Builds on ADR-38 (HIST-05; Phase 3).
- Problem: HIST-05 asks for hotspots, change frequency multiplied by size or complexity, so a lead can
  see where risk gathers. The walked history (ADR-38) knows which commits changed each symbol; the index
  knows each symbol's size now. The index keeps no complexity measure.
- Decision:
  - Computed on request from state.db's `symbol_history` and the index; nothing new is stored.
  - The window is the newest `commits` walked commits on HEAD's first-parent line (1 to 10,000, default
    500), ordered by their place on the line, not by date (commit times tie or go backwards after a
    rebase); commits not yet walked between them are skipped, not counted.
  - A symbol's changes are its rows in the window (added, modified, renamed, moved), read newest first:
    rows under an ID it had before a rename or move count toward the ID it has now; rows under an ID
    before that ID was deleted, added, or entered by a rename or move, belong to another symbol and are
    not counted, unless an older rename or move takes that ID back to the symbol it then named. The rows
    of one commit all see the IDs as they were after it.
  - Only symbols in the index now are listed (the kinds the walker tracks). Score = changes x lines now
    (end line - start line + 1); ties go to more changes, then the ID. Each item also has its churn
    (lines added and removed in those changes) and the newest change's time.
  - Served as `GET /history/hotspots?commits=&prefix=&limit=` (1 to 1000) and MCP `hotspots`, with
    `walked` so a caller can tell an unwalked history (0) from a quiet one.
  - Submodule folders (gitlinks in HEAD) are left out of uncommitted changes (ADR-54): their files belong
    to another repository.
- Consequences: hotspots are only as fresh as the last history walk, and size is today's, not the size
  at each change. Rules out for now: complexity (branch count) as the multiplier, which needs a new index
  fact and a schema bump; windows by date; uncommitted edits counted as changes.

## ADR-56 Graph changes between two versions are computed on request from the files that differ

- Status: accepted (2026-12-12). Builds on ADR-38 and ADR-54 (HIST-06; Phase 3).
- Problem: HIST-06 asks for the edges added or removed between two commits. The index holds one
  version, the current one, with edges resolved across files; indexing each commit again would cost a
  full index per version, and running a project's build or git hooks to get there is not allowed.
- Decision:
  - Computed on request, nothing stored, no trust needed. `from_rev` and `to_rev` are revisions as
    ADR-54 allows (HEAD, HEAD~N, a commit id), or `to_rev` "working" for the working folder.
  - Only files under the prefix that differ between the two versions are read (by blob id, line endings
    ignored for the working folder), at most 500 (`truncated` past that); submodule folders, ignored
    files and files no adapter reads are left out. A file with the same blob id on both sides is not
    read. A file there on a side but not read (over 2 MB, binary, a link, unreadable) is left out, not
    taken for deleted. Both versions are parsed with the index's adapters, and a version an adapter fails
    on leaves its file out (`files` counts the files compared).
  - An edge is (source symbol, kind, target) for each reference (calls, references, reads, writes,
    inherits) and each import of the module. The target is the ID of a definition in the same file
    version; else, for a name the file binds by an import (`from lib import helper`, `lib.helper`), the
    one top-level symbol of that name in an indexed file whose module path is that module, or none (a
    library's name is never an edge); else, for a name used bare or on self, cls or this, the ID of the
    one symbol in the index now with that name; else just the name used (`resolved` file, import, name
    or null). A name on any other qualifier (`x.append`) is never resolved by name alone. Each file
    version is parsed once for its edges and its symbols. Imports name the module and name imported.
  - Symbols renamed or moved between the versions (paired as the walker pairs them) are read under
    their new ID on the old side, so a renamed function's unchanged calls do not show as removed and
    added.
  - Served as `GET /history/graph?from_rev=&to_rev=&prefix=&limit=` (1 to 5000 edges) and MCP
    `graph_changes`. The comparison holds no store snapshot (its read lock would stall other reads while
    git is read and files parsed); it reads the index only for paths and names.
- Consequences: resolution by name uses today's index, so a target that was renamed since, or whose
  name is shared, shows by name only; calls resolved through imports in the index (medium confidence)
  are not reproduced here. Rules out: storing per-commit graphs, a graph diff over the whole repository
  in one request, and contains and test edges (structure and tests have their own views).
- Addendum (2026-12-12, #208 minors): an import binding matches a module only by its whole path. A
  JavaScript or TypeScript specifier, relative (anchored at the workspace root by the adapter) or a
  package name, must equal the file's module path. A Python module (a relative one arrives as its dotted
  path from the root) may also equal what follows a source-root folder, as the index's Python rule does
  (`SOURCE_ROOTS`: `src/pkg/util.py` is `pkg.util`); so a Python relative import whose own target is
  missing can still match such a module. `from json import loads` never resolves to
  `mypkg/utils/json.py`, nor `import { format } from "util"` to `src/util.ts`, at the cost of no edge
  for a top-level package kept in another folder.
  Symbolic links in a commit (mode 120000) are no files: `tree()` leaves them out and the walker's
  `changes()` counts a side that is a link as absent, so a file turned into a link reads as deleted
  and a link's target path is never parsed as code. Timelines walked before this keep their rows.
- Addendum 2 (2026-12-12, #210 minors): an import binding is matched by the index's own module rule
  (`ModuleIndex`, read on the read connection): Python files are named from their package root (the
  nearest folder above them without `__init__.py`) as well as from the workspace root, so
  `backend/myapp/models.py` in a package is `myapp.models`, and a file outside any package gets a bare
  name only under a source root; a JavaScript or TypeScript module is its whole path. Only files in the
  referring file's module space count (Python with Python; JavaScript with TypeScript), so a binding
  never resolves across languages. This replaces the first addendum's path matching. Bare specifiers
  that tsconfig paths or workspace packages map to project files are not followed here.
- Addendum 3 (2026-12-23, names outside the project): a call, read, reference or write whose name (its last part)
  no indexed symbol and nothing the compared versions of the files define has, and that is imported from no
  file of either version, is counted in `outside` and left out of the lists
  and `total`, unless `include_outside` is set. Imports and bases stay: a new library or base says something
  about the project. A library's name that the project has too (`json.loads` beside its own `loads`) stays as well.


## ADR-57 A Python block runs in the project's interpreter through a harness script, as a limited job

- Status: accepted (2026-12-12). Builds on ADR-18 (workspace trust) and ADR-32 (the project's own
  interpreter) (RUN-01 to RUN-03; Phase 4).
- Problem: RUN-01 asks to call one function or method with the user's arguments and show what it
  returns, prints and raises; RUN-03 asks for a time and a memory limit on every run; RUN-02 asks to
  keep named input sets. The function must run with the project's own packages, never in the server's
  interpreter, and project code may hang, eat memory or end the process.
- Decision:
  - A block is a Python function at the top of its module, or a method of a class reachable from there
    (nested classes too), in a `.py` file. A function inside another function cannot be reached and is
    refused, as are other languages until their runners come.
  - `runner/py_block/codeithax_block.py`, a standard-library script that keeps to Python 3.8, runs in
    the interpreter `find_python` picks (ADR-32), through `run_limited` (filtered environment, scratch
    folder, whole tree killed on a limit). Its own folder is taken off `sys.path`. It imports the module
    by name from its source root (the nearest folder above the file that is not a package), with the
    project root next on `sys.path`; builds a method's instance from `init_args` and `init_kwargs` (a
    static or class method is called on the class); runs a coroutine to its end; and writes its answer
    to a file in the scratch folder, so the function's stdout and stderr stay its own.
  - Inputs are JSON: `args`, `kwargs`, `init_args`, `init_kwargs`, at most 64,000 characters. The answer
    is `returned` with the value's type, repr (10,000 characters) and the value itself when it is JSON
    (100,000 characters), or `raised` with the phase (`import`, `init`, `call`), type, message and the
    traceback without the harness's frames; else `timeout`, `memory`, `stopped` (cancelled) or
    `crashed` (no answer, with the exit code). stdout and stderr are kept to 64,000 bytes each.
  - Limits: 10 s and 512 MB unless the request asks for others, at most 600 s and 8,192 MB.
  - A run is a `blocks.run` job (not exclusive), trusted workspaces only, checked again when it starts.
    A raised traceback is traced as an error with source `block` (ADR-50), so its frames, calls and
    suspects come as for a pasted one, and `error.traced` is published.
  - Saved cases (RUN-02) are rows of `block_cases` in state.db (the table was in the schema since
    Phase 0, so no migration): an id, the symbol ID, a name and the inputs. A run takes inputs or a case
    of the same symbol, never both.
  - Served as `POST /blocks/run` (`symbol_id`, `inputs` or `case_id`, `timeout_s`, `max_rss_mb`) and
    `GET`, `POST /blocks/cases`, `DELETE /blocks/cases/{id}`.
- Consequences: arguments are JSON values only, so an object argument must be built by the function or
  an `__init__` from JSON; a block that needs fixtures is a test's job. Cases are kept by symbol ID and
  not re-anchored as notes are: a renamed function leaves its cases under the old ID. There is no network
  or file-system isolation yet (the network namespace that architecture names for Linux is open), as for
  tests. Rules out: running a block in the server's interpreter, pickled or code-built arguments, and
  blocks in untrusted workspaces. Turning a case into a test file, the JavaScript, TypeScript and C++
  runners, and MCP `run_block` (off by default) come later in Phase 4.
- Addendum (2026-12-12, export and #216 minors): a case turns into a pytest file (RUN-02):
  `POST /blocks/cases/{id}/export` with an optional `job_id`, a finished `blocks.run` of that case
  (same symbol and inputs, which the job's result now carries). The test imports the block's top-level
  name from its module (named from its source root, as the harness imports it), calls it with the
  case's inputs as Python literals (a method on an instance built from `init_args` and `init_kwargs`; a
  static or class method, told by its decorators, on the class; a property read, not called; a
  coroutine through `asyncio.run`), and
  checks the value the run returned when it was JSON, or the name of the type it raised in the call;
  with no run, only that the call returns. It is returned as text, and with `write` created at `path`
  (default `tests/test_<module>_<name>_<case>.py`), a `test_*.py` file inside the workspace, never over a
  file (`conflict`); writing runs nothing, so it needs no trust. The harness now checks that the
  imported module is the block's file (a project `json.py` beside a loaded standard `json` is an import
  error, never the standard function), keeps a raised error whose `__str__` fails (`<str failed: T>`),
  counts a property's error as the call's, and ends its process once the answer is written, so a thread
  or atexit hook the code leaves never turns a return into a timeout. The job's result redacts
  stdout, stderr, the message and the traceback as a stored error is. Limits as built: memory is the
  process tree's resident size, polled every 0.1 s by `run_limited` (the runner tests use too), not resource
  limits or job objects, so one allocation between two polls can pass the limit before the kill; no
  network namespace yet. A file in a folder without `__init__.py` (a PEP 420 namespace package) is
  imported as a top-level module of that folder, so its relative imports fail: such code runs as a test
  for now.
  A value carries `json` only when it is made of JSON's own types (lists, dicts with string keys,
  strings, numbers, booleans, None), so a tuple or an int-keyed dict, which would read back as something
  else, is never checked by an export; inputs with NaN or Infinity are refused, having no literal.
- Addendum 2 (#217 minors, export; built in #220): the decorators that decide how an export calls a block (async,
  static or class method, property) are read from the file parsed with `ast`, at the def within the
  symbol's lines, by their last name (`functools.cached_property` and a parenthesized `@(staticmethod)`
  too). A returned value's repr is redacted, and its JSON is dropped (`redacted: true`) when redaction
  would change it, so an export never writes a secret: an export against that run is refused, and an
  export without a run checks only that the call returns. Redaction also takes Python's repr form of a
  secret key and value (`'password': '...'`), in output and logs too. An
  export refuses a module whose top name is a standard library module's (the test would import the
  standard one) and a stored case with NaN or Infinity; test names from a case's name keep ASCII letters
  and digits only.

## ADR-58 Agents run blocks over MCP only once the user turns run_block on for a folder

- Status: accepted (2026-12-12). Builds on ADR-37 (agent policy and approvals) and ADR-57 (block runs)
  (RUN-01; spec: MCP tools, "A run_block tool ... is off by default. Users turn it on per workspace").
- Problem: `run_block` lets an agent call any function of the project with any JSON arguments. That is
  more than `run_tests`, which runs only tests the project already has, so the spec asks for it to be off
  unless the user turns it on, and the gate must be one an agent cannot open.
- Decision:
  - `run_block` is the third gated tool of ADR-37, with its own default: `deny`. The policy file keeps a
    per-tool default (`DEFAULTS`); `run_tests` and `add_note` stay `ask`. The user turns it on with
    `codeithax policy FOLDER ask|allow --tool run_block`, which covers the folders inside, and `default`
    turns it off again. Nothing over REST or MCP changes it.
  - When off, the call is refused (`policy_denied`, logged) before its arguments or the workspace's
    trust are looked at. Once on, the workspace must be trusted (ADR-18), and the arguments are checked
    as `POST /blocks/run` checks them before the user is asked.
  - The request the user sees and allows is the exact call: the symbol, the inputs (a case's filled in,
    so the user sees what runs, and a later edit of the case does not change it) and both limits. An
    approval answers only a call that asks exactly that, once; the inputs and limits stored with it are
    what runs. A start that fails gives the approval back unless the block is gone or refused
    (`not_found`, `bad_request`), as for `run_tests`.
  - It starts the same `blocks.run` job as the UI, tagged `started_by=agent`; the agent reads the value,
    output and traceback with `job_status`. REST: `POST /blocks/agent-run`, where `codeithax mcp` over
    stdio sends it. Saving, deleting or exporting cases stays off MCP.
- Consequences: an agent cannot call project functions at all until the user acts on the command line,
  and then, by default, not without the user's yes per call. The web app's Agent requests prompt shows
  a `run_block` request's symbol, each part of its inputs as JSON and its limits before Allow once, so a
  call is never allowed unseen. Rules out: `run_block` on by default or turned on from the UI or over REST, and an
  approval that covers a symbol for any inputs. The ADR-37 limits hold: a holder of the session token can
  call `POST /blocks/run` directly.

## ADR-59 JavaScript and TypeScript blocks run in Node through a harness module

- Status: accepted (2026-12-12). Extends ADR-57 to JavaScript and TypeScript (RUN-01, RUN-03; Phase 4).
  Changes the architecture's plan for JS and TS blocks (a generated scratch test for Vitest or Jest)
  for code plain Node can load; that plan stays for the rest.
- Problem: RUN-01 asks to call one function with the user's arguments in every supported language. A
  scratch test for the project's runner brings that runner's transforms and simulated DOM, but needs
  Vitest or Jest installed and configured, adds the runner's start-up to every call, and reports through
  a test reporter. Most functions in `.js`, `.mjs`, `.cjs` and plain `.ts` files load in Node as they
  are.
- Decision:
  - `runner/js_block/codeithax_block.mjs`, a module that uses only Node's own modules, runs with the
    `node` on the filtered `PATH`, through `run_limited` (same limits, filtered environment, scratch
    folder and tree kill as ADR-57). It loads the file with `import()`, so ES modules and CommonJS load
    as Node loads them, and finds the top-level name among the file's exports, its default export (by
    function name) or the properties of `module.exports`. A name the file does not export cannot be
    reached: the run is `raised` in phase `import` with a `ReferenceError` that says so.
  - Inputs are `args` and `init_args` only: JavaScript has no keyword arguments, so `kwargs` and
    `init_kwargs` are refused (`bad_request`). A method runs on `new Class(...init_args)`, a static
    method on the class, a getter is read; a promise is awaited.
  - The answer has the same shape as Python's: the value's type (`typeof`, or the constructor's name),
    a repr from `util.inspect` and `json` only for values that read back from JSON equal (no
    `undefined`, `-0`, `NaN`, `Map` or class instances); an error's `type` is its `name`, its
    traceback the V8 stack without the harness's frames, traced with source `block` as Node stacks are
    (ADR-50). The process exits once the answer is written, so a timer left open never turns a return
    into a timeout. The job result names the `node` that ran it.
  - TypeScript (`.ts`, `.mts`, `.cts`) loads through Node's type stripping: on from Node 22.18 and
    23.6, behind `--experimental-strip-types` from 22.6; an older Node fails the job (`environment`)
    with the reason. `.tsx` is refused (it needs a build). TypeScript that needs a transform (enums,
    namespaces, parameter properties) or extensionless and path-alias imports fail to load and come
    back as `raised` in phase `import`, with Node's message.
  - No Node on `PATH` fails the job (`environment`). Export as a test file stays Python only (pytest);
    a JavaScript case is refused there.
- Consequences: functions in ordinary Node code run without a test runner installed, in about 0.1 s.
  Rules out, for now: browser code (no simulated DOM), `.tsx`, TypeScript transforms and the project's
  module aliases, keyword-style arguments, and exporting a JavaScript case as a test. Those come with the
  architecture's scratch-test route for the project's Vitest or Jest (build plan, Phase 4), which keeps
  the spec's "Node only, browser code against a simulated DOM". Same limits as ADR-57: no network or
  file-system isolation yet.
- Amended by ADR-64: in a project with Vitest or Jest, every JavaScript or TypeScript block runs in that
  runner through a scratch test; `.tsx` and `.jsx` run there, and are refused only without one.
- Addendum (#220 minors): `codeithax policy FOLDER allow --tool run_block` warns on stderr that agents
  may then call any function without asking. The export addendum that #220 filed under ADR-58 now
  stands under ADR-57 as its addendum 2.

## ADR-60 The VS Code extension is a thin client in the web workspace that finds or starts one server

- Status: accepted (2026-12-12). Builds on ADR-18 (token, Host and Origin checks, workspace trust) and
  ADR-23 (the generated API client) (VSC-01, VSC-02; build plan Phase 5).
- Problem: the extension must reach the user's one Code-Ithax server from VS Code's extension host,
  start it when it is not running, refuse a server whose API it does not speak, and draw lenses and
  hovers without parsing anything in the editor (NFR-13). The architecture's sketch of a discovery file
  per workspace with the API version in it is not what the server writes.
- Decision:
  - The extension lives in `web/packages/vscode` (`@codeithax/vscode`, since addendum 6 `codeithax`), a package of the pnpm workspace,
    so CI's web job lints, type-checks and tests it, and it uses the generated client of ADR-23 typed
    from `openapi.json`. esbuild bundles it into one CommonJS file, `vscode` left external. Its
    `extensionKind` is `workspace`: in SSH, WSL, containers and Codespaces it runs where the code is,
    and starts the server there (VSC-10).
  - Connection: the discovery file is the server's own (`server.json` in `runtime_dir()`: under
    `$XDG_RUNTIME_DIR/codeithax`, else `run` under `$CODEITHAX_HOME` or `~/.codeithax`), one per user. A
    file whose server does not answer `/hello` with its token within 2 s is stale, unless the process it
    names is alive: that one gets 10 s more before another server is started beside it. With no server,
    the extension starts `codeithax serve --headless --quiet` detached, in the user's home folder (never
    the project's, ADR-18), with a filtered environment (the server's `ENV_ALLOW` without PYTHONPATH and
    NODE_PATH, plus `XDG_RUNTIME_DIR` and `CODEITHAX_HOME`; never the editor's tokens or VS Code's own
    variables), and waits up to 20 s for a server to answer. The program is the setting
    `codeithax.server.command`, read only from the user's own settings (scope `machine`; the extension
    reads its user value), so a folder's `.vscode/settings.json` cannot make the editor run a program;
    `codeithax.server.start` turns starting off. Each workspace folder is opened on the server once
    (`POST /ws`, which only watches it) and an index pass started on it (`POST /ws/{ws}/index`, which
    reads only files changed since the last pass); when that job ends, lenses are asked for again.
    Indexing runs no project code, so this happens in untrusted VS Code workspaces too, and running
    tests or blocks stays behind the server's own trust.
  - Version check: `/hello` gives `api_version` (`MAJOR.MINOR`). The extension speaks major 1 and
    accepts any minor (a minor only adds); another major, or none, is refused with a message that says
    whether to update the server or the extension. A server that goes away, or answers 401 or 403 (a
    new server with a new token), is found or started again on the next request; the status bar item
    shows the state and reconnects on a click. A 404 or 400 (a file not indexed yet, no symbol there)
    shows nothing; any other refusal, such as a folder another server owns, is shown once.
  - CodeLens (VSC-02): over every function, method, class, struct and test of the file's outline,
    which now nests to any depth within the file (`GET /outline`: a class's methods under the class
    under the module). Callers, callees and tests are fetched when VS Code resolves a lens (only lenses
    on screen are), one `GET /symbol` and one `GET /tests/for` per symbol; open notes come from one
    `GET /notes?prefix=<file>` per file and get a lens only when there are some. A click on callers
    peeks each call site, on callees each call the symbol makes, on tests each linked test.
  - Hovers: `GET /definition` at the cursor (columns counted in characters, as the server counts
    them, not in VS Code's UTF-16 units); over a reference or a definition of an indexed symbol the
    hover names it, says how a reference was resolved and how sure that is, and counts callers,
    callees and tests. Signatures and docs are left to the language's own hover. (Since 2026-12-24 it
    no longer says how a reference was resolved, and speaks of how sure that is only when it is not:
    "Likely this one", "A guess".)
- Consequences: one server serves every editor window and the browser app, and the extension never
  holds an index (NFR-13). Lenses cost two requests per symbol on screen against a local server.
  Rules out: a server per workspace, a start program taken from workspace settings, and parsing in
  the extension. Gutter marks, commands, the Testing view, notes as comment threads and MCP
  registration come next on this connection (build plan); panels wait for the views in ui-core.
- Addendum (gutter marks, commands, start lock): VS Code windows restored together each find no
  server, so starting takes a lock first (`server.start.lock` beside `server.json`, created exclusively
  and holding a nonce of its starter). A lock older than the start timeout plus 5 s is stale: it is
  moved aside under a name of the taker's own and deleted only when what was moved is the stale lock
  that was read (else it is put back, never over a newer lock, and the taker waits). The starter gives
  the lock up when its wait ends, whether a server answered or not. A window that cannot take the
  lock waits for the discovery file and never starts a server itself; if the starter fails, the next
  request tries again. A window that takes the lock looks for a server once more before starting
  one, since another window may have started one and given the lock up after this one's first
  look. One race is left: while a taker has a fresh lock aside, a third window can
  create its own lock, and the fresh lock's starter then loses it while still starting; that needs
  three windows within milliseconds, and the cost is one extra server that finds the port taken.
  Gutter marks (VSC-03), per open editor, on opening and after every index pass,
  save or change of the setting: a coloured dot at each function, method and class's first line from
  `GET /tests/status` (failing, passing, not run), its open notes counted at the end of that line, and
  a warning bar on each statement line no test reaches (`GET /tests/unreached?prefix=<file>`, from the
  last coverage run); `codeithax.gutter.enabled` turns them off. Commands (VSC-07) act on the symbol at
  the cursor (`/definition`, the name there or the symbol around it): Run tests for symbol runs its
  linked tests (`POST /tests/run`), repaints, and says when the run failed or was cancelled; Show in
  graph, Show changes since the last commit and Show impact open the browser app's Explorer, Changes
  and Impact pages through `/launch?token=…&next=<page>`, which redirects to `next` when it is a path
  on this server (starts with one `/`, no backslash, printable) and to `/` otherwise, so the redirect
  never leaves the server. The app opens its first workspace, so for another folder the command says
  so instead of opening a wrong page. A symbol's history timeline, pages for other folders and Run
  block come with the panels (VSC-06). Rules out: a second window starting a server while a fresh
  lock stands, and a redirect to any page off the server.
- Addendum 2 (Testing view, MCP): the Testing view (VSC-04) lists, per workspace folder and file, the
  tests the server has discovered (`GET /tests`, paged), each at its line; listing runs no project
  code, and the view's Refresh asks the server to discover again (`POST /tests/discover`, which needs
  the folder trusted). A run sends the chosen tests to `POST /tests/run`, cancels the job when the user
  stops it, and reports each test's stored result (passed, failed with its message, skipped, errored
  for a broken file or no result), looked up in the test's own folder; when a folder's run job did not
  finish (refused, failed or cancelled) its tests are reported errored rather than with an older
  run's result. A folder that leaves the workspace leaves the view. VS Code's agents get the MCP server (VSC-09) through
  `mcpServerDefinitionProviders`: `codeithax mcp` over stdio, the program from the user's own
  `codeithax.server.command`, started in the user's home folder (never the project's, ADR-18), with
  every editor variable but those `serverEnv` keeps set to null, so the editor's tokens do not reach it; `codeithax.mcp.enabled` withdraws it. Tools that run code or
  write notes stay behind the server's agent policy (ADR-37). Rules out: discovery started by opening
  the view, an MCP server reached with the editor's whole environment or started in the project, and
  one folder's results shown on another folder's tests.
- Addendum 3 (notes as comment threads, live events): VSC-05 shows each note of an open file as a
  comment thread on its inner block's first line (`block_lines`), else its symbol's, with the author
  (an agent's marked), tags, a moved or needs-review anchor, and its open or resolved state; a note
  whose symbol is in another file is shown there. A symbol's lines take a new note, anchored to the
  innermost symbol holding the line (`POST /notes`); a note can be edited, resolved, reopened and
  deleted (after a modal confirmation) through the notes API, with no replies, since a note is one
  text. Threads are read again when the file is shown or saved, after an index pass, after each change
  the extension makes, and on the server's `note.*`, `index.updated` and `tests.result` events, which
  also repaint marks and lenses (once for a burst). So that others' changes arrive, the server now
  publishes `note.updated` for each note added (by REST or an agent), edited or resolved or reopened,
  and `note.deleted` for each note deleted, besides the existing move, re-anchoring and sharing
  events. A note being edited keeps its thread and the text typed across a read (until it is saved,
  cancelled, or the server deleted or moved it, which is said), and the text of a new note the server
  refuses is put on the clipboard (VS Code may clear the reply box once the command returns). Show history opens the Explorer's History tab
  (`/explorer?symbol=…&tab=history`). Events come over `/api/v1/events` (ADR-19), opened
  only to a server the extension is already connected to (never starting one), signed in with the
  token in an `Authorization` header (Node's WebSocket takes headers; no Origin is sent, as for other
  local clients), and opened again 5 s after it closes; a `hello` after a reconnect reads everything
  again, since events may have been missed. Also: a refusal for an untrusted folder or by the agent
  policy (`untrusted_workspace`, `policy_denied`) is shown once and keeps the connection; Refresh on
  such a folder still lists the tests it knows; stopping a run skips the folders not started yet and
  cancels a job whose id came back after the stop; a test whose stored run did not change is reported
  as having no result. Rules out: notes polled on a timer, a socket that starts a server, and an old
  run's result shown as this run's.
- Addendum 4 (#233 review minors): each folder's tests are read again just before its run starts, so a
  run another client made after the list was read is not taken for this run's result. Threads of a file
  open in a tab that is not in view are read again with the visible ones, and a file's threads are
  dropped when it is closed.
- Addendum 5 (editor panel, VSC-06, VSC-07): the panel is a webview in the editor area (one at a time,
  `codeithax.panel` in `panel.ts`) that mounts ui-core's own screens under a small root: a strip with
  Graph, Tests (with the Test map) and Stats, and a Follow cursor switch, on by default. Every screen's
  route now lives in ui-core (`makeRouteTree(Root)` in `routes.tsx`), and the browser app and the panel
  each give it their own root, so links between screens work the same in both; the frame styles the
  panes need (`views/frame.css`, `base.css`) moved to ui-core with them. The webview gets no token and
  no network: its content security policy allows only the extension's own script by nonce, its styles
  and fonts, and `connect-src 'none'`. Its API client's `fetch` posts each request (method, path with
  query, content type, body) to the extension host, which sends it to the server with the token
  (`Server.request`) and posts the answer back (`proxy.ts`); a path outside `/api/v1/`, with a `.` or
  `..` segment, a backslash or `//`, or a method that is not GET, POST, PUT, PATCH or DELETE, is
  answered 400 without reaching the server, so a panel cannot sign a browser in (`/launch`) or reach
  anything else. Event sockets are relayed the same way, one server socket per panel socket, closed
  with the panel, so ui-core's live stream (hello, resync, results) runs unchanged. Show in graph, Show
  history, Show changes and Show impact open the panel on the symbol at the cursor instead of the
  browser app, for any workspace folder; `Code-Ithax: Open panel` opens it on the graph. While it is
  open, the cursor's symbol (`GET /definition`, as the commands use) is sent 300 ms after the cursor
  rests, and the graph moves to it while Follow cursor is on and the graph is showing, keeping its
  inspector tab and zoom. VS Code's dark and high-contrast themes show ui-core's Ink, the others Paper.
  Run block opens the panel on the symbol's Run tab (`tab=run`), where its inputs are typed and it runs
  as in the browser app (RUN-01, ADR-57); a symbol that cannot run as a block (the same `runnable` rule
  as the Run tab, `views/explorer/runnable.ts`, which the extension host imports) gets a message
  instead of a panel. In the Testing view, each test's description names the code it is linked to
  (`covers` on `GET /tests`), and its menu has Show tested code, which reads `GET /tests/links` and opens
  the panel on that symbol, or on the one the user picks when there are several. VS Code's own API for
  test-to-code links (related code) is still proposed, so the extension does not use it.
  The panel's graph opens as the graph and code view (ADPT-06): Graph in its strip, Show in graph and
  Open panel go to `/explorer?view=split`, the code of each use beside the graph while the main pane is
  wider than 760 px (its content box; a container query, so the browser app follows the same rule), else under it; a
  tab under 720 px stacks the files, the main pane and the inspector, as the browser app does.
  Consequences: the panel and the browser app share every view and route, and the extension's bundle
  grows by the webview (React and ui-core, about 1 MB, loaded only when a panel opens). Rules out: a
  token or server port in the webview, a panel reaching the server or the network directly, and a
  second copy of the routes per host.
- Addendum 6 (Marketplace package name): `vsce`, which builds the `.vsix` the VS Code Marketplace and
  Open VSX take, refuses a scoped npm name, and the extension's ID is its publisher and name joined by a
  dot. The package is now named `codeithax` (it was `@codeithax/vscode`), so the ID is
  `codeithax.codeithax`; scripts and the reviewer's `pnpm --filter` name it so. The manifest names the
  repository, ships only `dist`, the licence (a copy of the repository's, which a test keeps equal) and
  a README for the Marketplace page, and stays `private`, so it is never published to npm. Consequences:
  `vsce package --no-dependencies` builds the extension with no warnings (the bundle has every
  dependency), and a clone can install it with `code --install-extension`. `@vscode/vsce` is a pinned
  dev dependency; `pnpm --filter codeithax package` writes `codeithax.vsix`, `scripts/check_web.sh`
  runs it, so a manifest vsce refuses fails the check, and CI's web job keeps the file as the
  `codeithax-vsix` artifact. Rules out: a scoped name, and
  changing the name or publisher once it is published, since that would be a different extension to
  everyone who installed it.

## ADR-61 Notebooks are indexed as Python through a virtual file of their code cells

- Status: accepted (2026-12-12). NB-01, NB-02, NB-03, NB-07 (Phase 6). Builds on ADR-16 (symbol IDs and
  `~N` suffixes), ADR-38 (history walker) and ADR-45 (note anchoring); the symbol ID form
  `py:<path>:cell[<id>]` is the one the architecture fixed at G0.
- Problem: a notebook is JSON, with code split across cells and mixed with IPython magics, shell lines,
  outputs and execution counts. Its code calls project functions, and people want notes and history on
  cells. Parsing the JSON as code finds nothing; parsing each cell alone loses names defined in one cell
  and used in another; hashing the file makes every re-run a change.
- Decision:
  - `lang/notebook` (`NotebookAdapter`, globs `*.ipynb`, language `py`) reads the notebook with the
    standard `json` module, not nbformat: only `cells`, each cell's `cell_type`, `id` and `source`, and
    the kernel's language are read, so the dependency (and its jsonschema validation) buys nothing.
    A file that is not JSON or has no `cells` list (format 3) is indexed as a module with one parse
    error saying why; a notebook whose kernel language is not Python is indexed with no symbols.
  - Its *virtual file* is the code cells' sources in file order, one after another (an empty cell keeps
    one line). Every line of IPython syntax is blanked (`pass` when indented, so its block stays valid):
    `%` and `!` lines, `x = !cmd` and `x = %magic`, and `obj?` help. A cell magic blanks its whole cell,
    except `%%time`, `%%timeit`, `%%capture`, `%%prun` and `%%debug`, whose body is Python. Outputs,
    execution counts and metadata are never in it. The Python adapter parses it, so every Python rule
    applies; all of a notebook's symbols and edges have lines in the virtual file.
  - Each code cell is a `cell` symbol, `cell[<id>]`, child of the module, by its nbformat cell ID (4.5
    and later; one that does not match nbformat's pattern is not used); before 4.5, by 8 hex digits of
    a hash of its source, so adding or moving other cells renames nothing. A repeated ID (a copied cell)
    gets `~2`, `~3`. Definitions at a cell's top level become its children (`cell[<id>].load_data`),
    numbered `~N` per cell, and the cell owns its top-level code's calls, reads and imports. A name
    defined in several cells resolves, from a use, to the last definition above it, else the first
    below it (medium confidence, as any local name): cells can run in any order. `%run file.py`,
    `%run -m mod` and `%load file.py` of a path inside the workspace are import references to that
    module (resolved like `import mod`).
  - The server reads a notebook as its virtual file wherever it reads a file's lines for symbols
    (`lang.notebook.source_text`): the source endpoint (`/source`, so the Code tab and clients see the
    cells' code), note anchoring and its text, project health, and the history walker. A cell's line `n`
    is virtual line `start_line + n - 1` of its cell symbol. History tracks `cell` symbols too.
  - A notebook may be up to 20 MB (an adapter's `max_bytes`; others keep 2 MB), since plots in outputs
    make them large and only the code is read. Pool workers name adapters by class, since two share `py`.
  - `INDEX_SCHEMA_VERSION` 30: notebooks were not read before.
- Consequences: calls from cells into project code are edges; notes on a cell or a symbol in a cell
  stay on it while cells around it change (by cell ID), and in an old notebook follow an edited cell by
  likeness of its code (ADR-45); re-running a notebook changes no symbol, body hash or history entry
  (NB-07). Rules out: notebooks as test targets (spec), cell outputs in search or history, execution
  order taken from execution counts, a block run of a cell (NB-08 is later), and notebooks in other
  languages. Known limits: a line starting with `%` or `!` that continues an expression is blanked like
  a magic; an unclosed bracket at a cell's end runs into the next cell, as in one file.
- Addendum (#235 review minors): history and uncommitted changes read a notebook's versions up to the
  same 20 MB (`history.source.blob_limit`; other files keep 2 MB), so a notebook with large outputs keeps
  its cell history. Open-in-editor links to a notebook symbol name the notebook without a line (line 1),
  since its lines count the code cells and an editor opens the notebook itself. Known limit: commits walked
  before this change are not read again (ADR-38 walks each commit once), so a notebook over 2 MB keeps no
  cell history from those commits until the history is rebuilt; commits walked from now on have it.

## ADR-62 A failed or cancelled job is retried as a new job through the start it came from

- Status: accepted (2026-12-12). Builds on ADR-18 (trust), ADR-37 and ADR-58 (agent policy) and the
  Phase 0 job runner (NFR-06: "Crashed jobs can be retried"; build plan, Phase 0).
- Problem: a job that failed (a crash, a stopped server, a lost environment) or was cancelled could only
  be started again by asking for it from scratch, and a block run's limits were not even kept with it.
  The `jobs` table already had an `attempt` column that nothing wrote. A retry must not become a way
  around the checks the first start made: trust, test IDs, the block's symbol and inputs, the agent policy.
- Decision:
  - `POST /ws/{ws}/jobs/{id}/retry` takes a job in state `failed` or `cancelled` (one a stopped server
    left, which startup marks `failed`, included) and starts a new job of the same type with the
    `params` it was started with, by calling the same service start as the first time (`index`,
    `precise`, `tests.discover`, `tests.run` and `tests.coverage` with their `test_ids`, `history.walk`
    with its `limit`, `blocks.run` with its `symbol_id`, inputs and both limits). Every check of that
    start runs again. A block run is retried with the inputs that ran, not its case as it is now. Any
    other state is `conflict` (409); an unknown type is `bad_request`.
  - The new job's `attempt` is the old one's plus one, set by `JobManager.attempt(n)` (a context
    variable read when the job is created), so a type that runs one at a time and hands back the job
    already running leaves that job's attempt alone. The answer is `{job_id, retry_of}`. A job is
    retried once: its result gains `retried_by` (the new job), and a second retry of it (a second click or
    tab) is `conflict`, so the same work never runs twice from one failure; the retry is retried instead. `started_by` is `user`: only the user retries, over REST, so an agent's earlier run
    is retried as the user's own act, as if the user had asked for it.
  - Job reads are unchanged: `params` are read only for the retry (`Store.job_params`), so a block run's
    inputs are not added to every job read. `blocks.run` jobs now keep `timeout_s` and `max_rss_mb` in
    their params; older ones retry with the default limits. No schema change.
- Consequences: one call starts a failed index pass, test run, coverage run, history walk or block run
  again; the job list shows how many tries a piece of work took. Rules out: automatic retries (a job
  that fails for a reason in the project would fail again, and a test or block run runs project code,
  which needs the user's act each time), retrying a job that is running or finished, and a retry over
  MCP for now: an agent starts the work again through its own gated tool, so the policy still asks. The
  web app's Retry button on the job list is the frontend's.
- Addendum (#222 review minors): a retry counts only a job its own start created. When the start hands
  back a job already running (a type that runs one at a time, with other test IDs or another limit, or the
  failed job itself in the moment it ends), the retry is `conflict` naming that job, and the failed job
  stays retryable: `retried_by` is never set to work that is not its own.
  A precise retry while a precise job is queued or running is `conflict` before its start queues
  anything, checked under the same hold of the precise lock (#227 and #228 review minors).

## ADR-63 A C++ block runs as a generated stub built from its own file with the file's flags

- Status: accepted (2026-12-12). Extends ADR-57 and ADR-59 to C++ (RUN-01, RUN-03, RUN-04; Phase 4).
  Changes the architecture's plan (a GoogleTest or Catch2 stub built as an extra target): no test
  framework is needed, and linking against the project's target stays planned for blocks that need it.
- Problem: RUN-04 asks to build a stub that calls one C++ function and run it. C++ needs a compile with
  the project's include folders and defines, arguments of the right types (which also choose among
  overloads), and a way to show any return type. Building the whole project target for every call is
  slow and needs its build system; a test framework adds a dependency the project may not have.
- Decision:
  - `runner/cpp_blocks.py` writes one translation unit: it includes the block's own source file (so
    `static` functions and anything else in that file are reachable; a `main` there is renamed by a
    macro), then `cpp_block/codeithax_block.hpp` (standard library only, C++17), then a call function
    defined inside the block's own namespaces, so names resolve as in the block's code, and a `main` that
    calls it and writes the answer file. The call function declares each JSON argument as a variable of
    the parameter's type with references and `const` removed: for a name defined once, the type the
    compiler gives the parameter (through `decltype` of the function, so a class's nested types work
    too); for an overloaded name, the type spelled in the indexed signature (names and defaults left
    out; `auto` when the list cannot be read or arguments are left to defaults). Each argument is passed
    with `std::forward` of its parameter type, so `T&&` parameters bind. It builds
    `Class{init_args...}` for a method (a `static` one is called on the class). A `char*` (not `const`)
    parameter cannot take a string literal and fails the build; `main` is not a block. Arguments are numbers, strings (string literals in UTF-8, so a
    `std::string`, `std::string_view` or `const char*` parameter takes one and a view never outlives its
    text; a string holding NUL is refused), booleans, null and arrays (braced lists); objects and `kwargs`
    are refused (`bad_request`). The include names the file's path as it is (no escapes); a path with a
    quote or a line break is refused. The answer file is read as UTF-8 with bad bytes replaced, so a
    returned string that is not UTF-8 still comes back. A constructor or
    destructor is not a block.
  - The compiler and flags are the file's entry in the compilation database (ADR-29's lookup), less
    what writes an object or dependency file; without an entry, the first of `c++`, `g++`, `clang++`
    on the filtered `PATH`, with `-std=c++17` and the file's folder, the root and `include/` as include
    folders. A standard older than C++17 gets `-std=c++17` added. MSVC-style compilers (`cl`,
    `clang-cl`) are refused for now. The stub is built with `-g -O0`, keeping only the sections the call
    reaches (`--gc-sections`, `-dead_strip` on macOS), so other functions of the file that need other
    files do not stop the build. On Windows (MinGW) the PE linker resolves every reference before it
    drops unused code, so there a file with any call into another file reports the link error for
    each of its blocks. The build has its own limits (180 s, 4,096 MB) and runs through
    `run_limited` like the run.
  - Answers: `returned` with the value's demangled type, a repr (numbers, strings, booleans, `void`,
    containers as lists, pairs as tuples, anything else as `<type>`) and `json` when it is JSON (no
    `char`, pair or non-finite number); `raised` (phase `init` or `call`) with the exception's demangled
    type and `what()`, and no traceback; `crashed` with the exit code for a signal; `build_failed` with
    `build`, the compiler's output (redacted), for a compile or link error such as a call into another
    file; `timeout`, `memory` and `stopped` as before. No compiler fails the job (`environment`).
- Consequences: a function that uses only its own file and headers runs in about a second, with the
  project's defines and include folders. Rules out, for now: blocks whose call needs code in other
  files (they report the link error; lifted by ADR-66), stack traces for a raise or a crash (no
  sanitizer build yet), and MSVC. Export as a test file stays Python only. Same limits as ADR-57: not a sandbox.
- Addendum (#225 review minors): a name counts as overloaded when the index holds more than one
  parameter list for it anywhere (by exact name, a header's declaration included; `const`, `volatile`
  and `&`/`&&` after the parameters make another overload, and the method is called on the object
  cast to those qualifiers, so the overload asked for is the one that runs). Parameter types are compared in
  one spelling (`T const&` as `const T&`; the top-level `const` or `volatile` dropped, a by-value
  parameter's own or one after the last `*`, so `char* const` is `char*` but `const char*` stays; spaces
  inside template arguments do not count, #236 minors), and a list that
  cannot be read (variadic, function pointers, a cut signature) by the overload tag of the symbol ID. An overloaded method is static when its
  own signature or a declaration with the same parameters says `static`. For a method defined once the
  compiler decides whether it is static (`std::is_member_function_pointer_v` in a branch that is only
  compiled when taken), so an out-of-line static method is called on the class and needs no
  `init_args`. A function template is refused (`bad_request`: its definition starts at `template`),
  since it has no address until its arguments are chosen. A returned null C string reads as `null`.
  The stub is built with `-Wno-error=return-type`, so a renamed `main` with no `return` still builds
  under `-Werror`. A string argument that is not valid Unicode (a lone surrogate) is refused.

## ADR-64 A JavaScript or TypeScript block runs in the project's Vitest or Jest when it has one

- Status: accepted (2026-12-12). Amends ADR-59 (RUN-01, RUN-03; Phase 4): the architecture's scratch-test
  route, which ADR-59 left planned, is built, and it is now the route for every JavaScript or TypeScript
  block in a project that has Vitest or Jest, not only for code plain Node cannot load.
- Problem: plain Node (ADR-59) cannot load `.tsx` or `.jsx`, TypeScript that needs a transform (enums,
  namespaces, parameter properties), the project's path aliases (`@/util`), or code that needs a DOM.
  The project's own test runner already knows how to load all of these: its transform, aliases and
  environment (jsdom or happy-dom) are what its own tests use. A block that runs in Node in a project
  whose code only works in the runner gives answers the project's tests would not.
- Decision:
  - The runner is found by `services.blocks.js_runner`: from the block's folder up to the workspace
    root, the first folder whose package.json names `vitest` or `jest` (any dependency section or its
    config key) or that holds one of their config files; Vitest before Jest in one folder. Without one,
    the block runs in Node as in ADR-59, and a `.tsx` or `.jsx` block is refused (`bad_request`).
  - The runner is the project's own copy, found as the test adapters find it (`bin_argv`, from that
    folder up to the workspace root; TEST-08), started with the `node` on the filtered `PATH`, in that
    folder, with its `node_modules/.bin` folders first on `PATH` and `CI=true`, `NO_COLOR=1`. A runner
    the project names but has not installed fails the job (`environment`) with the reason. Code-Ithax
    never installs one.
  - `runner/blocks.py` writes a scratch test beside the block's file, named
    `<stem>.codeithax-block-<12 hex>.test<the file's suffix>`, opened for exclusive creation, so the
    runner's default file patterns take it and its own per-folder settings apply. It holds the shared
    part of the Node harness (between the `SHARED` markers of `codeithax_block.mjs`, so both routes call
    and answer alike), loads the block's file by its name with its suffix (so
    a built `.js` beside a `.ts` of the same stem is never taken instead), and writes the answer to a
    file in a scratch folder outside the project. It starts with `// @ts-nocheck`, so a type-checking
    transform (ts-jest) does not reject the harness; the block's own file is still checked as the
    project's tests would be, and a type error comes back as `raised` in phase `import`. The scratch
    test is removed when the run ends, however it ends.
  - Vitest reads every test as an ES module; the scratch test imports Node's modules and `vitest`.
    Jest reads a test as CommonJS unless the project runs it with native ES modules, and with no
    transform it cannot parse an `import` statement: so the Jest scratch test has none, and loads Node's
    modules and the block's file with `require` where there is one, else `import()`. In a Jest project
    `.mjs`, `.cjs`, `.mts` and `.cts` blocks run in Node (ADR-59): Jest's default patterns never take a
    `.test.mjs`, and it loads ES modules only behind a Node flag. A `.js` file written as an ES module in
    a Jest project with no transform cannot load there, as in the project's own tests: it comes back
    `raised` in phase `import` with Jest's message (#239 review).
  - Vitest runs as `vitest run <scratch path> --coverage.enabled=false`, Jest as `jest --runTestsByPath
    <scratch path> --ci --forceExit --coverage=false --watchman=false`; both with `--testTimeout` set to
    the run's time limit. The run's limits, filtered environment and tree kill are ADR-57's.
  - The answer has ADR-59's shape. The traceback leaves out the scratch test's frames and the runner's
    own (`node_modules/vitest`, `@vitest`, `vite-node`, `tinypool`, `jest-*`, `@jest`, `expect`), keeps
    the runner's source-mapped lines of the project's files, and loses colour codes, as does the message.
    No answer file means the runner never ran the test: the result is `crashed`, with the runner's
    output saying why (a file pattern that leaves the name out, a config that fails to load). The job
    result names the runner (`runner`: `vitest`, `jest` or `node`).
  - The index never reads a file with `.codeithax-block-` in its name (`index/ignore.py`), so a watcher
    does not index the scratch test while it exists.
- Consequences: `.tsx`, `.jsx`, transformed TypeScript, aliases and DOM code run as the project's tests
  run them, checked with Vitest 3.2 and 5.1 and Jest 29.7 and 30.5 with jsdom
  (`tests/e2e/test_blocks_in_runners.py`). A run takes the runner's start-up (about 1 s for Vitest,
  2 to 3 s for Jest), and code that ran in plain Node before now runs in the runner in such a project.
  The scratch test is a file in the project for the length of the run: the project's own watchers (a
  dev server, `vitest --watch`, a linter) may see it come and go, and a server killed during a run
  leaves it behind, to be deleted by hand (its name says what it is). A runner whose file patterns
  leave out `*.test.*` beside the source never runs it. Rules out, for now: Mocha and node:test as
  block runners (they bring no transform or DOM of their own), a browser runner (Vitest browser mode,
  Playwright), and exporting a JavaScript case as a test file, which can now build on this route.
- Addendum (#239 review minors; RUN-02): a block's `stdout` and `stderr` in a runner are its own: the
  scratch test takes console calls (`log`, `info`, `debug`, `dir`, `dirxml`, `table` to stdout;
  `warn`, `error`, `trace` with its stack and a failed `assert` to stderr, formatted as Node's console
  does) and writes to `process.stdout` and `process.stderr` while
  the call runs, and puts them in the answer; the runner's own report is kept only for `crashed`. In a
  Jest project whose nearest package.json says `"type": "module"`, `.js` blocks run in Node, since Jest
  runs ES modules only behind `--experimental-vm-modules`, which is not passed; Jest reads that field
  for `.js` only, so `.ts`, `.tsx` and `.jsx` stay in Jest (#241 review).
  `scripts/g2_check.sh` also runs the real-runner tests (`tests/e2e/test_blocks_in_runners.py`), so the
  gate fails when they are skipped; CI does not install the runners. A JavaScript or TypeScript case
  turns into a test file for the runner its block runs in (`services/js_export.py`): by default beside
  the block as `<stem>.<name>-<case slug>.test<suffix>` (`.cjs` and `.cts` blocks get `.js` and `.ts`),
  any other path must be a `*.test<suffix>` or `*.spec<suffix>` file with that same suffix (#241 review:
  a `.js` test cannot import a `.tsx` block, and Jest never takes a `.test.mjs`), in the workspace, never
  over a file. It imports the block's file (Jest's tests for a plain `.js` file use `require`, as a Jest
  project with no transform reads CommonJS, and take what it gives as `import()` would: a Babel
  `__esModule` module as its namespace, any other `module.exports` as the default export), calls the block as the harness does (a getter read, a method called, an
  own field called only when it is a function, a static member on the class), awaits it, and checks the
  run's JSON value (`toEqual`) or the type of what it raised in the call, by the harness's rule (an
  `Error`'s `name`, else the constructor's name); without a run, only that the call
  returns. A case whose block runs in Node has no test to write (`bad_request`).

## ADR-65 The Jupyter server extension forwards the page's API calls to the local server

- Status: accepted (2026-12-12). NB-04 (its server part), NFR-08; Phase 5. Builds on ADR-60 (discovery
  file, headless start, API version check) and the architecture's "Jupyter extension" section.
- Problem: JupyterLab and Notebook 7 pages run on Jupyter's origin. The Code-Ithax server accepts only its
  own origin and its token, and the token must not reach page code, which any notebook output or
  extension could read. The page still needs the whole API (relations, tests, notes) for the cell panels.
- Decision:
  - A separate pip package, `codeithax-jupyter` (`jupyter/`), holds a Jupyter server extension
    (`codeithax_jupyter`, enabled by its `jupyter_server_config.d` file). It does not depend on codeithax,
    which may be installed elsewhere (pipx); it reads the same discovery file (`$XDG_RUNTIME_DIR/codeithax`,
    else `$CODEITHAX_HOME/run` or `~/.codeithax/run`, `server.json`; a test keeps it equal to the server's
    `runtime_dir`), takes a server as live only when `/hello` answers with its token, and refuses one whose
    API major version is not its own (`incompatible`).
  - When no server answers, it starts `<command> serve --headless --quiet` (`c.CodeIthax.command`, default
    `["codeithax"]`; `[]` never starts one), detached, in the user's home, with the same kept environment as
    the VS Code extension (Jupyter's tokens and the rest stay out), and waits up to 20 s for its discovery
    file. One start at a time within the Jupyter server (an asyncio lock).
  - Routes, all behind Jupyter's own login (`web.authenticated`, and Jupyter's XSRF check on writes)
    and its authorizer (`authorized`, resource `codeithax`: GET is `read`, other methods `write`, so a
    deployment can give some users read-only access):
    `GET /codeithax/hello` (connected, version, api_version, or 503 with `not_running`, `start_failed` or
    `incompatible`), `POST /codeithax/workspace` (opens Jupyter's root folder, `POST /api/v1/ws`), and
    `/codeithax/api/v1/<path>` for GET, POST, PUT, PATCH and DELETE, forwarded to
    `http://127.0.0.1:<port>/api/v1/<path>` with the query (without Jupyter's own `token` and `_xsrf`),
    body (at most 10 MB) and content type only, and the server's token. A path is forwarded as the page
    encoded it, and only when every segment is non-empty and not `.` or `..` in any encoding. The answer
    comes back with its status, content type and body only (a 204 or 304, or an empty body, with none). A refused connection, or a 401 (another
    server took the port), looks the server up again and sends the request once more; a request sent but
    not answered (a timeout, a dropped connection) is sent again only when it is a GET, since a write may
    have been made; otherwise the page gets 502 `unreachable`.
- Consequences: the page calls the API on its own origin with Jupyter's login, and the token stays in
  the Jupyter server process. Rules out: the page calling the server directly, another origin allowed on
  the server, forwarding anything outside `/api/v1/`, forwarding the page's cookies or headers, and for
  now the events WebSocket (the frontend reads again on its own actions until it is forwarded). The
  JupyterLab frontend (side panel, cell toolbar, note markers, ui-core panels) comes later. The package
  is tested with the rest (a dev dependency, `tests/integration/test_jupyter_extension.py` against a real
  server, with pytest-jupyter's fixtures for that module only); `scripts/check.sh` lints and type-checks
  `jupyter/src`, which CI's lint job does not yet name (a change to `.github/` is the owner's).
- Addendum (#238 review minors): `/codeithax/hello` asks the known server again (the discovery file and
  `/api/v1/hello`) and forgets it when it is gone, so a stopped server is reported (or started again)
  instead of shown as connected. A forwarded write that runs project code or a program on this machine
  (`tests/discover`, `tests/run`, `tests/coverage`, `tests/agent-run`, `blocks/run`, `blocks/agent-run`,
  `precise`, `approvals/<id>`, `jobs/<id>/retry`, `editor/open`) also needs Jupyter's `execute` on
  `codeithax`, as running a kernel does. `POST /api/v1/ws` through the extension opens only an absolute
  folder inside Jupyter's root (403 otherwise; a relative one would be resolved in the server's own
  working folder). Both checks match the decoded path, the form the server routes on, so an encoded
  path cannot get around them. Known limit: the server is the user's own, so workspaces opened
  elsewhere (from VS Code or the browser) are listed and readable through it by the same user.
- Addendum 2 (the JupyterLab page): JupyterLab 4 ships React 18 and global styles of its own, and
  ui-core needs React 19 and its tokens. So ui-core's screens run in a page of their own that the server
  extension serves on Jupyter's origin, behind Jupyter's login: `GET /codeithax/panel?to=<screen>`
  (built from `web/packages/jupyterlab` into the package's `static/` folder, shipped in the wheel, not in
  git; `/codeithax/static/*` needs the login too). JupyterLab will frame it, in the main area and the
  side panel, so it shares no React or CSS with JupyterLab. The page calls only `/codeithax/*` with
  Jupyter's `_xsrf` cookie as `X-XSRFToken` on writes, so the forwarding above (and its `execute` check)
  is the only way it reaches the server. Its CSP allows only its own files (`default-src 'none';
  script-src 'self'; connect-src 'self'; frame-ancestors 'self'`). It takes host messages (`show`,
  `follow`, as the VS Code panel does: `ui-core/src/panel/follow.ts`) only from its parent frame on the
  same origin, and its theme from the parent's `data-jp-theme-light`. The VS Code panel's frame
  (`PanelRoot`, `panel.css`, `follow.ts`) moved to `ui-core/src/panel/` so both hosts share it. Rules
  out: a JupyterLab widget rendering ui-core in JupyterLab's own React, and a page that calls the
  server directly. Without the events WebSocket the page reads again on its own actions only. The
  JupyterLab extension that frames the page (side panel following the active cell, cell toolbar) comes
  next.
- Addendum 3 (the JupyterLab extension): `web/packages/jupyterlab-extension` (built with
  `@jupyterlab/builder` 4.5 into the package's `labextension/`, shipped as a prebuilt extension under
  `share/jupyter/labextensions`, so no JupyterLab rebuild) frames `/codeithax/panel` three ways: a right
  side panel whose graph follows the active code cell 300 ms after it rests, "Show in graph" on each
  code cell's toolbar (and the palette), which opens one main-area graph beside the notebook and moves
  it after, and a marker in the prompt of each code cell with open notes, which opens its Notes tab. A
  cell's symbol is the outline's `cell[<nbformat id>]`, else the code cell at the same place (older
  notebooks name cells by a fingerprint; a cell added since the last save has no symbol yet). The side
  panel loads when first shown, and note markers are read only once one of these views has opened, so
  JupyterLab alone, opening notebooks included, never starts the server. A notebook's outline is read again whenever it lacks one of the notebook's code cells as of its last load or save (a cell added since waits for the save), and a notebook the server has not indexed yet (the folder's first pass) is asked again a few times, two seconds apart; the side panel's first follow waits for the page to load. The frames allow scripts and same-origin (the page signs in with Jupyter's cookie and
  reads JupyterLab's theme), so the sandbox does not confine them: they hold only this package's page.
  The extension's own reads (the workspace, a notebook's outline and notes) go through the same routes
  with JupyterLab's `ServerConnection`. `POST /codeithax/workspace` now starts an index pass the first
  time a Jupyter server opens the folder, as the VS Code extension does (indexing runs no project code;
  the server's watcher keeps it fresh), so a notebook has symbols to follow. Rules out: a JupyterLab
  rebuild on install, and a JupyterLab that starts Code-Ithax before the person opens one of its views.
  Notebook 7 loads the same prebuilt extension; its right panel holds the side panel.

## ADR-66 A C++ block that calls other files links against the project's built objects

- Status: accepted (2026-12-12). Extends ADR-63 (RUN-04; Phase 4) and uses ADR-36's build. Lifts ADR-63's
  "blocks whose call needs code in other files" limit.
- Problem: ADR-63 builds a block's stub from its own file only, so a function that calls code in another
  file of the project fails to link (`build_failed`). Most real functions do. Linking the stub into the
  project's own target would need its build system to know about the stub; and the project's objects
  include other `main` functions (the program's, other executables', test runners') and copies of one
  source built for several targets, which a plain link of every object would reject as duplicates.
- Decision:
  - The stub is built alone first, as before. Only when that fails with the linker missing symbols
    (`undefined reference to`, `undefined symbol`, `Undefined symbols for architecture`: GNU ld, lld,
    ld64) is it built again against the project's code; a compile error is answered at once.
  - Before that second build the workspace's build runs (ADR-36: the `codeithax build` command, else
    CMake's default build of the test folder), so the objects are current; a build that fails is the
    answer, `build_failed` with the first link error and the build's output. With no build to run, the
    objects are used as they were last built.
  - The project's code is every object file the compilation database names as an entry's `output` (or
    its `-o`) that exists, except the block's own file's (the stub includes that file). They go into
    temporary archives (`ar rcs`, the `ar` of the compiler's toolchain, else `ar` or `llvm-ar` on PATH;
    a response file except on macOS, whose `ar` reads none), given to the linker after the stub: a
    linker takes from an archive only the members that define something still undefined, so another
    `main`, and a second copy of an object, stay out. The order follows the block's own target, so its
    definitions win over another target's copy (a test's fake of the same function, #247 review): first
    an archive of the other objects in the same CMake object folder (`CMakeFiles/<t>.dir`) as the block's
    file, then that target's libraries, from its `link.txt` (Makefile generators) or the
    `LINK_LIBRARIES` of its link statement in `build.ninja` (Ninja), keeping `-l`, `-L`, `-pthread`,
    `-Wl,-rpath,`, `-framework <name>` and library files (`.a`, `.so`, `.dylib`, `.lib`), then an
    archive of every other object, then the libraries again for what those need (a linker reads each
    archive once; on GNU toolchains the archives and libraries are one `--start-group` ... `--end-group`
    group, read until nothing new is found, so a library function that calls back into the block's own
    target links, #247 review). A static library target links nothing: its own libraries are on its
    users' link lines, which are not read. Unused sections are still dropped. The answer
    has `linked`, the number of objects offered. A stop while the project builds answers `stopped`.
  - No `ar`, or a build program that cannot start, is a job failure (`environment`), like no compiler. No compilation database, or no object
    beside the block's own, leaves the first answer as it was.
- Consequences: a block that calls other files of a CMake project (or one whose compilation database
  names its outputs) runs against the code as it is now built, with the target's external libraries.
  Ruled out, for now: libraries of build systems other than CMake (their objects still link, their
  external libraries do not), shared-library targets whose code the stub would need to load at run
  time from the build folder (an rpath in the target's flags is kept, others are not), a needed member
  that also defines `main` (a duplicate `main` link error), a symbol that neither the block's target nor
  its libraries define and two other targets do (the first in the compilation database is taken),
  external libraries of a block in a static library target (they are named only where it is used), MSVC, and sanitizer traces (lifted by ADR-68). Same limits as
  ADR-57: not a sandbox, and the build is the project's own code, run only in a trusted workspace.
  The project's build runs under the build's own limits (ADR-36: an hour, 16,384 MB), not the run's
  `timeout_s` and `max_rss_mb`, which bound only the block's call; a run can be stopped while it builds
  (#247 review).

## ADR-67 The focus and module graphs are exported as JSON, GraphML, DOT and Mermaid text

- Status: accepted (2026-12-12). WS-03; Phase 6.
- Problem: people want a graph in a document, a review comment or another tool (Graphviz, Gephi, yEd,
  Markdown that renders Mermaid), and agents want one they can paste into an answer. The two graphs the
  app draws (the focus graph of a symbol, VIEW-02, and the module graph of folders, files or clusters,
  VIEW-01) are the useful units; the whole symbol graph of a real project is too large to read in any of
  these formats.
- Decision: `GET /api/v1/ws/{ws}/graph/export?view=focus|modules&format=json|graphml|dot|mermaid` takes
  the graph's own parameters (`id`, `hops`, `kinds` for focus; `prefix`, `level`, `cluster` for modules;
  `min_confidence`, `limit`, `include_disputed` for both) and answers JSON like every API route:
  `text`, a suggested `filename` (the symbol's or folder's name made safe, with `.json`, `.graphml`,
  `.dot` or `.mmd`), `media_type`, node and edge counts and `truncated`. The MCP tool `export_graph`
  (default format Mermaid) returns the same. The writers are pure functions (`graph/export.py`) over the
  graph the services already return, so an export holds exactly what the view shows. Nodes are sorted
  by ID and edges by source, target and kind, so the same graph gives the same text; an edge to a node
  the graph does not list is left out. Labels: a symbol's name (a module's path), or the folder, file or
  cluster. Every field of a node and an edge is kept in JSON and GraphML (typed `key`s); DOT and Mermaid
  carry the label, the edge kind (with its count in the module graph) and a dashed line for a disputed
  edge, and a comment when the limit cut the graph short. Text from the code is escaped for each
  format: DOT double-quoted strings, Mermaid labels with every quote, bracket, pipe, angle bracket,
  backslash, backtick and `#` as an entity code and Mermaid node names `n0, n1, ...`, GraphML through an
  XML writer.
- Consequences: the web app's download button and an editor's "copy as Mermaid" are thin (they save or
  copy `text`). Ruled out for now: SVG or PNG rendering (it needs Graphviz or a browser; the app's own
  SVG can be saved by the frontend), exporting the whole symbol graph, node styles (labels and colours,
  ADR-48) in exports, which wait for saved views to be shared through git.

## ADR-68 A C++ block that crashes is run again built with the sanitizers, and their report is its error

- Status: accepted (2026-12-12). Extends ADR-63 (RUN-04, RUN-03; Phase 4) and uses ADR-50's sanitizer
  parser (TRACE-02, TRACE-03). Lifts the "no stack trace for a crash" limit of ADR-63 and ADR-66.
- Problem: a C++ block that crashes (a null dereference, a bad cast, an out-of-bounds write that hits
  unmapped memory) answers `crashed` with an exit code and nothing more, so the user cannot see where
  it went wrong, and the crash is not traced to a symbol as a Python or JavaScript raise is.
- Decision:
  - When a C++ run ends `crashed` (not on Windows, where MinGW has no sanitizer runtime), the stub is
    built again with `-fsanitize=address,undefined -fno-omit-frame-pointer
    -fno-sanitize-recover=undefined` (the same flags, objects and libraries otherwise, ADR-63, ADR-66)
    and run once more under the same limits, with `ASAN_OPTIONS=detect_leaks=0:abort_on_error=0:
    symbolize=1:allocator_may_return_null=1:quarantine_size_mb=16` (a small free quarantine, so the
    sanitized run's memory stays near the first run's under the same limit) and `UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1:
    symbolize=1` (leaks are not errors of a call). Not after a stop.
  - The report on stderr loses the frames of the stub and its helper header, so its stack ends in the
    block's own code: a frame goes by its folder (links resolved too, as macOS prints `/private/var`) or,
    where the symbolizer prints a bare file name (Apple's atos), by the stub's functions (`main`,
    `codeithax_block_call`, `codeithax_block::`; a block's own renamed `main` stays; PR 302). When ADR-50's parser finds a sanitizer report in it, the answer stays `crashed`
    and gains `error` (phase `call`, type such as `AddressSanitizer: SEGV` or `UndefinedBehaviorSanitizer:
    load of null pointer of type 'int'`, the message, and the report as `traceback`), `stderr` is the
    sanitized run's, and `sanitized` is true; the error is traced (stored, frames mapped to symbols,
    `error_id`) as a raise is. When the sanitized build fails (no sanitizer runtime for the compiler) or
    its run shows no report, the first answer stands with `sanitized` false and `sanitize_note` says
    why (the sanitized build failed, the sanitized run went over the memory or time limit, or it printed
    no report; #249 review); a stop during the sanitized build or run answers `stopped`.
- Consequences: a crash points at the line and symbol of the block's code that caused it, and joins the
  project's traced errors. It costs one more build and run, for crashes only, and the block's code runs
  twice: what it did before the crash (files written, requests sent) is done again by the sanitized
  run (#249 review). Ruled out, for now:
  memory errors that do not crash an unsanitized run (they are only found if they crash; running every
  block sanitized doubles each build), sanitizers on Windows and MSVC, MemorySanitizer and
  ThreadSanitizer, and stack traces for exceptions that are raised (`raised` keeps type and `what()`).
  The small free quarantine (16 MB, not ASan's 256 MB) keeps the sanitized run's memory near the
  first run's, at a cost: freed memory is reused sooner, so a use after free with much allocation
  between the free and the use can go unreported (the crash then stands with `sanitize_note`; #252
  review).

## ADR-69 MCP resources and prompts carry the workspace id in the URI and fetch their facts first

- Status: accepted (2026-12-12). Implements the spec's MCP resources and prompts (G6; Phase 4) on
  ADR-15's one-backend tool definitions.
- Problem: the spec names four resources (`codeithax://workspace/summary`, `codeithax://schema`,
  `codeithax://modules`, `codeithax://index-status`) and three prompts (`explain_symbol`,
  `review_change`, `write_tests_for`), but a server holds many workspaces, a resource URI has no
  arguments but its own parts, and a prompt is only text an agent client shows to its model.
- Decision:
  - `codeithax://schema` is one static resource: the symbol ID format with examples and its escaping,
    the languages, and the names of symbol kinds, edge kinds, confidences (lowest first) and resolvers
    (weakest first), read from the code's enums (`Services.graph_schema`), so it cannot drift from them.
  - The workspace resources are URI templates with the workspace id (from `list_workspaces`):
    `codeithax://workspace/{workspace}/summary` (the workspace's root, trust, watch state and index
    counts, and `get_project_stats` by language), `codeithax://workspace/{workspace}/modules`
    (`module_graph` at folder level for the whole workspace) and
    `codeithax://workspace/{workspace}/index-status` (counts of fresh, stale, failed and skipped files, and
    the failed ones, at most 100, with their errors). A folder path is not accepted: it does not fit in
    one URI segment. All are JSON (`application/json`), read through the same backend as the tools, so
    stdio and HTTP give the same answer; a backend error (e.g. `not_found`) is the read's error.
  - Each prompt takes `workspace` (an id or an absolute folder path, as tools do) and fetches the facts
    it is about before it answers, so the model starts from them: `explain_symbol(symbol_id)` and
    `write_tests_for(symbol_id)` give the symbol (`get_symbol` with its own lines of source;
    `write_tests_for` also the tests linked to it), `review_change(path_prefix?)` the working folder's
    uncommitted changes per symbol. The text says which tools to call next (`impact`, `diff_symbol`,
    `get_tests_for`, `untested_lines` and others). A backend error is the prompt's error (invalid
    params), not a rendering failure.
- Consequences: an agent client can attach a workspace's shape without a tool call, and a prompt
  works without the model first discovering which tools to call. Prompts only read; nothing in them
  runs code or writes, so they need no approval (ADR-37). Ruled out, for now: resource subscriptions
  (change notices when the index updates; the tools give freshness), a resource per symbol or file
  (the tools page and filter better), and prompts that embed whole files.

## ADR-70 SCIP indexers upgrade and dispute edges as a job, read with our own decoder

- Status: accepted (2026-12-12). Implements the scip tier of the Architecture's "Symbol resolution
  tiers" (IDX-07; Phase 4) for Python, JavaScript and TypeScript, under the "Upgrade rules" the Jedi
  tier (ADR-62 and before) follows.
- Problem: Jedi confirms Python calls one file at a time and nothing confirms JavaScript or
  TypeScript calls, so many edges stay medium or low. SCIP indexers (scip-python, scip-typescript)
  resolve every name of a project with its type checker, but they are external programs that write a
  protobuf file, run the project's tooling, and take minutes on large projects.
- Decision:
  - A `scip` job (`POST /ws/{ws}/precise/scip?langs=py,ts`, `Services.start_scip`; retryable) runs on
    request, in trusted workspaces only (ADR-18: the indexers read the project's configuration and run
    its tooling), and checks trust again when it starts each indexer. It runs scip-python for `.py`
    and `.pyi` files and scip-typescript for the JavaScript and TypeScript files, each once over the
    whole workspace, in the workspace root, through `run_limited` (filtered environment) with 30
    minutes and 8 GB. The program is the project's own (`node_modules/.bin`) or one on PATH; neither
    is installed by Code-Ithax. scip-python gets a fixed project name and version and an empty package
    list (`--environment`), so it asks no pip (a uv venv has none); installed packages' symbols are then
    only targets outside the project. With no root `tsconfig.json`, scip-typescript gets a tsconfig of
    our own in a temporary folder that takes every JavaScript and TypeScript file of the workspace
    (`allowJs`); `--infer-tsconfig` is not used, because it writes a `tsconfig.json` into the user's
    folder.
  - `precise/scip_index.py` reads `index.scip` with a small decoder of the protobuf wire format for the
    fields it needs (documents, their paths and position encodings, occurrences with their ranges,
    symbols and roles), skipping unknown fields. No protobuf package and no generated code are added.
  - A call or read site is placed on the first occurrence of its name at or after where it starts, on
    its line or the next three (a method on a later line), that is not a definition; two sites on one
    occurrence are left out. Characters are converted from the document's encoding (UTF-16 when
    unset, as LSP) to byte columns. A site placed on a symbol the index defines in a project file is an
    answer: the call's target is the innermost indexed symbol of that name around the definition's line
    (calls name functions, methods and types; reads also terms). A site placed on a local or on a symbol
    the index does not define (a package, the standard library) counts as looked at with no project
    target. A file is upgraded only when its content is the one indexed before the indexer started and
    still on disk.
  - Answers are recorded as Jedi's are (`Store.apply_precise` with `resolver=SCIP`): SCIP evidence at
    high confidence, a ref rebound when SCIP names another target, and a low-confidence call edge all of
    whose sites in the file SCIP looked at and none confirmed is disputed. A lower tier never replaces a
    higher static tier's answer: Jedi, running after a later index pass, keeps a ref's SCIP evidence
    (and counts it confirmed when it names the same target).
  - The job's result lists the indexers that ran (`langs`), their errors (also an index whose documents match no indexed file), the missing programs
    (`missing`), files upgraded, calls and reads confirmed, edges disputed and files skipped. It fails
    (cause `environment`) only when every indexer asked for is missing, and with cause `user_code` when
    none gave an index for another reason.
- Consequences: Python, JavaScript and TypeScript edges can reach high confidence across files, and
  wrong guesses get disputed, at the cost of one long run on request. SCIP evidence lasts until the
  file is indexed again (its refs are new then); the job is run again to restore it. Ruled out, for
  now: scip-clang for C++ (a binary download, no Windows build; clangd lookups come with the on-demand
  LSP tier), a nightly schedule, installing the indexers, per-subproject runs in monorepos (one run
  from the workspace root), and an MCP tool for the job (the spec's tool list does not name one).
- Addendum (2026-12-12, the PR 259 minors): a site is placed on a later line only when that line
  continues its expression (it starts with `.` or `?.`, maybe after closing brackets, or the line above
  ends in `.` or a backslash; argument lines in between are passed over), so
  a same-name occurrence on another statement is no longer taken for it. A symbol of the project's own
  package (the package the index's own definitions are in: `codeithax-workspace 0` for scip-python, the
  `package.json` name and version for scip-typescript) that the index does not define (a file the
  indexer left out) is neither an answer nor looked at, so the edge it would have disputed stays.

## ADR-71 Workspace settings over HTTP hold no command; forgetting a workspace keeps its user data

- Status: accepted (2026-12-12)
- Problem: the web app's workspace settings page needs to show a workspace (its sub-projects, languages,
  index size, branch and precise state), to remove it, and to change its settings (WS-01, WS-02). The
  spec lists include and exclude paths, interpreters, test commands and build commands as settings.
  A command the server will run is chosen only from the CLI (ADR-30 editor, ADR-36 build, ADR-37 agent
  policy): holding the session token must not be enough to pick a program. Settings that change
  nothing (run on save, per-test coverage) would mislead.
- Decision:
  - `GET /ws/{ws}` adds `indexed_at` (the newest file read), `index_bytes` (`index.db` and its WAL),
    `languages` (indexed files per language), `subprojects` (what the language adapters recognise at the
    root and in its top-level folders that are not ignored: root, kind, languages), `precise` (`jedi`,
    the server's `--precise` flag; `scip_at`, when the last `scip` job finished, while the index still
    holds SCIP evidence) and `git_branch` (read from `.git/HEAD`, a worktree's `gitdir:` followed; no
    git program is run). `GET /ws` stays the short entry.
  - `GET|PUT /ws/{ws}/settings` holds two settings, kept in the workspace's data folder, never in the
    repository: `skip`, gitignore-style lines that `IgnoreRules` reads after the root `.codeithaxignore`
    (so the index, the watcher and the history walker all leave those paths out; a change re-reads the
    watcher's rules and starts a full index pass, which drops newly skipped files and reads unskipped
    ones; a `!` line takes a path back in, which serves as an include path; a line that is no gitignore pattern, such as a lone `!`, is refused, and one in a file edited by hand is dropped); and `test_run_timeout_s` (30 s to 24 h, default 3600 s), the limit each framework's test or
    coverage run gets. Both values are checked before either is written. The body refuses any other
    field (422). The build command is shown read only with the CLI command that sets it
    (`codeithax build set`); interpreters come from environment detection (TEST-08) and test commands
    from the framework adapters, so neither is a setting.
  - `DELETE /ws/{ws}` takes the workspace out of the registry (later requests get 404), stops its
    watcher, cancels its jobs (a queued one never starts; a running one is waited for up to 30 s, else
    409 and the workspace stays open and usable), closes its store under the index lock and deletes
    `index.db`. `state.db` (notes, test runs, approvals) and the settings files stay, so opening the
    folder again brings them back with a fresh index. `?purge=true` then deletes the whole data folder, after the owner lock is released; files it could not delete are named in a 409. The
    project folder is never touched. A `workspace.closed` event says so.
- Consequences: settings that need a command stay on the CLI; the web page shows them with the command
  to type. Ruled out: run-on-save and per-test-coverage switches until there is behaviour behind them,
  per-framework test commands (the adapters build their own command lines), and skip patterns in
  `state.db` (`IgnoreRules` is built from the root alone, in places with no store).
- Addendum (2026-12-12, the PR 261 minors): a request that found the workspace just before it was
  forgotten gets `not_found` from its store, never an error from a closed connection. When forgetting
  gives up on a job that does not stop, the workspace's other jobs are no longer asked to stop. Until the
  deletion (and a purge) ends, this server refuses to open the folder again (409), so a purge never
  deletes a store it has just opened; another server process is not held off. A `!` skip line takes back
  only what an ignore file left out: built-in and dot folders stay out, a deeper `.gitignore` still wins,
  and a file inside an excluded folder needs its folder taken back first. `scip_at` looks for SCIP
  evidence file by file (the `(file_id, resolver)` index), never through every piece of evidence.

## ADR-72 A language server answers for one symbol's calls on request, and is kept running while used

- Status: accepted (2026-12-13). Implements the lsp tier of the Architecture's "Symbol resolution tiers"
  (IDX-07; Phase 4's on-demand LSP lookup) under the "Upgrade rules" that Jedi and SCIP (ADR-70) follow.
- Problem: Jedi checks only Python, and SCIP checks a whole project in one long run and has no C++
  indexer here. A user looking at one symbol wants its calls checked now, in any language, without
  running an indexer over the project. Language servers (pyright, typescript-language-server over
  tsserver, clangd) answer "where is this defined" in seconds once they have loaded the project, but
  they are long-lived programs that read the project's configuration and can load its plugins
  (tsserver plugins named in tsconfig, clangd's compile flags).
- Decision:
  - An `lsp` job (`POST /ws/{ws}/precise/lsp?id=<symbol>`, `Services.start_lsp`; not exclusive) runs in
    trusted workspaces only (ADR-18), checked when it is asked for and again when it starts. The server
    is the language's first one found, the project's own (`node_modules/.bin`) first, then on PATH:
    basedpyright-langserver or pyright-langserver for `.py`/`.pyi`, typescript-language-server for
    JavaScript and TypeScript, clangd (no background index) for C and C++. Code-Ithax installs none;
    a missing one fails the job with cause `environment` and names it.
  - `precise/lsp.py` is a small JSON-RPC client over stdio: the server gets the filtered environment
    (`safe_env`), its own process group, and the workspace root as its folder. Requests it makes of
    the client get the answer a plain client gives (`null`, or one `null` per configuration item).
  - The file's text as read is opened in the server, and the lookup waits until the server has
    checked it (its first diagnostics for the file, at most 20 s): servers answer before they have
    loaded the project, and tsserver then stops at the import instead of the definition.
  - Each call and read inside the symbol's lines is asked about at its name on its line, as a whole
    word (UTF-16 positions, LSP's default). A read, and a call with no receiver, is asked about only
    when its name stands where it starts. A method call starts at its receiver, so its name is the first
    one after a receiver chain from there (names, member operators, balanced brackets, no space or
    comma: `self.items[0].add`, not the `f` in `f(a.f)`). Two sites on one name are asked about once. An answer in an indexed
    project file names the identifier at the definition; it is an answer only when the index holds a
    symbol of that name around that line (an import the server stops at is not). An answer outside the
    workspace (a package, the standard library) is looked at with no project target, unless its path
    as the server gives it lies in the workspace (a link out of it), which is not looked at. No answer, or one
    in a project file that is not indexed, is not looked at. The answers go through
    `Store.apply_precise` with `resolver=LSP`, the highest static tier: LSP evidence at high
    confidence, refs rebound, a low-confidence call edge whose sites in the file were all looked at and
    none confirmed disputed. Nothing is written when the file changed since it was indexed.
  - Servers are kept in a pool, one per workspace and language, used by one lookup at a time. One is
    closed after 10 minutes unused, when its process tree passes 4 GB (checked before each use; a new one
    is started), when a lookup finds the workspace no longer trusted, when its workspace is forgotten
    (after its jobs stop), and when the server shuts down. The client's reader thread never waits for
    the write lock: its answers to the server's own requests are written from a thread of their own.
  - The result gives the server's program name, the sites in the symbol, how many it looked at, calls
    and reads confirmed, edges disputed, and `changed` when the file changed since indexing.
- Consequences: one symbol's calls can reach high confidence in any of the three languages in seconds
  after the first lookup, and wrong name guesses in it get disputed. LSP evidence lasts until the file
  is indexed again, as SCIP's does. The first lookup pays the server's start and project load (seconds
  to a minute on large projects). Ruled out, for now: references (who calls the symbol: that is a
  workspace-wide query), hover and type information, an MCP tool (the spec's tool list names none),
  sharing a server between workspaces, servers named in settings over HTTP (a command is chosen only
  from the CLI, ADR-71), and a symbol's sites in files other than its own.
- Addendum (2026-12-13, the PR 278 minors): a client whose reader stopped (a frame it cannot read) no
  longer counts as alive, so the pool closes it and starts another. The file a server reports
  diagnostics for is compared by resolved, case-normalised path, so a URI spelled another way still
  ends the wait. Calls that start at the same place with the same name (`a.get(k).get(j)`) are not
  asked about, since their names cannot be told apart. A constructor call (`new Foo()`, starting at
  `new`) and an optional call (`a?.run()`) are placed on their names. The pool's reaper also closes,
  every 30 s at most, the servers of a workspace that is closed or no longer trusted. clangd, which
  gets no project index (its background index writes into the project folder), answers a call with
  the declaration its header gives; an answer on a declaration of the C++ function the call is already
  bound to (same qualified name and overload tag, ADR-29) confirms that binding to the definition
  instead of moving it to the header. With this, C++ calls are checked by clangd on demand, and the
  scip-clang indexer stays left out (ADR-70).

## ADR-73 A summary is written from the index's facts, stored as a draft and written to a README only when accepted

- Status: accepted (2026-12-13). Implements DOC-02, DOC-03, DOC-05 and DOC-06 (UC-14) and the
  Architecture's "LLM features (on request)" steps 1, 3 and 4; the provider adapter and generation job
  (DOC-01, DOC-04, DOC-07, step 2) come next and store their drafts the same way.
- Problem: a README written by an LLM is only as good as what it is told, and it must never land in the
  repository unseen. An agent can already write the text with its own model, but it needs the same
  facts the UI would give a provider, and its draft is the user's data, like a note. The user must be
  able to compare the draft with the README it replaces, and to know when the code has moved on.
- Decision:
  - A summary is of a folder (kind `module`, written to `<folder>/README.md`) or of the project (path
    `''`, kind `readme`, written to `README.md`); not of one file. The path is relative to the root,
    with no `.`, `..` or backslash, and must hold indexed files.
  - The context (`GET /ws/{ws}/summaries/context?path=`, MCP `get_summary_context`, no approval) is read
    from the index only, in one snapshot, and bounded: the folder's application files (no test or
    generated files, at most 200) with their top-level symbols and the members of top-level classes,
    with signatures and first docstring lines (at most 600); the 25 symbols that application code in
    other files uses most (calls, reads, imports, references and bases; tests don't count), with their
    docstrings (800 characters) and test status as the Tests filter gives it; links at medium
    confidence or above between its parts (sub-folders or files one level down), to folders outside
    it and from them (test files left out), 20 each; test stats as `GET /tests/summary`; line stats as
    `GET /stats` by folder without tests; the README as it is (64,000 characters), or `doc_is_link` when it or a folder on the way to it is a link, which is not followed; and `source_hash`.
  - `source_hash` is one SHA-256 over the ids and body hashes of the application symbols under the
    folder. A summary stores it when saved; it is `stale` when the hash changes (a symbol added,
    removed or with a changed body; tests and generated files don't count). It is never regenerated
    by itself.
  - Drafts live in state.db `summaries` (state.db v16 adds `author` and `doc_hash`, the SHA-256 of the
    README when the draft was saved). MCP `save_summary` (`POST /summaries/agent-save` for the stdio
    proxy) is gated like `add_note`: a new tool `save_summary` in the agent policy, `ask` by default,
    the approval naming the exact path and Markdown (at most 200,000 characters). A saved draft is
    authored by the agent's client, route `agent`.
  - Review: `GET /summaries?path=&status=` lists them newest first with `stale`; `GET /summaries/{id}`
    adds the Markdown, the README as it is now (for the diff) and `doc_changed`. `POST
    /summaries/{id}/accept` (body `markdown` for the user's edit, `force`) writes the README and marks
    the draft accepted; it is refused with `conflict` when the README changed since the draft was saved
    (unless `force`), when the draft was already decided, or when the README or any folder on the way to
    it is a link. The file is written whole through a new temporary file and a rename, so a link put
    there is replaced, never written through; it keeps the replaced README's permission bits (a new one gets 0o666 less the umask). An agent's save through a link is refused before the user is asked. `POST /summaries/{id}/discard` writes nothing. Accept and
    discard take one lock, so only one decides a draft. Each save, accept and discard publishes
    `summary.updated`.
- Consequences: an agent can write a README now, with the user's review, and the UI can show any draft
  as a diff against the README. Accepting needs no trust: it writes a file the user saw and runs
  nothing. Ruled out, for now: summaries of a single file or symbol (the table's `symbol` kind stays
  unused), writing anywhere but `README.md`, source excerpts in the context (the provider adapter
  chooses what to send, DOC-04), regenerating stale summaries without being asked, and deleting
  summaries over REST.

## ADR-74 Plain C files are read by the C++ adapter and indexed as C++

- Status: accepted (2026-12-13, owner's choice in the NumPy journey thread). Extends ADR-29 (IDX-02,
  IDX-03).
- Problem: the C++ adapter read `.h` headers but no `.c` sources, so a C or mixed C/C++ project (NumPy's
  core: 182 `.c` files) showed its headers' declarations and none of the code behind them. The spec
  named C++ only.
- Decision: `.c` joins the C++ adapter's source extensions. C files are parsed with the C++ tree-sitter
  grammar and stored as language `cpp`, so their symbol IDs are `cpp:<path>:<name>#<tag>`, as for the
  `.h` headers they include, and every C++ tier (includes, the C++ scope tier, the name fallback, entry
  points such as `main`, clangd in the lsp tier) applies unchanged. No second grammar and no `c`
  language: the UI and the stats show C under C++.
- Consequences: a C name that is a C++ keyword (`new`, `class`, `this`, `template`) is a parse error at
  that spot; the file is still indexed and the rest of its facts kept. K&R-style definitions may parse
  poorly. `static` functions with one name in several `.c` files are separate symbols, and a call the
  file cannot bind to its own one is left to the name fallback, which finds them ambiguous. An index
  built before this change gains the `.c` files on its next pass as new files, so INDEX_SCHEMA_VERSION
  is unchanged. A C function cannot run as a block (RUN-04 builds C++ only); the runner says so for a
  `.c` file. Ruled out: a separate C adapter (tree-sitter-c) and language label, which would double
  the C++ tiers for little gain; `.c.src` templates (NumPy) stay unread.
- Addendum (2026-12-13, Journeys lane): the label a person sees follows the file, not the adapter. The
  stats (`/stats` languages, groups by language, largest files) and the workspace page's language
  counts show a `.c` file stored as `cpp` as `c` ("C" in the UI), because a maintainer reading NumPy's
  stats saw its C core called C++. Only what is shown changes: the stored language, symbol IDs, search
  and reference filters (`langs=cpp` still finds C files) and the C++ tiers stay as decided above. A `.h`
  header stays C++, since it may belong to either.

## ADR-75 Summaries are written by the LLM route set from the CLI, with the API key in the OS keychain

- Status: accepted (2026-12-13). Implements DOC-01, DOC-04 and the API-key and local-model routes of
  DOC-07 (the Architecture's "LLM features" step 2), on top of ADR-73's context and drafts.
- Problem: a summary written by Code-Ithax itself sends the project's facts (names, signatures,
  docstrings, the old README) to a model. Where they go is the user's choice, and holding the
  server's session token must not be enough to change it. API keys are secrets and must not sit in a
  settings file, the index or a log. A request can take a minute and must be cancellable.
- Decision:
  - The route is set only by `codeithax llm set` (`--route api_key --provider anthropic|openai`, or
    `--route local --base-url`, with `--model` and `--max-tokens`), in `~/.codeithax/llm.json`, as the
    editor and build commands are (ADR-30, ADR-36). A hosted provider is chosen by name, never by URL:
    Anthropic's Messages API or OpenAI's chat completions at their own endpoints. A local model is any
    OpenAI-compatible server (Ollama, LM Studio, llama.cpp) at an http(s) URL on a loopback address
    (localhost, 127.0.0.0/8, ::1), without user info; any other URL is refused, and a file edited to
    hold one is read as no setting. `GET /api/v1/llm` shows the setting and whether a key is stored,
    never the key; no HTTP route or MCP tool sets either.
  - `codeithax llm key --provider P` reads the key from standard input (no echo on a terminal) into
    the OS keychain through `keyring` (MIT; service `codeithax`, user the provider); `--delete`
    removes it. A machine with no keychain gets `unsupported`, not a fallback file.
  - `POST /ws/{ws}/summaries` (body `path` only; any other field is refused) starts a `summary` job
    when a route (and, for `api_key`, a key) is set up, else `unsupported`. The job builds the ADR-73
    context, sends it as JSON with a fixed instruction to use only its facts (at most 120,000
    characters: fewer files' outlines first, then without the old README), and saves the answer,
    without a code fence around it, as a draft (author `<provider or local>:<model>`, route
    `api_key` or `local`), with the source and doc hashes of the context it was written from (also given
    as `doc_hash` in the context), so a README edited or code changed while the model wrote still shows
    as changed or stale. An answer with no Markdown fails the job with cause `environment`. Without files
    and doc the rest of the context is bounded by its own caps. Nothing is written to the repository. A provider error fails the job with
    cause `environment` and the provider's message (status and at most 300 characters), never the key.
  - The request runs on a thread of its own; the job checks for a cancel every 0.2 s and closes the
    connection, so a cancel ends it at once and saves nothing. The local route is reached directly,
    never through a proxy from the environment. Timeouts: 30 s to connect; to read, 180 s plus
    `max_tokens` / 20 s (a 32,000-token answer gets 30 minutes). A cancel that lands after the answer
    but before the draft is saved also saves nothing; one that lands while it is saved leaves the
    draft, named in the cancelled job's result.
  - One LLM job (summary or error explanation, ADR-76) at a time on the server, since the job pool has
    two workers shared by every workspace and a model can take minutes: the same request again (same
    job type, workspace and folder or error) returns the running job; any other is refused with `busy`
    (409) until it ends.
  - The OpenAI route sends `max_completion_tokens` (its reasoning models refuse `max_tokens`); the
    local route keeps `max_tokens`, which local servers understand.
  - A README.md that is not a file (a folder of that name) is refused with `conflict` when a summary is
    started or accepted (the PR 285 minor).
- Consequences: a user with an API key or a local model gets a README draft for any folder with one
  request, and reviews it as any other draft. Code leaves the machine only on that request, and only
  to the route the user set. Ruled out, for now: the subscription route (MCP sampling through the
  connected agent, VS Code's Language Model API), which comes next with its own tool; other hosted
  providers or custom URLs for them; streaming; a key in an environment variable; sending source
  excerpts; and redaction of secrets inside docstrings (the context holds no file bodies).
- Amended (security review, 2026-12): a constant's outline entry is its statement, so the context can hold
  `API_KEY = "..."`; every string of the context (outline, docstrings, the old README) now goes through the
  log redaction patterns before it is sent, and those patterns also match a keyword inside a longer name
  (`AWS_SECRET_ACCESS_KEY`). Redaction inside docstrings is no longer ruled out.

## ADR-76 Error explanations are hypotheses from the user's LLM route, stored as suggestions

- Status: accepted (2026-12-13). Builds on ADR-75 (the LLM route), ADR-52 (suspects) and ADR-53 (the
  error path). Amends ADR-75's consequences: code also leaves the machine on an explain request, and an
  explanation sends source excerpts and diffs of the suspects, which ADR-75 (and ADR-73) ruled out for
  summaries. Summaries still send no file bodies. It also replaces ADR-75 addendum's one summary job per workspace with
  one LLM job (summary or explanation) per server, because the job pool's two workers are shared by every
  workspace.
- Problem: TRACE-06 asks for an explanation of a traced error on request, through the route the user
  chose, with all LLM output labelled as suggestions. The model needs enough of the error and the code
  to say something specific, and nothing it says may count as fact.
- Decision:
  - `POST /ws/{ws}/errors/{id}/explain` starts a cancellable `explain` job (the user's request; no MCP
    tool, since an agent explains errors with its own model from `error_suspects` and `error_graph`).
    It needs a route set with `codeithax llm` (`unsupported` otherwise) and shares the one LLM job slot
    of ADR-75's addendum (`busy`).
  - The model gets, as JSON: the error's type, its message and causes (already redacted when stored,
    ADR-50, and redacted again), the path's frames (at most 40, innermost kept), and the top five
    suspects with their score, their reasons in words, their code (at most 80 lines, read from the
    indexed file inside the root, secrets redacted) and their latest change (the uncommitted edit, else
    the diff of the commit that last changed it, against that commit's first parent as the history walk
    recorded it; a change in a root commit is left out; at most 3,000 characters). Nothing else of the project
    is sent.
  - It is asked for JSON: up to 8 hypotheses, each with a title, why, the suspect it blames and a
    check. A fenced or bare-list answer is read too; any other text becomes one hypothesis titled
    "Explanation". A `symbol_id` that is not one of the suspects shown is dropped. An answer with no
    hypothesis fails the job with cause `environment`.
  - Hypotheses go in the `hypotheses` table (state.db v17 adds `batch`, `title`, `symbol_id`, `author`,
    `route`, `created_at` and an index by error), status `pending`, one `batch` per answer, deleted with
    their error. `GET /ws/{ws}/errors/{id}/hypotheses` lists them newest explanation first, each with
    `suggestion: true`; `error.explained` announces a new batch. An error deleted while the model wrote
    stores nothing.
- Consequences: the user gets specific, checkable hypotheses next to the ranked suspects; they change no
  score, edge or file. Ruled out, for now: running a hypothesis's check (TRACE-06's confirm step, which
  needs a block-runner case or generated test), LLM-proposed edges for low-confidence calls (TRACE-09),
  sending whole files or more than five suspects, and the subscription route.
- Secrets: the code and the diff are redacted (the patterns of ADR-50) before they are cut to their
  caps, so a secret is never cut into a shape the patterns miss.
- Caps on code (PR 292 review): each line of a suspect's code is cut to 500 characters and its code to
  8,000, so a minified file cannot fill the prompt.

## ADR-77 A hypothesis is checked by running its case as a block, and only a run that reaches the code decides

- Status: accepted (2026-12-13). Completes TRACE-06's confirm step on ADR-76, with the block runner of
  ADR-57, ADR-59 and ADR-63.
- Problem: a hypothesis about an error is only a suggestion. TRACE-06 and the architecture's step 7 ask
  for a check that confirms or rules it out, and nothing may count as confirmed unless the check
  reproduces the error.
- Decision:
  - The explanation prompt asks, per hypothesis, for an optional `case`: JSON inputs (`args`, `kwargs`,
    `init_args`, `init_kwargs`) for a call of the suspect it blames that should raise the same error if
    the hypothesis holds. A case is kept only when the block runner would take it (`blocks.inputs` and
    `blocks.check`) for that suspect; otherwise the hypothesis has none. State.db v18 adds `check_case`
    (JSON {symbol_id, inputs}), `check_status` and `checked_at` to `hypotheses`.
  - `POST /ws/{ws}/errors/{id}/hypotheses/{hid}/check` (body `inputs`, optional; nothing else) starts a
    cancellable `hypothesis.check` job: one block run of the blamed suspect with the user's inputs, else
    the stored case, under the block runner's default limits. It runs project code, so the workspace must
    be trusted (ADR-18); with no case and no inputs, or no blamed suspect, it is `bad_request`.
  - Verdict: `confirmed` when the call (or the constructor) raised, or a C++ run crashed with, an error of
    the traced error's type (compared without module or namespace: `builtins.TypeError` is `TypeError`);
    `ruled_out` when it returned or raised another type; inconclusive (status unchanged) when the run
    never reached the code: a failed import or build, a timeout, the memory limit, a stop, a crash with
    no error read, a returned generator (Python `generator`/`async_generator`, or a JavaScript generator object, which
    the harness marks `lazy`), whose body runs only when iterated, or a raise whose traced error has no frame in the blamed symbol (or, raised while the
    instance was built, in its class). The last covers Python arguments that do not fit the signature,
    which raise a TypeError before the function runs. A C++ exception has no stack, and C++ and
    JavaScript have no such binding failure, so a raise there with no traced error counts. A traced error with no
    type decides nothing. The deciding run's status, job and start time are kept on the hypothesis
    (`check_status`, `check_job_id`, `checked_at`); `hypothesis.checked` announces it. An inconclusive run
    changes nothing on the hypothesis; its job result says so. Of two checks, the one asked for later
    decides, whichever ends last (start times are strictly increasing microseconds, and after the
    hypothesis's stored one, so a clock set back cannot leave new checks behind); the job result's
    `decided` says whether that run set the status. A raised error is traced as any block run's.
- Consequences: a hypothesis can be confirmed or ruled out in one click when the model gave a case, or
  with the user's own inputs. A same-type error from another cause also confirms: the verdict says the
  error reproduces with those inputs, not why. Ruled out, for now: generated tests as checks (a case can
  be exported as a test with ADR-57's export), checks for hypotheses that blame no runnable function, and
  an MCP tool (agents run blocks with `run_block`).

## ADR-78 A low-confidence call's suggested target is the LLM's pick among the indexed candidates, kept apart from edges

- Problem: TRACE-09 asks for the LLM's view of calls the index cannot place for sure: a call bound
  only by a bare name defined once elsewhere (low confidence), and a call it could not bind at all (the
  name is defined more than once, or only as a method). ADR-12 says LLM output is a suggestion until
  evidence confirms it, and ADR-14 put such suggestions in `edge_suggestions` in `index.db`. But
  `index.db` is disposable (ADR-13): a rebuild or a schema bump would drop answers the user paid for.
- Decision:
  - On the user's request only, for one symbol: `POST /ws/{ws}/symbol/suggest-calls?id=` starts a
    cancellable `suggest_calls` job through the route set with `codeithax llm` (ADR-75), one LLM job at a
    time on the server (ADR-75 addendum). The model gets the symbol's code (redacted, capped as ADR-76's
    suspect code) and up to 30 of its calls, in source order, whose edge is low confidence (bound by a
    bare name with no other evidence, such as a trace, raising it) or that are unbound with no library or
    local binding, each with its name, qualifier, line, argument text (redacted), the target it is bound
    to (if any) and up to 8 candidates (signature and docstring line redacted): the indexed functions, methods and classes of that name in
    the caller's language family (JavaScript and TypeScript together), stubs and tests left out, those
    sharing the caller's folders first. A call with no candidate is not sent; with none left the request
    is `bad_request` and nothing leaves the machine.
  - The model answers, per call number, one candidate's ID or null. Only an ID among that call's
    candidates is kept, at most one per call; anything else is dropped. Picks are stored in `state.db`
    (v19) `call_suggestions` by text symbol IDs (caller, target), with the call's name and line, the
    model's reason, the batch, model and route. `calls.suggested` announces a batch.
  - `GET /ws/{ws}/symbol/call-suggestions?id=&limit=` lists them newest answer first, each with
    `suggestion: true` and `target_exists` (false once the index no longer has the target).
  - Nothing here writes to `index.db`: no edge is added, none changes confidence, and graph queries never
    read the suggestions. `edge_suggestions` in `index.db` stays unused (this replaces ADR-14's
    placement of LLM suggestions).
- Consequences: a reader can ask which `helper` a call means and see the model's pick and why beside the
  call, while the graph keeps only evidence. A pick for a low-confidence call that names its one candidate
  is the model agreeing with the name tier, still no evidence. Ruled out, for now: suggestions for a whole
  folder or project in one request (cost; one symbol at a time), candidates outside the index (library
  functions), an MCP tool, and turning a pick into an edge after a check (a runtime trace or precise
  indexer already adds evidence on its own).

## ADR-79 The docs site is built from `docs/` with MkDocs 1.x and Material 9.x, its reference pages written from the code

- Problem: Phase 6 asks for a docs site. The guides and design documents are Markdown in `docs/`, read
  on GitHub; a reader has no search, no navigation and no reference for the commands, MCP tools and REST routes,
  which change with every phase. In 2026 the usual Python tools are in flux: MkDocs 2.0
  breaks every theme and plugin of 1.x, Material for MkDocs 9.x is in maintenance (critical fixes through
  May 2027) and its successor, Zensical, is still 0.0.x.
- Decision:
  - The site is built by MkDocs 1.x (`mkdocs>=1.6,<2`) with Material for MkDocs 9.x
    (`mkdocs-material>=9.7.5,<10`, which itself refuses MkDocs 2), from `docs/` as it is, by
    `scripts/build_docs.sh` into `site/` (not committed). Both are dev dependencies (BSD-2 and MIT), not
    shipped in the wheel. `mkdocs.yml` lists the pages in the navigation; strict mode fails the build on
    a broken link to a page.
  - It works offline and calls no third party: Material's Google Fonts are off, search is the built-in
    plugin, and no analytics is set.
  - `docs/reference/` (command line, MCP tools, REST API) is written by `scripts/gen_reference.py` from
    `cli.build_parser()`, the MCP server's tool list and the committed OpenAPI schema; a test fails while a
    committed page differs, as for `openapi.json`. Every CLI argument has help text for it.
  - Publishing (GitHub Pages) needs a workflow under `.github/`, which is the owner's; until then the site
    is built locally.
  - Addendum (2026-12-14, owner's go-ahead): `.github/workflows/docs.yml` builds the site with
    `scripts/build_docs.sh` on every push to `main` that touches the docs, checks that the committed
    reference pages are current, and deploys `site/` to GitHub Pages
    (`https://gravelaw.github.io/Code-Ithax/`) with the official upload and deploy actions. Only `main`
    is deployed; the deploy job alone gets `pages: write` and `id-token: write`. `site_url` stays unset:
    it would add a canonical link to an absolute address, which the offline check refuses, and without
    it the 404 page of a nested missing path loses its styles (it still says the page is missing). The Pages source must be set to "GitHub
    Actions" once in the repository settings.
- Consequences: the reference cannot drift from the code, and the site needs no network to build or read.
  Moving to Zensical later should need no change to the Markdown, since it reads `mkdocs.yml`; that move
  waits until it is past 0.x. Ruled out: MkDocs 2.0 (no Material theme), Sphinx (a second markup for
  pages written in Markdown), and a hand-written site generator.

## ADR-80 Start here: the reading order a folder's README gives

- Status: accepted (2026-12-13, Journeys lane). Extends VIEW-01 (Overview); reads the README the way
  ADR-73's summaries do.
- Problem: a person learning to code opened a teaching repository (trekhleb/learn-python) and saw a map
  of folders with no way in. Its README lists the lessons in order, as links to the files, but the app
  showed none of it: README files are not indexed and no screen reads them.
- Decision: `GET /api/v1/ws/{ws}/start-here?path=<folder>` reads `<folder>/README.md` (`README.md` for
  the project) from disk, never through a link on the way (ADR-73's rule), up to 64,000 characters.
  Its Markdown links that stay inside the workspace become steps, in the order they first appear, each
  once: a link to an indexed file gives that file's module symbol, a link to a folder with indexed files
  gives the folder. Image links, links with a scheme (`https:`, `mailto:`), anchors, absolute paths,
  paths leading out of the root and files the index does not hold are left out; at most 100 steps
  (`truncated`). The Overview's inspector shows them under "Start here" for the folder on screen: a file
  opens on the Explorer, a folder on the Overview. Nothing shows when there is no README or no step.
- Consequences: reading the README runs no project code, so no trust is needed, as for `/source`; it is
  read on each request and not watched, so an edited README shows on the next visit. Only Markdown
  links count: a README that names files in plain text, or another format (`README.rst`), gives no
  steps. Ruled out: indexing Markdown, guessing a reading order from file names, and an LLM-written
  tour (summaries, ADR-73, stay the way to get prose).
- Addendum (2026-12-24): the answer also gives `about`, the first paragraph of prose in the folder's README
  (the project's for path '') as plain text: headings, badges, images, quotes, lists, tables and code skipped;
  looked for in the first 8,000 characters; cut near 300; empty when there is none. The Explorer's first
  screen shows the project's. It is the project's own text, shown as text, never as HTML.

## ADR-81 Jedi runs in a worker process of its own

- Status: accepted (2026-12-13, Journeys lane). Amends how ADR-18's Jedi tier is run (IDX-07); its
  guards are unchanged.
- Problem: Jedi is pure Python and holds the interpreter lock while it infers. Run on a job thread of
  the server, a whole-project check slowed every request of every workspace: on NumPy a test list took
  9 to 14 s instead of 0.7 s while it ran. In a measurement over 40 NumPy files, a request thread's
  slowest step took 0.67 s with Jedi in the server and 0.04 s with Jedi in a worker (0.02 s idle).
- Decision: each precise upgrade starts one worker, `python -P -m codeithax.precise.jedi_worker`, with
  the server's own interpreter, the server's `-E` and `-s` flags, the environment Jedi's helper gets
  (`helper_env`: no tokens, keys or PYTHONPATH) and the temporary folder as its working folder, so
  neither the current folder nor the workspace is on its path. The worker imports `jedi_upgrade`, so
  compiled modules load only through `_guarded_load` there, whose site fingerprint is taken when the
  worker starts. It reads one JSON request per line (root, path, the file's bytes, the sites) and writes
  one answer per line (targets, the sites answered) on the stdout it was started with; everything else
  that prints goes to its stderr. The upgrade closes the worker when it ends, also when cancelled or
  failed. The store, the lock and the hash check stay in the server.
- Consequences: two workspaces' checks run in two workers and no longer wait for each other; each
  worker holds its own Jedi caches, so memory grows by one Jedi per running check, and caches are not
  kept between checks. When the worker cannot start (codeithax importable only through PYTHONPATH, say)
  or stops, the check goes on in the server's process as before, with a warning in the log. A file that
  takes Jedi long still cannot be cut off mid-file: cancelling stops before the next file. Ruled out:
  `multiprocessing` (it passes the server's whole environment and would re-import the server's main
  module) and a long-lived shared worker (a crash or a stale site setup would outlive the check).
- Addendum (2026-12-13 review of #315). This amends ADR-18's guard in two ways. The `.pth` fingerprint
  is taken when each worker starts, not when the server starts; and because a worker started after an
  editable install can have the workspace on its own import path where the server does not, the worker
  checks `safe_for` against its own `sys.path` and, for an untrusted workspace, answers nothing ("not
  checked: trust it") for the rest of that check. A worker that stops on a file is started again, at most
  twice, and that file is skipped with a warning: it never runs in the server, where it could hit the
  server the same way, even when it is the first file the worker is given; after the third stop the rest of
  that check is skipped. Only a worker whose program cannot be launched leaves the check to the server's process.
  The worker's log records (the guards' "not importing" lines among them) travel back with each answer
  and are written to the server's log, which redacts them; the worker writes no log of its own.
  Second addendum (2026-12-13 review of #316). A file the worker did not check counts in the job's
  result as `skipped`, not among the files checked, and its edges keep their state. A refusal fails the
  `precise` job with cause `untrusted`, as the server's own check does, so the user is asked for trust
  rather than shown a check that confirmed nothing. Only the worker's `main` takes over its log.
  Third addendum (2026-12-22, IDX-07). Jedi was given only the workspace folder to import from, and looked
  there after the installed packages. In a project whose packages sit in `src/` or a subfolder, an import
  was not found, or was found in an installed copy, so correct calls were never confirmed and method calls
  were disputed, which hides them. Each file is now sent with its import roots: its own source root (the
  folder above its top package, or the nearest one a script lies in), then the workspace's other source
  roots. Two roots can offer a module of the same name (each project's `tests`), and the order of the
  roots would then pick one. So a file whose imports (or those of a `conftest.py` over it) lead to such a
  name, directly or through a module they import, is checked again with the roots the other way round, and
  as often as it takes for each root with the name to come first once (at most 12 orders; beyond that an answer is
  taken only when names of a single root lead to it). So is any answer that lies under such a name. An answer that
  is the same in every order that gives one is taken (a name found in a library, or as a variable, is an
  answer too), unless the file's own project has the package it was
  imported from: Python looks there first. Of different ones, the file's own project decides when its
  imports name the module there; else the call is neither confirmed nor disputed, so two sample projects
  that both have an `app.py` never answer for each other. The
  first version left the root out instead, which also hid correct calls into its other modules. They are
  placed after the standard library and before the first `site-packages`; the workspace folder stays last.
  The roots only say where Jedi reads source: the guards on compiled modules and trust are unchanged. On
  Code-Ithax's own repository, confirmed calls went from 3,002 to 7,715 and disputed ones from 1,357 to
  393. `INDEX_SCHEMA_VERSION` is 43 (46 since the check in several orders), so existing indexes are built and
  checked again. Asking twice adds a second check of those files only: 107 s against 105 s here.

## ADR-82 Explore: a question in plain words is answered by a small ranked walk, within a token budget

- Status: accepted (2026-12-22, Graph lane). Adds NAV-05; symbol search (NAV-01) is unchanged.
- Problem: a person new to a project, and an agent at the start of a task, have a question and not a
  name. Symbol search asks for every word at once, so "How is a background job cancelled?" found nothing
  in this repository. The graph reads that could answer cost too much: here, a 2-hop focus graph of one
  method took about 37,000 tokens, the outline of a large file 32,000 and the top module graph 24,000.
- Decision: `explore` (service, `GET /explore`, MCP) answers in four steps, all from the index and the
  files, with no model.
  1. Words: names written as code are kept whole and in parts; other words are cut to a stem; words every
     question has are dropped. Each word is matched on its own (FTS5, `bm25`), together with a short list
     of words alike in code (remove, delete, drop) at half weight. A symbol's score is the sum over the
     words it covers, times the share of words covered; a word that only its class, its module's
     docstring or its path has counts for less. Tests, generated files and stubs count a quarter unless
     the question is about tests.
  2. Walk: the 24 best pass part of their score along calls, inheritance and overrides (and, since the
     amendment below, functions handed on by name) of medium
     confidence or better, divided by the square root of their fan-out. What is reached is damped by how
     many symbols use it, so a helper that everything calls does not fill the answer. Each further symbol
     of one name counts 0.6 of the one before: it is mostly a wrapper (a route, a tool) of the first.
  3. Order: callers before what they call, staying in one file where that leaves a choice; tests last.
  4. Budget: every step gets a line, and fewer steps are kept when the lines alone would take over 70% of
     the budget (2,000 tokens by default, 300 to 20,000). Then, best first, each gets its whole source, or
     the lines that carry the question's words or use another step, until the budget is used. No one symbol
     takes over two fifths of it, unless it was asked for with `expand`; one of those that does not fit is
     sent from its first line, with the line where it was cut. No line is sent twice: a method whose
     lines another step has says which step that is.
  An answer is one text for agents, with the part of the ID that a file's symbols share written once and
  links by step number, and the same steps as data for the app. A symbol ID is the way back to what was cut (`expand`), so nothing
  is cached; `known` names symbols whose code the reader already has. Code of a file that changed since it
  was indexed is marked, and left out when the symbol is no longer at its lines.
- Measured (`scripts/bench_explore.py`; the expected symbols were picked by reading the code): on ten
  questions about this repository, used to tune it, 74% of the 23 expected symbols were in answers of
  about 1,900 tokens. On eight questions about httpx 0.27.2, which it was not tuned on, 75% of 16. Symbol
  search found none of either. On the 5,300-file, 106,000-line benchmark project an answer takes 0.12 to
  0.18 s.
- Amended 2026-12-23: the walk and the links also follow a function handed on by name (`run(job.work)`,
  ADR-87), which ended a path before. Such a link is `passes`, or `reads` for a property; a constant that is
  read joins no steps, and a function both called and handed on is a call. Measured on the ten questions
  with the names Jedi binds: 70% of the 23 symbols before and after (the code has grown since the 74%), 48%
  with code instead of 43%, in as many tokens. httpx stays at 75%.
- Consequences: token counts are an estimate (3.5 characters a token), as no tokenizer is shipped. English
  questions only. Words that share no stem and are not on the list are missed ("sent back" for
  `set_cookie_header`); `missing` names words that matched nothing. A word list and weights are tuned by
  the question sets, so a change to them must show both. Ruled out: embeddings (a model download, or code
  leaving the machine), and an LLM rewriting the question (an agent already does that).

## ADR-83 Concepts are drafted from names and docstrings, and only a person's decisions are stored

- Status: accepted (2026-12-22, Graph lane). Adds NAV-06; amends ADR-82, step 1.
- Problem: a project has words of its own (job, anchor, workspace). A new reader does not know them, and a
  question that uses another word for the same thing misses the code. The index has functions and classes,
  but nothing that says which things the project is about.
- Decision: a concept is a word, or two words that go together, with a meaning, other words for it and the
  code whose names carry it.
  1. Drafts are computed on request and never stored, so they follow the code. A word counts when at least
     three functions or classes in two files have it; words of any code (get, value, handler) do not. It
     ranks by how many symbols and files have it, and higher when a file, a folder or a type has exactly
     that name. A pair replaces its words when they nearly always occur together. Tests, generated files and
     stubs are left out. At most 60 are listed.
  2. The drafted meaning is the first sentence of the docstring of the word's home: the type of that name,
     else the file, else the function. The home is shown with it, so a wrong draft can be traced.
  3. A person approves a word (with the drafted meaning or their own, and other words for it), hides it, or
     adds one the code does not have. Only these decisions are kept, in `concepts` (state.db version 20), by
     the stems of the word, so they outlast an index rebuild. Letters of other alphabets and the signs of C++
     and C# count. A field left out of a decision keeps what was written before.
     An approved word stands for its other words: their code, home and links are shown as its own, and they
     are no drafts of their own until a person decides on them too. A hidden word stands for none.
  4. `explore` uses approved concepts only. A question that has the word, or another word for it, also looks
     for the rest of its words at nine tenths of the weight, and the answer starts with what the word means.
  5. Agents read concepts (MCP `concepts`), drafts marked as drafts. No tool lets an agent approve one.
- The Python adapter now reads the docstrings of modules and classes; it read only those of functions, so
  neither search nor a meaning could use them. `INDEX_SCHEMA_VERSION` is 45. This alone moved `explore` on
  its question sets: 65% to 74% of 23 symbols on this repository, 81% to 75% of 16 on httpx (one symbol
  lost, as more text matches). What approved concepts add to `explore` is not measured: that needs a
  glossary written by someone who does not know the expected answers.
- Links between concepts are the calls and base classes between their code, counted when one is opened. They
  are not stored and carry no name of their own.
- Consequences: a name that lies gives a wrong draft; the person sees its home and can correct it. English
  stems only. Two things with one name are one concept. Decisions stay on this computer, as bookmarks do; a
  shared glossary would need files in the repository, as notes have (ADR-46). Ruled out: an LLM that writes
  meanings unasked, and an ontology language (OWL, RDF), which adds a second model beside the index.

## ADR-84 Agents get lean answers, and what was cut on request

- Status: accepted (2026-12-22, Graph lane). Adds NAV-07; applies the spec's "Rules for every tool".
- Problem: an agent pays for every token of an answer, and keeps paying while it stays in its context. The
  MCP SDK wrote answers as indented JSON and, for tools that return text, sent them a second time as
  structured content. `focus_graph` two steps around a busy class was 43,000 tokens. The descriptions of
  the tools alone are over 9,000, before the first question.
- Decision (`mcp/lean.py`, one place for every tool):
  1. Answers are JSON without spaces, line breaks or null fields. A list of three objects or more is a
     table, `{"columns": [...], "rows": [...]}`, with the fields of an object inside an object named by
     path (`symbol.id`). Text answers go out as they are, once. What a function of the project returned
     (`json`) or was given (`inputs`) keeps its nulls: they are its own data.
  2. An answer is at most about 4,000 tokens. The list that is longest, not counting the lists inside it,
     is cut first, so a class with 200 methods loses methods, not its name. `cut` says which list, how much
     of it was sent and a handle; the tool `more` takes the handle and sends the next part. A table is cut
     at whole rows, also one that the tool itself wrote (`query_graph`).
  3. The newest 64 cut lists are kept in memory by the MCP server, as they were when the tool answered.
     An older handle is refused with a message that says to ask again.
  4. Schemas go out without the titles the SDK adds. `codeithax mcp --tools core` offers 15 tools of 49,
     for clients that load every description at the start. The default stays all of them, because many
     clients now load descriptions only when needed.
- REST is unchanged: the app needs whole answers and pays no tokens. The service layer is shared as before.
- Measured on this repository with 16 sample calls: 152,000 tokens before, 83,000 with the format alone,
  27,000 with the cap. The eleven that needed no cut went from 16,800 to 9,700.
  Tool definitions: 9,300 for all 49, 2,700 for the core 15 (10,900 before, for 48).
- Consequences: an answer reads less well to a person, who has the app. A client that parsed the JSON must
  read tables and take a missing field as null. Token counts are the estimate of ADR-82. One long text (a
  diff) is not cut, as it is what was asked for and has its own limits; the lists beside it then still get
  a quarter of the cap, so such an answer can be longer. The lines of a file are a list, so they are cut
  and read on with `more`. Ruled out: compression that
  drops facts it guesses to be unimportant, and a new text format, which models know less well than JSON.

## ADR-85 Named views are files in the project

- Status: accepted (2026-12-22, leftovers lane). Implements VIEW-09 (Must); 82 to 84 belong to the graph lane.
- Problem: the spec asks for named views (filters, layout, selection) saved and shared as files in the
  repository. The first schema gave them a `saved_views` table in `state.db`, which git does not carry.
- Decision: a view is one JSON file, `.codeithax/views/<id>.json`, beside the shared notes (ADR-46), and the
  file is the only copy. It holds a format version, the name, the screen (Explorer or Overview) and that
  screen's state: for the Explorer the symbol, zoom level, Graph, Code or Split, and the filter bar; for
  the Overview the folder, level, confidence, table or graph, and the hidden boxes. Symbols are text IDs
  and folders are paths in the project, so a view opens on another machine. The ID comes from the name
  (ASCII letters and digits, with a short hash where others were left out). `GET`, `POST` and
  `DELETE /ws/{ws}/views` read and write them; a taken name (compared without case) is a 409 unless
  `replace` is set, which writes that view's own file. No other file is written over: a name whose file is
  taken by another view, a link or anything else gets one with a hash. At most 500 files are listed.
- Safety: a cloned repository chooses these files, so they are data only. A link at `.codeithax`,
  `views` or a file is never followed (`services/repo_files.py`, now shared with the notes); each field is
  checked for its type, its allowed values and its length, on reading as on writing; a file that is not a
  view of this format is left alone and counted as skipped.
- Consequences: no sync step and no deletion rules, unlike notes: a pull brings views and takes them away.
  Saving writes to the project, only when a person presses Save. A project whose `.gitignore` lists
  `.codeithax` keeps its views local, and the panel says so. A view names a symbol by ID, so it opens on
  "not found" after a rename; notes follow a symbol (NOTE-02), views do not yet. An opened cluster is
  saved as the Clusters level, because cluster IDs are local to one index; for the same reason hidden
  clusters are not saved, and opening a view leaves the ones hidden in this browser as they are. Not saved:
  the box picked on the Overview, pane widths, zoom percentage, folded boxes, the number of steps of the
  focus graph. The `saved_views` table stays empty:
  dropping it would need a migration for nothing. Node styles (ADR-48) stay local for now.

## ADR-86 Overlays mark the Overview's boxes with counts from the health and test facts

- Status: accepted (2026-12-22, leftovers lane). Implements VIEW-07 (Must).
- Problem: the spec asks for cycles, orphan code and untested functions as overlays. The facts existed as
  lists (Project stats, ADR-44; coverage gaps, TEST-07), which do not show where in the project they are.
- Decision: the Overview marks one thing at a time: import cycles, unused code or no test.
  `GET /graph/modules?overlay=cycles|unused|untested` adds an `overlay` to its answer: how much of each node
  is `marked` of its `total` (files for cycles, functions and methods for the others), the pairs of nodes
  joined by an import inside a cycle, and the cycles with a file in the graph, each with the nodes it passes
  through. What counts is what ADR-44 and TEST-07 already say, so a box, Project stats and the Tests
  screen agree on a function. One that only disputed calls reach is not marked unused.
  - The facts are taken over the whole project, then counted on the nodes shown. A file whose cycle leaves
    the open folder is still marked, where Project stats under that folder counts only cycles inside it.
  - A box says its count in words in place of its size, with a stripe that widens with the share marked (up
    to a third, up to two thirds, more), so colour is never the only sign (WCAG 1.4.1). Show as table lists
    the marked boxes. The inspector lists a cycle's files, or the picked file's functions.
- Consequences: computed on request, not stored: on Django (555,000 lines) 0.3 to 0.7 s and on SymPy (758,000)
  0.5 to 1.2 s, so the drawing stays while the marks load. MCP `module_graph` does not take the overlay:
  agents have `get_project_health` and `coverage_gaps`, which name the functions. The exported graph
  carries no marks. A named view (ADR-85) keeps the overlay; one saved without it opens with none.
- Rules out: several overlays at once, cycles through calls, and marks on the focus graph, where a
  function's callers and tests are in view already.

## ADR-87 A function handed on by name is a step of a flow

- Status: accepted (2026-12-22, Journeys lane). Amends ADR-51 (flows walked calls only) and ADR-44 (unused
  functions).
- Problem: code often gives a function to another one, which calls it later: `run_in_thread(services.list_tests)`,
  `parser.set_defaults(fn=cmd_index)`. The index had no call there, so every route's flow of this repository
  stopped after two steps, and a command's function read as called by nothing.
- Decision:
  1. An argument of a call that names a function is a `reads` edge from the function that hands it on, not a
     `calls` edge: at that line nothing is called, and call lists, call counts and the call tree stay true.
     Names of module functions and imports already had one. The Python adapter now also records a nested
     function, a method of `self` or of a class of the file, and an attribute of a parameter, a local name or
     the module's own variable (`services.list_tests`).
  2. For the last kind nothing in the file says what the name is, so no tier but Jedi binds it. It is stored
     with `refs.hidden`, never guessed by name, and goes back to hidden when its target is lost. It is not
     counted among the calls that could not be followed.
  3. A flow follows a `reads` edge whose target is a function or a method, as it follows a call. The edge
     says so (`passed` on `GET /flows/trace` and MCP `trace_flow`), the Flows screen marks a step reached
     only that way "Handed on by name", and Explorer lists who hands a function on under "Handed on by". A
     function both called and handed on by the same one is a call. A property (`symbols.getter`) runs where
     it is read: a flow follows it too, but it is not `passed`, and Explorer says "Read by".
     Its reads through `self` in the class that defines it are recorded, on the way to something else
     (`self.conn.execute()`) and in functions nested in a method too. A read through another value, or through
     the `self` of a subclass, is recorded only when it is itself an argument of a call, and bound by Jedi; the
     card says so. A name Jedi gives by its setter is bound to the getter, in the class or one it inherits from.
  4. `sub.add_parser("index")` with `set_defaults(func=...)` (or `fn`, `handler`, `command` and the like) is
     an entry point of kind `cli`, when the value names a function or a class.
  5. A function whose name is an unbound hidden argument is not listed as unused: it may be the one meant.
- Measured on this repository: 89 of 108 routes now go five steps deep (none went past two before) and its 9
  commands are listed. 1,405 arguments are stored hidden, of which Jedi names a function for 130; its check
  takes about 15% longer (118 s for 105 s). `INDEX_SCHEMA_VERSION` is 47.
- Consequences: a flow can hold a step that never runs, when the receiver keeps the function and does not
  call it, or a function is read for another reason (compared, stored); the mark lets the reader judge.
  Without Jedi (an untrusted workspace) the hidden ones stay unknown, and flows are as short as before there.
  JavaScript and TypeScript record names of module functions and imports only. Ruled out: a `calls` edge
  from the receiver to the function, which needs to know what the receiver does with its parameter; and a new
  edge kind, which every filter, export and client would have to learn for the same fact.

## ADR-88 JavaScript tests of projects below the workspace folder

- Status: accepted (2026-12-22). Extends ADR-32 (one adapter per framework on the workspace folder).
- Problem: the JavaScript frameworks were looked for in the workspace folder only. A repository with its web
  code in `web/` or `packages/*` showed "no tests" for it, and nothing said that they had not been looked for.
- Decision:
  1. Every folder below the workspace folder with a `package.json` is looked at, at most six levels down and
     200 folders, outer ones first. Left out: what the index ignores, sample projects under `fixtures`, and a
     folder whose own trust was withdrawn (ADR-18).
  2. A framework still has one adapter in the registry. `NodeProjects` runs the framework's own adapter in each
     folder, and names test ids, files and covered files from the workspace folder
     (`vitest:web/src/a.test.ts::adds`), so the stored tests, links and coverage need no new column.
  3. The outermost folder that uses a framework has its tests: its configuration says which tests the project
     has (workspaces, `projects`), and asking the folders inside it too would list each test twice.
  4. A folder whose runner is not installed is not run. The job's result names it (`not_installed`) and so does
     the Tests screen. Tests found there before stay in the list, and running one says what to install. The
     workspace folder itself still fails with the reason, as before.
  5. A folder that cannot list its tests is a broken test at its `package.json`; when none can, the discovery
     fails and the earlier tests stay. A run goes through the folders one after the other, and one that cannot
     run fails it once the others have run. Measuring coverage does the same.
- Consequences: a trusted workspace runs the test configuration of the projects in it, which its trust already
  covered. A runner measures only files of its own project, so a test in `packages/app` gives no coverage of the
  code it runs in `packages/lib`; its static links stay. An inner project with its own configuration that an
  outer one does not include is not found. Python and C++ projects below the workspace
  folder are still those pytest and CMake find from the workspace folder.

## ADR-89 Start here falls back to the places the code gives

- Status: accepted (2026-12-23). Extends ADR-80 (the README's reading order).
- Problem: most READMEs link to a site and to badges, not to code. A beginner who opened such a project got the
  map of folders and no way in, the thing "Start here" was made for. ADR-80 ruled out guessing an order from
  file names.
- Decision:
  1. When the project's README gives no step, or there is none, `GET /start-here` answers from the index
     (`source: "code"`): up to three files its programs start in, then up to three files most others import.
     Both are facts, not guesses from names, and each step says which (`why`).
  2. A start is a file with a main, a command or a route. Files that import most of the project come first, so
     the application comes before a small script. Tests, generated files and sample projects under `fixtures`
     count on neither side.
  3. Only the project as a whole gets them. A folder without a reading order still shows no inspector.
- Consequences: a project of one file that nothing imports, with no entry point, still shows nothing. A library
  has no start, so it gets only what its files import. The first screen has an inspector on more projects.

## ADR-90 A web client's request is a call to the handler of its route

- Status: accepted (2026-12-23). Extends ADR-51 (routes are entry points).
- Problem: reading stopped at the network. `api.GET("/api/v1/ws/{ws}/symbols")` in the browser app led nowhere,
  or by its name alone to an unrelated constant called `GET`, and the handler that answers it showed no caller.
  A change to the handler did not reach the screens that depend on it.
- Decision:
  1. The JavaScript and TypeScript adapter keeps the method and path of a call that makes a request
     (`Reference.request`, table `requests`, index version 51): `x.get("/p")`, `x.GET("/p")` and the other
     methods, and `fetch("/p", { method })`. What the code fills in is `{}`; the query, and a server address
     filled in before the path (`${base}/p`), are left out. Not read as requests: an address with a host
     (another server's paths are not the project's), a call given a function (a mock's handler), a call on `app`,
     `router` or `server` given a name (`app.get("/p", users.list)` declares a route), and every call in a file
     that uses a Node server framework.
  2. At the end of every index pass each request is matched to the routes the entry points hold
     (`store/routes.py`). A segment the route spells out must be spelled out by the request; a parameter takes any.
     Of the routes that fit, the one that spells out most wins, as `/users/me` does over `/users/{id}`. When two
     handlers are left there is no link: a wrong step costs a reader more than a missing one. In `/users${more}`
     the code may add a query or more of the word, so both are tried. Two kinds of route are left out: one that
     takes every path (`/{path:path}`, the page of a single-page app), which would take each request whose real
     route has a prefix the index does not know (one below a prefix, `/api/{rest:path}`, is left out where another
     route fits the end of the request); and one declared in a test file, which answers that test only.
  3. The link is a `calls` edge from the calling symbol to the handler, medium confidence, resolver `route`. So
     Callers, Flows, Impact, Explore and the tests of a handler follow it without knowing of it. It stands beside
     what the name itself means: a client of the project (`http.get`) keeps its own call, and a precise answer for
     the name does not remove the link. Go to definition on the method leads to the handler when the name is no
     symbol of the project. The method's name is never matched by name alone.
  4. A route on a FastAPI `APIRouter(prefix=...)` or Flask `Blueprint(url_prefix=...)` of the same file has the
     prefix in its path, in Flows too. A prefix that the code works out shows as `…` and gets no request
     (index version 52), and it belongs to the router of its own function (53),
     which `global` and `nonlocal` may put further out (54, 55).
- Consequences: on this repository 177 of 184 requests are linked. Three of the others go to the Jupyter
  extension, whose routes are not read, three to the page that takes every path, and one works out its last
  segment. Matching takes about 30 ms a pass here.
  A prefix given in another file (`include_router(prefix=)`, `register_blueprint`, Django's `include`, Express's
  `app.use`) is read since ADR-92. A client's own base path (`baseURL`) is not known, so those requests have no link.
- Rules out: matching the end of a path when the whole does not fit (`/items` is in many routers); guessing
  between two servers; a new edge kind, which every reader of the graph would have to learn; and, for now, requests
  in Python, whose tests already reach handlers through coverage and runtime calls.

## ADR-91 Documents that name a symbol are listed with it

- Status: accepted (2026-12-23).
- Problem: why code is as it is stands in decision records and guides, and nothing led there from the code. A
  reader had to know that a document exists, and an agent read whole documents to find one paragraph.
- Decision:
  1. `GET /symbol/docs` (MCP `get_symbol_docs`, a folded list above the code in the inspector) gives the passages
     of the workspace's Markdown and reStructuredText files that name a symbol: the paragraph, list item or table
     row, with its section, line and document. One per section; those whose heading has the name come first.
  2. A name is what a document sets as code (`Store.replace`, `store/repo.py`, `load_all()`), or a project file it
     links to, outside fenced examples. Prose is not searched: `index` is a word before it is a function. A bare
     name counts only when it looks like code: with an underscore, capitals inside, or a call's brackets.
  3. A name counts for a symbol only when it ends that symbol's own path or dotted name and no other symbol's.
     Tests, generated files, type stubs and sample projects are no rivals of the project's own code. In C++ `::` joins a name
     as `.` does; overloads, a declaration and its definition share their passages, and a class's name is not its
     constructor's. Two source files that each define the name are two owners,
     unless a header of the project's own code declares it: then they are its overloads or its versions for two platforms.
  4. Documents are read on request and kept in memory while they are unchanged on disk; the folders are walked
     again after five seconds at the soonest. Files git ignores, links and files over 2 MB are not read, and at most
     3,000 documents are, of one no more than its first 50,000 names. Nothing is stored, so there is no schema change, and the text never enters the code graph.
- Consequences: on this repository 68 documents hold 5,800 names; the first request takes 0.1 s, the next ones well
  under a millisecond of matching. A document is as right as its author: a passage may describe code that has
  changed since, and nothing says so.
- Rules out: documents as nodes of the graph or steps of Explore, whose reading paths are made of code; a guess at
  what a name with two owners means; and sending documents to a model.

## ADR-92 A route has the prefixes that other files give its router

- Status: accepted (2026-12-23). Extends ADR-90.
- Problem: most web projects declare their routes in one file and say in another where they are served:
  `app.include_router(users.router, prefix="/api/users")`. The index knew such a route as `GET /{id}`. The request
  `/api/users/7` got no link, a request to `/7` could get a wrong one, and Flows showed an address nobody can call.
- Decision:
  1. Adapters add two facts (index version 56). A file's routers with the prefix each is made with (`routers`), and
     its mounts (`mounts`): which router is served below which, and the prefix given there. Read are FastAPI's
     `include_router` and `mount`, Flask's `register_blueprint`, Django's `path(..., include(...))` with a module, its
     name, a list or a named list, and Express's `use` with a router, `require("./users")` or `module.exports`.
  2. A route names its router, and a mount its two: one made in the file by its name, one of another file by the
     reference that leads to it. So the resolver that binds every other name binds routers too, and nothing here
     follows imports. A router found by its name alone is not taken.
  3. At the end of every pass the prefixes are joined from the route outwards (`store/routes.py`) and
     `entry_points.detail` gets the whole address, so requests, Flows, Impact and `v_entry_points` agree, and a changed
     prefix moves the routes of files that did not change. In Flask a prefix at the registration stands for the
     blueprint's own one. A router served at two places has both addresses (the first 16 of more). One that no file serves keeps its own
     prefix alone, as before; so does one that only a test serves.
  4. A prefix is text, or a constant that the file sets once (in Python one in capitals, in JavaScript a `const`).
     Any other (`settings.API_V1`) shows as `…` and its routes get no request. In Express `use(name, users)` may name
     a path or a middleware; unless the file defines it as a function it is taken for a path that is not read.
  5. `include("users.urls")` is an import of that module: Django loads it by its name.
- Consequences: a project whose prefixes come from settings has no more links than before, and loses those that only
  fitted because the prefix was missing. Routers in a loop (`for r in routers: app.include_router(r)`), made by a
  call, or served by a function that is given both, keep their own prefix alone. Express routes with an inline
  handler still have no symbol to lead to.
- Rules out: running the application to ask for its routes, which needs its environment and a trusted workspace;
  and reading settings, whose value depends on where the program runs.

## ADR-93 Pyright checks every Python call on request, through the language server

- Status: accepted (2026-12-23; the owner asked for the checker on 2026-12-11). Extends ADR-72.
- Problem: Jedi infers types from the code it can follow and leaves many calls open (a method of a value from a
  library's typed function, say). Pyright reads annotations and type stubs, but was asked about one symbol at a time.
- Decision:
  1. A `pyright` job (`POST /precise/pyright`, a button on Index status) asks the server of ADR-72, basedpyright or
     else pyright, where each call and read of every indexed Python file goes. It runs on request, never after an
     index pass, and in trusted workspaces only, because the server reads the project's configuration.
  2. Answers are recorded as that tier's are: `lsp` evidence at high confidence, a reference bound to another target
     moved, and a guessed call that was looked at and never confirmed disputed. It ranks above Jedi, so Jedi, which
     runs again after a save, keeps it. A saved file loses its evidence with its references, as with SCIP.
  3. The server is held for one file at a time and told to close the file after it. A check of one symbol gets its turn
     between two files, one that died or passed 4 GB is started again, and memory does not grow with the project.
     A file the server fails on is counted as skipped; three in a row end the job.
  4. The program is the project's own (`node_modules/.bin`, `.venv`) or one on PATH. It is not a dependency: it
     needs Node.js, which its package brings along.
- Consequences: on this repository (231 Python files, 30,752 calls) Jedi confirms 13,154 calls in 2.3 minutes and
  basedpyright then 13,699 in 3.9, and settles 55 of the 66 links that were still open after Jedi.
- Rules out: Pyright's command line, whose output lists problems and not where names lead; and running both checkers
  after every save.

## ADR-94 Folder rules say which folders may use which, checked against the index

- Status: accepted (2026-12-23, leftovers lane). Implements STATS-10.
- Problem: a project has layers ("the store never uses the API") that live in people's heads and in documents. The
  index knows every import and call between files, but nothing compares them with what was meant.
- Decision:
  1. The rules are one file, `.codeithax/rules.json`, which git shares and people can edit. A rule names a folder or
     file, says `may_not_use` or `may_only_use`, lists the others it is about, and may say why. A folder may always
     use what is inside it, so `may_not_use` with a folder inside its own is no rule. What else the file says is kept
     when a rule is added or deleted.
  2. What breaks a rule is worked out from the index when it is asked for (`GET /stats/health`, MCP
     `get_project_health`, Project stats), so it is right after every index pass and nothing is stored: no schema
     changes. A break is a pair of files, with the first line of the first that uses the second. Counted are
     imports (those inside a function too), calls, references, reads, writes and base classes at medium confidence or
     better and not disputed. A guess by name alone, a test link and coverage break nothing. Neither does a web
     request to a route (ADR-90), since a frontend that calls the backend's address does not depend on its code, nor
     a call that only a test run or a stack trace showed (ADR-35), which another machine's index would not have.
  3. A rule about a folder that holds no indexed file says so, since it would pass for ever after a rename. An
     entry that is no rule is counted and stays in the file. A file that cannot be read is said, and never
     written over.
  4. `codeithax rules FOLDER` indexes a folder and prints each break as `path:line: ...`. It ends with 1 when a
     rule is broken and with 2 when rules, or a file under a rule's folder, could not be checked, so a CI job can use
     it. A file with syntax errors is named but does not change that: most of them lose no use.
- Consequences: this repository's own layers, written as five rules, take 24 ms to check. Libraries from outside the
  project are not covered, because the index holds no file of theirs. Rules are the same for test files and
  application code under a folder.
- Rules out: rules in `state.db`, which would not reach the rest of a team; patterns (`src/*/api`), until someone
  needs them; and refusing an edit or a commit, which is for the project's CI to do.

## ADR-96 A coding agent's plan is used from the agent, and API keys are set up by answering questions

- Status: accepted (2026-12-23). Amends ADR-75 (the key is only in the keychain; the subscription route comes
  through MCP sampling), ADR-76 (only the route set by `codeithax llm` explains errors) and ADR-37 (which tools
  are gated). Implements more of DOC-07 and TRACE-06.
- Problem: many people pay for a coding agent and have no API key. MCP sampling, the planned way to use that plan,
  is deprecated, and Anthropic does not let other products sign in with a Claude plan or send requests through
  one. For those with a key, setup took two commands and a model name known by heart, said nothing of a wrong key
  until the first request, and was impossible on a machine without a keychain, such as WSL.
- Decision:
  1. The agent does the work, signed in to its own plan, and Code-Ithax holds no sign-in of it. It reads what
     the model would get and saves its text: summaries as before (ADR-73), and now error explanations, with MCP
     `get_error_context` (`GET /errors/{id}/context`) and `save_explanation` (`POST /errors/{id}/agent-explain`).
  2. Reading needs no approval and no trust, as the summary context does not: the agent asks, and it can read the
     folder already. The context is redacted as for a model. Saving is gated by the agent policy as
     `save_explanation`, `ask` by default, and the approval prompt shows every part of what would be saved.
  3. An agent's hypotheses are suggestions like a model's (route `agent`, author the client). What a model's
     answer would lose without a word is an error here, before the user is asked: none or more than eight, one
     without words, text over its length, an unknown field, blame on a symbol that is not one of the suspects
     shown, or a case that cannot run.
  4. Errors and Summaries give the words to paste into an agent, for the error or folder on screen.
  5. `codeithax llm setup` asks which model to use, reads the key without showing it, lists the models the key may
     use (`GET /v1/models` of the provider), which also checks it, and saves the one picked. Nothing is saved
     before the provider accepts the key.
  6. With no keychain, setup offers `~/.codeithax/keys.json`, mode 0600; no is the default. `llm key --file` does
     the same. A key in that file is read before the keychain, one stored in the keychain later removes it, and
     `--delete` clears both, and says so when the keychain could not be cleared. A `.gitignore` written beside the
     file first keeps it out of git when the home folder is itself a repository.
- Consequences: a Claude plan covers summaries and explanations today, with a paste instead of a button. A key in
  the file is plain text to any program that runs as the user; the keychain stays the default. Suggested call
  targets (ADR-78) still need a model of their own.
- Rules out: signing in to a Claude plan from Code-Ithax or reading Claude Code's stored sign-in; starting an agent
  program from the server; a key in an environment variable; a silent fallback from the keychain to the file.

## ADR-97 In VS Code, the editor's own models write explanations and summaries

- Status: accepted (2026-12-23). Completes DOC-07's subscription route with ADR-96; adds to ADR-75 and ADR-76.
- Problem: a GitHub Copilot plan can be used by VS Code extensions, through the editor's Language Model API and with
  the user's consent, but not by a server beside it.
- Decision:
  1. Two commands of the extension, "Explain an error" and "Write a README draft", are the only things that start
     a request. The user picks the error (or the stack trace on the clipboard) or the folder, and the model when the
     editor offers more than one. VS Code asks for consent itself.
  2. The server makes the prompt (`GET /errors/{id}/prompt`, `GET /summaries/prompt`) and reads the answer
     (`POST .../answer`), so redaction, limits and parsing are those of ADR-75 and ADR-76. The prompt needs a trusted
     workspace, since it goes to a model. The answer brings back the suspects the prompt showed, which are the
     symbols it may blame while they are indexed.
  3. The answer is a suggestion or a draft like any model's, route `subscription`, author `vscode:<model>`. It needs
     no approval: the user started it. The panel then opens on it.
  4. Any chat model of the editor may be picked, not only Copilot's. The API has no system role, so the
     instructions go first in the user message. A request the user stops keeps nothing.
- Consequences: no key and no sign-in reach Code-Ithax. A holder of the session token can store a suggestion or a
  draft, as it can already accept one; no MCP tool reaches these routes. The one-job limit of ADR-75 does not
  apply, because the server runs nothing.
- Rules out: a dependency on the Copilot extension; asking a model without a command of the user; the same buttons in
  the browser app, which has no such API.

## ADR-98 Motion shows where things went, from tokens, and never after a key press

- Status: accepted (2026-12-23, the owner asked for fluid transitions that add no cognitive load). Replaces the
  150 ms limit of the design system's Motion section and of the spec's Motion row.
- Problem: almost nothing moved. Folding a pane, opening a folder or focusing another symbol swapped the picture in
  one frame, and the reader had to find their place again. "Loading." flashed on loads of a few hundredths of a
  second.
- Evidence: people follow boxes to new places with fewer errors when they move than when they jump (Heer and
  Robertson 2007), and an animated change of view leaves a better memory of the layout at no cost in time (Bederson
  and Boltman 1999). Slow start and end is followed best (Dragicevic and others 2011); one item after another brings
  nothing (Chevalier and others 2014). Those moves took 0.3 to 2 seconds. For menus and panels there are only
  guidelines, IBM Carbon's productive motion and Nielsen Norman Group's among them: 70 to 300 ms. No study found
  looked at beginner developers; that keys should be instant is practice, not an experiment.
- Decision:
  1. Motion is for a change of state or place, with four durations (100, 150, 240 and, for graphs, 350 ms), three
     easings and one delay, all tokens. A test refuses a raw one in a stylesheet.
  2. After a key press every duration but the graph's is 0, until the pointer is used again.
  3. The system's reduced motion, VS Code's, and a new "Reduce motion" in Settings set all of them to 0 in one
     stylesheet.
  4. A pane that folds takes its new size at once and then slides (a transform, with `clip-path` for what it uncovers), so a large drawing is laid out once.
  5. Words that say something is loading wait 300 ms.
  6. In a graph React draws each frame of a move, so lines stay on their boxes, and a change in mid-move starts from
     where the boxes are. Above 400 moving parts, or 300 boxes for a zoom, it jumps (NFR-04).
  7. A drawing that is left stays on top as a picture that takes no clicks and is not read out, for the length of the
     move, because its own part of the page is gone at once.
- Consequences: the page carries whether the last input was a key (`data-input` on `<html>`). Views read the
  durations from the page, so a view without the stylesheets, such as a test, never animates.
- Rules out: an animation library; the browser's document-wide view transitions, which take no clicks while they run;
  animating width or height; loops, bounce and spinners.

## ADR-99 The tutorial is done in the app itself, on the person's own copy of a sample project

- Status: accepted (2026-12-23, the owner asked for a basic tutorial for people new to the app).
- Problem: someone new meets a list of screens and words such as "flow" or "edge", often with a project they do not know
  either. A guide outside the app (`docs/guides/tutorial.md`) has to be found first, and needs a clone.
- Decision:
  1. Five steps, each one thing to do in the app and then one or two sentences on what is now on the screen: the map,
     a function, what uses it, the program from its start, a note. The card in the corner sees when a step is done,
     covers no dialog and takes no focus of its own accord. "Take me there" does the step for the person.
  2. It is offered once, in a card with "No thanks", and after that starts from Help or the command palette. How far
     the person is stays in the browser.
  3. It runs on tinyshop, which every install carries (`codeithax/sample/tinyshop` in the wheel, `examples/tinyshop`
     in a clone). `POST /api/v1/sample` copies it to `~/.codeithax/sample/tinyshop` the first time, and after that opens
     the copy as it was left.
  4. The copy is a workspace like any other and is not trusted (ADR-18): no step runs its code.
- Consequences: the sample's symbol IDs are part of the tutorial, so a test checks each step against a real index of it.
  The wheel grows by the sample's few small files. The route takes no path, so it can open or write nothing else.
  The Jupyter extension does not forward it, because the copy is outside Jupyter's root (ADR-65).
- Rules out: a tour that dims the page and points at controls, which is read past and shows the app without using it;
  steps on the person's own project, whose content cannot be known; a project fetched over the network.

## ADR-100 An arrow's colour says how sure a link is, and every arrow has the same head

- Status: accepted (2026-12-24, the owner asked for guesses and confirmed links to be told apart by the arrows'
  colour, for heads that look alike, and for something simple). Replaces the edge styles of ADR-28 and the design
  system's rule that confidence is never told by colour.
- Problem: how sure a link is was a grey `~` or `?` at the middle of its line. Where several lines run together the
  marks fell on other lines, and nobody could say which was whose. The kind was one of six heads; next to each other
  they read as a drawing fault, and boxes covered half of the round ones.
- Decision:
  1. In the Focus graph and the error path, colour is for certainty alone: confirmed green, likely blue, guess orange.
     A confirmed line is also thicker and a guess's head hollow, so the levels are told apart without colour.
  2. One head for every link, of one size, in its line's colour. The line ends where the head begins and the tip
     touches the box.
  3. Line style keeps three sorts: solid (calls, inherits, imports), dotted (reads, writes, names), dashed (tests).
     The exact kind is in the line's title and in the table view.
  4. Nothing is written on a line. A key under the drawing names the arrows that are in it, in plain words.
  5. Heads of unlike certainty at one box stand apart, and so do lines between the same two boxes.
- Consequences: a read and a write, or a call and an import, look alike until pointed at. The lines of the symbol in
  focus are no longer in the accent colour; they are drawn over the others. A call on an error path is drawn
  confirmed, because the trace shows it. Lists keep `~` and `?` beside the confidence word.
  On the Test map the colour stays the test's result, and the line's weight and dashes say how sure the link is.
- Rules out: marks or words on lines; a head per kind; colour for anything but certainty in these two drawings.
