"""Design tokens meet the contrast rules (NFR-16)."""

from __future__ import annotations

import importlib.util
import json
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


check_tokens = _load("check_tokens")


def test_contrast_formula() -> None:
    assert round(check_tokens.contrast("#000000", "#FFFFFF"), 2) == 21.0
    assert check_tokens.contrast("#777777", "#777777") == 1.0


def test_tokens_meet_contrast_rules() -> None:
    assert check_tokens.failures(json.loads(check_tokens.TOKENS.read_text("utf-8"))) == []


def test_low_contrast_token_is_reported() -> None:
    tokens = json.loads(check_tokens.TOKENS.read_text("utf-8"))
    for t in tokens["color"]["tokens"]:
        if t["name"] == "edge":
            t["value"]["paper"] = "#C9C5BC"  # the token v1 value, about 1.6:1
        if t["name"] == "fail-soft":
            del t["value"]["ink"]
    bad = check_tokens.failures(tokens)
    assert any(b.startswith("paper: edge on ground") for b in bad)
    assert "missing ink value: fail-soft" in bad
