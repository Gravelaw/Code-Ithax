# Code-Ithax

Local-first codebase understanding for Python, JavaScript, TypeScript and C++: a code graph you can zoom
from projects to functions, notes pinned to code, tests mapped to code, and an MCP server so coding agents
can ask the same questions. The repo to help you understand projects written by agents or insane valve
programmers.

**Status: in development, not yet released.** Indexing (Python, JavaScript, TypeScript, C++, notebooks),
the web app, tests and coverage, history, error tracing, the MCP server and the VS Code and Jupyter
extensions work; the build plan in [docs/product](docs/product/build-plan.md) tracks what is left.

## Install

Code-Ithax is not on PyPI yet, so `uv tool install codeithax` and `pipx install codeithax` come later.
Today, build it from a clone. You need [uv](https://docs.astral.sh/uv/), git 2.42 or newer (the
repository uses SHA-256 object IDs), Node.js 22.22.2 or newer and pnpm (`corepack enable pnpm`):

```bash
git clone https://github.com/Gravelaw/Code-Ithax.git
cd Code-Ithax
scripts/build_release.sh                     # web app, then the wheel in dist/
uv tool install dist/codeithax-*.whl
codeithax doctor
codeithax serve --open path/to/project
```

`uv tool install git+https://…` does not work, because uv's git fetch cannot read a SHA-256 repository.
Once a [GitHub release](https://github.com/Gravelaw/Code-Ithax/releases) is published, installing its
wheel needs only uv. To work on Code-Ithax itself, run `uv sync` and put `uv run` in front of each command.

Start with the [first-run guide](docs/guides/first-run.md), which has the details. To use it from a coding agent (Claude Code,
VS Code, Cursor, Codex, …), see [MCP setup](docs/guides/mcp-setup.md); from a checkout:

```json
{ "mcpServers": { "code-ithax": { "command": "uv", "args": ["run", "--directory", "/path/to/Code-Ithax", "codeithax", "mcp"] } } }
```

Planning documents: [docs/product](docs/product/README.md) (spec, architecture, build plan). Design:
[design](design/README.md) (mockups and design system). Pre-development review:
[docs/reviews](docs/reviews/pre-development-assessment.md).

Docs site: <https://gravelaw.github.io/Code-Ithax/>, published from `main`. `scripts/build_docs.sh` builds it
into `site/` from [docs](docs/index.md), with the command line, MCP tools and REST API
[reference](docs/reference/cli.md) written from the code.

Contributing: read [AGENTS.md](AGENTS.md). Decisions: [docs/adr](docs/adr). Security:
[docs/security/threat-model.md](docs/security/threat-model.md).

MIT licence.
