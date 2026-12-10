# Screens and patterns

How the components come together in each screen. Every web screen uses the same shell.

## The shell

| Area | Size | Built from |
| --- | --- | --- |
| Top bar | `topbar-height` 48, `ground`, `soft` divider below | Product name and workspace, `LocationBar`, `SearchTrigger` (340 wide), Reading mode hint (`Kbd`), avatar |
| Navigation rail | `sidebar-width` 240, `sidebar` ground | `NavItem` list (Explorer, Errors, Tests, Changes, Notes, Stats), then Pinned, then a screen-specific list (`TreeItem` files on Explorer, recent symbols elsewhere) |
| Main pane | flexible, `ground`, padding `space-6`–`space-7` | Screen title (`title-lg`) with one meta line and at most one `primary` `Button`, then `SegmentedControl` filters, then content |
| Inspector | `inspector-width` 360, `soft` divider on the left | Name (`symbol`), one-paragraph summary (`reading-sm`), one `Banner` if something needs attention, then `Section`s |
| Status line | `statusline-height` 30 | `StatusLine`: trail on the left; index state, jobs and key hints on the right |

## Screens

| Screen | Main pane | Inspector |
| --- | --- | --- |
| Explorer | Toolbar: `SegmentedControl` (Graph, Code, Split), `ZoomControl`, Legend toggle. `GraphCanvas` at one of three zoom levels: Project (`FileBox` folders, file chips, counted edges), File (the file's `SymbolChip`s inside its box, other files around it), Function (`SymbolCard`s with call lines, reads and tests). `EdgeLegend` in the bottom-left corner when open | Changes with the zoom level. Project: workspace summary, languages, entry points, most connected files, cycles. File: summary, symbols, used by, uses, tests. Function: summary, attention `Banner`, `Section`s: Notes, Called by, Calls, Reads, Tests, History, Summary by LLM |
| Reading mode | Shell hidden. Centred column: symbol meta, summary, `CodeBlock` with coverage marks, legend | Notes in the right margin beside their lines |
| Errors | Error list with paste box; message in `mono`; error path of `SymbolCard`s (entry, raise, suspect); frames list | Ranked suspects with reasons; LLM suggestion card marked "not confirmed yet" with "Run a check" |
| Tests | `DataTable` grouped by file, `StatusDot` results, broken group with its error | Selected test: error `Banner`, Run buttons, covered functions with thin coverage bars |
| Changes | Uncommitted symbols with change type; `DiffBlock` for the selected one | Impact: callers, tests to run, notes that may be out of date |
| Notes | `NoteCard` list with filters | Thread on the selected note, code anchor, Reply, Resolve |
| Project stats | `KpiTile` row, language share and test health bars, trend line, health list, folder table | none |
| Jobs | Running jobs with `ProgressBar`; finished jobs table | Log of the selected job in a `code-bg` block |
| Workspaces | Workspace table with index state | Facts (`KeyValue`), sub-project `Checkbox`es, Re-index and Remove |
| Settings | Section list, then fields: `TextField`, `Checkbox`, `RadioGroup`, Save | none |
| Command palette | `CommandPalette` over the `scrim`, 110px from the top | none |

## Patterns

- **Attention first.** If anything is failing on the current path, the inspector's first block after the summary is a `fail` `Banner` with one action. Nothing else in the view uses `fail`.
- **Suggestions are labelled.** LLM output sits in a `surface` card whose first line says the route and "not confirmed yet". Only a passing check removes the label.
- **Empty states** say what the screen is for and the one action that fills it: "No notes yet. Select a line and press N to add one."
- **Loading.** Under 1 second: a skeleton in the shape of the content, in `soft`. Longer: content as it arrives, progress in the status line.

## Interaction patterns

These come from the clickable prototype on the design canvas.

- **Selection drives the side panel.** Picking a row, card or job fills the inspector; the selected item uses `accent-soft` (rows) or an `accent` border with `shadow-focus` (cards).
- **Filters keep the panel honest.** When a filter hides the selected item, the panel moves to the first visible one rather than showing something the list no longer shows.
- **Zoom keeps the path.** The location bar shows the zoom level as crumbs (project › folder › file › symbol); each crumb steps back up.
- **Suggestions must be confirmed.** An LLM suggestion card offers "Run a check" and "Dismiss". A passing check turns it into "Confirmed by a check" in `pass` with what the check did; dismissing leaves a way back ("Explain with LLM"). The state belongs to that error, not the screen.
- **On request only.** LLM summaries start as a "Write summary" button inside a closed `Section`; nothing is sent until the user asks.
- **Expand in place.** Suspects, inspector sections and the legend open where they are, with a caret and `aria-expanded`; nothing opens a pop-up.
- **Links between screens.** Trace (from a failing banner, test or job) opens Errors; Show on graph opens the Explorer; R opens Reading mode, Esc and G return; the workspace name opens Workspaces; the index state in the status line opens Jobs.
