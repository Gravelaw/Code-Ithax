"""Explore: a question in plain words to a reading path within a token budget (NAV-05, ADR-82)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services
from codeithax.services.explore import _is, forms, question_words, stem, tokens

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


def project(services: Services, root: Path, files: dict[str, str]) -> str:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    return wid


def test_words_of_a_question() -> None:
    assert question_words("How does the FileWatcher re-index saved files?") == [
        "filewatcher", "file", "watch", "index", "save"
    ]  # fmt: skip
    assert {stem(w) for w in ("resolve", "resolved", "resolver", "resolves", "resolving")} == {"resolv"}
    assert stem("running") == "run" and stem("cancelled") == stem("cancel") and stem("calls") == "call"
    assert stem("logs") == "log" and stem("class") == "class"
    assert forms("resolv") == (["resolv"], True)
    short, prefix = forms("log")
    assert not prefix and {"log", "logs", "logging"} <= set(short) and "login" not in short
    # Whatever it is cut to, a word finds itself.
    every = """settings runners loggers mappings plugin plugins getters stopping dropped embed string edges
        files types boxes fixes order paper layer saver trimmed tagging logs ids db
        io ui apis keys entries policies classes process access summation permission cancelled controllers
        added adder egg eggs fitted fittings buzzer rubbery"""
    for word in every.split():
        assert _is(word, forms(stem(word))), word
    # And its forms find each other.
    for same in ("save saves saved saving saver", "move moved moving", "hide hiding", "type types typing typed",
                 "add adds added adding", "fix fixes fixed fixing", "log logs logged logging logger",
                 "copy copies copied copying", "try tries tried trying"):  # fmt: skip
        for word in same.split():
            assert all(_is(w, forms(stem(word))) for w in same.split()), word


def test_a_word_finds_its_own_name(tmp_path: Path, services: Services) -> None:
    wid = project(services, tmp_path / "p", {"a.py": "class Settings:\n    pass\n\n\ndef db_open(): ...\n"})
    assert services.explore(wid, "settings")["steps"][0]["id"] == "py:a.py:Settings"
    assert services.explore(wid, "Where is the db?")["steps"][0]["id"] == "py:a.py:db_open"
    assert services.explore(wid, "Where is the ui?")["missing"] == ["ui"]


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


@pytest.mark.parametrize("question", ["how are parcels shipped", "how are parcels shipped " + "zebra9 quantum7 " * 110])
def test_long_lines_and_a_long_question_keep_to_the_budget(tmp_path: Path, services: Services, question: str) -> None:
    args = ", ".join(f"argument_number_{i}: dict[str, list[int]]" for i in range(6))
    doc = "Ship one parcel to the address of the customer who ordered it, by the carrier with the lowest price"
    text = "".join(f'def ship_parcel_{n}({args}) -> None:\n    """{doc}."""\n    print({n})\n\n\n' for n in range(40))
    wid = project(services, tmp_path / "p", {"application/warehouse/shipping/parcels_of_customers.py": text})
    for budget in (300, 1000, 2000):
        out = services.explore(wid, question, budget)
        assert out["steps"] and out["tokens"] == tokens(out["text"]) <= budget


def test_expand_says_where_it_stopped(tmp_path: Path, services: Services) -> None:
    body = "".join(f"    line_{i} = {i}\n" for i in range(2, 1501))
    wid = project(services, tmp_path / "p", {"a.py": f"def big():\n{body}\n\ndef small():\n    return 1\n"})
    big, small = "py:a.py:big", "py:a.py:small"
    out = services.explore(wid, expand=[big, small])
    steps = {s["id"]: s for s in out["steps"]}
    assert steps[small]["detail"] == "whole" and steps[big]["detail"] == "start"
    code = steps[big]["code"].split("\n")
    assert code[:2] == ["def big():", "    line_2 = 2"] and out["tokens"] <= 2000 < out["tokens"] * 1.2
    assert f"[cut: L{len(code) + 1}-1500 not sent" in out["text"]  # the next line to read
    (tmp_path / "p" / "a.py").unlink()
    assert "[source not read" in services.explore(wid, expand=[big])["text"]


def test_more_symbols_than_the_budget_holds_are_refused(tmp_path: Path, services: Services) -> None:
    text = "".join(f"def a_function_with_quite_a_long_name_{n}(): ...\n" for n in range(60))
    wid = project(services, tmp_path / "p", {"a.py": text})
    ids = [f"py:a.py:a_function_with_quite_a_long_name_{n}" for n in range(60)]
    with pytest.raises(CodeIthaxError, match="60 symbols need a budget over"):
        services.explore(wid, budget=300, expand=ids)
    assert len(services.explore(wid, budget=5000, expand=ids)["steps"]) >= 60


def test_ids_can_be_put_together_from_the_text(tmp_path: Path, services: Services) -> None:
    files = {
        "a/v.cpp": "int parcel(int a) { return a; }\nint parcel(double a) { return 1; }\n",
        "a/c.ts": "export class Cart {\n  #parcelSize(): number { return 1; }\n  parcel(): number { return 2; }\n}\n",
        "a/p.py": "def parcel():\n    return 1\n",
    }
    wid = project(services, tmp_path / "p", files)
    out = services.explore(wid, "parcel", 4000)
    ids, heading = [], ""
    for line in out["text"].splitlines():
        if line.startswith("## "):
            heading = line[3:]
        elif re.match(r"\d+\. ", line):
            ids.append(heading + line.split()[1])
    assert ids == [s["id"] for s in out["steps"]]
    assert sum(i.startswith("cpp:a/v.cpp:parcel#") for i in ids) == 2 and "ts:a/c.ts:Cart.%23parcelSize" in ids
    services.explore(wid, expand=ids)  # each one is a symbol
    assert out["text"].count("## ") == 3


def test_a_helper_in_a_test_file_comes_after_the_code(tmp_path: Path, services: Services) -> None:
    files = {
        "app/o.py": "def order_place():\n    return 1\n",
        "tests/test_o.py": "from app.o import order_place\n\n\ndef helper_build():\n    return order_place()\n",
    }
    wid = project(services, tmp_path / "p", files)
    ids = [s["id"] for s in services.explore(wid, "order place")["steps"]]
    assert ids == ["py:app/o.py:order_place", "py:tests/test_o.py:helper_build"]


def test_a_question_in_the_past_tense(tmp_path: Path, services: Services) -> None:
    code = "def save_file(): ...\ndef move_file(): ...\ndef persist_note(): ...\n"
    wid = project(services, tmp_path / "p", {"a.py": code})
    saved = {s["name"] for s in services.explore(wid, "How is it saved?")["steps"] if s["matched"]}
    assert saved == {"save_file", "persist_note"}
    assert services.explore(wid, "what gets moved")["steps"][0]["name"] == "move_file"


def test_a_question_about_tests_starts_with_them(services: Services, shop: str) -> None:
    ids = [s["id"] for s in services.explore(shop, "which tests cover placing an order?")["steps"]]
    assert ids[0] == "py:tests/test_orders.py:test_place_order"  # a caller of the code, not a side step


def test_what_everything_calls_comes_after_what_only_the_match_calls(tmp_path: Path, services: Services) -> None:
    text = "def ship():\n    aa_shared()\n    zz_own()\n\n\ndef aa_shared(): ...\n\n\ndef zz_own(): ...\n\n\n"
    text += "".join(f"def other_{n}():\n    aa_shared()\n\n\n" for n in range(40))
    wid = project(services, tmp_path / "p", {"a.py": text})
    out = services.explore(wid, "ship", 300)
    ranked = [s["name"] for s in out["steps"]] + [m["name"] for m in out["more"]]
    assert "zz_own" in ranked and "aa_shared" not in ranked[: ranked.index("zz_own")]


def test_what_everything_hands_on_comes_after_what_only_the_match_calls(tmp_path: Path, services: Services) -> None:
    text = "def ship():\n    run(aa_shared)\n    zz_own()\n\n\ndef run(work): ...\n\n\n"
    text += "def aa_shared(): ...\n\n\ndef zz_own(): ...\n\n\n"
    text += "".join(f"def other_{n}():\n    run(aa_shared)\n\n\n" for n in range(40))
    wid = project(services, tmp_path / "p", {"a.py": text})
    out = services.explore(wid, "ship", 300)
    ranked = [s["name"] for s in out["steps"]] + [m["name"] for m in out["more"]]
    assert "zz_own" in ranked and "aa_shared" not in ranked[: ranked.index("zz_own")]


def test_one_name_many_times_leaves_room_for_another(tmp_path: Path, services: Services) -> None:
    files = {f"a{n:02}.py": "def ship_parcel(): ...\n" for n in range(20)}
    files["z.py"] = 'def label():\n    """Ship it."""\n'
    wid = project(services, tmp_path / "p", files)
    assert "label" in [s["name"] for s in services.explore(wid, "ship", 1000)["steps"]]


def test_no_line_is_sent_twice(tmp_path: Path, services: Services) -> None:
    text = "class Cart:\n    size = 1\n\n    def cart_total(self):\n        return 11\n\n"
    text += "    def cart_clear(self):\n        return 22\n"
    wid = project(services, tmp_path / "p", {"a.py": text})
    cart, total = "py:a.py:Cart", "py:a.py:Cart.cart_total"
    for out in (services.explore(wid, "cart"), services.explore(wid, expand=[total, cart])):
        steps = {s["id"]: s for s in out["steps"]}
        assert steps[cart]["detail"] == "whole" and steps[total]["inside"] == steps[cart]["step"]
        assert out["text"].count("return 11") == 1 and f"(in step {steps[cart]['step']})" in out["text"]


def sent_lines(out: dict[str, Any]) -> list[str]:
    """Every source line in the answer's code, without line numbers."""
    code = [line for s in out["steps"] if s["code"] for line in s["code"].splitlines()]
    return [re.sub(r"^\d+: ", "", line).strip() for line in code if line.strip() and not line.startswith("[")]


def test_no_line_is_sent_twice_when_the_class_is_cut(tmp_path: Path, services: Services) -> None:
    methods = "".join(
        f"    def cart_part_{n}(self):\n        cart_x_{n} = {n}\n        return {n}\n\n" for n in range(60)
    )
    wid = project(services, tmp_path / "p", {"a.py": f"class Cart:\n{methods}"})
    cart, first = "py:a.py:Cart", "py:a.py:Cart.cart_part_0"
    by_question = services.explore(wid, "cart")
    asked = services.explore(wid, budget=1000, expand=[cart, first])
    asked_last = services.explore(wid, "cart", 1000, expand=[cart])
    details = [{s["id"]: s["detail"] for s in out["steps"]}[cart] for out in (by_question, asked, asked_last)]
    assert details[1:] == ["start", "start"] and "whole" in {s["detail"] for s in by_question["steps"]}
    for out in (by_question, asked, asked_last):
        lines = sent_lines(out)
        assert lines and len(lines) == len(set(lines)) and out["tokens"] <= out["budget"]
    text = next(s for s in asked["steps"] if s["id"] == cart)["code"].splitlines()
    assert text[0] == "class Cart:" and text[1].startswith("[from L2: in step ")


def test_an_excerpt_leaves_out_a_method_sent_before_it(tmp_path: Path, services: Services) -> None:
    body = "".join(f"        x_{n} = ship({n})\n" for n in range(300))
    code = f"class Cart:\n    def ship_parcel(self):\n        return ship(1)\n\n    def rest(self):\n{body}"
    wid = project(services, tmp_path / "p", {"a.py": code})
    out = services.explore(wid, "ship parcel cart")
    steps = {s["name"]: s for s in out["steps"]}
    assert steps["ship_parcel"]["detail"] == "whole" and steps["Cart"]["detail"] == "excerpt"
    assert "return ship(1)" in steps["ship_parcel"]["code"] and out["text"].count("return ship(1)") == 1
    lines = sent_lines(out)
    assert len(lines) == len(set(lines))


def test_a_known_method_is_left_out_of_its_class(tmp_path: Path, services: Services) -> None:
    code = "class Cart:\n    def cart_total(self):\n        return 11\n\n    def cart_clear(self):\n        return 22\n"
    wid = project(services, tmp_path / "p", {"a.py": code})
    out = services.explore(wid, "cart", known=["py:a.py:Cart.cart_total"])
    assert "return 11" not in out["text"] and "return 22" in out["text"] and "[from L2: known]" in out["text"]
    assert "return 11" in services.explore(wid, expand=["py:a.py:Cart"], known=["py:a.py:Cart.cart_total"])["text"]


def test_what_is_asked_for_is_sent_also_when_it_is_known(tmp_path: Path, services: Services) -> None:
    code = "class Cart:\n    def cart_total(self):\n        def cart_in():\n            return 11\n"
    code += "        return cart_in\n\n    def cart_clear(self):\n        return 22\n"
    wid = project(services, tmp_path / "p", {"a.py": code})
    total = "py:a.py:Cart.cart_total"
    nested = next(i["id"] for i in services.search_symbols(wid, "cart_in")["items"])
    for known in (total, nested):
        out = services.explore(wid, "cart", expand=[total], known=[known])
        assert out["text"].count("return 11") == 1 and "return 22" in out["text"]
    # Not asked for: the method is in its class, but for the function the reader knows.
    out = services.explore(wid, "cart", known=[nested])
    assert "return 11" not in out["text"] and out["text"].count("return cart_in") == 1


def test_inside_names_the_step_that_has_the_code(tmp_path: Path, services: Services) -> None:
    code = "def outer():\n    def mid():\n        def inner():\n            return 1\n        return inner\n"
    wid = project(services, tmp_path / "p", {"a.py": code})
    ids = [
        s["id"] for s in services.search_symbols(wid, "inner")["items"] + services.search_symbols(wid, "mid")["items"]
    ]
    steps = {s["name"]: s for s in services.explore(wid, expand=[*ids, "py:a.py:outer"])["steps"]}
    assert steps["outer"]["detail"] == "whole"
    assert steps["mid"]["inside"] == steps["inner"]["inside"] == steps["outer"]["step"]


def test_the_methods_of_a_known_class_are_known(tmp_path: Path, services: Services) -> None:
    code = "class Cart:\n    def cart_total(self):\n        return 11\n\n\ndef cart_new():\n    return Cart()\n"
    wid = project(services, tmp_path / "p", {"a.py": code})
    steps = {s["name"]: s for s in services.explore(wid, "cart", known=["py:a.py:Cart"])["steps"]}
    assert steps["cart_total"]["known"] and not steps["cart_total"]["code"] and steps["cart_new"]["code"]


def test_a_test_is_found_among_many_matches_in_the_code(tmp_path: Path, services: Services) -> None:
    files = {
        "app.py": "".join(f"def order_{n}(): ...\n" for n in range(400)),
        "tests/test_a.py": "".join(f"def test_a{n}(): ...\n" for n in range(40))
        + "def test_the_order_is_right(): ...\n",
    }
    wid = project(services, tmp_path / "p", files)
    assert services.explore(wid, "which tests cover order?")["steps"][0]["name"] == "test_the_order_is_right"


def test_a_stub_comes_after_the_code(tmp_path: Path, services: Services) -> None:
    files = {
        "lib/parcel.pyi": "def alpha() -> int: ...\ndef beta() -> int: ...\n",
        "lib/x.py": 'def gamma():\n    """One parcel."""\n    return 1\n',
    }
    wid = project(services, tmp_path / "p", files)
    assert services.explore(wid, "parcel")["steps"][0]["name"] == "gamma"


def test_a_very_long_line_does_not_keep_the_others_out(tmp_path: Path, services: Services) -> None:
    body = "".join(f"    x{i} = {i}\n" for i in range(600))
    text = f'def ship_parcel():\n    a = "ship parcel {"z" * 3000}"\n{body}    return parcel\n'
    wid = project(services, tmp_path / "p", {"a.py": text})
    step = services.explore(wid, "ship parcel")["steps"][0]
    assert step["detail"] == "excerpt" and step["code"].endswith("return parcel")


def test_a_recursive_function_is_not_reached_from_itself(tmp_path: Path, services: Services) -> None:
    wid = project(services, tmp_path / "p", {"r.py": "def walk_tree(n):\n    return walk_tree(n - 1)\n"})
    assert services.explore(wid, "walk tree")["steps"][0]["via"] is None


def test_a_function_handed_on_by_name_is_on_the_path(tmp_path: Path, services: Services) -> None:
    code = """LIMIT = 3


def later(work, *more) -> None:
    work()


def tidy_shelf() -> None: ...


def grow() -> None: ...


class Room:
    @property
    def heat(self) -> int:
        return LIMIT

    def water_plants(self) -> None:
        later(tidy_shelf)
        later(grow, LIMIT)
        grow()
        self.heat
"""
    wid = project(services, tmp_path / "home", {"room.py": code})
    out = services.explore(wid, "how are plants watered")
    own = "py:room.py:"
    links = {(e["src"].removeprefix(own), e["kind"], e["dst"].removeprefix(own)) for e in out["links"]}
    assert ("Room.water_plants", "passes", "tidy_shelf") in links  # it runs, though nothing here calls it
    assert ("Room.water_plants", "reads", "Room.heat") in links  # a property runs where it is read
    assert {kind for _src, kind, dst in links if dst == "grow"} == {"calls"}  # handed on and called: a call
    assert not any(dst == "LIMIT" for _src, _kind, dst in links)
    number = {s["name"]: s["step"] for s in out["steps"]}
    assert number["water_plants"] < number["tidy_shelf"]
    assert f"{number['water_plants']} passes {number['tidy_shelf']}" in out["text"]
    who = services.explore(wid, "tidy shelf")  # and from the other end
    assert "water_plants" in [s["name"] for s in who["steps"]]


def test_a_folder_is_found_by_any_form_of_its_name(tmp_path: Path, services: Services) -> None:
    files = {"copies/x.py": "def alpha(): ...\n", "saving/y.py": "def beta(): ...\n"}
    wid = project(services, tmp_path / "p", files)
    for question, name in (("copies", "alpha"), ("how is it copied", "alpha"), ("saving", "beta"), ("save", "beta")):
        out = services.explore(wid, question)
        assert [s["name"] for s in out["steps"]] == [name] and out["missing"] == []


def test_a_changed_file_is_read_where_its_lines_are_still_right(tmp_path: Path, services: Services) -> None:
    code = "import p\n\n\n@p(\n    1,\n    2,\n    3,\n    4,\n)\ndef zeta():\n    return 77\n"
    wid = project(services, tmp_path / "p", {"app/d.py": code, "app/__init__.py": ""})
    empty = services.explore(wid, expand=["py:app/__init__.py:<module>"])
    assert empty["steps"][0]["detail"] == "whole" and "not read" not in empty["text"]
    (tmp_path / "p" / "app" / "d.py").write_text(code + "# more\n")
    for sid in ("py:app/d.py:<module>", "py:app/d.py:zeta"):
        out = services.explore(wid, expand=[sid])
        assert out["steps"][0]["stale"] and "return 77" in out["text"]
    (tmp_path / "p" / "app" / "d.py").write_text("@p\n" + "x = 1\n" * 20)
    assert "[source not read" in services.explore(wid, expand=["py:app/d.py:zeta"])["text"]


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
    # The warning is on the file, also when the first of its steps is one whose code is not sent.
    file.write_text(SHOP["shop/orders.py"] + "\nX = 1\n")
    out = services.explore(shop, "place order", known=[ORDER])
    steps = {s["id"]: s for s in out["steps"]}
    assert steps[ORDER]["stale"] and steps[PRICE]["code"]
    assert "## py:shop/orders.py: (changed since indexed" in out["text"]
    # Too large to index now: the facts are those of the last pass, and the lines are not.
    file.write_text("def intruder(): ...\n" * 200_000 + SHOP["shop/orders.py"])
    services.jobs.wait(services.start_index(shop)["job_id"], timeout=120)
    assert services.workspaces.get(shop).store.file_row("shop/orders.py").state == "skipped"  # type: ignore[union-attr]
    out = services.explore(shop, "place order")
    assert next(s for s in out["steps"] if s["id"] == ORDER)["stale"] and "intruder" not in out["text"]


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
