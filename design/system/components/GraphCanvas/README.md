# GraphCanvas

The graph surface: file boxes at the back, edges in the middle, nodes and count pills on top. Pass boxes as `boxes`, edges as data, and nodes as children with `x` and `y`.

**Zoom levels (semantic zoom).** Zooming changes what a node is:

1. **Project:** files as `SymbolChip kind="file"` inside folder `FileBox`es; one edge per pair of files with a `count`.
2. **File:** the selected file's box opens in place with its symbols; other files stay as boxes that show only the symbols this file uses.
3. **Function:** callers left, callees right as `SymbolCard`s with their file and call line; reads and tests below.

Go in by clicking a node or pressing +; come back with −, Esc or the `LocationBar`. Keep neighbours in view at every level. Open at the File level for a file and the Function level for a symbol; the whole project opens at the Project level.

Lay out left to right in columns, `space-6` or more between columns, so no edge crosses a node. Every graph has a list alternative in the inspector.
