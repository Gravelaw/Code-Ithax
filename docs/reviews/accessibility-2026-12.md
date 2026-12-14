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

## Not covered

- Screen reader runs (NVDA, VoiceOver) by a person. The rules above check names and roles, not how the
  screens read aloud.
- Zoom to 400% and reflow at 320 CSS pixels (1.4.10) were not measured. The shell has a narrow layout
  that hides the inspector edge and stacks the panes.
- The VS Code and JupyterLab panels (Phase 5) are not in this audit.
