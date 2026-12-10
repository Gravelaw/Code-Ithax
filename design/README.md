# Design artifacts

Snapshots of the design work done before Phase 0, copied from the published Claude artifacts on
2026-12-10. The live versions are the source of truth; update these copies when they change.

| Folder | What it is | Live artifact (version copied) |
|---|---|---|
| `mockups/` | UI mockups for every screen, calm v2 direction: Explorer (paper and ink themes), graph zoom levels and edge legend, Tests, Notes, Changes, Errors, Jobs, Stats, Workspaces, Settings, Reading mode, VS Code and Jupyter panels, principles and palette. `V2*` files are current; the files without the prefix are the superseded v1 boards. | Code-Ithax — UI Mockups (`1796826589-73de`) |
| `system/` | The production design system: `tokens.json`, `design-system.json`, the component library (`components/bundle.js`, `bundle.css`, `index.d.ts`, one folder per component with a README and preview) and `Screens.md` mapping screens to components. | Code-Ithax Design System (`1796850423-96c9`) |

The `.dc.html` mockup files are design-canvas sources: they render inside the Claude Design canvas,
not as standalone pages. `mockups/canvas.json` holds the board layout. The canvas is linked to the
design system; its tokens are the same file as `system/tokens.json`.

Screens and states still to design are listed in [`docs/design-backlog.md`](../docs/design-backlog.md).
