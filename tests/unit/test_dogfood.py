"""The dogfood check (build plan principle 4): every language of the repository is read."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "dogfood.py"
_SPEC = importlib.util.spec_from_file_location("scripts_dogfood", _PATH)
assert _SPEC and _SPEC.loader
dogfood = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dogfood)


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_every_language_read_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(
        tmp_path / "p", {"a.py": "def f():\n    return 1\n", "b.cpp": "namespace n { int g() { return 1; } }\n"}
    )
    assert dogfood.main([str(root), "--langs", "py,cpp"]) == 0
    out = capsys.readouterr().out
    assert "cpp  files=    1 symbols=     3" in out  # the file, n and n::g
    assert "py   files=    1 symbols=     2" in out  # the module and f


def test_a_language_without_symbols_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _tree(tmp_path / "p", {"a.py": "def f():\n    return 1\n"})
    assert dogfood.main([str(root), "--langs", "py,cpp"]) == 1
    assert "no cpp symbols" in capsys.readouterr().err


def test_a_failed_file_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from codeithax.lang.cpp.adapter import CppAdapter

    def broken(self: object, rel: str, src: bytes) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(CppAdapter, "extract", broken)
    root = _tree(tmp_path / "p", {"a.py": "def f():\n    return 1\n", "b.cpp": "int g() { return 1; }\n"})
    assert dogfood.main([str(root), "--langs", "py"]) == 1
    assert "failed: b.cpp: the cpp adapter failed: RuntimeError: boom" in capsys.readouterr().err
