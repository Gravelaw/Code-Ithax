# Accessibility audit (2026-12-14)

NFR-11 asks for WCAG 2.1 AA on every screen, except the graph canvas, which has a list-based
alternative (Show as table on the Overview and the Explorer's File level). This file records the
audit against that requirement: what was checked, how, what it found and what was fixed.

## How it was checked

- **Automated rules.** axe-core 4.14 (run by hand from a scratch folder; it is not a project
  dependency) with the `wcag2a`, `wcag2aa`, `wcag21a` and `wcag21aa` rule tags, in headless Chromium at
  1440×900. It ran against a live server indexing a copy of this repository's `src/` and `tests/`,
  in the light and the dark colour scheme. It checks colour contrast, names, roles, landmarks, labels,
  lists, ARIA use and the label-in-name rule.
- **Screens.** Explorer with no symbol open, and with one open on Code, Relations, Tests, Notes, Run and
  History; the File and Project levels; Reading mode; Overview at the top and inside a folder; Flows;
  Tests and its Gaps view; Impact; Changes; Errors; Notes; Bookmarks; Project stats; Summaries; Index
  status; Jobs; Settings; Workspaces.
- **Keyboard.** On Explorer (with a symbol), Overview, Flows, Tests, Impact, Notes and Settings, 80 Tab
  presses each. Each focused element showed a focus indicator: an outline, a ring, or, for the
  inspector's width splitter, the accent bar. The graph canvases take focus and scroll with the arrow
  keys (ScrollCanvas).

## What it found

| Rule | Where | Fix |
|---|---|---|
| Label in name (2.5.3), serious | Overview boxes (34 on the test project): the name was "path: 3 files, 23 symbols" while the box showed the name relative to the open folder and "3 files · 23 symbols" | The box is named by what it shows: its label, counts and marks ("api 3 files · 298 symbols 1 open note"). The full path stays in the tooltip. |
| Label in name (2.5.3), serious | Explorer Project level boxes (26): "path: 6 symbols (holds the symbol in focus)" | Named by what it shows. `aria-current` still marks the file that holds the symbol. |

After the fixes, axe reports no violations on any screen listed above, in either colour scheme.

## Zoom to 400% and reflow (2026-12-22)

1.4.10 asks that content reads without scrolling both ways at 320 by 256 CSS pixels, a 1280 by 1024
window at 400%. `scripts/reflow_check.mjs` opens every screen, the inspector's daily tabs, the zoom levels
and the palette at that size, with tests, a note, a bookmark, a traced error and a change to show, picks a row
in seven lists, and fails on what breaks it. (Summaries has no draft there, since writing one needs a model.) It failed on every screen that has the shell:

| What | Before | Fix |
|---|---|---|
| The panes stacked but still shared one window's height | The main pane was 48 px tall, all padding, and the inspector 40 px | At 900 px and under the page scrolls and each pane is as tall as its content; Files keeps a scroll bar of its own |
| Top bar and status line | One row, 359 px wide, cut off | Both wrap |
| Choices such as Tests' views, the Overview's path field, long paths in Flows, long words in notes, the uses under Split | Ran past the right edge | They wrap |
| Split's code | The whole pane was as wide as the longest line, at any window size | The code scrolls in its own box |
| The palette | Ran past the bottom of the window | Its list takes the height that is left |

Data tables, code and the graph drawings still scroll sideways in their own boxes, which the criterion
allows. With the panes stacked, picking a row scrolls to the inspector it fills. axe at this
size found two more, on the Explorer: the Function level's cards were named "function area in app/area.py"
while they show "fn area app/area.py" (2.5.3; now named by what they show), and Split's code, now a box
that scrolls, took no focus (2.1.1; it does now). After both, axe reports no violation at 320 by 256.

## The VS Code and JupyterLab panels (2026-12-22)

The same axe rules, by hand, on the built panels:

- **VS Code**: the built webview with a stand-in for the editor, in its light, dark and high contrast
  themes, at 1000, 420 and 320 px wide.
- **JupyterLab**: a real JupyterLab with the extension, the side panel and the graph page, in both
  schemes at the same widths, and the parts the extension adds around the frames.

| Rule | Where | Fix |
|---|---|---|
| Keyboard (2.1.1), serious | The code of each use in the Explorer's Code view scrolls sideways and took no focus | It takes focus, so the arrow keys scroll it |
| Label in name (2.5.3), serious | Focus graph nodes and the boxes of a traced error's path had a name in other words than they show | Named by what they show, in that order, its icons in words, then the file and its place in the path |
| Frame title (4.1.2), serious | JupyterLab's side panel and graph frames had no title | They are titled "Code-Ithax side panel" and "Code-Ithax graph" |

After the fixes, axe reports no violation in either panel, every Tab stop shows its focus, and nothing
overflows sideways at 320 px. The VS Code run had a labelled node, a note and a traced error to show. The
first two were in the web app too, which shares these views.

## What is said when something is done (2026-12-23)

4.1.3 asks that a message about a result reaches a screen reader without a move of the focus. axe has no rule for
it. A script did the usual steps in the browser and listened to the live regions, and these were silent:

| Step | Before | Now |
|---|---|---|
| Add, change or delete a note, a bookmark, a word or a saved case; open a folder; change a cluster | Nothing | "Note added", and so on |
| Trace an error | Nothing | "Traced: KeyError, 'x'" |
| A job the person started ends, such as a test run | The progress stopped | "Running tests: finished, 1,204 passed, 2 failed" |
| The progress of a job on the Tests and Index status screens | Read twice, there and in the status line | Read once, in the panels too |
| Five errors, such as "Could not trace it", and the error of a job started from Stats, Impact, History or Run | Shown only | Read at once (`role="alert"`) |

A job the server starts by itself, such as the index pass after a save, or that an agent starts, says nothing at its
end. A job whose view shows the outcome, such as the check with a language server, is read once, from that view.

## Not covered

- Screen reader runs (NVDA, VoiceOver) by a person. The rules above check names and roles, not how the
  screens read aloud. The script for such a run is [Checking with a screen reader](../guides/screen-reader.md).
- VS Code's and JupyterLab's own interface around the panels, which is theirs.
