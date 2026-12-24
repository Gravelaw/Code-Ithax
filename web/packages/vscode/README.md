# Code-Ithax for VS Code

Callers, callees, tests and notes from the local Code-Ithax server, beside your code.

- **CodeLens** over each function, method, class and test: its callers, callees and linked tests, with
  failing and not-run counts.
- **Hovers** that name what a name stands for, and say when it is not sure.
- **Gutter marks** for test results, open notes and lines no test reaches.
- **The Testing view** with the tests the server found, run through the server.
- **Notes as comment threads**, pinned to their symbol as the code moves.
- **An editor panel** with the graph, the Tests screen and the Test map, and Project stats, following the
  cursor.
- **AI on your own plan**: _Explain an error_ and _Write a README draft_ use a model VS Code offers, such as
  those of your GitHub Copilot plan. VS Code asks you before the first request.
- **The Code-Ithax MCP server**, offered to VS Code's agents.

## You need the server

The extension is a client of the Code-Ithax server, which indexes your code on your own computer. Install
the `codeithax` command first (see the
[first-run guide](https://github.com/Gravelaw/Code-Ithax/blob/main/docs/guides/first-run.md)). The
extension finds the running server, or starts `codeithax serve --headless --quiet` when none is running.
Over SSH, in WSL, in a dev container or in Codespaces it runs next to the code, so install the server
there (see the [remote guide](https://github.com/Gravelaw/Code-Ithax/blob/main/docs/guides/remote.md)).

Your code stays on your computer unless you run one of the two AI commands: they send the code they name to
the model you pick. The server listens on `127.0.0.1` only and every request needs its
session token. Tests and other project code run, and AI commands work, only in folders you have trusted with `codeithax trust`.

## Settings

| Setting                      | Default         | What it does                                            |
| ---------------------------- | --------------- | ------------------------------------------------------- |
| `codeithax.server.command`   | `["codeithax"]` | The program that starts the server (user settings only) |
| `codeithax.server.start`     | `true`          | Start the server when none is running                   |
| `codeithax.codeLens.enabled` | `true`          | Show the lenses                                         |
| `codeithax.gutter.enabled`   | `true`          | Show the gutter marks                                   |
| `codeithax.mcp.enabled`      | `true`          | Offer the MCP server to VS Code's agents                |

## Licence

MIT
