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
| Errors (built, TRACE-02, -03, -04, -05, -10; ADR-50, -52, -53) | Stack trace (paste a Python traceback, a Node stack, or a C++ sanitizer report or gdb/lldb backtrace) and Trace (`POST /errors`), which selects the traced error and says "Seen before: now N times." for a repeat; the errors (`GET /errors`, last seen first), each with its type, message in `mono`, ×count when repeated and when last seen, and "in <test name>" for one a failing test raised, a page of 100 at a time; none says how to start; read again on `error.traced` | The selected error (`?error=<id>`): type and message; "Caused by" the earlier exceptions; for an error a failing test raised (TRACE-01), "Raised in the failing test <id>" opening it on the Tests screen, "in run <first 8 of the run id>" and "(the latest)" for a repeat; how often and when it was seen, its language and source; Suspects (`GET /errors/{id}/suspects`, TRACE-05, ADR-52): how many failing tests rank them, or that none fail yet; each symbol with kind, name, file:line, score and "not on the path" for one that writes data read at the raise, and its reasons in words (Run by failing tests, Near the raise, Changed recently, Writes data read there, No test), opening on the Explorer; Show more suspects (20, then 50); "N of M frames mapped to symbols, outermost first."; the frames, each with its function and file:line, tagged library, not in the index, or "call not in the index" (no call edge from the frame above), mapped ones opening on the Explorer; the trace as pasted with secrets removed; Delete asks first ("Delete this error for good" or "Keep it"); a deleted error says so. Text with no stack trace keeps the draft and the selection and says why; another workspace drops the draft, the selection and a failed Trace's message. Under the Trace form, the selected error's path (`GET /errors/{id}/graph`, TRACE-04, ADR-53): its steps top down from where the trace enters the project to the raise, numbered, the raise last; callers on the left and data and tests on the right, beside the first step they link to; the path's lines in `accent`, a call only the trace shows dash-dotted (GraphEdge); "⋮ frames left out" above a step that follows library frames or code not in the index (`gaps`), with no line (a return to an earlier step through such frames, in a recursion, has no band to break: the table lists it); suspects marked "suspect N", as many as the Suspects list shows; an error deleted elsewhere draws no path; "Show as table" lists the links; every symbol opens on the Explorer. No mapped frame says there is no path to draw |
| Tests (list built) | `DataTable` grouped by file, `StatusDot` results, broken group with its error. Built: one section per file, broken files first with their collect error; each row the test's name in its file, a dot and a word (Passed, Failed, Error, Skipped, Not run, Broken) and its duration; Show: All, Failed, Not run, Flaky (tests that passed and failed on the same code, `GET /tests?last=flaky`; a flaky test also carries a Flaky tag in every view; until the list is read the view says it is reading it, or that it could not be loaded, never that no test is flaky), Coverage gaps (the untested functions under a folder or file, `GET /tests/gaps`, with how many of the functions there have a linked test, page by page, each opening on the graph), Unreached lines (for each measured file under a folder or file, how many of its lines a test reached and the lines left, as runs such as 5-7, under the function around them, each opening on the graph, and the rest as "Outside any function", `GET /tests/unreached`, page by page; with no measured file it says to measure coverage from a test); Find tests, Run all tests, Run failed tests (N), with the running job's words | Selected test: error `Banner`, Run buttons, covered functions with thin coverage bars. Built: failure message, parameters, file and line, last run, Run this test, Open in editor, Show on graph, and Run history (`GET /tests/history`: the latest 50 runs, newest first, each with its result in words, time, duration, the code version it ran on (a digest of the indexed files, ADR-40) and the first line of a failure's message, under a Flaky banner when it passed and failed on the same code), Tests these (the symbols linked to the test, its test class or its file's module, `GET /tests/links`, each with its link confidence and opening on the graph, and a thin bar for the share of the symbol's lines the test ran, from `GET /tests/coverage`), Measure coverage for the test, and "Coverage not measured yet." or "The last coverage run reached no project code." when there is none |
| Changes (built, HIST-02, -03; ADR-54) | Folder or file (a prefix) with Show and Refresh; the symbols changed since HEAD (`GET /history/uncommitted`, staged or not), each with its change (added, modified, deleted, renamed, moved), qualified name, file, +added −removed lines and "was <old id>" for a rename or move; "Changed since HEAD (<first 8>)", none since HEAD, or no commit yet; at most 1,000 listed, saying how many there are; read again on `index.updated` | The selected symbol (`?symbol=`): Compare with (HEAD, HEAD~N or a commit id; others refused with the server's reason) against the working folder (`GET /history/diff`); where it was and is now, +added −removed, or that it is new or deleted; for an uncommitted rename or move, what it was renamed or moved from, with no diff until the server follows such a rename (it finds old IDs only in the walked history); `DiffBlock`: hunk headers faint, removed lines on `fail-soft` with −, added on `add-soft` with +; no change says so; Open on Explorer and Impact (not for a deleted symbol). Not yet: recent commits, notes that may be out of date |
| Notes (built) | `NoteCard` list with filters. Built: Share notes through git (in .codeithax/notes, `PUT /notes/sharing`) and, when on, Read note files now (`POST /notes/sync`, with what it read, wrote and deleted); Status (Open, Resolved, All), Needs review only, Tag, Author and Folder or file (Filter applies); each note listed by its first line, its symbol's name, resolved and tags, and a Needs review tag; none says to add one from a symbol's Notes tab | Thread on the selected note, code anchor, Reply, Resolve. Built (`?note=<id>`): the note as written (Markdown shown as text), a banner when it needs review (until its code is found again or the note is moved to another symbol), status, author ("(an agent)" for agents), date, private, tags, its symbol; Edit (text and tags), Resolve or Reopen, Show on graph, Delete then "Delete this note for good" or "Keep it", which clears the selection; a note that leaves the list stays here, and one deleted elsewhere leaves it when read again (another failed read keeps it, saying the read failed). Move opens a symbol finder ("Move to the symbol named", Find, up to 8 matches, the note's own symbol left out) and moves the note there (`PATCH /notes/{id}` `symbol_id`); a note on an inner block (ADR-49) says "On the block for[1]/if[1], lines a to b". The symbol inspector's Notes tab lists the symbol's notes the same way and adds one (Note, Tags separated by commas, Your name, kept in this browser). The Notes tab's form also asks On: The whole symbol, or one of its inner blocks by path and lines (`GET /symbol/blocks?id=`; left out when there are none or they cannot be read), and puts the note on the symbol ID, "/", then the block's path. Not built: replies |
| Flows (built, ADPT-02, ADR-51) | Kind (Any kind, Main, Command, HTTP route, Test) and Folder or file (Filter applies) over the entry points (`GET /flows`); each listed by its kind, name, detail (the route or command) and file:line; Show more past 100, a page of 100 at a time; none says when entry points are found; filters start again in another workspace. The symbol inspector's Flows tab lists the flows that reach the symbol (`GET /flows/trace?id=`): each entry point's kind, name and detail (the route or command, so two routes on one view are told apart) and how many calls away it is, "run by a test" when every step was; Calls deep 1 to 5; none says no entry point reaches it within that many calls; "Not every flow is shown: lower the depth to see fewer." when the list was cut; each opens here | The selected entry point (`?entry=<id>`): its kind, name, framework and detail; Calls deep (1 to 5, 3 first); how many steps a test ran ("2 of 3 steps run by a test.", or "Every step was run by a test"); the steps in call order, indented by depth, each with its kind, name, file and "Run by a test" or "not run", opening on the Explorer's graph; "Cut at 2,000 steps: lower the depth to see a whole flow." when the trace was cut; an entry point no longer in the index says so |
| Impact (built, ADPT-03, UC-09) | A pasted diff (Diff, Show impact), or the symbol in `?symbol=<id>` (the inspector's Impact button; Paste a diff instead), and Callers up to (1 to 5 calls, 3 first) to `POST /impact`: Tests to run first, each with its name, file and why (Changed itself, Ran the changed code, Linked to the changed code, Named after the changed code, Tests a caller) and the symbol it reaches through, "coverage out of date" when stale, and Run these N (at most 1,000) as one test run; Changed (kind, name, file:lines; removed symbols a test ran, tagged removed); Callers (file, calls from the changed symbol); Entry points (name, detail, calls away), each opening on Flows; paths not in the index and merge diffs not read listed; a note when a limit cut the changed symbols, callers or tests; each empty part says so | none |
| Bookmarks (built, ADPT-08, ADR-48) | Category (a choice of the categories in use, or Any category), Needs review only, Folder or file (Filter applies); each bookmark listed by its symbol's name, its category or "no category", the first line of its comment, and a Needs review tag; none says to bookmark a symbol from its inspector. The symbol inspector's heading has ☆ Bookmark (adds one and opens it here) or ★ Bookmarked (opens it) | The selected bookmark (`?mark=<id>`): a banner when it needs review, its symbol and date (and that it followed its symbol after a move or rename), Category (the categories in use suggested) and Comment with Save ("Saved."), Show on graph, Move (the same symbol finder as a note's), Delete then "Delete this bookmark" or "Keep it", which clears the selection. The form follows the stored bookmark until edited; a category filter whose category is gone goes back to Any category. |
| Project stats | `KpiTile` row, language share and test health bars, trend line, health list, folder table. Built (tests, STATS-05): a Tests block under the language share with its own Folder or file filter (Enter applies, `GET /tests/summary?prefix=`): "Functions with a test" (share, and tested of functions there), "Lines reached" (share of measured statement lines, reached of executable in N measured files, or "not measured" with a pointer to Measure coverage), and tests by last result in the Tests screen's words (Passed, Failed, Error, Skipped, Not run; zero counts left out), then how many of them are flaky and how many are broken, since a broken test also counts by its last result; tests by state (Found, Runnable, Broken); a table of tests per framework, language or folder (Group tests by, `GET /tests/summary?group_by=`; Found, Runnable, Broken, each last result and Flaky; test files right under the chosen folder show as "(right here)", the tests of a file chosen as the filter as "(this file)", a file at the project root too, and at the project root those at the top level, or with no file, as "(top level)"); no tests there says so; while another folder loads, the numbers keep the folder they are for; another workspace starts with no folder and none of the last one's numbers. Built (trend, STATS-08): a Trend block after it, from the latest 50 stats snapshots (`GET /stats/trend`, one per commit, oldest first): one small line each for Code lines, Symbols, Tests found, Failing tests (failed and error), Functions with a test and Lines reached, each with its first and latest value in words (a share with nothing measured leaves a gap, not a zero, and a value alone between gaps is a dot), the commits it spans, and "Every snapshot" opening a table of them; no snapshots yet says when one is kept; the stats, trend and health read again after an index pass, which may take a snapshot. Built (health, STATS-07): a Health block after the trend with its own Folder or file filter (`GET /stats/health?prefix=&limit=20`): Import cycles (count, and files in any cycle), Unused functions (that nothing in the project uses), Unreadable files (and how many could not be indexed), Notes needing review (on symbols there); then the first 20 import cycles, largest first, each as its files; unused functions opening on the graph; unreadable files with "could not be indexed" or "read with N parse errors"; "and N more" under a cut list; another workspace starts with no folder | none |
| Jobs | Running jobs with `ProgressBar`; finished jobs table | Log of the selected job in a `code-bg` block |
| Workspaces | Workspace table with index state | Facts (`KeyValue`), sub-project `Checkbox`es, Re-index and Remove |
| Settings | Section list, then fields: `TextField`, `Checkbox`, `RadioGroup`, Save | none |
| Command palette | `CommandPalette` over the `scrim`, 110px from the top | none |
| Agent requests (built, ADR-37) | Pinned above the status line on every screen while an agent's `run_tests` waits under the `ask` policy (`GET /approvals?state=pending` for every open workspace, read again on `approval.requested` and `approval.decided`; with more than one workspace each request starts with its name): each request in words ("claude-code asks to run 2 tests with coverage."), its first five test ids or, for `add_note` ("claude-code asks to add this note on Shape.area."), the note's symbol id, its text as written and its tags, Allow once and Deny, each described by its request (`POST /approvals/{id}?decision=`); a polite status, mounted while the list is empty too, says how many requests wait; a request already answered or expired (409) says so | none |
| Overview (built, ADR-27) | Path breadcrumbs and a folder path field; `SegmentedControl`s for level (Folders, Files, Clusters) and minimum confidence; Show as table. SVG of `FileBox`-style folder or file boxes, dependencies left to right with counted edges; a truncation note per view. Clusters (ADPT-01, `level=cluster`): one box per module cluster with a file under the path, by its name (its folder in the tooltip, and also after the name when two clusters share one, numbered "1 of 2" when they share the folder too), edges and the table named by cluster; a typed path or a breadcrumb keeps showing clusters; opening one lists all its files wherever they are (`cluster=`), with Project / Clusters / name in the path, and Clusters goes back to the path it was opened from; a cluster that is gone (clusters are computed again as code changes) says so and offers the clusters again | Hint: what a click does and what edge width means. An opened cluster's inspector (`PATCH /clusters/{id}`, ADR-47): its name, files and folder, the computed name when renamed, Cluster name and Rename, Use the computed name, and Pin (keep these files together when the clusters are computed again); a change that fails says so, and a cluster that is gone says so here too |
| Focus graph (built, ADR-28, ADR-31) | Under the Explorer search when a symbol is selected: steps (1, 2, 3; opens at 1), Show as table. Callers in columns to the left, callees to the right, each `SymbolChip` inside its file's box, and members of a class, namespace or function in a box under its name inside that; each file or class box but the focus's folds to its header (name and symbol count) with a − / + button, its edges meeting the header; edges per the `GraphEdge` table; `EdgeLegend` line under it. Clicking a symbol focuses it. Beside it, **Code** (ADPT-06, Hide code / Show code in the graph's controls, shown by default; under the graph when the pane is narrower than 1200 px): the uses References lists, as code, two lines either side of each use (uses in one file whose lines touch share a snippet), the used line marked; above each snippet its file and, per use, the kind, the symbol it is in and its evidence, which focuses that symbol; 10 snippets at first, Show more code adds 10 and loads the next page of uses; the same filters as References; a stale file says its lines may be off | The Explorer's symbol inspector |
| Note markers (built, NOTE-05) | A small ✎ with the count of open notes, in the accent colour, or the warning colour when some need review; its label and tooltip say "2 open notes, 1 needing review". On the Explorer's file tree: folder and file rows count the notes on the symbols in them, symbol rows their own. On Focus graph nodes, also read out with the node. On the Code tab's source, in a gutter after the line numbers, at the first line of the symbol and of each outline symbol in it with notes. Notes in a language the Language filter hides count on no folder or file row; a folder also counts notes on files it does not list (a needs-review note whose file is gone, say). Symbols that start on one line share one marker, their counts added. A note on an inner block is marked at the block's first line in the code, and on its symbol everywhere else. The Overview's boxes count the open notes on symbols in their own files: a file box its file, a folder box the files right in that folder ("." those in the project root), since its subfolders have boxes of their own; cluster boxes show none. From the open notes the Notes screen lists first (`GET /notes?status=open`), read again on note events and index passes; resolved notes are not marked | The Explorer's symbol inspector (Code tab) |
| Bookmark markers (built, ADPT-08) | A ★ after a bookmarked symbol's name on its Focus graph node and its file tree row, read out (and in its tooltip) as "bookmarked as Docs" (its category, if any) and ", needing review", in the warning colour then; a symbol bookmarked twice shows its latest bookmark. The Overview's folder and file boxes show ★ with the number of bookmarks on symbols in their own files, counted as their notes are ("2 bookmarks, 1 needing review"), after their open-note marker; cluster boxes show neither. From the Bookmarks screen's list (`GET /bookmarks`), read again on bookmark events and index passes | none |
| Node styles (built, ADPT-07, ADR-48) | A symbol's custom label and colour: the label in small faint text after its name, with the colour as a small swatch, in the inspector heading and on file tree rows (the tooltip on hover); on Focus graph nodes the label after the name (and read out, "labelled Entry"), the colour as a 3px stripe on the leading edge, the tooltip as the node's tooltip. The colour never colours text. Read from `GET /node-styles`, again on `node_style.changed` | The symbol inspector's Style tab: Label (80 characters), Colour (a checkbox, then a colour picker), Tooltip (2,000 characters), Save ("Saved.", or that a style with nothing in it is removed) and Remove style |
| Index status | Counts per status as a `SegmentedControl` filter (All, Fresh, Stale, Failed, Skipped, each with its count), then a `DataTable` of files: path, language, status (`StatusDot` + word), parse errors, indexed time | Selected file: status word and why, the parser `error` in a `code-bg` block, `parse_errors` count, Re-index file, Open in editor |

## Patterns

- **Attention first.** If anything is failing on the current path, the inspector's first block after the summary is a `fail` `Banner` with one action. Nothing else in the view uses `fail`.
- **Suggestions are labelled.** LLM output sits in a `surface` card whose first line says the route and "not confirmed yet". Only a passing check removes the label.
- **Empty states** say what the screen is for and the one action that fills it: "No notes yet. Select a line and press N to add one."
- **Loading.** Under 1 second: a skeleton in the shape of the content, in `soft`. Longer: content as it arrives, progress in the status line.

## Interaction patterns

These come from the clickable prototype on the design canvas.

- **Selection drives the side panel.** Picking a row, card or job fills the inspector; the selected item uses `accent-soft` (rows) or an `accent` border with `shadow-focus` (cards).
- **Filters keep the panel honest.** When a filter hides the selected item, the panel moves to the first visible one rather than showing something the list no longer shows. The Explorer is the exception: its selection is the symbol in focus, which stays (see "Filter bar").
- **Zoom keeps the path.** The location bar shows the zoom level as crumbs (project › folder › file › symbol); each crumb steps back up.
- **Suggestions must be confirmed.** An LLM suggestion card offers "Run a check" and "Dismiss". A passing check turns it into "Confirmed by a check" in `pass` with what the check did; dismissing leaves a way back ("Explain with LLM"). The state belongs to that error, not the screen.
- **On request only.** LLM summaries start as a "Write summary" button inside a closed `Section`; nothing is sent until the user asks.
- **Expand in place.** Suspects, inspector sections and the legend open where they are, with a caret and `aria-expanded`; nothing opens a pop-up.
- **Links between screens.** Trace (from a failing banner, test or job) opens Errors; Show on graph opens the Explorer; R opens Reading mode, Esc and G return; the workspace name opens Workspaces; the index state in the status line opens Jobs.

## Boards described here, not yet drawn

The v2 canvas has no board for these. Each is specified here so the frontend can build it from existing
components; draw the board on the canvas when the design is next opened.

### Filter bar (VIEW-05)

Sits under the Explorer toolbar, one row, `control-height` 30, on `ground`.

- Five filter buttons, each a secondary `Button` with a caret that opens a popover of `Checkbox`es:
  **Edges** (calls, reads, writes, references, tests, inherits, imports; each row shows its line sample
  from the edge table), **Symbols** (fn, method, class, const, var, attr, test), **Language** (only
  languages present in the workspace, with counts), **Confidence** (high, medium, low; "at least"
  semantics, shown as a `RadioGroup`; under it a "Show disputed calls" checkbox, off by default and
  enabled only at low, that also shows the low-confidence calls Jedi checked and could not confirm;
  the button then reads "Confidence · with disputed", and "Clear filters" keeps it, since it shows
  more rather than hiding anything), **Tests** (passing, failing, not run, untested).
- A button with a filter applied reads "Edges · 3 of 7" and gets an `accent` text colour plus the
  count, never colour alone. "Clear filters" (ghost `Button`) appears when any filter is on.
- Filters apply to graph, tree and inspector lists alike. When a filter hides the selected item, the
  Explorer keeps it in focus (the exception to the selection rule in "Interaction patterns").
- Empty result: "No symbols match these filters. Clear filters".
- Keyboard: F focuses the bar; arrows move between filters; Enter or Space opens one; Esc closes it.
- Built so far: Edges (each row with its line sample) and Confidence, one set for the Explorer: the
  server applies them to the Focus graph and References (before paging, so counts are true) and the
  confidence floor to the Call tree; the client applies them to Relations. Symbols (kind groups) and
  Language (only languages present, with file counts) hide symbols of the Focus graph on the client,
  keep the symbol in focus, and say how many they hid. In the file tree, Language hides files (and
  folders left empty) and says how many; Symbols hides outline rows, and a shown member of a hidden
  class moves up to its file; each file says how many rows it hid. The Explorer's selection is the
  symbol in focus: like the Focus graph, the tree keeps it instead of moving to another symbol. When
  the Language filter hides its file, the tree says so; when the Symbols filter hides its row, the
  file's count of hidden rows includes it. The bar stays while any filter is on, even with no symbol
  selected, so the tree can be cleared. In the inspector they narrow by the symbol at the other end:
  References asks the server (`symbol_kinds`, `langs`, before paging), Relations filters on the
  client, and the Call tree drops a hidden symbol's whole branch (lifting its callers would show calls
  that do not exist) and says how many it hid. F focuses the bar;
  arrows move along it. A list
  left empty reads "No … match these filters. Clear filters to see them all." Tests (passing, failing,
  not run, untested, from `GET /tests/status`; a symbol it does not list is untested) hides symbols like
  Symbols does, in the Focus graph, the file tree, Relations and the Call tree, and narrows References
  and Code on the server (`test_states` on `/references`: the using symbol's state). The
  inspector's Tests tab lists the tests linked to the symbol (`GET /tests/for`) with each one's result
  and link confidence; one opens on the Tests screen (`/tests?test=<id>`).

### Symbol history (HIST-01, HIST-04; built)

The inspector's History tab lists the commits that changed the symbol, newest first, followed back past
renames and moves (`GET /history?id=`, ADR-38). Each row says what happened ("Changed", "Added",
"Renamed from app/area.py:area_sum", "Moved from …", "Deleted"), the date, the author, the short
revision and the lines added and removed, then the first line of the commit message. Above the list,
"N changes in the M commits read, newest first", or that the symbol has no change in the commits read;
the tab shows the 200 latest changes and, when there are more, says older ones are not shown. A failed
read (no git, or a repository that cannot be opened) says so beside the button.
Before the git history has been read, the tab says so and offers "Read the git history" (`POST
/history/walk`, a `history.walk` job that runs none of the project's code); after, "Read more of the git
history". A read that finds no new commit says the whole history is read, or, before any commit was
read, that the repository has no commits yet. Dates are the commit's day in the person's time zone. The button waits while any history walk runs, and the tab reads the history again when it
ends. Uncommitted changes (HIST-02) and a symbol's diff (HIST-03) are on the Changes screen.

### Symbol search with facets (NAV-01)

The command palette in search mode, and the search field at the top of the tree.

- Under the input, two rows of toggle chips (`button.ix-chip` with `aria-pressed`): **Kind** (function,
  method, class, constant, variable, module) and **Language** (present languages only). Pressed chips
  use `accent-soft` plus the `selection-bar` underline and a check mark.
- Results group by kind; each row: kind tag, name (`mono`), qualified name and `path:line` in
  `text-faint`. The match is underlined, not only coloured.
- Facets map one to one to the API: `GET /api/v1/ws/{ws}/symbols?q=&kind=function,method&lang=py`,
  MCP `search_symbols(kind, lang)`.
- Empty: "No symbols named `foo` in Python. Search all languages".

### Index status (IDX-09)

The screen in the table above, reached from the index state in the status line and from Workspaces.
It reads `GET /api/v1/ws/{ws}/files?status=`.

| Status | Word and sign | Meaning shown to the user |
| --- | --- | --- |
| fresh | `pass` dot, "Fresh" | Indexed and unchanged on disk. If `parse_errors` > 0: "Fresh · 2 parse errors", `warn` dot, the error in the inspector |
| stale | `warn` dot, "Stale" | Changed or removed on disk since it was indexed. Action: Re-index |
| failed | `fail` dot, "Failed" | The parser or indexer failed; `error` shown in full. Action: Re-index, Copy error |
| skipped | neutral dot, "Skipped" | Not indexed on purpose (too large, binary, unsupported); `error` says why |

Failed and skipped files keep that status until the next index, even after the file is fixed: say so in
the inspector ("Fixed it? Re-index to check"). Empty state: "All 412 files are fresh."

### Items v1 had and v2 dropped (restore them)

- **Graph modes** (spec: Graph pane modes): a `SegmentedControl` in the Explorer toolbar beside the zoom
  control: Overview, Focus, Call tree, Test map, Flows. Error path is an overlay opened from Errors.
- **Relations with evidence:** each row in the inspector's Called by, Calls, Reads and Tests lists ends
  with the confidence word and resolver in `text-faint` ("medium · imports"), and the `~` or `?` marker
  from the edge table.
- **Focus depth:** built as a steps control (1, 2, 3) above the focus graph, opening at 1.
- **Open in editor:** a secondary `Button` in the inspector header for any symbol or file. Built for symbols in
  the Explorer and for the selected file on Index status (opening at its first line): it opens a popover with the file and line, the VS Code and JetBrains IDE links, and the person's own
  command with a "Your command" button when one is set; when none is, the hint
  `codeithax editor set -- PROGRAM ARGS`. The command is shown, never edited here (ADR-30).
- **Coverage gaps:** a section on Tests listing untested functions by caller count, with "Show on graph".
