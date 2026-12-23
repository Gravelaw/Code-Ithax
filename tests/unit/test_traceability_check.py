"""scripts/check_traceability.py: what it refuses."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_traceability.py"


def test_one_id_for_two_requirements_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = importlib.util.spec_from_file_location("scripts_check_traceability", SCRIPT)
    assert spec and spec.loader
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    (tmp_path / "docs/product").mkdir(parents=True)
    (tmp_path / "docs/traceability.md").write_text("| IDX-01 | done |\n")
    rows = "| IDX-01 | One, see IDX-02 | Must |\n| IDX-02 | Two | Must |\n"
    (tmp_path / "docs/product/spec.md").write_text(rows)
    assert check.main() == 0
    (tmp_path / "docs/product/spec.md").write_text(rows + "| IDX-02 | Three | Must |\n")
    assert check.main() == 1
    assert capsys.readouterr().err == "two requirements in spec.md: IDX-02\n"
