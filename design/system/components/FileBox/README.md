# FileBox

A container for one file or folder in the graph. Its path sits in the header in `mono`; symbols sit inside it. A line that leaves the box is a link into another file, so the reader always sees where code lives.

- On the `sidebar` ground with a `line` border. `library` uses a dashed `line-control` border on `ground`, for code that is not in the workspace.
- At the Project level a box is a folder holding file chips; at the File level a box is a file holding only the symbols that matter at this level.
