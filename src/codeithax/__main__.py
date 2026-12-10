import os
import sys

# `python -m codeithax` puts the current folder first on sys.path. The server is usually started from a
# project folder, and must never import that project's files (a `json.py` there would shadow the real
# one, and Jedi loads compiled modules from this path): drop it, as `python -P` would (ADR-18).
if sys.path and not sys.flags.safe_path and sys.path[0] in ("", os.getcwd()):
    del sys.path[0]

from codeithax.cli import main

sys.exit(main())
