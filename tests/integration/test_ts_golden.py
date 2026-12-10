"""Golden graph for the small TypeScript and JavaScript fixture. Changing the expected file gets the
protected-file review (AGENTS.md): agents must not re-bless a golden to make a test pass."""

from __future__ import annotations

import json
from pathlib import Path

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store

FIXTURE = Path(__file__).parents[1] / "fixtures" / "ts_small"
EXPECTED = Path(__file__).parents[1] / "fixtures" / "ts_small.expected.json"


def test_ts_small_golden(tmp_path: Path) -> None:
    st = Store(tmp_path / "data")
    index_workspace(FIXTURE, st)
    got = sorted([list(e) for e in st.edge_snapshot()])
    expected = json.loads(EXPECTED.read_text())
    assert got == expected["edges"]
    assert st.counts()["symbols"] == expected["symbols"]
    st.close()
