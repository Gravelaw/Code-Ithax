# Code-Ithax

Local-first codebase understanding for Python, JavaScript, TypeScript and C++: a code graph you can zoom
from projects to functions, notes pinned to code, tests mapped to code, and an MCP server so coding agents
can ask the same questions. The repo to help you understand projects written by agents or insane valve
programmers.

**Status: in development, not yet released.** Indexing (Python, JavaScript, TypeScript, C++, notebooks),
the web app, tests and coverage, history, error tracing, the MCP server and the VS Code and Jupyter
extensions work; the build plan in [docs/product](docs/product/build-plan.md) tracks what is left.

```bash
uv sync
uv run codeithax doctor
uv run codeithax index path/to/project       # one-shot, prints counts
uv run codeithax serve --open path/to/project
```

Start with the [first-run guide](docs/guides/first-run.md). To use it from a coding agent (Claude Code,
VS Code, Cursor, Codex, …), see [MCP setup](docs/guides/mcp-setup.md); from a checkout:

```json
{ "mcpServers": { "code-ithax": { "command": "uv", "args": ["run", "--directory", "/path/to/Code-Ithax", "codeithax", "mcp"] } } }
```

Planning documents: [docs/product](docs/product/README.md) (spec, architecture, build plan). Design:
[design](design/README.md) (mockups and design system). Pre-development review:
[docs/reviews](docs/reviews/pre-development-assessment.md).

Contributing: read [AGENTS.md](AGENTS.md). Decisions: [docs/adr](docs/adr). Security:
[docs/security/threat-model.md](docs/security/threat-model.md).

MIT licence.
