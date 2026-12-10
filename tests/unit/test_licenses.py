"""Licence policy for the web app's npm dependencies (ADR-17)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import check_licenses


def test_web_licence_policy() -> None:
    listing = {
        "MIT": [{"name": "react", "versions": ["19.3.1"]}],
        "OFL-1.1": [{"name": "@fontsource/inter", "versions": ["5.3.1"]}],
        "GPL-3.0": [{"name": "copyleft-widget", "versions": ["1.0.0"]}],
    }
    assert check_licenses.web_violations(listing) == ["copyleft-widget 1.0.0: GPL-3.0"]
