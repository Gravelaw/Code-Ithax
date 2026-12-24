"""Check the contrast rules of design/system/tokens.json (NFR-16, WCAG 2.1 AA).

Text tokens need 4.5:1 and graphical tokens (control borders, edges, chart marks, focus ring) need
3:1 against the grounds they are drawn on, in both themes. Prints each failing pair.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENS = ROOT / "design" / "system" / "tokens.json"

# (foreground tokens, background tokens, minimum ratio)
RULES: list[tuple[tuple[str, ...], tuple[str, ...], float]] = [
    (
        ("text", "text-muted", "text-faint"),
        ("ground", "sidebar", "surface", "code-bg", "hover", "accent-soft", "fail-soft"),
        4.5,
    ),
    (
        ("accent", "pass", "fail", "warn", "edge-sure", "edge-likely", "edge-guess"),
        ("ground", "sidebar", "surface"),
        4.5,
    ),
    (("line-control", "edge"), ("ground", "sidebar", "surface"), 3.0),
    (("chart-1", "chart-2", "chart-3", "chart-4"), ("ground", "sidebar", "surface"), 3.0),
    (("focus-ring",), ("ground", "sidebar", "surface", "code-bg", "hover", "accent-soft"), 3.0),
]


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    channels = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def failures(tokens: dict[str, object]) -> list[str]:
    colour = tokens["color"]
    assert isinstance(colour, dict)
    themes = [t["id"] for t in colour["themes"]]
    values = {t["name"]: t["value"] for t in colour["tokens"]}
    bad: list[str] = []
    for fgs, bgs, minimum in RULES:
        for theme in themes:
            for fg in fgs:
                for bg in bgs:
                    if fg not in values or bg not in values:
                        bad.append(f"missing token: {fg if fg not in values else bg}")
                        continue
                    if theme not in values[fg] or theme not in values[bg]:
                        bad.append(f"missing {theme} value: {fg if theme not in values[fg] else bg}")
                        continue
                    ratio = contrast(values[fg][theme], values[bg][theme])
                    if ratio < minimum:
                        bad.append(f"{theme}: {fg} on {bg} is {ratio:.2f}:1, needs {minimum}:1")
    return sorted(set(bad))


def main() -> int:
    bad = failures(json.loads(TOKENS.read_text("utf-8")))
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
