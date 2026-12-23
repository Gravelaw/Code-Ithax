# codeithax-jupyter

Code-Ithax in JupyterLab 4 and Notebook 7. This package holds the Jupyter server extension (ADR-65): it
finds the local Code-Ithax server through its discovery file (starting `codeithax serve --headless --quiet`
when none answers), checks its API version, and forwards `/codeithax/api/v1/*` requests from Jupyter's own
origin to it with the server's token, which never reaches the page. It also holds the JupyterLab extension
(ADR-65 addenda 2 and 3), prebuilt, so JupyterLab needs no rebuild:

- a **Code-Ithax side panel** (the graph icon on the right) whose graph and code view follows the active
  code cell while its Follow cursor is on;
- **Show in graph** on each code cell's toolbar, which opens the graph on that cell beside the notebook
  ("Open Code-Ithax" in the palette opens it on the folder);
- a small count in the prompt of each code cell with open notes, which opens the cell's notes.

Jupyter's root folder is the workspace, indexed the first time one of these views opens it. Save a
notebook for new cells to be followed.

```bash
uv tool install code-ithax       # the server it starts (the command is codeithax), in an environment of its own
pip install codeithax-jupyter    # once on PyPI; until then, from the repository root: pip install ./jupyter
jupyter lab
```

Settings (in `jupyter_server_config.py`):

- `c.CodeIthax.command = ["codeithax"]`: the program started when no server answers; `[]` never starts one.
