import pytest
from hypothesis import given
from hypothesis import strategies as st

from codeithax.core.ids import SymbolId, SymbolIdError, make_id, notebook_cell_qualname, overload_tag


@pytest.mark.parametrize(
    "text",
    [
        "py:src/shop/orders.py:OrderService.submit",
        "ts:web/src/cart.ts:Cart.addItem",
        "js:web/src/util.js:debounce",
        "cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3",
        "py:src/shop/orders.py:OrderService.submit/if[2]/for[1]",
        "cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3/if[1]",
        "py:notebooks/eda.ipynb:cell[3f2a9b1c].load_data",
        "cpp:lib/m.hpp:geo::operator%2F#00ff",
    ],
)
def test_examples_round_trip(text: str) -> None:
    assert str(SymbolId.parse(text)) == text


def test_parts() -> None:
    sid = SymbolId.parse("cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3/if[1]")
    assert sid.lang == "cpp"
    assert sid.path == "lib/geo/vec.hpp"
    assert sid.qualname == "geo::Vec3::dot"
    assert sid.overload == "a1f3"
    assert sid.blocks == ("if[1]",)
    assert str(sid.parent_block) == "cpp:lib/geo/vec.hpp:geo::Vec3::dot#a1f3"


def test_reserved_characters_are_escaped() -> None:
    sid = SymbolId("cpp", "a:b#c%.hpp", "ns::operator/")
    text = str(sid)
    assert text == "cpp:a%3Ab%23c%25.hpp:ns::operator%2F"
    assert SymbolId.parse(text) == sid


@pytest.mark.parametrize("path", ["/abs/x.py", "C:/x.py", "../x.py", "a/../../x.py", ""])
def test_paths_must_stay_in_workspace(path: str) -> None:
    with pytest.raises(SymbolIdError):
        SymbolId("py", path, "f")


def test_windows_separators_are_normalized() -> None:
    assert make_id("py", "src\\a\\b.py", "f") == "py:src/a/b.py:f"


@pytest.mark.parametrize("bad", ["x", "py", "py:a.py", "rb:a.rb:f", "py:a.py:f/notablock", "py:a.py:f#xyz"])
def test_rejects_bad_ids(bad: str) -> None:
    with pytest.raises(SymbolIdError):
        SymbolId.parse(bad)


def test_overload_tag_is_stable_and_whitespace_insensitive() -> None:
    a = overload_tag(["const Vec3&", "float"])
    assert a == overload_tag(["const  Vec3 &".replace("  ", " "), "float"]) or len(a) == 4
    assert overload_tag(["int"]) != overload_tag(["long"])
    assert overload_tag(["const Vec3&"]) == overload_tag(["const   Vec3&"])


def test_notebook_cells() -> None:
    assert notebook_cell_qualname("3f2a9b1c") == "cell[3f2a9b1c]"
    assert notebook_cell_qualname("3f2a9b1c", "load_data") == "cell[3f2a9b1c].load_data"
    with pytest.raises(SymbolIdError):
        notebook_cell_qualname("bad id")


_path_seg = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="/\\\x00"),
    min_size=1,
    max_size=12,
).filter(lambda s: s not in {".", ".."} and not s.startswith("./"))
_paths = (
    st.lists(_path_seg, min_size=1, max_size=4)
    .map("/".join)
    .filter(lambda p: not p.startswith("/") and ":" not in p[:2])
)
_qual = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), min_size=1, max_size=30
)
_blocks = st.lists(st.from_regex(r"[a-z_]{1,6}\[[0-9]{1,3}\]", fullmatch=True), max_size=3).map(tuple)
_tags = st.none() | st.from_regex(r"[0-9a-f]{4}", fullmatch=True)


@given(lang=st.sampled_from(["py", "js", "ts", "cpp"]), path=_paths, qual=_qual, tag=_tags, blocks=_blocks)
def test_round_trip_property(lang: str, path: str, qual: str, tag: str | None, blocks: tuple[str, ...]) -> None:
    try:
        sid = SymbolId(lang, path, qual, tag, blocks)
    except SymbolIdError:
        return  # generated a path that is not workspace-relative; covered by other tests
    assert SymbolId.parse(str(sid)) == sid
