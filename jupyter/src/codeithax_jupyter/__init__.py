"""Code-Ithax's Jupyter server extension (NB-04's server part, ADR-65)."""

from __future__ import annotations

from typing import Any

from codeithax_jupyter.handlers import setup_handlers

__version__ = "0.0.1"


def _jupyter_server_extension_points() -> list[dict[str, str]]:
    return [{"module": "codeithax_jupyter"}]


def _jupyter_labextension_paths() -> list[dict[str, str]]:
    """The JupyterLab extension, built into the package (for `jupyter labextension develop`); the wheel
    also installs it under ``share/jupyter/labextensions``."""
    return [{"src": "labextension", "dest": "@codeithax/jupyterlab-extension"}]


def _load_jupyter_server_extension(server_app: Any) -> None:
    setup_handlers(server_app)
