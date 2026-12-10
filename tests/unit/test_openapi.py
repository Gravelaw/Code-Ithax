"""The committed OpenAPI schema matches the API, so the generated web client is current."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import export_openapi  # noqa: E402


def test_committed_openapi_schema_is_current() -> None:
    committed = export_openapi.TARGET.read_text("utf-8")
    assert committed == export_openapi.render(), "run: uv run python scripts/export_openapi.py"
