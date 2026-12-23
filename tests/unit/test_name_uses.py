"""Reads and writes of names become references, so navigation works on variables and constants (IDX-03)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from codeithax.core.models import EdgeKind
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.services.core import Services


def uses(src: str) -> set[tuple[str, str, str, str | None, str | None]]:
    """(owner, kind, name, qualifier, local target) of every read and write in a file."""
    facts = PythonAdapter().extract("m.py", src.encode())
    return {
        (r.src_qualname, r.kind.name.lower(), r.name, r.qualifier, r.local_target)
        for r in facts.references
        if r.kind in (EdgeKind.READS, EdgeKind.WRITES) and not r.receiver
    }


def test_reads_of_module_names() -> None:
    src = "PI = 3.14\ndef area(r):\n    return PI * r * r\ndef half():\n    return area(1) / 2, area\nTAU = PI * 2\n"
    assert uses(src) == {
        ("area", "reads", "PI", None, "PI"),
        ("half", "reads", "area", None, "area"),  # the function as a value; area(1) is a call
        ("<module>", "reads", "PI", None, "PI"),
    }


def test_local_names_hide_module_names() -> None:
    src = (
        "PI = 3.14\n"
        "def param(PI):\n    return PI\n"
        "def assigned():\n    PI = 3\n    return PI\n"
        "def looped(xs):\n    return [PI for PI in xs]\n"
        "def outer():\n    PI = 1\n    def inner():\n        return PI\n    return inner\n"
        "def walrus(x):\n    if (PI := x):\n        return PI\n"
        "def keyword():\n    return dict(PI=1)\n"
        "class Shape:\n    PI = 3\n    double = PI * 2\n    def area(self):\n        return PI\n"
        "for PI in range(3):\n    pass\n"  # a loop target binds PI; it does not read it
    )
    # Only the method sees the module PI: a class body's names are not visible inside its methods.
    assert uses(src) == {("Shape.area", "reads", "PI", None, "PI")}


def test_except_aliases_match_patterns_and_nested_classes() -> None:
    src = (
        "import colors\n"
        "ERR = 1\n"
        "NAME = 2\n"
        "class Point:\n    pass\n"
        "def handle():\n"
        "    try:\n        pass\n    except ValueError as ERR:\n        return ERR\n"
        "match NAME:\n"
        "    case NAME:\n        pass\n"  # a capture binds NAME; it does not read it
        "    case colors.RED:\n        pass\n"  # a value pattern reads colors.RED
        "    case Point(x=ERR, y=[*rest]):\n        pass\n"  # reads Point; ERR and rest are captures
        "def factory(NAME):\n"
        "    class Local:\n"
        "        size = NAME\n"  # the class body sees the function's NAME
        "        def get(self):\n            return NAME\n"  # and so do its methods
        "    return Local\n"
    )
    assert uses(src) == {
        ("<module>", "reads", "NAME", None, "NAME"),  # the match subject
        ("<module>", "reads", "RED", "colors", None),
        ("<module>", "reads", "Point", None, "Point"),
    }


def test_writes() -> None:
    src = (
        "import pkg.config as config\n"
        "COUNT = 0\n"
        "def bump():\n    global COUNT\n    COUNT += 1\n    COUNT = COUNT + 1\n"
        "def configure():\n    config.DEBUG = True\n"
        "COUNT += 1\n"
        "def local_only():\n    COUNT = 5\n    return COUNT\n"
    )
    assert uses(src) == {
        ("bump", "writes", "COUNT", None, "COUNT"),
        ("bump", "reads", "COUNT", None, "COUNT"),
        ("configure", "writes", "DEBUG", "config", None),
        ("<module>", "writes", "COUNT", None, "COUNT"),
    }


def test_only_names_that_can_resolve_are_kept() -> None:
    src = (
        "import os\n"
        "from pkg.consts import LIMIT\n"
        "class Box:\n"
        "    def size(self, other):\n"
        "        return self.width, other.height, os.sep, LIMIT, len, undefined_name\n"
    )
    # self.width and other.height have no import behind them; len and undefined_name are not
    # defined in the file. Keeping them would let the name fallback bind them to anything.
    assert uses(src) == {("Box.size", "reads", "sep", "os", None), ("Box.size", "reads", "LIMIT", None, None)}


def test_a_constant_that_a_method_is_called_on_is_read() -> None:
    src = (
        "import re, os, conf\n"
        "from other import WORDS, helper, Shop\n"
        "P = re.compile('a')\n"
        "class C:\n"
        "    def go(self):\n        return P.sub('', 'x')\n"
        "def f(x, Q):\n"
        "    P.sub('', x); WORDS.get(1); conf.TABLE.get(2)\n"
        "    os.path.join('a'); helper.run(); Shop.make(); C.go(1); C().go()\n"  # modules or classes: calls only
        "    Q.go(); OTHER.x()\n"
        "def g(P):\n    P.sub()\n"
        "def h(x):\n    return [P.sub() for P in x]\n"
        "P.sub('', 'y')\n"
    )
    assert uses(src) == {
        ("C.go", "reads", "P", None, "P"),
        ("f", "reads", "P", None, "P"),
        ("f", "reads", "WORDS", None, None),
        ("f", "reads", "TABLE", "conf", None),
        ("<module>", "reads", "P", None, "P"),
    }
    # An imported name may be a variable: kept with a mark for the import tier. A module (`os`) is not.
    references = PythonAdapter().extract("m.py", src.encode()).references
    assert {(r.src_qualname, r.name) for r in references if r.receiver} == {("f", "helper"), ("f", "Shop")}


def test_more_binding_forms() -> None:
    src = (
        "from __future__ import annotations\n"
        "annotations = 1\n"
        "ARGS = 1\n"
        "KW = 2\n"
        "P = 3\n"
        "xs = [4]\n"
        "def typed(*ARGS: int, **KW: str):\n    return ARGS, KW\n"  # typed splats are parameters
        "def captured(v):\n    match v:\n        case [1] as P:\n            return P\n"
        "def same_name():\n    return [xs for xs in xs]\n"  # the first iterable is the outer xs
        "def keyed(items):\n    return sorted(items, key=lambda P: P + KW)\n"
    )
    assert uses(src) == {
        ("same_name", "reads", "xs", None, "xs"),
        ("keyed", "reads", "KW", None, "KW"),  # in a lambda body; the lambda's P hides the module P
    }


def test_tuple_writes_to_globals() -> None:
    src = (
        "import cfg\n"
        "A = 0\nB = 0\n"
        "def swap():\n    global A, B\n    A, B = B, A\n"
        "def unpack(pair):\n    cfg.LOW, *rest = pair\n"
    )
    assert uses(src) == {
        ("swap", "writes", "A", None, "A"),
        ("swap", "writes", "B", None, "B"),
        ("swap", "reads", "A", None, "A"),
        ("swap", "reads", "B", None, "B"),
        ("unpack", "writes", "LOW", "cfg", None),
    }


def test_a_function_import_is_read_through_the_import() -> None:
    src = (
        "LIMIT = 1\n"
        "def check(n):\n"
        "    from pkg.consts import LIMIT\n"
        "    import json\n"
        "    return n < LIMIT, json.JSONDecodeError\n"
    )
    # Neither name is a local that hides a read, and LIMIT is the imported one, not this file's.
    assert uses(src) == {("check", "reads", "LIMIT", None, None), ("check", "reads", "JSONDecodeError", "json", None)}


def test_nested_and_enclosing_imports_are_read_through_the_import() -> None:
    src = (
        "LIMIT = 1\n"
        "def guarded():\n"
        "    try:\n        from pkg import LIMIT\n    except ImportError:\n        pass\n"
        "    if LIMIT:\n        import pkg.rates as RATE\n"
        "    def inner():\n        return LIMIT, RATE.daily\n"  # a closure reads its enclosing imports
        "    return LIMIT\n"
        "TAX = 2\n"
        "class Box:\n"
        "    from pkg import TAX\n"
        "    def get(self):\n        return TAX\n"  # a class body's import is not visible in methods
    )
    facts = PythonAdapter().extract("m.py", src.encode())
    # The nested imports are recorded, so the import tier can bind what reads them.
    assert {(i.alias, i.module, i.name) for i in facts.imports} == {
        ("LIMIT", "pkg", "LIMIT"),
        ("RATE", "pkg.rates", None),
        ("TAX", "pkg", "TAX"),
    }
    imports = {(r.src_qualname, r.name) for r in facts.references if r.kind == EdgeKind.IMPORTS}
    assert {("guarded", "LIMIT"), ("guarded", "pkg.rates")} <= imports
    assert uses(src) == {
        ("guarded", "reads", "LIMIT", None, None),  # not this file's LIMIT: the import's
        ("guarded.inner", "reads", "LIMIT", None, None),
        ("guarded.inner", "reads", "daily", "RATE", None),
        ("Box.get", "reads", "TAX", None, "TAX"),
    }


def test_a_base_class_is_not_read_through_the_class_body_import() -> None:
    src = "class Base:\n    pass\nclass C(Base):\n    from x import Base\n"
    facts = PythonAdapter().extract("m.py", src.encode())
    bases = [r.local_target for r in facts.references if r.kind == EdgeKind.INHERITS]
    assert bases == ["Base"]  # the base is evaluated before the body's import runs


def test_a_lambda_body_calls() -> None:
    facts = PythonAdapter().extract(
        "m.py", b"def score(x):\n    return x\ndef rank(xs):\n    return sorted(xs, key=lambda x: score(x))\n"
    )
    calls = {(r.src_qualname, r.name, r.local_target) for r in facts.references if r.kind == EdgeKind.CALLS}
    assert ("rank", "score", "score") in calls


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[Services, str]]:
    root = tmp_path / "p"
    files = {
        "pkg/__init__.py": "",
        "pkg/consts.py": "LIMIT = 10\nRATE = 0.5\n",
        "pkg/use.py": (
            "from pkg.consts import LIMIT\n"
            "import pkg.consts as c\n"
            "\n"
            "def check(n):\n"
            "    return n < LIMIT and n * c.RATE\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    wid = str(services.open_workspace(root)["id"])
    services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
    yield services, wid
    services.close()


def test_go_to_definition_on_a_constant(project: tuple[Services, str]) -> None:
    services, wid = project
    line = "    return n < LIMIT and n * c.RATE"
    on_limit = services.go_to_definition(wid, "pkg/use.py", 5, line.index("LIMIT") + 1)
    assert on_limit["match"] == "reference" and on_limit["kind"] == "reads"
    assert on_limit["symbol"]["id"] == "py:pkg/consts.py:LIMIT" and on_limit["how"] == "import"
    on_rate = services.go_to_definition(wid, "pkg/use.py", 5, line.index("RATE") + 1)
    assert on_rate["symbol"]["id"] == "py:pkg/consts.py:RATE"


def test_find_references_lists_reads(project: tuple[Services, str]) -> None:
    services, wid = project
    refs = services.find_references(wid, "py:pkg/consts.py:LIMIT")
    assert [(i["user_name"], i["kind"], i["line"]) for i in refs["items"]] == [
        ("use", "imports", 1),  # a module symbol is named after its file
        ("check", "reads", 5),
    ]


def test_an_imported_constant_that_a_method_is_called_on_has_a_reads_edge(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "consts.py").write_text("import re\nPATTERN = re.compile('a')\n")
    (root / "use.py").write_text("from consts import PATTERN\ndef clean(s):\n    return PATTERN.sub('', s)\n")
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        callers = services.get_symbol(wid, "py:consts.py:PATTERN")["callers"]
        assert {(e["other_id"], e["kind"], e["line"]) for e in callers} == {
            ("py:use.py:<module>", "imports", 1),
            ("py:use.py:clean", "reads", 3),
        }
    finally:
        services.close()


def test_what_a_method_is_called_on_is_read_only_when_it_is_a_variable(tmp_path: Path) -> None:
    root = tmp_path / "p"
    files = {
        "pkg/__init__.py": "",
        "pkg/log.py": "import logging\nlogger = logging.getLogger('x')\n\n\nclass Sink:\n    def put(): ...\n",
        "pkg/tools.py": "def run(): ...\n\n\ndef lib(): ...\n",
        "pkg/again.py": "from pkg.log import logger as log\n",
        "pkg/use.py": (
            "from pkg import tools\n"
            "from pkg.log import Sink, logger\n"
            "from pkg.again import log\n"
            "from somewhere import x as lib\n"
            "def work():\n"
            "    logger.info('x')\n"
            "    log.info('x')\n"  # through a re-export
            "    tools.run()\n"  # a module, a class and a library: the call shows their use
            "    Sink.put()\n"
            "    lib.go()\n"  # not the function of that name in tools.py
        ),
        "web/log.ts": "export const logger = make();\nexport default logger;\nexport class Api {}\n",
        "web/use.ts": (
            "import main, { logger, Api } from './log';\n"
            "import * as all from './log';\n"
            "export function work() {\n"
            "  logger.info('x');\n"
            "  Api.get();\n"
            "  all.logger;\n"
            "}\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)

    def reads(symbol: str) -> set[tuple[str, int]]:
        callees = services.get_symbol(wid, symbol)["callees"]
        return {(e["other_id"], e["line"]) for e in callees if e["kind"] == "reads"}

    try:
        wid = str(services.open_workspace(root)["id"])
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        assert reads("py:pkg/use.py:work") == {("py:pkg/log.py:logger", 6)}
        assert {(e["other_id"], e["kind"]) for e in services.get_symbol(wid, "ts:web/use.ts:work")["callees"]} == {
            ("ts:web/log.ts:logger", "reads")
        }
        store = services.workspaces.get(wid).store
        assert "lib" in {f.name for f in store.unused_functions("")}  # `lib.go()` says nothing of tools.lib
        assert not [r for r in store.refs_on_line("pkg/use.py", 8) if r.name == "tools"]
        _, sites = store.precise_sites("pkg/use.py") or (b"", [])
        assert [n for _, _, _, n, kind in sites if kind == EdgeKind.READS] == ["logger", "log"]
        held = {"tools", "Sink", "lib", "Api"}  # no unknown names of the project
        with store.tx() as c:
            open_refs = c.execute(
                """SELECT n.s FROM idx.refs r JOIN idx.strs n ON n.id=r.name_sid
                   WHERE r.dst IS NULL AND r.kind<>?""",
                (int(EdgeKind.IMPORTS),),
            ).fetchall()
            imports = c.execute(
                "SELECT COUNT(*) FROM idx.refs WHERE dst IS NULL AND kind=?", (int(EdgeKind.IMPORTS),)
            ).fetchone()[0]
        names = [str(r[0]) for r in open_refs]
        assert held <= set(names)
        assert store.counts()["unresolved"] == imports + len([n for n in names if n not in held])
        # The name becomes a class, then a variable again: only its own file is read again.
        for text, found in (("class logger: ...\n", set()), (files["pkg/log.py"], {("py:pkg/log.py:logger", 6)})):
            (root / "pkg/log.py").write_text(text)
            services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
            assert reads("py:pkg/use.py:work") == found
    finally:
        services.close()


def test_a_nested_import_takes_no_receiver_of_another_function() -> None:
    src = (
        "logger = object()\ndef cached(): ...\n"
        "def g():\n    from log import logger, cached\n    logger.info(1); cached.clear()\n"
        "    def inner():\n        logger.info(1)\n"
        "def f():\n    logger.info(2); cached.clear()\n"
    )
    assert uses(src) == {("f", "reads", "logger", None, "logger")}
    references = PythonAdapter().extract("m.py", src.encode()).references
    assert {(r.src_qualname, r.name) for r in references if r.receiver} == {
        ("g", "logger"),
        ("g", "cached"),
        ("g.inner", "logger"),
    }


def test_a_receiver_imported_with_a_fallback_is_the_imports() -> None:
    src = (
        "try:\n    from fast import js\n    import orjson\n    import a.b as ab\n"
        "except ImportError:\n    js = orjson = ab = None\n"
        "def f():\n    js.loads(1); orjson.loads(1); ab.loads(1)\n"
    )
    assert uses(src) == set()
    references = PythonAdapter().extract("m.py", src.encode()).references
    assert {(r.src_qualname, r.name) for r in references if r.receiver} == {("f", "js")}


def test_a_read_of_a_nested_import_resolves_to_the_imported_name(tmp_path: Path) -> None:
    root = tmp_path / "p"
    files = {
        "pkg/__init__.py": "",
        "pkg/consts.py": "LIMIT = 10\n",
        "pkg/use.py": (
            "LIMIT = 1\n"
            "def check(n):\n"
            "    try:\n"
            "        from pkg.consts import LIMIT\n"
            "    except ImportError:\n"
            "        raise\n"
            "    return n < LIMIT\n"
        ),
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        services.jobs.wait(services.start_index(wid)["job_id"], timeout=30)
        hit = services.go_to_definition(wid, "pkg/use.py", 7, "    return n < LIMIT".index("LIMIT") + 1)
        assert hit["symbol"]["id"] == "py:pkg/consts.py:LIMIT" and hit["how"] == "import"
    finally:
        services.close()
