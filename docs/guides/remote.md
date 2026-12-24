# Remote setups

Code-Ithax runs next to the code. In VS Code over SSH, in WSL, in a dev container and in GitHub Codespaces,
the extension runs on the machine that holds the folder (its `extensionKind` is `workspace`). It finds or
starts `codeithax serve` there and talks to it on that machine's `127.0.0.1`. The editor panel reaches the
server only through the extension, so no port has to be forwarded for the extension, its CodeLens, gutter
marks, Testing view, notes or panel (ADR-60).

## What to install where

| Setup | Install Code-Ithax on | Extension runs on |
| --- | --- | --- |
| Remote - SSH | the SSH host | the SSH host |
| WSL | the WSL distribution, not Windows | WSL |
| Dev container | the container (for example in its `postCreateCommand`) | the container |
| GitHub Codespaces | the codespace (for example in `.devcontainer/devcontainer.json`) | the codespace |
| JupyterLab on a remote server | the machine Jupyter runs on, in Jupyter's environment | the browser (it calls Jupyter only) |

Set `codeithax.server.command` in the **remote** settings (Remote [SSH: host] or the container's), because
the setting is machine-scoped: a path on your laptop means nothing on the SSH host.

## The browser app over a remote

The browser app (`codeithax serve --open .`) accepts only requests whose `Host` is `127.0.0.1`, `localhost`
or `[::1]` with the server's own port (ADR-18). So:

- **SSH**: forward the same port number, for example `codeithax serve --port 8765 --open .` on the host and
  `ssh -L 8765:127.0.0.1:8765 host` on your laptop, then open the printed address.
- **VS Code port forwarding** (desktop): works when VS Code forwards to the same local port. If it picks
  another port, the server refuses the page; forward the port again with the same number.
- **Codespaces in a web browser** and other forwarding through a public host name (`*.app.github.dev`):
  refused on purpose. The server never answers a host name other than the loopback ones. Use the editor
  panel there, or a desktop VS Code connected to the codespace.

## What has been checked

VS Code's remote extension host, the same one SSH, WSL, containers and Codespaces use, was checked with
`code serve-web` (VS Code 1.150, December 2026): the extension started the server on the remote, showed
CodeLens, opened the panel on the symbol at the cursor, and listed and ran the tests in the Testing view.
VS Code asks to trust the folder before it runs tests, as it does for any test extension. Real SSH, WSL
and Codespaces hosts have not been checked yet: use the check and the checklist below, and add a line here for each
machine that passed both.

## Check a machine

`scripts/check_remote.py` checks the part that needs no editor. It is one file that needs only Python 3.10 or
newer, so copy it to the machine that holds the code, and run it there after installing Code-Ithax:

```bash
python3 check_remote.py                              # in WSL, on the SSH host, in the container or codespace
python3 check_remote.py --folder /mnt/c/Users/me     # also: a place whose saves may not be noticed
uv run --python 3.12 check_remote.py                 # where python3 is older
```

It starts a server on a small project of its own, and stops it again. It does not touch your settings, your
projects or a server that runs already. It checks that the server starts, indexes, notices a saved file, and answers nobody
without its token or under another host name. Every line should start with `[ok]`. The output names the kind of
machine but holds no path or host name, so you can paste it into an issue.

## Checklist for the editor

The automated end-to-end tests (`scripts/check_e2e.sh`) run VS Code and JupyterLab on one machine. For a
remote setup, check these by hand on a small Python project with one test:

1. Open a Python file. The status bar shows Code-Ithax connected, and `server.json` exists on the remote
   (`$XDG_RUNTIME_DIR/codeithax/` or `~/.codeithax/run/`), not on your laptop.
2. CodeLens above a function counts its callers and callees; a hover names what the name under the cursor stands
   for, and says when it is not sure.
3. Trust the folder (`codeithax trust <folder>` on the remote). Refresh in the Testing view lists the test,
   and running it reports a result; the lens above the tested function then shows it.
4. **Code-Ithax: Show in graph** opens the panel on the function under the cursor and follows the cursor.
5. Reload the window: the extension connects to the same server instead of starting a second one.
6. For JupyterLab on a remote server: open a notebook, open the Code-Ithax side panel, and check that it
   follows the active cell.
