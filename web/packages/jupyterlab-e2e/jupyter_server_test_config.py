"""JupyterLab for the end-to-end tests (Galata): the server extension on, this repository's built
JupyterLab extension loaded, and Code-Ithax started by the server extension in a home and runtime folder
of its own, never the person's. Galata's settings turn Jupyter's sign-in off: test use only."""

import os
import sys
import tempfile
from pathlib import Path

from jupyterlab.galata import configure_jupyter_server

configure_jupyter_server(c)  # type: ignore[name-defined]  # noqa: F821

repo = Path(__file__).resolve().parents[3]
built = repo / "jupyter" / "src" / "codeithax_jupyter" / "labextension"
if not (built / "package.json").is_file():
    sys.exit("Build the JupyterLab extension first: pnpm --filter @codeithax/jupyterlab-extension build")
extensions = Path(tempfile.mkdtemp(prefix="codeithax-labext-"))
(extensions / "@codeithax").mkdir()
(extensions / "@codeithax" / "jupyterlab-extension").symlink_to(built)
c.LabServerApp.extra_labextensions_path = [c.LabServerApp.extra_labextensions_path, str(extensions)]  # noqa: F821
c.ServerApp.jpserver_extensions = {"codeithax_jupyter": True}  # noqa: F821

# The Code-Ithax server the extension starts: its own state and discovery file, and the one in this
# repository's environment.
home = Path(tempfile.mkdtemp(prefix="codeithax-home-"))
os.environ["CODEITHAX_HOME"] = str(home)
os.environ["XDG_RUNTIME_DIR"] = str(Path(tempfile.mkdtemp(prefix="codeithax-run-")))
c.CodeIthax.command = [str(Path(sys.executable).parent / "codeithax")]  # noqa: F821
if hasattr(os, "geteuid") and os.geteuid() == 0:
    c.ServerApp.allow_root = True  # containers that run as root (CI images, dev containers)  # noqa: F821
