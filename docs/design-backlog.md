# Design backlog from the pre-development review

The designer, frontend designer and user-journey reviews found screens and states that the mockups do not
cover yet. Each item needs a design before the phase that builds it. Owner: design. Status: open.

## Blockers (needed before Phase 2 UI work)

| Item | Phase | Notes |
|---|---|---|
| Resolve VIEW-06 edge styles | 2 | Spec and design system disagree; pick one table of edge kinds, strokes and arrowheads |
| Edge colour contrast at least 3:1 | 2 | Current edge tokens are about 1.6:1 against the canvas |
| First-run states | 2 | Empty app, no workspace, indexing in progress, untrusted workspace banner |
| Call tree, test map, flows, error-path overlay, filter bar | 2–4 | Not designed |
| Block runner UI | 4 | Inputs, run, output, captured error |
| MCP approvals queue | 3 | Pending agent actions, approve or deny, per-tool policy |

## Majors

- Inspector: tabs or sections (pick one); 12 px type floor; focus states; remappable shortcuts.
- LLM send confirmation, showing what leaves the machine; LLM unavailable state.
- Large-repo behaviour: progressive loading, "too many nodes" summaries.
- Agent trace labels (what an agent touched and why); docs-generation journey; untested-code filter.
- Notes sharing model: one answer for project-repo `.codeithax/notes` vs a separate notes repo.
- Open in editor, editor hand-offs, branch compare.

## States to design for every main view

First run, empty, skeleton/loading, partial index, offline server, error, LLM unavailable, untrusted
workspace, read-only (shared notes).

## Frontend decisions already made (frontend-designer review)

Token pipeline (tokens.css, tokens.ts), Sigma for the project level with cluster outlines,
Cytoscape + ELK (in a worker) for file and function levels, a `DataPort` interface (fetch/WS,
postMessage, Jupyter proxy), React Aria components, TanStack Router deep links, self-hosted fonts.
