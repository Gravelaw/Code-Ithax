"""Fail when docs/traceability.md names a test file or test function that does not exist, or docs/product/spec.md
gives one requirement ID to two requirements."""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    bad: list[str] = []
    for ref in re.findall(r"`(tests/[^`]+)`", (ROOT / "docs" / "traceability.md").read_text("utf-8")):
        path, _, name = ref.partition("::")
        f = ROOT / path
        if not f.exists():
            bad.append(f"missing file: {path}")
        elif name and not re.search(rf"^(async )?def {re.escape(name)}\(", f.read_text("utf-8"), re.M):
            bad.append(f"missing test: {ref}")
    spec = (ROOT / "docs" / "product" / "spec.md").read_text("utf-8")
    ids = Counter(re.findall(r"^\| ([A-Z]+-\d+) \|", spec, re.M))
    bad += [f"two requirements in spec.md: {i}" for i, n in ids.items() if n > 1]
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
