# Design artifacts

Snapshots of the design work done before Phase 0, copied from the published Claude artifacts on
2026-12-10. **These repository copies are now the source of truth.** Token version 2 (contrast, focus
ring, type floor, one edge-style table, self-hosted fonts) was made here and is not in the live
artifacts; port changes back to the canvas if it is used again, never the other way without review.

| Folder | What it is | Live artifact (version copied) |
|---|---|---|
| `mockups/` | UI mockups for every screen, calm v2 direction: Explorer (paper and ink themes), graph zoom levels and edge legend, Tests, Notes, Changes, Errors, Jobs, Stats, Workspaces, Settings, Reading mode, VS Code and Jupyter panels, principles and palette. `V2*` files are current; the files without the prefix are the superseded v1 boards. | Code-Ithax — UI Mockups (`1796826589-73de`) |
| `system/` | The production design system: `tokens.json`, `design-system.json`, the component library (`components/bundle.js`, `bundle.css`, `index.d.ts`, one folder per component with a README and preview) and `Screens.md` mapping screens to components. | Code-Ithax Design System (`1796850423-96c9`) |

The `.dc.html` mockup files are design-canvas sources: they render inside the Claude Design canvas,
not as standalone pages. `mockups/canvas.json` holds the board layout and names the design-system
version it links (`1796850423-96c9`, the version in the table above). The canvas reads its tokens from
the design system; the mockups' inline CSS predates token version 2 (see `system/README.md`, "Using this
system in production"). They no longer load Google Fonts and fall back to system fonts.

Screens and states still to design are listed in [`docs/design-backlog.md`](../docs/design-backlog.md).
