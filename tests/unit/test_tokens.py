"""Design tokens meet the contrast rules (NFR-16)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_tokens  # noqa: E402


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
    bad = check_tokens.failures(tokens)
    assert any(b.startswith("paper: edge on ground") for b in bad)
