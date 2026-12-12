# codeithax-jupyter

Code-Ithax in JupyterLab 4 and Notebook 7. This package holds the Jupyter server extension (ADR-64): it
finds the local Code-Ithax server through its discovery file (starting `codeithax serve --headless --quiet`
when none answers), checks its API version, and forwards `/codeithax/api/v1/*` requests from Jupyter's own
origin to it with the server's token, which never reaches the page. The JupyterLab frontend comes later.

```bash
pip install codeithax-jupyter    # enables itself in jupyter_server_config.d
jupyter lab
```

Settings (in `jupyter_server_config.py`):

- `c.CodeIthax.command = ["codeithax"]`: the program started when no server answers; `[]` never starts one.
