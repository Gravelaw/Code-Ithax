# Code-Ithax

**See how a codebase fits together, on your own machine.** Code-Ithax indexes Python, JavaScript,
TypeScript and C++ (notebooks too) into a code graph you can zoom from the whole project down to one
function. It shows who calls what, which tests reach which code, what changed and where an error came
from, and it answers the same questions for coding agents over MCP. It is for projects written by agents,
or by insane Valve programmers.

![The Explorer: a function with its callers on the left, what it calls on the right, and its code in the inspector](docs/media/explorer.png)

> **Status: in development, not yet released.** Everything below works from a clone today. There is no
> PyPI package or published release yet; the [build plan](docs/product/build-plan.md) tracks what is left.

## What it does

- **Ask in plain words.** Ask answers "How is a job cancelled?" with the code to read, in order, and explains
  the words the project uses for its own things. It needs no model.
- **A map of the project.** Overview shows folders, files or module clusters and which ones use which.
  Click a folder to zoom in.
- **One symbol at a time.** Explorer finds any function, class, method or variable by name or docstring
  words, and draws its focus graph: callers, callees, references and tests, one to three steps away. The
  inspector beside it has the code, relations, tests, notes and history.
- **Edges you can trust.** Every edge says how sure it is: *high* when the code says so directly,
  *medium* when a name was resolved through imports, *low* when only the name matched. For Python, Jedi
  re-checks calls after each index; edges it does not confirm are hidden unless you ask for them.
- **Tests mapped to code.** It discovers and runs pytest, Vitest, Jest, Mocha, GoogleTest, Catch2 and
  CTest, records coverage, and shows which tests reach a function and which lines nothing tests.
- **Changes, impact and errors.** See what changed in the working tree or in history at the symbol
  level, what a change could break, and paste a traceback to see the suspects along its path.
- **Flows.** Start from an entry point (a route, a CLI command, a handler) and follow what it calls.
- **Notes pinned to code.** Notes and bookmarks stay attached to their symbol as the code moves.
- **Run a function.** The Run tab calls a single function with inputs you choose.
- **Agents get the same index.** `codeithax mcp` gives Claude Code, VS Code, Cursor, Codex and other MCP
  clients 49 tools: search symbols, find callers and references, tests and coverage, history, impact,
  error tracing, graph export and more.
- **In your editor and notebooks.** A VS Code extension adds CodeLens, hovers, gutter marks, the Testing
  view and notes as comment threads; a Jupyter server extension indexes notebooks cell by cell.

## Private by default

Code-Ithax runs entirely on your computer. The server listens on `127.0.0.1` only and every request needs
its session token. Your project's code runs (tests, builds, the Run tab) only in folders you have trusted
with `codeithax trust`, and agents get only what `codeithax policy` allows. Code goes to a language model
only when you ask for it (a summary, an error explanation or call suggestions), through the provider you
set with `codeithax llm` (your ChatGPT plan, an API key or a local model), with secrets redacted first. See the [threat model](docs/security/threat-model.md).

## Quick start

You need [uv](https://docs.astral.sh/uv/), git 2.42 or newer (the repository uses SHA-256 object IDs),
Node.js 22 (22.22.2 or newer) or 24 and pnpm 10 (`corepack enable pnpm`, or `npm install -g pnpm@10` where
Node has no corepack, as from Node 25). On Windows, use Git Bash or WSL.

```bash
git clone https://github.com/Gravelaw/Code-Ithax.git
cd Code-Ithax
scripts/build_release.sh                     # builds the web app, then the wheel in dist/
uv tool install dist/codeithax-*.whl
codeithax doctor                             # every line should start with [ok ]
codeithax serve --open path/to/project
```

Open the address it prints (`http://127.0.0.1:…/launch?token=…`). Indexing starts at once, and saved
files are indexed again as you work. To let Code-Ithax run your tests, trust the folder first:

```bash
codeithax trust path/to/project
```

`uv tool install git+https://…` does not work, because uv's git fetch cannot read a SHA-256 repository:
clone with git instead. The [first-run guide](docs/guides/first-run.md) covers updating, the editor
command, C++ build settings and where your data is kept.

**New to Code-Ithax?** The [tutorial](docs/guides/tutorial.md) walks you through a small sample project in
about 20 minutes: the project map, a function's callers, running tests, tracing an error, notes, and what
a change affects.

## Use it from a coding agent

With `codeithax` on your PATH, for example in Claude Code:

```bash
claude mcp add --transport stdio code-ithax -- codeithax mcp
```

`codeithax mcp` finds the running server or starts one in the background. [MCP setup](docs/guides/mcp-setup.md)
has the configuration for VS Code, Cursor and Codex, and how to run it straight from a checkout.

## Documentation

| | |
|---|---|
| [First run](docs/guides/first-run.md) | install, open a project, find your way around |
| [Tutorial](docs/guides/tutorial.md) | a 20-minute walk through a sample project, step by step |
| [MCP setup](docs/guides/mcp-setup.md) | connect Claude Code, VS Code, Cursor, Codex and other agents |
| [Command line](docs/reference/cli.md), [MCP tools](docs/reference/mcp-tools.md), [REST API](docs/reference/rest-api.md) | every command, tool and route, generated from the code |
| [Specification](docs/product/spec.md), [architecture](docs/product/architecture.md), [decisions](docs/adr) | what it does and why |
| [Build plan](docs/product/build-plan.md), [traceability](docs/traceability.md) | what is done, what is next |
| [Design](design/README.md) | mockups and the design system |
| [Security](docs/security/threat-model.md) | threat model and the December 2026 security review |

`scripts/build_docs.sh` builds all of this into a docs site in `site/`; the one published from `main` is at
<https://gravelaw.github.io/Code-Ithax/>.

## Contributing

Code-Ithax is built mostly by AI agents, in phases with gates, and every pull request gets a review.
Read [AGENTS.md](AGENTS.md) first: it has the work loop, the layering rules and the review rules. To work
on Code-Ithax itself, run `uv sync` and put `uv run` in front of each command; `scripts/check.sh` runs the
checks CI runs, and `scripts/check_web.sh` does the same for `web/`.

```bash
uv sync
scripts/check.sh
uv run codeithax serve --open path/to/project   # after scripts/check_web.sh build
```

## Licence

MIT. See [LICENSE](LICENSE).
