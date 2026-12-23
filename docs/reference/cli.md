<!-- Written by scripts/gen_reference.py from the code; do not edit by hand. -->

# Command line

Every command is `codeithax <command>`; `codeithax <command> --help` lists its arguments too.

## `codeithax serve`

run the local server (UI, REST, WebSocket, MCP over HTTP)

| Argument | What it does |
|---|---|
| `--port` `PORT` | port on 127.0.0.1 (default: a free one) |
| `--open` `FOLDER` | open a workspace (repeatable) |
| `--no-index` | open the --open folders without indexing them |
| `--no-watch` | do not re-index files when they are saved |
| `--no-precise` | do not upgrade Python call edges with Jedi after indexing |
| `--headless` | do not print the address to open |
| `--quiet` | log to the log folder only; without it the terminal shows warnings and errors |
| `--log-level` `LOG_LEVEL` | DEBUG, INFO, WARNING or ERROR Default: `INFO`. |

## `codeithax mcp`

MCP over stdio (proxies to the server, starting it if needed)

| Argument | What it does |
|---|---|
| `--tools` `TOOLS` | core: only the 15 tools for most work, for a client that loads every tool description at the start One of: `all`, `core`. Default: `all`. |

## `codeithax index`

index a folder once and print counts

| Argument | What it does |
|---|---|
| `folder` | the project folder |

## `codeithax rules`

check which folders use which against .codeithax/rules.json (for CI)

| Argument | What it does |
|---|---|
| `folder` | the project folder |

## `codeithax doctor`

check Python, SQLite, FTS5 and grammars

| Argument | What it does |
|---|---|
| `--json` | print the checks as JSON |

## `codeithax trust`

trust a folder so tests and builds may run its code

| Argument | What it does |
|---|---|
| `folder` | the project folder |
| `--revoke` | stop trusting the folder |
| `--status` | say whether the folder is trusted |

## `codeithax editor`

set the command that opens a file in your editor ({path}, {line}, {column})

| Argument | What it does |
|---|---|
| `action` | clear: back to the default One of: `set`, `clear`, `show`. |
| `command` … | after set: -- PROGRAM ARGS |

## `codeithax build`

set the command that builds a workspace before its C++ tests

| Argument | What it does |
|---|---|
| `action` | none: no build; clear: the default One of: `set`, `none`, `clear`, `show`. |
| `folder` | the workspace folder |
| `command` … | after set: -- PROGRAM ARGS |

## `codeithax llm`

set the LLM that writes summaries, or store an API key in the OS keychain

| Argument | What it does |
|---|---|
| `action` | setup: answer a few questions; key: read a key from standard input One of: `setup`, `set`, `clear`, `show`, `key`. |
| `--route` `ROUTE` | a provider with an API key, or a local server One of: `api_key`, `local`. |
| `--provider` `PROVIDER` | api_key: whose API One of: `anthropic`, `openai`. |
| `--model` `MODEL` | the model name the provider or server knows |
| `--base-url` `BASE_URL` | local: an OpenAI-compatible server on this machine |
| `--max-tokens` `MAX_TOKENS` | longest answer, in tokens Default: `4096`. |
| `--delete` | with key: remove the stored key |
| `--file` | with key: keep it in a user-only file, not the keychain |

## `codeithax policy`

set what agents over MCP may do in a folder: allow, ask or deny (default ask; run_block deny)

| Argument | What it does |
|---|---|
| `folder` | the project folder |
| `choice` | omit to show One of: `allow`, `ask`, `deny`, `default`. |
| `--tool` `TOOL` | the gated tool (default run_tests) One of: `run_tests`, `add_note`, `run_block`, `save_summary`, `save_explanation`. Default: `run_tests`. |
