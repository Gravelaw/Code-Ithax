# MCP setup for coding agents

Code-Ithax gives agents the same index the UI uses through MCP tools. They can search symbols, find
callers and references, follow tests and coverage, read history, trace errors and export graphs.
`codeithax mcp` speaks MCP over stdio. It finds the running server through its discovery file, or
starts one in the background, so you don't need to keep `codeithax serve` open.

Install Code-Ithax first ([first run](first-run.md)) so that `codeithax` is on your PATH. If you work
from a checkout instead, use the command `uv` with the arguments
`["run", "--directory", "/path/to/Code-Ithax", "codeithax", "mcp"]` everywhere below.

Agents name a project by its absolute folder path (the `workspace` argument), or call `list_workspaces`
first. A call that names none uses the only open workspace, or else the open workspace that holds the
folder the agent started `codeithax mcp` in (your project, when the agent runs there). A folder an agent names is opened and watched. If it has never been indexed, the agent starts
that with `index_workspace` and waits on `job_status`, or you open it once with
`codeithax serve --open FOLDER`.

## Claude Code

```bash
claude mcp add --transport stdio code-ithax -- codeithax mcp
```

Add `--scope project` to write it to the project's `.mcp.json`, which is shared through git, or
`--scope user` to use it in all your projects. The default scope is this project, for you only.

## VS Code

The Code-Ithax extension registers the server with VS Code's agents for you (setting
`codeithax.mcp.enabled`). Without the extension, add it to `.vscode/mcp.json`:

```json
{
  "servers": {
    "code-ithax": { "type": "stdio", "command": "codeithax", "args": ["mcp"] }
  }
}
```

## Cursor

In `.cursor/mcp.json` (this project) or `~/.cursor/mcp.json` (every project):

```json
{
  "mcpServers": {
    "code-ithax": { "command": "codeithax", "args": ["mcp"] }
  }
}
```

## Codex

```bash
codex mcp add code-ithax -- codeithax mcp
```

or in `~/.codex/config.toml`:

```toml
[mcp_servers.code-ithax]
command = "codeithax"
args = ["mcp"]
startup_timeout_sec = 30   # the first start may index a large project
```

## Claude Desktop and other clients

Most clients take the same `mcpServers` block as Cursor in their own config file:

```json
{ "mcpServers": { "code-ithax": { "command": "codeithax", "args": ["mcp"] } } }
```

On macOS and Windows, desktop apps may not see your shell's PATH. If the server does not start, give the
full path of `codeithax` (`which codeithax` or `where codeithax`).

## What agents may do

Reading is always allowed. Five tools run code or write data, and they follow a per-folder policy:

| Tool | Default | What it does |
|---|---|---|
| `run_tests` | ask | runs tests in a trusted folder |
| `add_note` | ask | pins a note to a symbol |
| `save_summary` | ask | saves a README draft, which you then review |
| `save_explanation` | ask | saves its guesses about an error's cause, for you to check |
| `run_block` | deny | calls one function with arguments the agent chooses |

"Ask" puts an approval prompt in the Code-Ithax UI. The agent retries with the approval once you
answer. Only you can change a policy, from the command line:

```bash
codeithax policy path/to/project                      # show
codeithax policy path/to/project allow                # run_tests without asking
codeithax policy --tool add_note path/to/project deny
codeithax policy path/to/project default              # back to the default
```

Running anything also needs `codeithax trust path/to/project`.

## Asking with fewer tokens

`explore` takes a question in plain words and answers in one call: the code that matters, in reading
order, in about 2,000 tokens (set `budget` for more or less). The agent then reads any symbol whole with
`expand`, and names the code it already has in `known`, so that code is not sent twice. The other tools
are for exact follow-ups: every caller of one function, the tests to run for a change.

`concepts` lists the project's own words and what they mean, and leads from a word to its code. Words marked
draft come from docstrings; the ones you approved come first, and `explore` uses them.

Every answer is compact JSON of at most about 4,000 tokens. When a list was longer, the answer says so in
`cut`, and the agent reads on with `more`.

Some clients load the description of every tool before the first question, about 10,600 tokens for all 52.
For those, start the server with 15 tools, about 3,000 tokens:

```json
{ "mcpServers": { "code-ithax": { "command": "codeithax", "args": ["mcp", "--tools", "core"] } } }
```

## Use your agent's plan for AI features

Code-Ithax can ask a model itself when you give it an API key or a local model: run `codeithax llm setup`.
You do not need either if you pay for a coding agent such as Claude Code. Ask the agent instead, and the work
counts on your plan with it:

- "Use code-ithax to explain error ID: read get_error_context, then save the likely causes with
  save_explanation." The causes show on the **Errors** screen, under **Possible causes**.
- "Use code-ithax to write a README for the folder `src/api`: read get_summary_context, then save it with
  save_summary." The draft waits on the **Summaries** screen.

In VS Code with GitHub Copilot, two commands do the same on your Copilot plan: **Explain an error** and
**Write a README draft** (press F1 and type Code-Ithax).

Both screens have these words ready to copy, with the ID and folder filled in. Code-Ithax never sees your
sign-in to the agent.

## Good first questions

- "Use code-ithax explore: how does a request get from the route to the database?"
- "Use code-ithax: what calls `save` in this project, and which tests cover it?"
- "Show the module graph of `src/` as Mermaid." (`export_graph`)
- "This stack trace came from the test run: which recent changes are the likely cause?" (`trace_error`,
  `error_suspects`)

## Troubleshooting

- **The agent sees no tools:** run `codeithax mcp` in a terminal. It should wait silently for input, so
  press Ctrl-C to stop it. An error there is what the client sees too. Logs are in `~/.codeithax/logs`.
- **"could not start the Code-Ithax server":** run `codeithax doctor`, then `codeithax serve` by hand to
  see why.
- **Over HTTP instead of stdio:** the server also serves MCP at `http://127.0.0.1:<port>/mcp`, with the
  server's token as `Authorization: Bearer <token>`. The port and token are in the discovery file. The
  token changes on every start, so prefer stdio.
