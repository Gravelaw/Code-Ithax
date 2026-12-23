"""Folder rules (STATS-10, ADR-94): what breaks them, the file they are in, and the command for CI."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from codeithax.api.app import create_app
from codeithax.cli import main
from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import Confidence, EdgeKind
from codeithax.services.core import Services

FILES = {
    "app/api/routes.py": "from app.store import db\nfrom app.core.log import say\n\n\ndef list_all():\n    say('x')\n"
    "    db.run()\n    return db.run()\n",
    "app/core/log.py": "def say(text):\n    return text\n",
    "app/core/late.py": "from app.core.log import say\n\n\ndef later():\n    from app.api import routes\n\n"
    "    say('y')\n    return routes.list_all()\n",
    "app/store/db.py": "import json\n\nfrom app.core.log import say\n\n\ndef run():\n    say('z')\n"
    "    return json.dumps({})\n",
    "app/api/__init__.py": "",
    "app/core/__init__.py": "",
    "app/store/__init__.py": "",
    "app/__init__.py": "",
    "apple.py": "from app.store.db import run\n\nrun()\n",
}


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[tuple[Services, str, Path]]:
    root = tmp_path / "p"
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    s = Services(workers=1)
    wid = str(s.open_workspace(root)["id"])
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    yield s, wid, root
    s.close()


def _file(root: Path, rules: Any, version: int = 1) -> None:
    (root / ".codeithax").mkdir(exist_ok=True)
    (root / ".codeithax" / "rules.json").write_text(json.dumps({"format_version": version, "rules": rules}))


def _pairs(rule: dict[str, Any]) -> list[tuple[str, str]]:
    return [(b["path"], b["to"]) for b in rule["breaks"]]


def test_what_breaks_each_kind_of_rule(proj: tuple[Services, str, Path]) -> None:
    s, wid, _root = proj
    assert s.project_health(wid)["rules"] == {"count": 0, "items": [], "skipped": 0, "error": None}
    s.add_rule(wid, "app/core", "may_not_use", ["app/api", "app/store"], why=" the core stands\nalone ")
    s.add_rule(wid, "app/api", "may_only_use", ["app/core"])
    s.add_rule(wid, "app/store", "may_only_use", ["app/core/log.py"])  # `json` is not the project's: no matter
    s.add_rule(wid, "app", "may_not_use", ["apple.py"])  # not a folder "app" starts the name of
    got = s.project_health(wid)["rules"]
    core, api, store, app = got["items"]
    assert core["breaks"] == [
        {
            "path": "app/core/late.py",
            "to": "app/api/routes.py",
            "kinds": ["calls", "imports"],
            "uses": 2,
            "line": 5,
            "symbol_id": "py:app/core/late.py:later",
        }
    ]
    assert core["why"] == "the core stands alone" and core["missing"] == []
    assert ("app/api/routes.py", "app/store/db.py") in _pairs(api)
    assert all(a == "app/api/routes.py" and b.startswith("app/store/") for a, b in _pairs(api))
    assert (store["count"], app["count"]) == (0, 0)
    assert got["count"] == core["count"] + api["count"]

    inside = s.project_health(wid, path_prefix="app/core", limit=1)["rules"]
    assert [r["count"] for r in inside["items"]] == [1, 0, 0, 0]  # what the files there do, every rule named


def test_a_web_request_and_a_call_only_a_run_showed_break_nothing(proj: tuple[Services, str, Path]) -> None:
    s, wid, root = proj
    for path, text in {
        "web/client.ts": 'export function load() {\n  return fetch("/api/users");\n}\n',
        "server/main.py": 'from fastapi import FastAPI\n\napp = FastAPI()\n\n\n@app.get("/api/users")\ndef users():\n'
        "    return []\n\n\ndef done():\n    return 1 / 0\n",
        "lib/each.py": "def each(fn):\n    return fn()\n",
    }.items():
        (root / path).parent.mkdir(exist_ok=True)
        (root / path).write_text(text)
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    s.trace_error(
        wid,
        f'Traceback (most recent call last):\n  File "{root / "lib/each.py"}", line 2, in each\n    return fn()\n'
        f'  File "{root / "server/main.py"}", line 12, in done\n    return 1 / 0\n'
        "ZeroDivisionError: division by zero\n",
    )
    # Both are links of the graph all the same.
    links = {(a, b) for a, b, *_ in s.workspaces.get(wid).store.file_links((EdgeKind.CALLS,), Confidence.MEDIUM)}
    assert {("web/client.ts", "server/main.py"), ("lib/each.py", "server/main.py")} <= links
    s.add_rule(wid, "web", "may_not_use", ["server"])
    s.add_rule(wid, "lib", "may_not_use", ["server"])
    assert [r["count"] for r in s.project_health(wid)["rules"]["items"]] == [0, 0]
    # Once the code itself names it, it is a break at that line.
    (root / "lib/each.py").write_text(
        "def each(fn):\n    return fn()\n\n\nfrom server.main import done\n\neach(done)\n"
    )
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    got = s.project_health(wid)["rules"]["items"]
    assert [r["count"] for r in got] == [0, 1] and got[1]["breaks"][0]["line"] == 5


def test_a_rule_is_checked_again_after_an_index_pass(proj: tuple[Services, str, Path]) -> None:
    s, wid, root = proj
    s.add_rule(wid, "app/core", "may_not_use", ["app/api"])
    (root / "app/core/late.py").write_text("X = 1\n")
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    assert s.project_health(wid)["rules"]["count"] == 0
    (root / "app/api/routes.py").unlink()
    (root / "app/api/__init__.py").unlink()
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    assert s.project_health(wid)["rules"]["items"][0]["missing"] == ["app/api"]  # it checks nothing now


def test_the_file_is_read_as_people_write_it(proj: tuple[Services, str, Path]) -> None:
    s, wid, root = proj
    good = {"folder": "./app/core/", "kind": "may_not_use", "to": ["app\\api"], "note": "kept"}
    bad: list[Any] = [
        "x",
        {**good, "kind": "must"},
        {**good, "folder": "../other"},
        {**good, "folder": "/"},
        {**good, "to": []},
        {**good, "to": "app/api"},
        {**good, "to": ["app/api", 3]},
        {**good, "why": "\ud800"},
        {**good, "to": ["app/core/late.py"]},  # its own: always allowed, so never broken
        {**good, "to": ["app/core"]},
        dict(good),  # said twice
    ]
    path = root / ".codeithax/rules.json"
    _file(root, [good, *bad])
    path.write_text(json.dumps({**json.loads(path.read_text()), "about": "our layers"}))
    got = s.project_health(wid)["rules"]
    assert (got["count"], got["skipped"], got["items"][0]["folder"]) == (1, len(bad), "app/core")
    added = s.add_rule(wid, "app/store", "may_not_use", ["app/api"])
    s.delete_rule(wid, added["id"])
    assert json.loads(path.read_text()) == {"format_version": 1, "rules": [good, *bad], "about": "our layers"}
    s.delete_rule(wid, got["items"][0]["id"])  # both that say it
    assert s.project_health(wid)["rules"]["items"] == []
    with pytest.raises(CodeIthaxError) as e:
        s.delete_rule(wid, added["id"])
    assert e.value.code == "not_found"


def test_a_file_that_cannot_be_read_is_said_and_never_written_over(
    proj: tuple[Services, str, Path], tmp_path: Path
) -> None:
    s, wid, root = proj
    path = root / ".codeithax" / "rules.json"
    _file(root, [], version=2)
    for text, says in ((path.read_text(), "this version"), ("{", "not valid JSON"), ("[" * 100_000, "not valid JSON")):
        path.write_text(text)
        assert says in s.project_health(wid)["rules"]["error"]
        with pytest.raises(CodeIthaxError) as e:
            s.add_rule(wid, "app/core", "may_not_use", ["app/api"])
        assert e.value.code == "conflict" and path.read_text() == text
    path.unlink()
    (tmp_path / "out.json").write_text('{"format_version": 1, "rules": []}')
    try:
        path.symlink_to(tmp_path / "out.json")
    except OSError:
        return  # Windows without the right to make links
    assert "link" in s.project_health(wid)["rules"]["error"]


def test_rules_over_rest(proj: tuple[Services, str, Path]) -> None:
    s, wid, _root = proj
    seq = s.bus.seq
    with TestClient(create_app(s, "tok", 80), base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = "Bearer tok"
        url = f"/api/v1/ws/{wid}/rules"
        body = {"folder": "app/core", "kind": "may_not_use", "to": ["app/api"], "why": ""}
        made = c.post(url, json=body)
        assert made.status_code == 201, made.text
        assert c.post(url, json={**body, "why": "again"}).status_code == 409
        for wrong in (
            {"folder": "nowhere"},
            {"to": ["app/nowhere"]},
            {"to": []},
            {"folder": ".."},
            {"to": ["app/core"]},
        ):
            assert c.post(url, json={**body, **wrong}).status_code == 400, wrong
        assert c.post(url, json={**body, "id": "x"}).status_code == 422
        rules = c.get(f"/api/v1/ws/{wid}/stats/health").json()["rules"]
        assert (rules["count"], rules["items"][0]["id"]) == (1, made.json()["id"])
        assert c.delete(f"{url}/{made.json()['id']}").status_code == 204
        assert c.delete(f"{url}/{made.json()['id']}").status_code == 404
    events = [e.data for e in s.bus.since(seq) or [] if e.type == "rules.changed"]
    assert events == [{"rule": made.json()["id"]}] * 2


def test_the_command_fails_a_build_that_breaks_a_rule(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "p"
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    assert main(["rules", str(root)]) == 0
    assert capsys.readouterr().out == "0 rules, 0 breaks\n"
    rule = {"folder": "app/core", "kind": "may_not_use", "to": ["app/api"], "why": "the core stands alone"}
    _file(root, [rule])
    assert main(["rules", str(root)]) == 1
    assert capsys.readouterr().out == (
        "app/core/late.py:5: uses app/api/routes.py, but app/core may not use app/api (the core stands alone)\n"
        "1 rules, 1 breaks\n"
    )
    _file(root, [{**rule, "to": ["app/gone"]}])
    assert main(["rules", str(root)]) == 2  # a rule about nothing would pass for ever
    assert "no indexed file is in app/gone" in capsys.readouterr().err
    _file(root, ["x"])
    assert main(["rules", str(root)]) == 2
    (root / ".codeithax/rules.json").write_text("{")
    assert main(["rules", str(root)]) == 2
    assert "not valid JSON" in capsys.readouterr().err
    # A file too large to read could use anything.
    _file(root, [{**rule, "to": ["app/store"]}])
    assert main(["rules", str(root)]) == 0
    (root / "app/store/data.py").write_text("X = 1\n" * 600_000)  # not one a rule is about
    assert main(["rules", str(root)]) == 0
    (root / "app/core/big.py").write_text("from app.store import db\n" * 100_000)
    capsys.readouterr()
    assert main(["rules", str(root)]) == 2
    assert "app/core/big.py: not checked" in capsys.readouterr().err
    (root / "app/core/big.py").write_text("from app.store.db import (((\ndef h(:\n")  # what it uses is lost
    (root / "app/store/data.py").write_text("def h(:\n")
    assert main(["rules", str(root)]) == 0
    err = capsys.readouterr().err
    assert "app/core/big.py: has syntax errors" in err and "app/store/data.py" not in err


def test_the_line_of_a_break_is_not_one_of_a_guess(proj: tuple[Services, str, Path]) -> None:
    s, wid, root = proj
    (root / "app/store/db.py").write_text("def run_it(): ...\n")
    (root / "app/core/late.py").write_text(
        "def f(q):\n    q.run_it()\n    x = 1\n    from app.store import db\n    db.run_it()\n"
    )
    s.jobs.wait(s.start_index(wid)["job_id"], timeout=60)
    s.add_rule(wid, "app/core", "may_not_use", ["app/store"])
    breaks = s.project_health(wid)["rules"]["items"][0]["breaks"]
    assert [(b["to"], b["line"]) for b in breaks if b["to"] == "app/store/db.py"] == [("app/store/db.py", 4)]
