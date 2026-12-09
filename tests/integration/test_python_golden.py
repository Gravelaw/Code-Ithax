"""Golden graph for the small Python fixture. Changing the expected file needs human review
(CODEOWNERS): agents must not re-bless a golden to make a test pass."""

from __future__ import annotations

import json
from pathlib import Path

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store

EXPECTED = Path(__file__).parents[1] / "fixtures" / "py_small.expected.json"


def test_py_small_golden(py_small: Path, tmp_path: Path) -> None:
    st = Store(tmp_path / "data")
    index_workspace(py_small, st)
    got = sorted([list(e) for e in st.edge_snapshot()])
    expected = json.loads(EXPECTED.read_text())
    assert got == expected["edges"]
    assert st.counts()["symbols"] == expected["symbols"]
    st.close()
