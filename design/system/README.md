# Code-Ithax

Code-Ithax is a local tool for understanding codebases: a code graph, tests mapped to code, notes on functions, change tracking and error tracing. People use it for hours at a time while they read, trace and compare code. This design system makes that comfortable: a calm workbench, quiet and exact, that feels like a precise tool and never like a marketing page.

This system is the source for production. The web app, the VS Code extension and the JupyterLab extension all build on it through the shared `web/packages/ui-core` package.

## Principles

1. **Content first, chrome recedes.** Code, notes and evidence lead. Navigation is text on a quieter `sidebar` ground, dividers are hairlines (`soft`), and there are few icons.
2. **Calm colour, no spectacle.** Warm, low-saturation neutrals. One accent (`accent`), used only for selection, focus and links. No neon, glow, gradient or glass.
3. **Two equal themes.** Paper (light) and Ink (dark) get the same care and the same contrast targets. The app follows the OS setting.
4. **Type set for reading.** Interface text 13px, reading text 15px at 24px line height and at most 70 characters per line, code 13.5px with ligatures off, tabular figures for numbers.
5. **Show less, reveal on demand.** Each view opens with a summary and what needs attention. Evidence, relations and history open when asked (`Section`).
6. **Never lose your place.** Location bar, back and forward, a trail of visited symbols, pins. A workspace reopens where it was left.
7. **Fast and quiet.** Local actions respond in under 100ms. Background work never opens a pop-up; it shows in the status line.
8. **Keyboard first.** Every action is in the ⌘K palette. J and K move between symbols, R opens Reading mode, Esc steps back.

## Content and voice

Write in simplified technical English: short sentences, one idea each, common words, the same term for the same thing everywhere.

- Sentence case everywhere: "Run with coverage", not "Run With Coverage".
- Buttons start with a verb: "Run failed", "Trace this error", "Add folder".
- Say what happened and what to do next: "1 failing test on this path · Trace". Never "Oops" or "Something went wrong".
- Numbers carry units and use thin context: "268 of 412 tests", "0.09 s", "74 MB". No exclamation marks, no emoji.
- An LLM's output is labelled as a suggestion until a check confirms it: "Suggestion · local model · not confirmed yet".
- Symbol names, paths and commands are always in `mono`: `compute_total`, `billing/invoice.py:122`.

## Colour

Every colour is a token with a Paper and an Ink value. Never write a hex value in a component.

| Job | Tokens | Rule |
| --- | --- | --- |
| Grounds | `ground`, `sidebar`, `surface`, `code-bg` | Panes sit on `ground`; navigation on `sidebar`; anything raised (cards, inputs, nodes) on `surface`. No pure black or white. |
| Text | `text`, `text-muted`, `text-faint` | All three pass 4.5:1 on every ground, `hover`, `accent-soft` and `fail-soft` in both themes. |
| Lines | `soft`, `line`, `line-control`, `edge` | `soft` divides rows; `line` borders cards, file boxes, KPI tiles, kbd hints and pills (decorative, about 1.2:1); `line-control` (3:1) borders every control: inputs, checkboxes, radios, secondary and zoom buttons, the search trigger, clickable chips; `edge` (3:1) draws graph edges. |
| Selection | `accent`, `accent-soft`, `hover` | `accent` for links and the focused node; `accent-soft` behind the selected row, always with a `selection-bar` (2px `accent`) on its leading edge, because the fill alone is about 1.1:1; `hover` for hover and the current nav item. |
| Focus | `focus-ring`, `focus-ring-width`, `focus-ring-offset` | A 2px outline, 2px away, on `:focus-visible` of every interactive element. Never `outline: none` without a replacement. |
| Action | `action`, `on-action` | The one primary button per view. |
| Status | `pass`, `fail`, `warn`, `fail-soft`, `add-soft` | Only where state matters, always with a word or sign (`StatusDot`, diff signs). Never decoration. |
| Charts | `chart-1` … `chart-4` | Fixed order, never cycled; checked for colour-blind separation in both themes. A fifth series folds into "Other". |
| Overlay | `scrim` | Behind the command palette and dialogs. |

Dark-theme text stays below pure white (`text` is #E6E3DD on #1B1B1D) to limit glare in long sessions.

## Type

Two families, self-hosted: Inter (`--font-sans`) and JetBrains Mono (`--font-mono`), both SIL OFL 1.1, shipped as woff2 files in `web/ui-core` and loaded with `@font-face`. The app makes no font request to the network (NFR-09).

**Type floor: 12px** (`type-floor`). Nothing is smaller: not kbd hints, pills, kind tags, table headers or graph meta. Components set sizes from the type tokens (`--type-body-size` and the like), never a hardcoded value.

- Interface: `title-lg` 20/28 for screen titles, `title` 15/22 for panels, `body` 13/20, `label` 12.5/18, `meta` 12/16, `kpi` 26/32.
- Reading: `reading` 15/24 for notes and summaries, `reading-sm` 14/22 in side panels. Cap the line at `measure` (70ch).
- Code: `code` 13.5/21, `code-sm` 12.5/19, `symbol` 15/22 medium for the selected symbol's name.
- Always `font-variant-numeric: tabular-nums` for counts, times and sizes. Always `font-variant-ligatures: none` for code.

## Space, layout and shape

- Spacing steps of 4px: `space-1` (4) to `space-8` (32). Pane padding `space-6`, card padding `space-5`, row gaps `space-3`.
- App shell: `topbar-height` 48, `sidebar-width` 240, `inspector-width` 360, `statusline-height` 30, `row-height` 34, `control-height` 30, `control-inset` 10 (inline padding of inputs, chips, nav and menu items), `tree-indent` 14.
- Stylesheets use these tokens for every colour, type weight and size, radius, margin, padding and gap. There only 1-2px hairlines are written as numbers, and any other raw value carries a `/* raw: why */` comment. Fixed heights and widths of single parts may still be numbers. `web/packages/ui-core/src/tokens/usage.test.ts` checks this, and checks that every `var(--x)` names a property that exists.
- Radii: `radius-sm` 4 (kbd), `radius-md` 6 (rows), `radius-lg` 8 (buttons, inputs, nodes), `radius-xl` 10 (cards), `radius-2xl` 14 (palette).
- Elevation is flat. Only overlays cast a shadow (`shadow-popover`). The selected card or focused node gets `shadow-focus`, a soft halo, not a shadow.

## Motion

Motion answers one question: where did that go, or where did this come from? When nothing changed place or state, nothing moves (ADR-98 has the research).

| What happens | What moves | Tokens |
| --- | --- | --- |
| Hover and press | Colour | `duration-fast`, `ease-enter` |
| Another screen | The main pane and inspector fade in; the rail and Files stay still | `duration-fast`, `ease-enter` |
| A tab or segment is picked | Its mark slides to it; the content changes at once | `duration-base`, `ease-move` |
| A menu, popover, palette or section opens | It fades in, a menu from its button | `duration-base`, `ease-enter`; leaving `duration-fast`, `ease-exit` |
| A pane folds or opens | The panes slide to their new places | `duration-move`, `ease-move` |
| An agent request arrives | It rises into its corner | `duration-move`, `ease-enter` |
| Boxes of a graph change place | They glide there with their lines; a new one fades in at the end | `duration-graph`, `ease-move` |
| A box of the Overview opens, or Back | The new drawing grows out of the box; going back, the drawing shrinks into it | `duration-graph`, `ease-move` |
| A call card is clicked | It glides to the middle, where that symbol is shown | `duration-graph`, `ease-move` |
| A drawing is zoomed | It grows or shrinks around the pointer, or around the middle for a button | `duration-base` |
| Something loads | Nothing for `delay-wait` (300ms), then the words fade in | `delay-wait`, `duration-fast` |

Rules:

- **Keys are instant.** After a key press only a graph's boxes move. People press keys often and fast, and a move would lag behind them.
- **Only `opacity`, colour and `transform` change** (with `clip-path` for what a folding pane uncovers, and a graph's own drawing), so the page is laid out once, not on every frame.
- **The old picture stays until the new one is here,** so a pane is never empty between two symbols.
- **Few parts move.** A graph with more than 400 parts goes to its new places at once, and one with more than 300 boxes zooms at once: nobody follows so many, and frames would be lost.
- **Nothing waits for motion.** A click during a move works, and the newest change wins.
- **Never:** loops, spinners, bounce, one row after another, or a graph laid out again because the pointer moved over it. Live numbers change without moving. Use `ProgressBar` with counts for longer jobs.
- **Reduced motion** (the system's, VS Code's, or Settings, Appearance) sets every duration to 0 in one place, `ui-core/src/base.css`. So every duration and easing in a stylesheet is a token; `tokens/usage.test.ts` checks it. CSS motion lives in `views/motion.css`, the rest in `ui-core/src/motion.ts`.

## Iconography

Few icons. Navigation, inspector sections and tables use words. Where an icon is needed (editor activity bar, back and forward), use a 1.5px stroke line icon at 16 or 20px in `text-faint`, never filled, never coloured. Status is a 6px dot plus a word (`StatusDot`), not an icon.

There is no logo yet. Until one is designed, the product name is set in Inter 600 beside a small `text`-filled rounded square with a "C" in `ground`.

## The code graph

The graph is the heart of the Explorer, so it follows its own rules on top of everything above.

- **Semantic zoom.** Zooming changes what a node is: **Project** (files in folder boxes, one edge per pair of files with a call count), **File** (the selected file opens in place with its functions, classes, constants and variables; other files stay as boxes showing only the symbols this file uses), **Function** (callers, callees, values read and tests for one function). Click a node or press + to go in; −, Esc or the location bar to come back. Neighbours stay in view at every level.
- **Where code lives is always visible.** At the File level every symbol sits inside its file's `FileBox`; an edge that leaves a box is a link into another file. At the Function level every card names its file.
- **An arrow says how sure, its line says what.** Confirmed is green and thick, likely blue, a guess orange with a hollow head, so colour is never the only cue; solid is a call, base or import, dotted a use of a value or name, dashed a test. Every head is the same triangle and stands outside its box, nothing is written on a line, and a key under the graph names what is in it. The one table is in `components/GraphEdge/README.md` and the `graph` group of `tokens.json`. Edges without a confidence use `edge`; low confidence is never drawn fainter.
- **Show what flows.** Callee cards carry the call line and arguments ("line 121 · (invoice, subtotal)"). Hovering any edge names it in words.
- **Layout.** Left to right: callers, the subject, callees. Reads and tests sit below. Columns `space-6` apart or more so edges never cross nodes. Kind tags (fn, class, const, var, attr, test) sit before each name in `text-faint`.
- **Accessible.** Every graph has a list alternative in the inspector (Called by, Calls, Reads, Tests), and the legend explains every line style.

Components: `GraphCanvas`, `FileBox`, `SymbolChip`, `SymbolCard`, `GraphEdge`, `CountPill`, `EdgeLegend`, `ZoomControl`.

## Data visualisation

One measure per axis, never two y-scales. Thin marks (2px lines, 12px bars), direct labels on up to four series, a legend otherwise, and a table view for every chart ("Show as table"). Grid lines in `soft`, axis text in `text-faint`. Status bars (test health) use the status tokens with their word and count beside them.

## Accessibility

WCAG 2.1 AA in both themes: text 4.5:1; control borders, graph edges, chart marks and focus rings 3:1. `scripts/check_tokens.py` checks these pairs. Focus is always visible: `focus-ring` outline, 2px wide, 2px offset. Real `<button>`, `<a>`, `<input>` and `<label>` elements. The graph always has a list alternative. Colour is never the only signal:

- Selection: `accent-soft` fill plus the `selection-bar` and `aria-selected`.
- Coverage marks in the code gutter (4px): covered and passing is a solid bar, covered by a failing test is a broken bar, not covered is a hollow bar in `line-control`. The gutter has a legend and each line's mark is in its accessible name.
- Edges: line style for the sort of link; line weight and a filled or hollow head, beside colour, for confidence; words on hover and in the inspector's Relations list.
- Status: a dot plus a word (`StatusDot`).

## Performance budgets

Under 100ms for local actions (select, switch tab, expand, keyboard move, palette results). Under 1 second for a view to show content or a skeleton. Work over 10 seconds runs in the background with progress in the status line.

## Using this system in production

- **Tokens.** Load the generated `tokens.css`. Set `data-theme="paper"` or `data-theme="ink"` on `<html>`, following `prefers-color-scheme` unless the user picks one in Settings › Appearance. Use the CSS variables (`var(--accent)`), never the raw values.
- **Components.** `components/bundle.js` defines `window.Ithax` (React 18). Production code lives in `web/ui-core` as typed React components with the same names and props as `components/index.d.ts`, styled by `components/bundle.css` or its CSS-module equivalent.
- **VS Code.** Webview panels map tokens to the editor's theme variables (`--vscode-editor-background` for `ground`, `--vscode-foreground` for `text`, `--vscode-focusBorder` for `accent`) so the extension follows the user's editor theme. Keep the shapes, spacing and type from this system.
- **JupyterLab.** The side panel maps tokens to `--jp-layout-color1`, `--jp-ui-font-color1`, `--jp-brand-color1` and the like, in the same way.
- **Mockups.** The full set of screens is on the design canvas "Code-Ithax — UI Mockups", page "v2 · Calm workbench". The mockups predate token version 2: they use text below 12px, reset controls with `all: unset` and draw no focus ring, and use the old edge and line colours. Build from the tokens, this README and `Screens.md`, not from the mockups' CSS.
