"""The tutorial's sample project (examples/tinyshop) still shows what docs/guides/tutorial.md says it shows."""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.services.core import Services

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "tinyshop"
TUTORIAL = ROOT / "docs" / "guides" / "tutorial.md"
IN_APP = ROOT / "web" / "packages" / "app" / "src" / "shell" / "tutorial.ts"

TRACE = """\
Traceback (most recent call last):
  File "tinyshop/__main__.py", line 3, in <module>
    raise SystemExit(main())
  File "tinyshop/cli.py", line 25, in main
    print(format_receipt(cart, code))
  File "tinyshop/receipt.py", line 12, in format_receipt
    lines.append(f"{'total':<12} {cart.total(code):6.2f}")
  File "tinyshop/cart.py", line 25, in total
    return apply_discount(self.subtotal(), code)
  File "tinyshop/prices.py", line 15, in apply_discount
    rate = DISCOUNTS[code]
KeyError: 'SAVE5'
"""


@pytest.fixture
def shop(tmp_path: Path) -> Iterator[tuple[Services, str]]:
    root = tmp_path / "tinyshop"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".venv", "__pycache__", "uv.lock"))
    s = Services(workers=1, watch=False)
    try:
        wid = str(s.open_workspace(root)["id"])
        job = s.start_index(wid)["job_id"]
        s.jobs.wait(job, timeout=120)
        assert s.job_status(wid, job)["state"] == "done"
        yield s, wid
    finally:
        s.close()


def _names(edges: dict[str, object]) -> set[str]:
    items = edges["items"]
    assert isinstance(items, list)
    return {str(e["other_name"]) for e in items}


def test_the_tutorial_steps_hold_on_the_sample_project(shop: tuple[Services, str]) -> None:
    s, wid = shop
    total = "py:tinyshop/cart.py:Cart.total"
    discount = "py:tinyshop/prices.py:apply_discount"

    # Step 3: Start here follows the README to the command line, then the cart.
    assert [step["path"] for step in s.start_here(wid)["steps"]] == ["tinyshop/cli.py", "tinyshop/cart.py"]

    # Step 4: searching "total" finds Cart.total; its callers and callees are the ones the guide names.
    assert total in {r["id"] for r in s.search_symbols(wid, "total")["items"]}
    assert _names(s.symbol_edges(wid, total, "in")) == {"format_receipt", "test_total_no_code"}
    assert _names(s.symbol_edges(wid, total, "out")) == {"subtotal", "apply_discount"}

    # Step 6: the KeyError's top suspect is apply_discount.
    err = s.trace_error(wid, TRACE)
    assert err["suspects"][0]["symbol_id"] == discount

    # Step 8: apply_discount is reached through total, then format_receipt, then main.
    callers = s.impact(wid, symbol_id=discount, depth=3)["affected"]
    assert {"total", "format_receipt", "main"} <= {c["name"] for c in callers}


def test_the_tutorial_names_the_sample_project_folder() -> None:
    assert "examples/tinyshop" in TUTORIAL.read_text("utf-8")
    assert (EXAMPLE / "README.md").is_file() and (EXAMPLE / "tests").is_dir()


def test_the_in_app_tutorial_steps_hold_on_the_sample_project(shop: tuple[Services, str]) -> None:
    s, wid = shop
    named = dict(re.findall(r'^const (\w+) = "(py:[^"]+)";', IN_APP.read_text("utf-8"), re.M))
    assert set(named) == {"TOTAL", "RECEIPT", "START"}
    total, receipt, start = named["TOTAL"], named["RECEIPT"], named["START"]

    assert total in {r["id"] for r in s.search_symbols(wid, "total")["items"]}  # step 2 types it
    callers = {e["other_id"] for e in s.symbol_edges(wid, total, "in")["items"]}
    assert receipt in callers  # step 3 clicks it under Called by
    assert start in {e["id"] for e in s.entry_points(wid)["entries"]}  # step 4 picks it
