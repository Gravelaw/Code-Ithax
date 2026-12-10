# Product documents

The product documents live here, in the repository, and this copy is the source of truth: a change to
a requirement, the architecture or the plan goes in the pull request that needs it, so it is reviewed
with the code (AGENTS.md, "The loop"). They began as Markdown exports of the planning documents written
before Phase 0, taken on 2026-12-10 from the project's Claude Docs; those Docs are now a readable
snapshot, re-synced from this folder when it is useful, and an edit made there first is brought here in
a pull request.

| File | Document (Doc revision first exported) |
|---|---|
| [`spec.md`](spec.md) | Code-Ithax — Product Specification (rev 151): requirements, NFRs, visual design |
| [`architecture.md`](architecture.md) | Code-Ithax — System Architecture (rev 59): components, data model, ADR-1 to ADR-12 |
| [`build-plan.md`](build-plan.md) | Code-Ithax — Build Plan (rev 85): phases, gates, work breakdown, testing strategy, risks |

`build-plan.md` was converted from the Word export so that its roadmap diagram could be kept; the
repository tree was re-set as a code block by hand. The two diagrams are in `media/`.

Decisions made from Phase 0 on are in [`docs/adr/`](../adr/README.md), and they take precedence over
the architecture document where the two differ (for example ADR-13's two stores and ADR-20's grammar
packages).
