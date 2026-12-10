# Design backlog from the pre-development review

The designer, frontend designer and user-journey reviews found screens and states that the mockups do not
cover yet. Each item needs a design before the phase that builds it. Owner: design. Status: open.

## Blockers (needed before Phase 2 UI work)

| Item | Phase | Notes |
|---|---|---|
| ~~Resolve VIEW-06 edge styles~~ | 2 | Done (tokens v2): one table in spec "Zoom levels and edges", `GraphEdge` README and the `graph` tokens. Kind by line style and end marker, confidence by a ~ or ? marker |
| ~~Edge colour contrast at least 3:1~~ | 2 | Done (tokens v2): `edge` is 3.3–3.8:1 Paper, 3.4–3.9:1 Ink; checked by `scripts/check_tokens.py` |
| First-run states | 2 | Empty app, no workspace, indexing in progress, untrusted workspace banner |
| Call tree, test map, flows, error-path overlay | 2–4 | Not designed. Graph-mode switch and filter bar are specified in `design/system/Screens.md`, not drawn |
| Draw the boards specified in Screens.md | 1–2 | Filter bar (VIEW-05), search facets (NAV-01), index status (IDX-09), v1 items v2 dropped. Specified in words; the frontend builds from that until a board exists |
| Block runner UI | 4 | Inputs, run, output, captured error |
| MCP approvals queue | 3 | Pending agent actions, approve or deny, per-tool policy |

## Majors

- Inspector: tabs or sections (pick one); remappable shortcuts. (12 px type floor and focus ring: done in tokens v2.)
- Mockups predate tokens v2: text below 12 px (about 560 instances), `all: unset` controls with no focus style, old edge colours. Redraw when the canvas is next opened; until then build from tokens and `Screens.md`.
- LLM send confirmation, showing what leaves the machine; LLM unavailable state.
- Large-repo behaviour: progressive loading, "too many nodes" summaries.
- Agent trace labels (what an agent touched and why); docs-generation journey; untested-code filter.
- Notes sharing model: one answer for project-repo `.codeithax/notes` vs a separate notes repo.
- Editor hand-offs, branch compare. (Open in editor button: specified in Screens.md.)

## States to design for every main view

First run, empty, skeleton/loading, partial index, offline server, error, LLM unavailable, untrusted
workspace, read-only (shared notes).

## Frontend decisions already made (frontend-designer review)

Token pipeline (tokens.css, tokens.ts), Sigma for the project level with cluster outlines,
Cytoscape + ELK (in a worker) for file and function levels, a `DataPort` interface (fetch/WS,
postMessage, Jupyter proxy), React Aria components, TanStack Router deep links, self-hosted fonts
(Inter and JetBrains Mono woff2 in `web/ui-core`; the mockups no longer load Google Fonts).

## Done in tokens v2 (design fixes before the shell)

`edge`, `line-control` on every control, Paper `chart-2` and `chart-4` reach 3:1; `focus-ring` tokens;
selection bar beside `accent-soft`; coverage marks by shape (solid, broken, hollow); 12 px floor; one
edge-style table; self-hosted fonts; IDX-09 `skipped` in the spec.
