"""Explore: a question in plain words to a reading path within a token budget (NAV-05, ADR-82)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services
from codeithax.services.explore import forms, question_words, stem, tokens

SHOP = {
    "shop/orders.py": '''"""Orders and what they cost."""

from shop.mail import send_receipt
from shop.tax import add_tax


def place_order(items: list[int]) -> int:
    """Take an order: price it, then mail the receipt."""
    total = price(items)
    send_receipt(total)
    return total


def price(items: list[int]) -> int:
    return add_tax(sum(items))
''',
    "shop/tax.py": """def add_tax(amount: int) -> int:
    return amount + amount // 5
""",
    "shop/mail.py": '''def send_receipt(total: int) -> None:
    """Mail the customer a receipt."""
    print(total)
''',
    "shop/users.py": '''class UserStore:
    """Accounts."""

    def discard(self, name: str) -> None:
        """Forget an account."""


def _password_hash(text: str) -> str:
    return text[::-1]
''',
    "tests/test_orders.py": """from shop.orders import place_order


def test_place_order() -> None:
    assert place_order([10]) == 12
""",
}
ORDER, PRICE = "py:shop/orders.py:place_order", "py:shop/orders.py:price"


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def shop(tmp_path: Path, services: Services) -> str:
    root = tmp_path / "shop_project"
    for path, text in SHOP.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    return wid


def test_words_of_a_question() -> None:
    assert question_words("How does the FileWatcher re-index saved files?") == [
        "filewatcher", "file", "watch", "index", "saved"
    ]  # fmt: skip
    assert {stem(w) for w in ("resolve", "resolved", "resolver", "resolves", "resolving")} == {"resolv"}
    assert stem("running") == "run" and stem("cancelled") == stem("cancel") and stem("calls") == "call"
    assert stem("logs") == "log" and stem("class") == "class"
    assert forms("resolv") == (["resolv"], True)
    short, prefix = forms("log")
    assert not prefix and {"log", "logs", "logging"} <= set(short) and "login" not in short


def test_a_sentence_finds_the_code_and_what_joins_it(services: Services, shop: str) -> None:
    question = "How is an order placed and the receipt mailed?"
    assert services.search_symbols(shop, question)["items"] == []  # symbol search asks for every word at once
    out = services.explore(shop, question)
    ids = [s["id"] for s in out["steps"]]
    assert {ORDER, "py:shop/mail.py:send_receipt"} <= set(ids)
    assert PRICE in ids  # it has none of the words: reached through the call
    assert ids.index(ORDER) < ids.index(PRICE) < ids.index("py:shop/tax.py:add_tax")  # callers first
    assert {"src": ORDER, "dst": PRICE, "kind": "calls", "confidence": "medium"} in out["links"]
    assert ids[-1] == "py:tests/test_orders.py:test_place_order"  # how it is used, after what it does
    step = next(s for s in out["steps"] if s["id"] == ORDER)
    assert step["detail"] == "whole" and step["code"].startswith("def place_order(")


def test_another_word_for_the_same_thing(services: Services, shop: str) -> None:
    ids = [s["id"] for s in services.explore(shop, "Where do we delete an account?")["steps"]]
    assert ids[0] == "py:shop/users.py:UserStore.discard"


def test_the_answer_stays_near_its_budget_and_nothing_is_lost(tmp_path: Path, services: Services) -> None:
    root = tmp_path / "big"
    root.mkdir()
    body = "".join(f"    parcel_{i} = {i}\n" for i in range(400))
    (root / "a.py").write_text("".join(f"def ship_parcel_{n}():\n{body}\n\n" for n in range(30)))
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    for budget in (300, 1000, 4000):
        out = services.explore(wid, "how are parcels shipped", budget)
        assert out["tokens"] == tokens(out["text"]) <= budget * 1.1
    assert {s["detail"] for s in out["steps"]} == {"excerpt", "line"}
    cut = out["steps"][-1]["id"]
    whole = services.explore(wid, budget=20_000, expand=[cut])["steps"]
    assert next(s for s in whole if s["id"] == cut)["code"].count("\n") == 400


def test_known_code_is_not_sent_again(services: Services, shop: str) -> None:
    question = "How is an order placed?"
    first = services.explore(shop, question)
    again = services.explore(shop, question, known=[ORDER])
    step = next(s for s in again["steps"] if s["id"] == ORDER)
    assert step["known"] and step["code"] is None
    assert again["tokens"] < first["tokens"] and "place_order function" in again["text"]


def test_a_file_changed_since_it_was_indexed_is_marked(services: Services, shop: str, tmp_path: Path) -> None:
    file = tmp_path / "shop_project" / "shop" / "orders.py"
    file.write_text("X = 1\n" * 60 + file.read_text())
    step = next(s for s in services.explore(shop, "place order")["steps"] if s["id"] == ORDER)
    assert step["stale"] and step["code"] is None  # those lines hold something else now


def test_what_it_cannot_answer(services: Services, shop: str) -> None:
    out = services.explore(shop, "quantum zebra order")
    assert out["missing"] == ["quantum", "zebra"] and "No match for: quantum, zebra" in out["text"]
    none = services.explore(shop, "quantum zebra")
    assert none["steps"] == [] and "Nothing in the index matches" in none["text"]
    for bad in ({}, {"question": "x" * 2001}, {"expand": ["py:shop/orders.py:nope"]}, {"expand": ["not an id"]}):
        with pytest.raises(CodeIthaxError):
            services.explore(shop, **bad)  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_agents_get_the_text(services: Services, shop: str) -> None:
    mcp = build_mcp(LocalBackend(services))
    res = await mcp.call_tool("explore", {"workspace": shop, "question": "How is an order placed?", "budget": 800})
    text = res.content[0].text  # type: ignore[union-attr]
    assert text == services.explore(shop, "How is an order placed?", 800)["text"]
    assert "## py:shop/orders.py:" in text and '"steps"' not in text
