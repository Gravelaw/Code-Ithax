# First run

This guide takes you from nothing to a graph of your project in a few minutes. Code-Ithax runs on your
machine only: the server listens on `127.0.0.1`, and nothing about your code leaves it unless you set up
an LLM provider and ask for a summary.

## 1. Install

You need **uv** ([install guide](https://docs.astral.sh/uv/getting-started/installation/)). It brings
Python 3.12 or newer with SQLite 3.43 or newer; another Python works if it has both, and `codeithax doctor`
checks. Then:

```bash
uv tool install code-ithax                 # or: pipx install code-ithax
codeithax doctor
```

The package on PyPI is `code-ithax`; the command it puts on your PATH is `codeithax`. If the shell does not
find it, run `uv tool update-shell` and open a new terminal. To run it once without installing, use
`uvx --from code-ithax codeithax doctor`.

To update: `uv tool upgrade code-ithax`.

If you installed Code-Ithax before 0.1.0 (from a clone, when the package was still called `codeithax`),
remove that install first, or uv refuses because the `codeithax` command already exists:

```bash
uv tool uninstall codeithax
uv tool install code-ithax
```

### Build from a clone

For the newest code on `main`, build the wheel yourself. You also need:

- **git 2.42 or newer.** The repository uses SHA-256 object IDs, which older git cannot clone. Check with
  `git --version`.
- **Node.js 22 (22.22.2 or newer) or 24**, to build the web app, for example with
  [nvm](https://github.com/nvm-sh/nvm): `nvm install 22`.
- **pnpm 10**: Node 22 and 24 bring corepack, so run `corepack enable pnpm` once. Node 25 and newer have no
  corepack: run `npm install -g pnpm@10` there. Corepack downloads pnpm from the npm registry the first
  time; where it cannot (a proxy that re-signs TLS gives a certificate error), install pnpm the same way,
  or point `NODE_EXTRA_CA_CERTS` at the proxy's
  certificate. The build uses any pnpm 10 it finds on `PATH` (or the one `PNPM` names) when corepack's
  cannot start.
- On Windows, a bash shell for the build script (Git Bash or WSL).

```bash
git clone https://github.com/Gravelaw/Code-Ithax.git
cd Code-Ithax
scripts/build_release.sh                   # web app, then the wheel and sdist in dist/
uv tool install --force dist/code_ithax-*.whl
```

`build_release.sh` stops at once and says what to install if uv, Node or pnpm is missing or too old.
`--force` replaces an install from PyPI or an earlier build.

`uv tool install git+https://github.com/Gravelaw/Code-Ithax` does not work: uv's git fetch speaks SHA-1
only and fails with "mismatched algorithms". Clone with git instead.

To update, pull and build again, then reinstall:

```bash
git pull
scripts/build_release.sh
uv tool install --force dist/code_ithax-*.whl
```

Each release also attaches the wheel, with the web app built in, to its
[GitHub release](https://github.com/Gravelaw/Code-Ithax/releases): `uv tool install ./code_ithax-<version>-py3-none-any.whl`.

### Working on Code-Ithax itself

In a clone, `uv sync` sets up a development environment. Put `uv run` in front of every command below.
The server then serves the web app only after `scripts/check_web.sh build` has built it.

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

A project with layers can say which folders may use which: Project stats, "Folder rules". The rules are in
`.codeithax/rules.json`, so commit that file to share them. `codeithax rules path/to/project` prints what breaks them
and ends with an error, so a CI job can run it.

## 3. Find your way around

New here? The app offers a five-step tutorial on a sample project the first time you open it, and **Help** in the top
bar starts it again. The sample is copied to `~/.codeithax/sample/tinyshop`, so you can change it freely.
The written [tutorial](tutorial.md) goes further: tests, an error's trace and a change.
In the app, point at a screen's name to see what it is for, press the **?** beside a title for the words on that
screen, or open **Help** in the top bar for all of them.

- **Find code** takes a description in plain words and lists the code to read, in order. It does not write an
  explanation. It also lists the project's own words with what they mean; approve or correct them, and searches
  use them.
- **Overview** shows folders, files or module clusters and how they depend on each other. Click a
  box to see its files or code, what it uses and what uses it, on the right. Double-click a folder to zoom in.
- **Explorer** has the file tree and a search that finds functions, classes, methods and variables by
  name or docstring words. Pick a symbol to read its code; click a name in it to go to that one. **Graph**
  draws its callers, callees, references and tests, one to three steps away.
- The **inspector** beside it lists the symbol's references, call tree, relations, tests, notes and
  history, and its Run tab calls the function with inputs you choose.
- **Flows**, **Tests**, **Changes** (what you changed, and what it affects), **Errors** and **Project stats**
  each have a screen of their own.

Some links are less sure than others. A link with no label is sure: the code says so directly, or a closer
check confirmed it. **Likely** means the name was followed through the file's imports. **A guess** means only
the name matched. Use the How sure filter (under **Options**, then **Filters**) to hide guesses. For Python,
Jedi checks calls after each index pass. Calls that Jedi does not confirm are hidden unless you turn on
"Show calls that are not confirmed". Agents and the command line see the same levels as high, medium and low.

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
  Until it is on the Marketplace, download `codeithax.vsix` from the `codeithax-vsix` artifact of a CI
  run on GitHub (the run's Summary page), or build it from the clone, and install it with **Install from
  VSIX…** in the Extensions view's `…` menu (in a WSL or SSH window it installs on that side) or:

  ```bash
  cd web && pnpm install && pnpm tokens && pnpm api
  pnpm --filter codeithax build && pnpm --filter codeithax package
  code --install-extension packages/vscode/codeithax.vsix
  ```
- **JupyterLab and Notebook 7:** install the `codeithax-jupyter` server extension into Jupyter's own
  environment. Until it is on PyPI, install it from the clone with `pip install ./jupyter`. Notebooks are
  indexed cell by cell.
- **Coding agents:** see [MCP setup](mcp-setup.md).

## Where things are kept

Your data is in `~/.codeithax`: notes, bookmarks, test results, trust and agent policy. Set
`CODEITHAX_HOME` to keep it somewhere else. The index can always be rebuilt. Logs are in
`~/.codeithax/logs`. While the server runs, its port and token are in a discovery file
(`$XDG_RUNTIME_DIR/codeithax/server.json`, or `~/.codeithax/run/server.json`), so editors and agents find it.
