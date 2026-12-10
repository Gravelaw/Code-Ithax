# Code-Ithax

Local-first codebase understanding for Python, JavaScript, TypeScript and C++: a code graph you can zoom
from projects to functions, notes pinned to code, tests mapped to code, and an MCP server so coding agents
can ask the same questions. The repo to help you understand projects written by agents or insane valve
programmers.

**Status: Phase 0 (foundations).** Python structural indexing, the store, the local server (REST,
WebSocket, MCP over HTTP and stdio) and the CLI work. The UI starts in Phase 2.

```bash
uv sync
uv run codeithax doctor
uv run codeithax index path/to/project       # one-shot, prints counts
uv run codeithax serve --open path/to/project
```

Use it from an MCP client (Claude Code, Cursor, …):

```json
{ "mcpServers": { "code-ithax": { "command": "uv", "args": ["run", "codeithax", "mcp"] } } }
```

Planning documents: [docs/product](docs/product/README.md) (spec, architecture, build plan). Design:
[design](design/README.md) (mockups and design system). Pre-development review:
[docs/reviews](docs/reviews/pre-development-assessment.md).

Contributing: read [AGENTS.md](AGENTS.md). Decisions: [docs/adr](docs/adr). Security:
[docs/security/threat-model.md](docs/security/threat-model.md).

MIT licence.
