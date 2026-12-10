"""The committed OpenAPI schema matches the API, so the generated web client is current."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType


def _load(name: str) -> ModuleType:
    """Import scripts/<name>.py without adding scripts/ to sys.path for the whole session."""
    path = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


export_openapi = _load("export_openapi")


def test_committed_openapi_schema_is_current() -> None:
    committed = export_openapi.TARGET.read_text("utf-8")
    assert committed == export_openapi.render(), "run: uv run python scripts/export_openapi.py"
