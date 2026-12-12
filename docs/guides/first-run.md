# First run

This guide takes you from nothing to a graph of your project in a few minutes. Code-Ithax runs on your
machine only: the server listens on `127.0.0.1`, and nothing about your code leaves it unless you set up
an LLM provider and ask for a summary.

## 1. Install

You need Python 3.12 or newer with SQLite 3.43 or newer. `uv`'s own Pythons have both.

Install Code-Ithax as a tool, apart from your projects:

```bash
uv tool install codeithax        # or: pipx install codeithax
```

Until Code-Ithax is on PyPI, install the wheel from a GitHub release
(`uv tool install ./codeithax-<version>-py3-none-any.whl`), or work from a checkout with `uv sync` and
put `uv run` in front of every command below.

Check the machine:

```bash
codeithax doctor
```

Every line should start with `[ok ]`. A `[FAIL]` line says what to fix, for example a Python whose
SQLite is too old.

## 2. Open a project

```bash
codeithax serve --open path/to/project
```

The server prints an address such as `http://127.0.0.1:53817/launch?token=…`. Open it in your browser.
The token moves into a cookie and leaves the address bar. Indexing starts at once, and saved files are
indexed again as you work (`--no-watch` turns that off).

To index without the UI, for example to check that a project parses, run `codeithax index path/to/project`.
It prints the counts of files, symbols and edges.

## 3. Find your way around

- **Overview** shows folders, files or module clusters and how they depend on each other. Click a
  folder to zoom in.
- **Explorer** has the file tree and a search that finds functions, classes, methods and variables by
  name or docstring words. Pick a symbol to see its **Focus graph**: its callers, callees, references and
  tests, one to three steps away.
- The **inspector** beside it lists the symbol's references, call tree, relations, tests, notes and
  history, and its Run tab calls the function with inputs you choose.
- **Tests**, **Changes**, **Errors**, **Flows**, **Impact** and **Project stats** each have a screen of
  their own.

Every edge carries a confidence. **High** means the code says so directly. **Medium** means a name was
resolved through the file's imports. **Low** means a name was matched alone. Use the Confidence filter to
hide guesses. For Python, Jedi checks calls after each index pass. Edges that Jedi does not confirm are
hidden unless you turn on "show disputed".

## 4. Let it run your tests (optional)

Running tests, builds and blocks runs your project's code, so Code-Ithax only does it in folders you
trust:

```bash
codeithax trust path/to/project            # --status shows it, --revoke takes it back
```

After that, Tests can discover and run pytest, Vitest, Jest, Mocha, GoogleTest, Catch2 and CTest, and
the Run tab can call a single function. For C++ tests, set the build command once
if the default (CMake) does not fit:

```bash
codeithax build set path/to/project -- cmake --build build
```

## 5. Open code in your editor (optional)

"Open in editor" runs a command you set yourself. `{path}`, `{line}` and `{column}` are filled in:

```bash
codeithax editor set -- code -g {path}:{line}:{column}
```

## 6. Editors, notebooks and agents

- **VS Code:** the extension finds the running server, or starts one, and adds CodeLens, hovers, gutter
  marks, the Testing view and notes as comment threads.
- **JupyterLab and Notebook 7:** install the `codeithax-jupyter` server extension into Jupyter's own
  environment. Until it is on PyPI, install it from a checkout with `pip install ./jupyter`. Notebooks are
  indexed cell by cell.
- **Coding agents:** see [MCP setup](mcp-setup.md).

## Where things are kept

Your data is in `~/.codeithax`: notes, bookmarks, test results, trust and agent policy. Set
`CODEITHAX_HOME` to keep it somewhere else. The index can always be rebuilt. Logs are in
`~/.codeithax/logs`. While the server runs, its port and token are in a discovery file
(`$XDG_RUNTIME_DIR/codeithax/server.json`, or `~/.codeithax/run/server.json`), so editors and agents find it.
