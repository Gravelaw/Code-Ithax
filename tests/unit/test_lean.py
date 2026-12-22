"""Tool answers in fewer tokens, and what was cut on request (ADR-84)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from codeithax.cli import build_parser
from codeithax.mcp.lean import CAP, KEPT, Answers, pack, unpack
from codeithax.mcp.server import CORE, LocalBackend, build_mcp
from codeithax.services.core import Services
from codeithax.services.explore import tokens


@pytest.fixture
def services() -> Iterator[Services]:
    s = Services(workers=1)
    yield s
    s.close()


def rows(n: int, start: int = 0) -> list[dict[str, Any]]:
    return [{"id": f"py:a.py:f{i}", "line": i, "note": None, "at": {"path": "a.py", "col": i}} for i in range(start, n)]


def test_a_list_of_objects_is_a_table_and_nulls_are_left_out() -> None:
    packed = pack({"items": rows(3), "next": None, "stale": False})
    assert packed == {
        "items": {
            "columns": ["id", "line", "at.path", "at.col"],
            "rows": [["py:a.py:f0", 0, "a.py", 0], ["py:a.py:f1", 1, "a.py", 1], ["py:a.py:f2", 2, "a.py", 2]],
        },
        "stale": False,
    }
    assert unpack(packed)["items"][1] == {"id": "py:a.py:f1", "line": 1, "at.path": "a.py", "at.col": 1}
    assert pack(rows(2)) == [{k: v for k, v in r.items() if v is not None} for r in rows(2)]  # two: no shorter
    odd = [{"a": 1}, {"b": [{"x": 1}] * 3}, {"a": 0}]
    assert unpack(pack(odd)) == [{"a": 1}, {"b": [{"x": 1}] * 3}, {"a": 0}]


def test_what_a_function_returned_keeps_its_nulls() -> None:
    for value in (None, {"a": None}, [{"a": None}, {"a": 1}, {}]):
        done = {"error": None, "value": {"type": "x", "repr": repr(value), "json": value}}
        assert json.loads(Answers().write(done)) == {"value": done["value"]}
    given = {"args": [{"a": None}], "kwargs": {"x": None}}
    assert json.loads(Answers().write({"inputs": given, "case": None})) == {"inputs": given}


def everything(answers: Answers, text: str) -> dict[str, list[Any]]:
    """Each cut list put together again from the answer and every ``more``."""
    out: dict[str, list[Any]] = {}
    for cut in json.loads(text)["cut"]:
        got: list[Any] = []
        handle = cut["more"]
        while handle:
            part_text = answers.more(handle)
            assert part_text is not None and tokens(part_text) <= CAP
            part = json.loads(part_text)
            assert part["from"] == cut["sent"] + len(got) + 1 and part["of"] == cut["of"]
            assert "cut" not in part
            got += part["items"]["rows"]
            handle = part.get("more")
        assert len(got) == cut["of"] - cut["sent"]
        out[cut["list"]] = got
    return out


def test_what_is_cut_can_be_read_to_the_last_row() -> None:
    answers = Answers()
    text = answers.write({"nodes": rows(1500), "edges": rows(900), "root": "x"})
    assert CAP * 0.6 < tokens(text) <= CAP
    body = json.loads(text)
    rest = everything(answers, text)
    assert body["root"] == "x" and set(rest) == {"nodes", "edges"}
    for name, n in (("nodes", 1500), ("edges", 900)):
        assert [r[1] for r in body[name]["rows"] + rest[name]] == list(range(n))
    assert answers.write({"nodes": rows(5)}).count("cut") == 0  # a small answer is whole


def test_a_long_list_inside_an_object_is_cut_there() -> None:
    answers = Answers()
    outline = [{"name": "A", "members": rows(2000)}, {"name": "B", "members": rows(4)}, {"name": "C", "members": []}]
    text = answers.write(outline)
    assert tokens(text) <= CAP
    body = json.loads(text)
    assert [r[0] for r in body["items"]["rows"]] == ["A", "B", "C"]  # every class is still named
    (gone,) = everything(answers, text).values()
    assert len(body["items"]["rows"][0][1]["rows"]) + len(gone) == 2000


def test_nothing_is_lost_when_a_shortened_list_is_then_cut_away() -> None:
    answers = Answers()
    whole = [{"name": f"C{i}", "members": rows(120)} for i in range(60)]
    seen: dict[str, set[int]] = {}

    def read(items: Any, start: int) -> None:
        for i, (name, members) in enumerate(items["rows"], start):
            assert name == f"C{i}"
            seen.setdefault(name, set()).update(r[1] for r in members["rows"])

    def follow(text: str, start: int) -> None:
        assert tokens(text) <= CAP
        body = json.loads(text)
        read(body["items"], start)
        for cut in body.get("cut", []):
            at, handle = cut["list"].removeprefix("items"), cut["more"]
            while handle:
                part_text = answers.more(handle)
                assert part_text is not None
                part = json.loads(part_text)
                if at:  # the methods of one class
                    name = body["items"]["rows"][int(at[1 : at.index("]")])][0]
                    seen[name].update(r[1] for r in part["items"]["rows"])
                    handle = part.get("more")
                else:
                    follow(part_text, part["from"] - 1)
                    handle = part.get("more")

    follow(answers.write(whole), 0)
    assert seen == {f"C{i}": set(range(120)) for i in range(60)}


def test_a_result_with_its_own_columns_is_cut_at_whole_rows() -> None:
    columns = [f"c{i}" for i in range(11)]
    for n in (90, 100, 400):
        answers = Answers()
        table = [[f"value {r} of {c}" for c in columns] for r in range(n)]
        text = answers.write({"columns": columns, "rows": table, "truncated": True})
        assert tokens(text) <= CAP
        body = json.loads(text)
        assert body["columns"] == columns and [c["list"] for c in body["cut"]] == ["rows"]
        assert body["rows"] + everything(answers, text)["rows"] == table


def test_long_lists_in_a_list_and_the_lines_of_a_file_are_cut() -> None:
    answers = Answers()

    def rest(cut: dict[str, Any]) -> list[Any]:
        got, handle = [], cut["more"]
        while handle:
            part = json.loads(answers.more(handle) or "")
            got += part["items"]
            handle = part.get("more")
        return got

    text = answers.write({"value": {"json": [list(range(9000)), [1, 2]]}})
    body = json.loads(text)
    assert tokens(text) <= CAP and [c["list"] for c in body["cut"]] == ["value.json[0]"]
    assert body["value"]["json"][0] + rest(body["cut"][0]) == list(range(9000)) and body["value"]["json"][1] == [1, 2]
    text = answers.write({"value": {"json": [["ok", list(range(9000))], ["b", [1]]]}})
    body = json.loads(text)
    assert tokens(text) <= CAP and [c["list"] for c in body["cut"]] == ["value.json[0][1]"]
    assert body["value"]["json"][0][1] + rest(body["cut"][0]) == list(range(9000))
    lines = [f"line {i} of the file" for i in range(3000)]
    text = answers.write({"path": "a.py", "start_line": 1, "end_line": 3000, "lines": lines})
    body = json.loads(text)
    assert tokens(text) <= CAP and body["lines"] + rest(body["cut"][0]) == lines


def test_lists_beside_a_long_text_are_not_stripped() -> None:
    long = "x = 1\n" * 4000
    small = Answers().write({"source": long, "callers": rows(30), "tags": ["a", "b"]})
    assert "cut" not in json.loads(small)
    big = json.loads(Answers().write({"source": long, "callers": rows(900), "tags": ["a", "b"]}))
    assert [c["list"] for c in big["cut"]] == ["callers"] and len(big["callers"]["rows"]) > 20
    assert big["source"] == long and big["tags"] == ["a", "b"]


def test_text_goes_out_as_it_is_and_old_lists_are_dropped() -> None:
    answers = Answers()
    assert answers.write("x" * 50_000) == "x" * 50_000
    first = json.loads(answers.write({"items": rows(1500)}))["cut"][0]["more"]
    for _ in range(KEPT):
        answers.write({"items": rows(1500)})
    assert answers.more(first) is None and answers.more("nope") is None


@pytest.mark.anyio
async def test_agents_read_the_rest_with_more(services: Services, tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "a.py").write_text("".join(f"def function_number_{n}(): ...\n" for n in range(600)))
    wid = str(services.open_workspace(tmp_path / "p")["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=120)
    mcp = build_mcp(LocalBackend(services))
    res = await mcp.call_tool("file_outline", {"workspace": wid, "path": "a.py"})
    assert getattr(res, "structured_content", None) is None  # not sent a second time
    text = res.content[0].text  # type: ignore[union-attr]
    assert tokens(text) <= CAP and "\n" not in text
    more = await mcp.call_tool("more", {"handle": json.loads(text)["cut"][0]["more"]})
    assert "function_number_599" not in text and "function_number_" in more.content[0].text  # type: ignore[union-attr]
    with pytest.raises(ToolError, match="no longer kept"):
        await mcp.call_tool("more", {"handle": "nope"})


@pytest.mark.anyio
async def test_nothing_names_a_tool_that_the_core_set_leaves_out(services: Services) -> None:
    class Facts:
        async def call(self, method: str, **params: Any) -> Any:
            return {"path": "a.py", "start_line": 1, "end_line": 2}

    async def texts(which: Any) -> set[str]:
        mcp = build_mcp(Facts(), which)
        args = {"workspace": "w", "symbol_id": "py:a.py:f"}
        prompts = [await mcp.get_prompt(p.name, {a.name: args[a.name] for a in p.arguments or [] if a.name in args})
                   for p in await mcp.list_prompts()]  # fmt: skip
        assert len(prompts) == 3
        said = [mcp.instructions or "", *((t.description or "") for t in await mcp.list_tools())]
        return set(re.findall(r"\w+", " ".join([*said, *(str(m.content) for p in prompts for m in p.messages)])))

    left_out = {t.name for t in await build_mcp(LocalBackend(services)).list_tools()} - CORE
    assert not left_out & await texts("core")
    assert {"get_callees", "diff_symbol", "get_code_for_test", "untested_lines", "list_tests"} <= await texts("all")


@pytest.mark.anyio
async def test_the_core_tools_cost_a_third_of_all(services: Services) -> None:
    def cost(tools: list[Any]) -> int:
        return tokens(json.dumps([t.model_dump(mode="json", exclude_none=True) for t in tools]))

    every = await build_mcp(LocalBackend(services)).list_tools()
    core = await build_mcp(LocalBackend(services), "core").list_tools()
    assert {t.name for t in core} == CORE and cost(core) < cost(every) / 3 + 100
    assert all('"title": "' not in json.dumps(t.input_schema) for t in every)
    assert build_parser().parse_args(["mcp", "--tools", "core"]).tools == "core"
    assert build_parser().parse_args(["mcp"]).tools == "all"
