"""Static and naming links from tests to code (TEST-02): ``tests`` edges, worked out again from the index as
it is at the end of every index pass, so an incremental index links as a full one does.

A test is a symbol the adapter marked as a test (``test_*`` functions, ``Test*`` classes), a C++ test
macro (``TEST(Suite, Name) {...}`` reads as a function ``TEST``), or the module of a JavaScript,
TypeScript or C++ test file that has none (JavaScript tests are anonymous callbacks, so their calls come
from the module). A Python test module without tests is a conftest or a helper, not a test, and names no
code file. Links are kept as evidence on ``tests`` edges, from the test's own file:

- **static**: every non-test symbol the test reaches through active call and reference edges in one or
  two steps, at the lowest confidence on the way;
- **naming**: ``test_foo`` to ``foo``, ``TestFoo``, ``FooTest`` and ``FooTests`` to ``Foo``, and a test
  file to the code file with its name (``test_geometry.py``, ``geometry_test.cpp`` and
  ``geometry.test.ts`` to ``geometry``; not ``__init__``, ``conftest`` or ``index``), when exactly one
  symbol or file in the language matches; a C++ header and source with one name count as one. Low
  confidence.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict

from codeithax.core.models import Confidence, EdgeKind, Resolver, SymbolKind

_FAMILY = {"js": "js", "ts": "js"}  # JavaScript and TypeScript import each other
_NOT_NAMES = {"__init__", "__main__", "conftest", "index"}  # file names that name no unit
_HEADERS = (".h", ".hh", ".hpp", ".hxx")
_CODE = f"({int(SymbolKind.FUNCTION)}, {int(SymbolKind.METHOD)}, {int(SymbolKind.CLASS)}, {int(SymbolKind.STRUCT)})"
# GoogleTest and Catch2 macros, which the C++ adapter reads as functions named after the macro.
_CPP_TESTS = "('TEST', 'TEST_F', 'TEST_P', 'TYPED_TEST', 'TYPED_TEST_P', 'TEST_CASE', 'TEST_CASE_METHOD', 'SCENARIO')"
_IS_TEST = f"""(t.is_test=1 OR (tf.lang='cpp' AND t.kind={int(SymbolKind.FUNCTION)}
                 AND t.name_sid IN (SELECT id FROM idx.strs WHERE s IN {_CPP_TESTS})))"""
_HAS_TEST = f"""EXISTS (SELECT 1 FROM idx.symbols t JOIN idx.files tf ON tf.id=t.file_id
                       WHERE t.file_id=s.file_id AND {_IS_TEST})"""
_TESTS_SQL = f"""
    SELECT s.sid, s.file_id, s.kind, n.s, f.lang, p.s
    FROM idx.files f CROSS JOIN idx.symbols s ON s.file_id=f.id JOIN idx.strs n ON n.id=s.name_sid
    JOIN idx.strs p ON p.id=f.path_sid
    WHERE f.is_test_file=1 AND (
      EXISTS (SELECT 1 FROM idx.symbols t JOIN idx.files tf ON tf.id=t.file_id WHERE t.sid=s.sid AND {_IS_TEST})
      OR (s.kind={int(SymbolKind.MODULE)} AND f.lang IN ('js', 'ts', 'cpp') AND NOT {_HAS_TEST}))"""
_WALK = f"({int(EdgeKind.CALLS)}, {int(EdgeKind.REFERENCES)})"
_STEPS_SQL = f"""
    SELECT e.src, e.dst, e.confidence, e.resolver, f.is_test_file
    FROM json_each(?) t CROSS JOIN idx.edges e ON e.src=t.value
    LEFT JOIN idx.symbols s ON s.sid=e.dst LEFT JOIN idx.files f ON f.id=s.file_id
    WHERE e.kind IN {_WALK} AND e.state=0"""

Reached = dict[tuple[int, int], tuple[int, int]]  # (test, code) -> the confidence and resolver of its best way there


def _reached(c: sqlite3.Connection, tests: list[int]) -> Reached:
    """What each test reaches in one or two steps, at the lowest confidence on the way: the best way counts, and of
    equal ones that of the better resolver. Joined here and not in SQL: a project's 100,000 links are 45,000 first
    steps through 5,000 symbols, and a recursive query drops doubles among all of them at three times the cost."""
    best: Reached = {}
    rows = c.cursor()
    rows.row_factory = None  # plain tuples
    first = rows.execute(_STEPS_SQL, (json.dumps(tests),)).fetchall()
    second: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for src, dst, conf, res, in_tests in rows.execute(_STEPS_SQL, (json.dumps(sorted({r[1] for r in first})),)):
        if in_tests == 0:
            second[src].append((dst, conf, res))
    for test, node, conf, res, in_tests in first:
        if in_tests == 0 and node != test and (conf, res) > best.get((test, node), (0, 0)):
            best[test, node] = (conf, res)
        for code, conf2, res2 in second.get(node, ()):
            way = (min(conf, conf2), min(res, res2))
            if code != test and way > best.get((test, code), (0, 0)):
                best[test, code] = way
    return best


def code_names(name: str, kind: int) -> list[str]:
    """The code names a test's own name points at (a module's name is matched as a file, not here)."""
    if kind == SymbolKind.MODULE:
        return []
    if kind in (SymbolKind.CLASS, SymbolKind.STRUCT):
        for prefix, suffix in (("Test", ""), ("", "Tests"), ("", "Test")):
            if name.startswith(prefix) and name.endswith(suffix) and len(name) > len(prefix) + len(suffix):
                return [name[len(prefix) : len(name) - len(suffix)]]
        return []
    if name.startswith("test_") and len(name) > 5:
        return [name[5:]]
    return []


def file_stem(path: str) -> str:
    """A test file's name without its test markers: ``test_geometry.py``, ``geometry_test.cpp`` and
    ``geometry.test.ts`` are all ``geometry``."""
    stem = path.rsplit("/", 1)[-1].split(".")[0]
    if stem.startswith("test_"):
        return stem[5:]
    for suffix in ("_unittest", "_tests", "_test"):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def _one(matches: list[tuple[int, str]]) -> list[int]:
    """The single match, or a C++ header with its source; anything more is ambiguous."""
    if len(matches) == 1:
        return [matches[0][0]]
    if len(matches) == 2 and sum(p.endswith(_HEADERS) for _, p in matches) == 1:
        return [m[0] for m in matches]
    return []


def wanted_links(c: sqlite3.Connection) -> set[tuple[int, int, int, int, int]]:
    """Every link the index implies now, as (test, code, resolver, confidence, test's file). The test
    queries start from the test files (CROSS JOIN keeps that order), so a pass reads the symbols of test
    files only, not every symbol (NFR-02)."""
    tests = c.execute(_TESTS_SQL).fetchall()
    file_of = {int(t[0]): int(t[1]) for t in tests}
    links = {
        (test, code, res, conf, file_of[test]) for (test, code), (conf, res) in _reached(c, sorted(file_of)).items()
    }
    names: dict[tuple[str, str], list[int]] = defaultdict(list)  # (family, code name) -> tests
    stems: dict[tuple[str, str], list[int]] = defaultdict(list)  # (family, file stem) -> test modules
    for sid, _, kind, name, lang, _ in tests:
        family = _FAMILY.get(lang, lang)
        for want in code_names(name, kind):
            names[(family, want)].append(int(sid))
    for sid, file_id, lang, path in c.execute(
        f"""SELECT s.sid, s.file_id, f.lang, p.s FROM idx.files f CROSS JOIN idx.symbols s ON s.file_id=f.id
            JOIN idx.strs p ON p.id=f.path_sid WHERE f.is_test_file=1 AND s.kind={int(SymbolKind.MODULE)}
              AND (f.lang IN ('js', 'ts', 'cpp') OR {_HAS_TEST})"""  # a Python helper module names nothing
    ):
        stem = file_stem(path)
        if stem not in _NOT_NAMES:
            stems[(_FAMILY.get(lang, lang), stem)].append(int(sid))
        file_of[int(sid)] = int(file_id)
    found: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    wanted = sorted({n for _, n in names})
    if wanted:
        for sid, name, lang, path in c.execute(
            f"""SELECT s.sid, n.s, f.lang, p.s FROM idx.strs n JOIN idx.symbols s ON s.name_sid=n.id
                JOIN idx.files f ON f.id=s.file_id JOIN idx.strs p ON p.id=f.path_sid
                WHERE n.s IN (SELECT value FROM json_each(?)) AND f.is_test_file=0 AND s.kind IN {_CODE}
                  AND NOT (f.lang='cpp' AND s.body_hash IS NULL)""",
            (json.dumps(wanted),),
        ):
            found[(_FAMILY.get(lang, lang), name)].append((int(sid), path))
    modules: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    if stems:
        for sid, lang, path in c.execute(
            f"""SELECT s.sid, f.lang, p.s FROM idx.symbols s JOIN idx.files f ON f.id=s.file_id
                JOIN idx.strs p ON p.id=f.path_sid WHERE f.is_test_file=0 AND s.kind={int(SymbolKind.MODULE)}"""
        ):
            key = (_FAMILY.get(lang, lang), path.rsplit("/", 1)[-1].split(".")[0])
            if key in stems:
                modules[key].append((int(sid), path))
    naming = int(Resolver.NAMING), int(Confidence.LOW)
    for key, test_ids in names.items():
        for code in _one(found.get(key, [])):
            links.update((t, code, *naming, file_of[t]) for t in test_ids)
    for key, test_ids in stems.items():
        for code in _one(modules.get(key, [])):
            links.update((t, code, *naming, file_of[t]) for t in test_ids)
    return links
