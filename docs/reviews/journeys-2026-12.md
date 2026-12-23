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
| J6 | Junior | The Run tab says "Raised builtins.KeyError while the call: 'NOPE'". | open |
| J7 | Staff | Project stats: "Unreadable files 3 · 0 could not be indexed", a language at "0%" and tests that took "0 ms". | open |
| J8 | Beginner | Ask suggests "How does views work?", shows raw backticks, and tags a method "fn". | open |
| J9 | Junior | A test file that cannot be read says only "ImportError while importing test module"; the cause is further down, in lines cut off at the right. | open |
| J10 | Junior | When Find tests finds none, the screen says the same as before it looked. | open |
| J11 | Beginner | A folder with no code in a language the app reads explains nothing on the Explorer, Overview and Files. | open |
| J12 | Beginner | A folder without git gets an error on Changes, and controls that cannot work. | open |
| J13 | Beginner | A file's page counts "2 symbols" for a class with six methods, and a folder's name selects it without opening it. | part fixed: the folder opens; count open |
| J14 | Beginner | "4 calls it makes could not be followed", in the warning colour, for ordinary list and string methods. | open |
| J15 | Mid-level | Flows lists the entry points of tests and fixtures before the project's own. | open |

## Design

| ID | Finding | Status |
|---|---|---|
| J16 | The "Pick a folder or file in Files" hint is glued to the control beside it on Tests, and sits off line on Changes, Flows and Notes. | open |
| J17 | Before any test is found, Run all tests (off) is the strongest button and Find tests, the step needed, is plain. A primary button that is off looks as if it can be pressed. | open |
| J18 | Changes: "Edges changed" touches the table above it, and "edges" is not a word for a reader. | open |
| J19 | Errors: with the inspector open the paste box and list push the selected error far down. | open |
| J20 | The focus ring of the workspace button is cut off on the left. | open |
| J21 | The bookmark inspector and the Run tab stack their buttons one to a row. | open |
| J22 | The Overview calls the project's root folder ".", and its hint is cut off. | open |
| J23 | The focus graph cuts long names without "…", and labels groups `<module>`. | open |
| J24 | Reading and Split explain coverage colours when nothing is measured. | open |
| J25 | `SymbolDocs.tsx` and `SymbolInspector.tsx` import each other. | open |
| J26 | Impact's diff field is not in the code font. | open |
