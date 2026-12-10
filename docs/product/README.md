# Product documents

Markdown exports of the planning documents written before Phase 0, taken on 2026-12-10. The live Claude
Docs are the source of truth; re-export when they change.

| File | Document (revision exported) |
|---|---|
| [`spec.md`](spec.md) | Code-Ithax — Product Specification (rev 151): requirements, NFRs, visual design |
| [`architecture.md`](architecture.md) | Code-Ithax — System Architecture (rev 59): components, data model, ADR-1 to ADR-12 |
| [`build-plan.md`](build-plan.md) | Code-Ithax — Build Plan (rev 85): phases, gates, work breakdown, testing strategy, risks |

`build-plan.md` was converted from the Word export so that its roadmap diagram could be kept; the
repository tree was re-set as a code block by hand. The two diagrams are in `media/`.

Decisions made from Phase 0 on are in [`docs/adr/`](../adr/README.md), and they take precedence over
the architecture document where the two differ (for example ADR-13's two stores and ADR-20's grammar
packages).
