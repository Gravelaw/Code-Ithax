# Design and frontend review (2026-12-22)

A review of every screen of the running app and of the code in `web/`, at commit `acc2633`. It lists what
gets in a person's way, how each finding was measured, and what to change. The ordered tasks are the
"Design and frontend review lane" in the [build plan](../product/build-plan.md).

**In short:** the look is calm and consistent and the wording is clear, but the app can say "Nothing calls
it" about a function with nine call sites, the panes leave too little room for the content on a laptop
screen, and the Tests screen is slow on a real project.

## How it was checked

- The app served this repository (1,420 tests) and a copy of `examples/tinyshop` with a bug and a broken
  test added. 24 views were captured at 1440×900 in the light and dark colour schemes, and six at
  1920×1080. Sizes and timings come from headless Chromium on a cloud machine.
- The frontend code was read in part, not line by line: the shell, the shared data and event code, and
  the larger views. The production build ran; the test suites did not, because nothing was changed.
- Not covered: windows of 900 px or less, 400% zoom and reflow (the performance and reflow work has
  them), the VS Code and JupyterLab panels, a screen reader, and tests with outside users.

## High: fix first

D1's numbers are from before #354, which lets Jedi confirm calls between files of a `src/` folder. With it,
this repository has 392 disputed calls (1,277 before) and 53 functions Health would list as unused, 5 of
them with a disputed caller. The wording fix is still needed for those that remain.

| ID | Finding | Evidence | Change |
|---|---|---|---|
| D1 | The app says "Nothing calls it" when it knows of callers it has hidden. | `Workspace.require_trust` has 9 call sites in `src/`. Explorer says "Called by 0", and Impact says no test or entry point reaches it. Jedi did not confirm those calls, so they are hidden as disputed. In this repository 122 symbols have only disputed callers, and at least 62 of the 147 functions Health lists as unused are among those with one. | Keep the default (owner, 2026-12-11), but count what is hidden wherever the app says none: "No confirmed callers. 9 disputed ones are hidden. Show them". Health leaves such functions out of Unused, or lists them apart. Impact also says that it leaves out low-confidence calls. |
| D2 | The navigation rail runs over the status line. | With the Project group open, and some bookmarks and recent symbols, the rail needs 863 px in a 822 px space and has no scrolling. | Let the rail scroll. |
| D3 | The main pane is too narrow. | At 1440 px the rail (240), Files (240) and the inspector (360) leave 600 px. The Tests table needs 1,182 px, so Time and Last run are cut off. Split view never puts graph and code side by side at 1440, and at 1920 its code is still cut off. | Leave out an inspector that has nothing to show (D6). Below about 1600 px, open one side pane at a time by default. In Split, fold the inspector, which repeats the graph's relations. |
| D4 | The Tests screen is slow and hard to scan. | It draws all 1,420 tests at once: a 78,120 px page with about 18,300 elements. A filter keystroke takes 123 ms and selecting a row 220 ms; NFR-15 allows 100 ms. Each file has its own table, so columns do not line up. Eight buttons mix filters (Failed, Flaky) with views (Map, Coverage gaps). | One table with foldable file groups that draws only the visible rows. Views on one control, result filters on another. |
| D5 | Going Back loses your place. | The Tests filter is empty after opening a symbol and going Back. The folder opened on the Overview is lost on reload. | Keep filters, tabs and the open folder in the URL. |

## Medium

| ID | Finding | Change |
|---|---|---|
| D6 | Eight screens keep an empty 360 px inspector ("Select a test to see its last result"): Tests, Changes, Notes, Bookmarks, Errors, Jobs, Workspaces and Summaries. Explorer, Overview and Flows no longer do. | Show the inspector only once something is selected. |
| D7 | The Overview's drawing starts 422 px down a 900 px window, under about eight rows of headings, hints and controls. The zoom level is shown twice. | One toolbar row, one hint, and the rest behind Filters. |
| D8 | Project stats: the Hotspots table is 1,598 px wide in a 1,200 px space, beside a mostly blank column about 1,500 px tall. Three blocks (Tests, Health, Hotspots) each have their own folder filter. | One folder field for the page (it has no Files pane), Hotspots at full width, and sections with a jump list. |
| D9 | Ten views have a "Folder or file" text field although the Files pane does the same job, and the fields apply in different ways (Show, Filter, Enter). | On the screens that have a Files pane, use its selection and show it as a chip that can be cleared. Project stats keeps one field (D8). |
| D10 | Summaries is missing from the navigation rail and has no breadcrumb. With no model set up its empty list says "Write one above", where there is nothing to write in. | Add it to the Project group and the breadcrumb, and leave that sentence out when no model is set up (the screen already says how to set one up). |
| D11 | Some links have the browser's default blue underline: Overview on the Explorer, Start here, and Add a note in Reading mode. | One base link style that uses the `accent` token. |
| D12 | "Open in editor" breaks over three lines, outside its own border, when a test name is long. | Buttons never wrap or shrink; the name does. |
| D13 | Every browser tab and history entry is called "Code-Ithax" (WCAG 2.4.2). | Title each page, such as "require_trust · Explorer · Code-Ithax". |
| D14 | The Explorer's Project level says "choose Show as table", but has no such button. Its count labels are hard to read over thick lines. | Add the table, and give the labels a background. |
| D15 | An error's headline, message and last-seen time are shown twice, in the main pane and in the inspector. | Keep them in the main pane. |
| D16 | A keyboard user presses Tab 23 times to reach the main pane, and there is no skip link. | Add "Skip to content". |
| D17 | The Explorer's Filters and Legend buttons sit about 5 px lower than the controls beside them. | Align the row; take the margin out of the shared button style. |

## Low

- D18: The status line offers "F Filters" and "R Reading mode" on the Explorer with no symbol open, where
  they do nothing.
- D19: One symbol is tagged "fn", "method" or "function" on different screens, and languages show as "py"
  or "Python".
- D20: Numbers are written both "1420" and "1,420"; "1 dependencies" and "1 call … to their target" are
  wrong in the singular.
- D21: Impact shows the internal ID (`py:src/…`). A bookmarked file shows as `<module>`. Note titles show
  raw `**` marks.
- D22: In Reading mode, wrapped code loses its indentation, and lines are marked "not covered" when no
  test has been measured.
- D23: The Forward button never looks disabled. An unknown address shows a bare "Not Found", and a crash
  shows the router's default page.
- D24: Settings stacks Save and Discard with large gaps. Many small buttons on the Overview are under
  24 px (a WCAG 2.2 rule; NFR-11 asks for 2.1).

Added from the career-level journeys of the same day:

- D25 (medium): On Errors, a long assertion message wraps into a tall narrow column, and frame and suspect
  names run past the inspector's right edge at 1440×900.
- D26 (low): On first load the app asks for the notes of a workspace with an empty ID, which answers 404.

## Frontend code

| ID | Finding | Change |
|---|---|---|
| C1 | The app is one 998 kB script (296 kB compressed), and Vite warns about it. | Load each screen when it is first opened. |
| C2 | Data cache keys are loose strings in many files, and `live.ts` lists by hand which to refresh after each event. A forgotten key leaves a screen out of date. Two events, the end of an index pass (`index.updated`) and of a job, refresh every workspace. | One module that builds the keys, with a test that every key is covered, and those two limited to the event's workspace (the list of workspaces itself stays shared). |
| C3 | `Segmented` exists twice and eight views build their own; `plural` exists five times; language names and `testName` twice; the edge drawing twice. This is the cause of D19 and D20. | One shared copy of each. |
| C4 | `Overview.tsx` has 758 lines and about 12 state variables in one component. `Tests.tsx` has 628 and `SymbolInspector.tsx` 605. | Split them when D3 to D7 touch them, not as a separate rewrite. |
| C5 | Helpers live in screen files, so `TestMap.tsx` and `Tests.tsx` import each other. Five screens (Bookmarks, Changes, Errors, Flows, Impact) import the Notes styles. | Move them to shared files. |
| C6 | Server: a mistyped field in a request body is ignored. `POST /tests/coverage` with `ids` in place of `test_ids` measures every test. | Refuse unknown fields. |

## What works well

- One quiet visual language in both colour schemes, built on the design tokens.
- Empty states and errors say what to do next, in plain words.
- Relations show how sure the app is and which tool said so. D1 matters because the rest earns this trust.
- The command palette, links to a selected item, and the Files pane that follows the open symbol.
- Live results stay smooth: over a 41-test run (10.3 s) the page was busy for 0.4 s in all, and never for
  more than 0.1 s at a time.
- No console errors and no sideways page scroll on this repository. Notes render Markdown without
  injecting HTML.
