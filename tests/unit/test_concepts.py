"""Concepts: the project's own words, drafted from the code and decided on by the user (NAV-06, ADR-83)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.errors import CodeIthaxError
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services
from codeithax.services.explore import said

SHOP = {
    "shop/parcels.py": '''"""Boxes that travel."""

from shop.carriers import book_carrier


class Parcel:
    """A box on its way to a customer. It has one label."""

    def parcel_weight(self) -> int:
        return 1


def send_parcel(parcel: Parcel) -> None:
    """Hand a parcel over."""
    book_carrier(parcel)


def get_value(key: str) -> str:
    return key
''',
    "shop/carriers.py": '''"""The companies that deliver."""


def book_carrier(parcel: object) -> None: ...


def carrier_price() -> int:
    return 1


def carrier_names() -> list[str]:
    return []


def parcel_limit() -> int:
    return 1


def get_value_key() -> str:
    return ""
''',
    "shop/api.py": """from shop.parcels import send_parcel


def post_parcel() -> None:
    send_parcel(None)


def pick_carrier() -> None: ...


def shipping_label() -> None: ...


def shipping_label_text() -> None: ...
""",
    "shop/billing.py": '"""Charges people."""\n\n\ndef charge() -> None: ...\n',
    "shop/print.py": "def print_shipping_label() -> None: ...\n",
    "tests/test_parcels.py": "def test_turtle_one(): ...\ndef test_turtle_two(): ...\ndef test_turtle_three(): ...\n",
}


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


@pytest.fixture
def shop(tmp_path: Path, services: Services) -> str:
    for path, text in SHOP.items():
        (tmp_path / "shop" / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "shop" / path).write_text(text)
    wid = str(services.open_workspace(tmp_path / "shop")["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    return wid


def test_words_are_drafted_from_names_and_docstrings(services: Services, shop: str) -> None:
    items = {c["term"]: c for c in services.list_concepts(shop)["items"]}
    parcel = items["parcel"]
    assert parcel["status"] == "draft" and parcel["meaning"] == "A box on its way to a customer."
    assert parcel["home"]["id"] == "py:shop/parcels.py:Parcel" and parcel["files"] == 3
    assert items["carrier"]["meaning"] == "The companies that deliver."  # a file of that name says it
    assert "shipping label" in items and "shipping" not in items  # two words that always go together
    assert not {"get", "value", "key", "turtle"} & set(items)  # words of any code, and words of tests
    assert next(iter(items)) == "parcel"


def test_a_concept_leads_to_its_code_and_to_what_it_works_with(services: Services, shop: str) -> None:
    got = services.get_concept(shop, "Parcels")
    ids = [c["id"] for c in got["code"]]
    assert ids[0] == "py:shop/parcels.py:Parcel" and "py:shop/parcels.py:send_parcel" in ids
    assert {"term": "carrier", "uses": 1, "used_by": 0} in got["related"]
    back = services.get_concept(shop, "carrier")["related"]
    assert {"term": "parcel", "uses": 0, "used_by": 1} in back
    with pytest.raises(CodeIthaxError, match="no concept"):
        services.get_concept(shop, "zebra")


def test_a_decision_is_kept_over_the_next_index_and_can_be_dropped(services: Services, shop: str) -> None:
    out = services.put_concept(
        shop, "parcel", meaning="  What we\n ship. ", aliases=["shipment", "Parcels", "shipment"]
    )
    assert (out["status"], out["meaning"], out["aliases"]) == ("approved", "What we ship.", ["shipment"])
    services.put_concept(shop, "carrier", status="hidden")
    services.jobs.wait(services.start_index(shop)["job_id"], timeout=120)
    got = services.list_concepts(shop)
    assert got["items"][0]["term"] == "parcel" and "carrier" not in [c["term"] for c in got["items"]]
    assert got["counts"]["approved"] == got["counts"]["hidden"] == 1
    assert [c["term"] for c in services.list_concepts(shop, status="hidden")["items"]] == ["carrier"]
    assert [c["term"] for c in services.list_concepts(shop, "shipm")["items"]] == ["parcel"]
    assert services.get_concept(shop, "shipments")["term"] == "parcel"  # by another word for it
    assert "carrier" not in [r["term"] for r in services.get_concept(shop, "parcel")["related"]]
    services.forget_concept(shop, "parcel")
    assert services.get_concept(shop, "parcel")["status"] == "draft"
    with pytest.raises(CodeIthaxError):
        services.forget_concept(shop, "parcel")


def test_approving_keeps_the_drafted_meaning_and_a_word_can_be_added(services: Services, shop: str) -> None:
    assert services.put_concept(shop, "carrier")["meaning"] == "The companies that deliver."
    added = services.put_concept(shop, "CI/CD", meaning="How releases are made.")
    assert added["symbols"] == 0 and added["code"] == [] and added["home"] is None
    bad = ({"term": " "}, {"term": "x" * 61}, {"term": "a", "status": "draft"}, {"term": "a", "meaning": "x" * 1001},
           {"term": "a", "aliases": ["b"] * 21})  # fmt: skip
    for case in bad:
        with pytest.raises(CodeIthaxError):
            services.put_concept(shop, **case)  # type: ignore[arg-type]
    with pytest.raises(CodeIthaxError):
        services.list_concepts(shop, status="nope")


@pytest.mark.parametrize("word", ["history", "directory", "factory", "category", "repository"])
def test_a_word_whose_stem_has_a_stem_is_the_word_that_was_decided_on(services: Services, shop: str, word: str) -> None:
    out = services.put_concept(shop, word, meaning="Mine.")
    assert (out["term"], out["meaning"]) == (word, "Mine.") == (services.get_concept(shop, word)["term"], "Mine.")
    assert services.put_concept(shop, word, status="hidden")["status"] == "hidden"


def test_approving_a_word_too_rare_for_a_draft_takes_the_docstring_too(services: Services, tmp_path: Path) -> None:
    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "a.py").write_text('class Parcel:\n    """A box."""\n\n\ndef send_parcel(): ...\n')
    wid = str(services.open_workspace(tmp_path / "one")["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    assert services.list_concepts(wid)["items"] == []
    assert services.put_concept(wid, "parcel")["meaning"] == "A box."


def test_what_a_person_wrote_is_kept_when_a_word_is_hidden_and_approved_again(services: Services, shop: str) -> None:
    services.put_concept(shop, "carrier", meaning="Mine.", aliases=["courier"])
    services.put_concept(shop, "carrier", status="hidden")
    back = services.put_concept(shop, "carrier")
    assert (back["status"], back["meaning"], back["aliases"]) == ("approved", "Mine.", ["courier"])
    assert services.put_concept(shop, "carrier", meaning="", aliases=[])["aliases"] == []


def test_words_that_differ_by_a_sign_or_an_alphabet_are_different_words(services: Services, shop: str) -> None:
    for term in ("C", "C++", "C#", "été", "日本"):
        services.put_concept(shop, term, meaning=f"About {term}.")
    for term in ("C", "C++", "C#", "été", "日本"):
        assert services.get_concept(shop, term)["meaning"] == f"About {term}."
        assert [c["term"] for c in services.explore(shop, f"what about {term}?")["concepts"]] == [term]


def test_other_words_widen_the_search_for_a_term_that_no_name_has(services: Services, shop: str) -> None:
    for term in ("Müller", "Straße", "C++"):
        services.put_concept(shop, term, meaning="Who sends.", aliases=["parcel"])
        steps = services.explore(shop, f"how is {term} handled")["steps"]
        assert "py:shop/parcels.py:send_parcel" in [s["id"] for s in steps]
        services.forget_concept(shop, term)


def test_a_sign_between_words_is_no_part_of_them(services: Services, shop: str) -> None:
    assert said("Parcel#send, parcel+carrier and C++ (or C#)") == [
        "parcel",
        "send",
        "carrier",
        "and",
        "c++",
        "or",
        "c#",
    ]
    services.put_concept(shop, "parcel", meaning="A box.")
    assert [c["term"] for c in services.explore(shop, "how does Parcel#send work")["concepts"]] == ["parcel"]


def test_marks_are_part_of_a_word_and_an_accent_has_one_form(services: Services, shop: str) -> None:
    assert said("हिन्दी") == ["हिन्दी"] and said("cafe\u0301") == said("caf\u00e9") == ["caf\u00e9"]
    for term in ("हिन्दी", "हिन्दू"):
        services.put_concept(shop, term, meaning=f"About {term}.")
    assert services.get_concept(shop, "हिन्दी")["meaning"] == "About हिन्दी."


def test_a_decision_stored_under_an_older_key_is_found_kept_and_dropped(services: Services, shop: str) -> None:
    store = services.workspaces.get(shop).store
    old = {"status": "approved", "aliases": [], "updated_at": "2026-12-22T00:00:00Z"}
    store.save_concept({**old, "key": "c", "term": "C++", "meaning": "The fast one."})
    store.save_concept({**old, "key": "na ve", "term": "naïve", "meaning": "Simple."})
    assert services.get_concept(shop, "C++")["meaning"] == "The fast one."
    services.put_concept(shop, "C", meaning="The old one.")
    assert services.get_concept(shop, "C++")["meaning"] == "The fast one."
    assert services.get_concept(shop, "C")["meaning"] == "The old one."
    services.forget_concept(shop, "naïve")
    assert sorted(c["term"] for c in store.concepts()) == ["C", "C++"]


def test_a_word_only_a_file_has_takes_its_meaning_from_the_file(services: Services, shop: str) -> None:
    out = services.put_concept(shop, "billing")
    assert (out["meaning"], out["symbols"], out["files"]) == ("Charges people.", 0, 1)
    assert out["home"]["id"] == "py:shop/billing.py:<module>"


def test_a_word_too_rare_to_be_listed_is_still_a_draft(services: Services, shop: str) -> None:
    assert "billing" not in [c["term"] for c in services.list_concepts(shop)["items"]]
    one = services.get_concept(shop, "billing")
    assert (one["status"], one["meaning"], one["files"]) == ("draft", "Charges people.", 1)
    services.put_concept(shop, "billing", meaning="Mine.")
    services.forget_concept(shop, "billing")
    assert services.get_concept(shop, "billing")["status"] == "draft"


def test_another_word_for_an_approved_one_is_that_one_also_when_the_code_has_it(services: Services, shop: str) -> None:
    services.put_concept(shop, "parcel", meaning="What we ship.", aliases=["billing", "carrier", "shipment"])
    for term in ("billing", "carrier", "shipment"):  # rare in the code, a draft of its own, not in the code
        assert (services.get_concept(shop, term)["term"], services.get_concept(shop, term)["status"]) == (
            "parcel", "approved",
        )  # fmt: skip
    # So it is no draft of its own, in the list or beside the word it is.
    assert "carrier" not in [c["term"] for c in services.list_concepts(shop)["items"]]
    assert "carrier" not in [r["term"] for r in services.get_concept(shop, "parcel")["related"]]
    services.put_concept(shop, "parcel", status="hidden")  # a hidden word stands for no draft
    assert "carrier" in [c["term"] for c in services.list_concepts(shop)["items"]]
    assert (services.get_concept(shop, "carrier")["term"], services.get_concept(shop, "carrier")["status"]) == (
        "carrier", "draft",
    )  # fmt: skip
    assert services.get_concept(shop, "shipment")["term"] == "parcel"  # not in the code: the only one it can be
    services.put_concept(shop, "carrier", meaning="Who delivers.")  # decided on by itself
    assert services.get_concept(shop, "carrier")["meaning"] == "Who delivers."


def test_an_approved_word_has_the_code_of_its_other_words(services: Services, shop: str) -> None:
    before = services.get_concept(shop, "parcel")
    services.put_concept(shop, "shipment", meaning="What we ship.", aliases=["parcels"])  # not in the code itself
    got = services.get_concept(shop, "parcel")
    assert (got["term"], got["key"], got["meaning"]) == ("shipment", "shipment", "What we ship.")
    for part in ("home", "symbols", "files", "code", "related", "drafted_meaning"):
        assert got[part] == before[part]
    listed = {c["term"]: c["symbols"] for c in services.list_concepts(shop)["items"]}
    assert listed["shipment"] == before["symbols"] and "parcel" not in listed
    assert before["in_code"] and not got["in_code"]  # without the decision the word is gone, not a draft
    services.forget_concept(shop, "shipment")
    drafted = services.put_concept(shop, "shipment", aliases=["parcels"])  # approved as drafted
    assert drafted["meaning"] == before["drafted_meaning"]
    assert "shipment" in [r["term"] for r in services.get_concept(shop, "carrier")["related"]]
    # A word with code of its own has both, each name once.
    services.put_concept(shop, "shipment", status="hidden")
    carriers = {c["id"] for c in services.get_concept(shop, "carrier")["code"]}
    services.put_concept(shop, "carrier", aliases=["parcel"])
    both = services.get_concept(shop, "carrier")
    assert {c["id"] for c in both["code"]} == carriers | {c["id"] for c in before["code"]}
    assert both["symbols"] == len(both["code"]) and both["home"]["name"] == "Parcel"
    # Decided on by itself it is its own again, with the meaning its code gives it.
    assert services.put_concept(shop, "parcel")["meaning"] == before["drafted_meaning"]
    assert {c["id"] for c in services.get_concept(shop, "carrier")["code"]} == carriers


def test_one_cookie_and_many_cookies_are_the_same_word(services: Services, shop: str) -> None:
    services.put_concept(shop, "cookie", meaning="A small box.", aliases=["parcel"])
    for question in ("how is a cookie set", "how are cookies set"):
        got = services.explore(shop, question)
        assert [c["term"] for c in got["concepts"]] == ["cookie"]
        assert "py:shop/parcels.py:send_parcel" in [s["id"] for s in got["steps"]]


def test_explore_knows_a_term_with_words_that_no_question_is_searched_for(services: Services, shop: str) -> None:
    services.put_concept(shop, "unit of work", meaning="One save.", aliases=["parcel"])
    services.put_concept(shop, "I/O path", meaning="Where bytes go.")
    services.put_concept(shop, "work", meaning="Too common.")

    def named(question: str) -> list[str]:
        return [c["term"] for c in services.explore(shop, question)["concepts"]]

    assert named("where is the unit of work?") == ["unit of work"]
    assert named("the I/O path") == ["I/O path"]
    assert named("how does the unit test work?") == [] == named("which path does it take?")
    ids = [s["id"] for s in services.explore(shop, "where is the unit of work?")["steps"]]
    assert "py:shop/parcels.py:send_parcel" in ids  # by its other word


def test_explore_uses_what_was_approved(services: Services, shop: str) -> None:
    question = "Where does a shipment go?"
    before = services.explore(shop, question)
    assert before["concepts"] == [] and "py:shop/parcels.py:send_parcel" not in [s["id"] for s in before["steps"]]
    services.put_concept(shop, "parcel", meaning="What we ship. Always one box.", aliases=["shipment", "outgoing box"])
    after = services.explore(shop, question)
    assert after["concepts"] == [{"term": "parcel", "meaning": "What we ship. Always one box."}]
    assert after["text"].startswith("parcel: What we ship.\n")
    assert "py:shop/parcels.py:send_parcel" in [s["id"] for s in after["steps"]]
    assert services.explore(shop, "the outgoing mail")["concepts"] == []  # one word of two is not the name
    services.put_concept(shop, "parcel", status="hidden", aliases=["shipment"])
    assert services.explore(shop, question)["concepts"] == []


@pytest.mark.anyio
async def test_agents_read_them_as_text(services: Services, shop: str) -> None:
    services.put_concept(shop, "carrier", aliases=["courier"])
    mcp = build_mcp(LocalBackend(services))
    listed = (await mcp.call_tool("concepts", {"workspace": shop})).content[0].text  # type: ignore[union-attr]
    assert listed.splitlines()[0] == "carrier (also: courier): The companies that deliver."
    assert "parcel [draft]: A box on its way to a customer." in listed.splitlines()
    one = (await mcp.call_tool("concepts", {"workspace": shop, "term": "parcel"})).content[0].text  # type: ignore[union-attr]
    assert "py:shop/parcels.py:Parcel class  # A box on its way to a customer." in one
    assert "Works with: carrier (uses 1, used by 0)" in one
    services.put_concept(shop, "carrier", status="hidden")
    gone = (await mcp.call_tool("concepts", {"workspace": shop, "term": "carrier"})).content[0].text  # type: ignore[union-attr]
    assert gone.startswith("carrier (also: courier) [hidden]: ")
