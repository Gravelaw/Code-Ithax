# Code-Ithax

Code-Ithax helps you understand a codebase, on your own machine. It indexes Python, JavaScript,
TypeScript and C++ (and notebooks) into a code graph you can zoom from projects down to functions, pins
notes to code, maps tests to the code they reach, traces errors to their causes, and answers the same
questions for coding agents over MCP.

Nothing leaves your machine unless you ask for it: the server listens on 127.0.0.1 only, every call
needs the session token, and project code runs only in folders you trust (`codeithax trust`). Code goes
to a language model only when you start a summary, an error explanation or a call suggestion, through
the route you set with `codeithax llm`, with secrets redacted first.

## Start here

- [First run](guides/first-run.md): install, open a project, find your way around.
- [Tutorial](guides/tutorial.md): a 20-minute walk through a sample project: the map, a function's
  callers, tests, an error, a note and the impact of a change.
- [Agents (MCP setup)](guides/mcp-setup.md): use Code-Ithax from Claude Code, VS Code, Cursor, Codex and
  other MCP clients.
- [Command line](reference/cli.md), [MCP tools](reference/mcp-tools.md) and [REST API](reference/rest-api.md):
  every command, tool and route, written from the code.

## How it is built

The [specification](product/spec.md), [architecture](product/architecture.md) and
[decisions](adr/0013-phase-0-foundation-decisions.md) describe what Code-Ithax does and why; the
[build plan](product/build-plan.md) tracks what is left. The [threat model](security/threat-model.md) and
the [December 2026 security review](security/review-2026-12.md) cover how it keeps your code and machine
safe.

Code-Ithax is MIT-licensed. It is in development and not yet released; see the
[repository](https://github.com/Gravelaw/Code-Ithax) to build it from source.
