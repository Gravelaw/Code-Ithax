"""The in-app tutorial's sample project (NAV-08, ADR-99)."""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.core.errors import CodeIthaxError
from codeithax.services import sample
from codeithax.services.core import Services

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def own_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODEITHAX_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def test_the_sample_is_copied_once_and_edits_stay(own_home: Path) -> None:
    root = sample.own_copy()
    assert root == own_home / "sample" / "tinyshop"
    assert (root / "tinyshop" / "cart.py").read_bytes() == (
        ROOT / "examples" / "tinyshop" / "tinyshop" / "cart.py"
    ).read_bytes()
    (root / "tinyshop" / "cart.py").write_text("x = 1\n", encoding="utf-8")
    assert sample.own_copy() == root
    assert (root / "tinyshop" / "cart.py").read_text(encoding="utf-8") == "x = 1\n"
    assert [p.name for p in root.parent.iterdir()] == ["tinyshop"]  # nothing left of the copying


def test_an_install_without_the_sample_says_so(monkeypatch: pytest.MonkeyPatch, own_home: Path) -> None:
    monkeypatch.setattr(sample, "_PACKAGE", own_home / "a" / "b" / "c")
    with pytest.raises(CodeIthaxError, match="no sample project"):
        sample.own_copy()


def test_opening_the_sample_indexes_it_and_does_not_trust_it() -> None:
    services = Services(workers=1, watch=False)
    try:
        app = create_app(services, "t", 8765)
        with TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer t"}) as http:
            first = http.post("/api/v1/sample")
            assert first.status_code == 200, first.text
            ws = first.json()
            assert (ws["name"], ws["trusted"]) == ("tinyshop", False)
            for job in services.workspaces.get(ws["id"]).store.list_jobs():
                services.jobs.wait(job.id, timeout=60)
            assert http.get(f"/api/v1/ws/{ws['id']}").json()["counts"]["files"] == 8
            assert http.post("/api/v1/sample").json()["id"] == ws["id"]  # opened again, not a second one
    finally:
        services.close()


def test_the_wheel_carries_the_sample_and_no_leftovers(tmp_path: Path) -> None:
    built = subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as z:
        names = {n.removeprefix("codeithax/sample/") for n in z.namelist() if n.startswith("codeithax/sample/")}
    assert {"tinyshop/README.md", "tinyshop/tinyshop/cart.py", "tinyshop/tests/test_cart.py"} <= names
    assert not any("/." in n or "__pycache__" in n for n in names)
