# Using the app along six journeys, December 2026

The owner asked (2026-12-23) for the usage bugs and design problems people meet along the six career-level
journeys (beginner to principal developer; "Journeys by career level" in the build plan). The app was walked
again after the [design and frontend review](design-frontend-2026-12.md) was done, on four folders: this
repository, a copy of the `tinyshop` sample with a bug put in, a small FastAPI and JavaScript project without
git, and a folder with no code. Light and dark colours, at 1440 px and narrower. No screen crashed.

Status: **fixed** names the change; **open** is still to do. J numbers follow the order they were found in.

## Usage bugs

| ID | Who | Finding | Status |
|---|---|---|---|
| J1 | Senior, staff | Impact asks for a pasted diff, so seeing what one's own edits reach means running git in a terminal. A pasted diff is lost on Back. | fixed: Use my uncommitted changes, also from Changes and for agents (`uncommitted`); the diff is kept |
| J2 | Beginner | A folder or file opened in the Explorer is not in the address: Back is off, a reload loses it, and the location bar does not name it. | fixed: `?in=` |
| J3 | Beginner | Bookmark takes the reader away from the code they are reading. | fixed: it stays |
| J4 | Junior | A failing test does not lead to its traced error, and an error does not say that its test passes again. | fixed: a link from the test, "its test passes now" on the error |
| J5 | Senior | Impact says "Tests a caller · test_x" of test_x itself. | fixed: "Reaches the changed code" |
| J6 | Junior | The Run tab says "Raised builtins.KeyError while the call: 'NOPE'". | fixed: "Raised KeyError during the call: 'NOPE'" |
| J7 | Staff | Project stats: "Unreadable files 3 · 0 could not be indexed", a language at "0%" and tests that took "0 ms". | fixed: "Files with problems", with how many were not read and how many have parse errors; "<1%"; "<1 ms" |
| J8 | Beginner | Ask suggests "How does views work?", shows raw backticks, and tags a method "fn". | fixed: "How does this code use views?", names shown as code, "method" |
| J9 | Junior | A test file that cannot be read says only "ImportError while importing test module"; the cause is further down, in lines cut off at the right. | fixed: pytest's own reason under the file's name; long lines wrap |
| J10 | Junior | When Find tests finds none, the screen says the same as before it looked. | fixed: it says that it looked, and for which tools' tests |
| J11 | Beginner | A folder with no code in a language the app reads explains nothing on the Explorer, Overview and Files. | fixed: each says what the app reads and what to do |
| J12 | Beginner | A folder without git gets an error on Changes, and controls that cannot work. | fixed: it says what git is needed for, with Refresh alone (`not_git`) |
| J13 | Beginner | A file's page counts "2 symbols" for a class with six methods, and a folder's name selects it without opening it. | fixed: the folder opens; every level is listed and counted |
| J14 | Beginner | "4 calls it makes could not be followed", in the warning colour, for ordinary list and string methods. | fixed: plain colour, and why they are not listed |
| J15 | Mid-level | Flows lists the entry points of tests and fixtures before the project's own. | fixed: the project's own first |

## Design

| ID | Finding | Status |
|---|---|---|
| J16 | The "Pick a folder or file in Files" hint is glued to the control beside it on Tests, and sits off line on Changes, Flows and Notes. | fixed: in line with the controls beside it |
| J17 | Before any test is found, Run all tests (off) is the strongest button and Find tests, the step needed, is plain. A primary button that is off looks as if it can be pressed. | fixed: Find tests is the primary button until there are tests, and a primary button that is off has no fill |
| J18 | Changes: "Edges changed" touches the table above it, and "edges" is not a word for a reader. | fixed: "Connections changed", in a part of its own |
| J19 | Errors: with the inspector open the paste box and list push the selected error far down. | fixed: a small paste box and a list that scrolls in place |
| J20 | The focus ring of the workspace button is cut off on the left. | fixed |
| J21 | The bookmark inspector and the Run tab stack their buttons one to a row. | fixed: side by side, wrapping when there is no room |
| J22 | The Overview calls the project's root folder ".", and its hint is cut off. | fixed: "project root", and room for two lines |
| J23 | The focus graph cuts long names without "…", and labels groups `<module>`. | fixed: "…", and no group for what stands in the file itself |
| J24 | Reading and Split explain coverage colours when nothing is measured. | fixed: colours are explained only when a line has one |
| J25 | `SymbolDocs.tsx` and `SymbolInspector.tsx` import each other. | fixed: `withCode.tsx` |
| J26 | Impact's diff field is not in the code font. | fixed |
| J27 | A drawing is called wider than its pane when only its empty edge is out of sight. | fixed |
| J28 | Settings shows the default build, a sentence about CMake, in the code font, also on projects without C++. | fixed: only a command is in the code font |
