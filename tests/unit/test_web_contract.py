"""Names the web client hard-codes match the server's (VIEW-05)."""

from __future__ import annotations

import re
from pathlib import Path

from codeithax.core.models import SymbolKind

VIEWS = Path(__file__).parents[2] / "web" / "packages" / "ui-core" / "src" / "views"


def test_the_filter_bar_lists_every_symbol_kind() -> None:
    """The Symbols filter builds `symbol_kinds` from INDEX_SYMBOL_KINDS; a kind missing there would be
    dropped from every filtered list, and an unknown one makes the server answer 400."""
    source = (VIEWS / "explorer" / "FocusFilters.tsx").read_text(encoding="utf-8")
    block = re.search(r"export const INDEX_SYMBOL_KINDS = \[(.*?)\]", source, re.S)
    assert block, "INDEX_SYMBOL_KINDS not found in FocusFilters.tsx"
    web = re.findall(r'"([a-z_]+)"', block.group(1))
    assert sorted(web) == sorted(k.name.lower() for k in SymbolKind)
