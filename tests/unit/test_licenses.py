"""Licence policy for the web app's npm dependencies (ADR-17)."""

from __future__ import annotations

import importlib.util
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import ModuleType

import pytest


def _load(name: str) -> ModuleType:
    """Import scripts/<name>.py without adding scripts/ to sys.path for the whole session."""
    path = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_licenses = _load("check_licenses")


def test_web_licence_policy() -> None:
    listing = {
        "MIT": [{"name": "react", "versions": ["19.3.1"]}],
        "OFL-1.1": [{"name": "@fontsource/inter", "versions": ["5.3.1"]}],
        "GPL-3.0": [{"name": "copyleft-widget", "versions": ["1.0.0"]}],
    }
    assert check_licenses.web_violations(listing) == ["copyleft-widget 1.0.0: GPL-3.0"]


def test_the_python_licence_check_covers_what_we_publish() -> None:
    # The PyPI names: a wrong one must fail, not give an empty closure that lets any licence through.
    shipped = check_licenses.runtime_closure()
    assert {"fastapi", "tree-sitter", "mcp"} <= shipped
    assert check_licenses.runtime_closure("codeithax-jupyter")
    with pytest.raises(PackageNotFoundError):
        check_licenses.runtime_closure("codeithax")
