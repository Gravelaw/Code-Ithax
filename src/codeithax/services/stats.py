"""Project stats (STATS-01, STATS-02, STATS-03, STATS-06): line counts by language, sub-project, folder
or file; symbol counts by kind; the largest files and functions. Application code and test code are
counted apart, and generated files are left out unless asked for."""

from __future__ import annotations

from collections import Counter
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.models import SymbolKind
from codeithax.store.repo import FileStatRow, Store

GROUPS = ("language", "subproject", "folder", "file")
TOP = 10  # largest files and functions listed


def shown_lang(lang: str, path: str) -> str:
    """The language a person sees: a ``.c`` file is read by the C++ adapter and stored as ``cpp`` (ADR-74),
    but it is C."""
    return "c" if lang == "cpp" and path.endswith(".c") else lang


def _under(path: str, prefix: str) -> bool:
    return not prefix or path == prefix or path.startswith(prefix + "/")


def _totals(rows: list[FileStatRow]) -> dict[str, int]:
    return {
        "files": len(rows),
        "code": sum(r.code for r in rows),
        "comment": sum(r.comment for r in rows),
        "blank": sum(r.blank for r in rows),
    }


def _share(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def project_stats(
    store: Store,
    group_by: str = "language",
    path_prefix: str = "",
    include_tests: bool = True,
    include_generated: bool = False,
    limit: int = 100,
) -> dict[str, Any]:
    """Stats for the files under ``path_prefix`` (a folder or file; empty for the whole workspace).

    ``app`` and ``tests`` always give the two totals apart. ``include_tests`` decides whether test files
    count in ``languages``, ``groups``, ``symbol_kinds`` and the largest lists. Groups for ``folder``
    are the folders one level below ``path_prefix``; files directly in it are grouped under it.
    """
    if group_by not in GROUPS:
        raise CodeIthaxError("bad_request", f"group_by must be one of {', '.join(GROUPS)}")
    if not 1 <= limit <= 1000:
        raise CodeIthaxError("bad_request", "limit must be between 1 and 1000")
    prefix = path_prefix.strip("/")
    with store.snapshot():
        under = [r for r in store.file_stats() if _under(r.path, prefix)]
        rows = [r for r in under if include_generated or not r.is_generated]
        shown = [r for r in rows if include_tests or not r.is_test]
        functions = store.largest_symbols(
            (SymbolKind.FUNCTION, SymbolKind.METHOD), prefix, include_tests, include_generated, TOP
        )

    depth = len(prefix.split("/")) + 1 if prefix else 1

    def key(r: FileStatRow) -> str:
        if group_by == "language":
            return shown_lang(r.lang, r.path)
        if group_by == "subproject":
            return r.subproject or ""
        if group_by == "file":
            return r.path
        return "/".join(r.path.split("/")[:-1][:depth])

    grouped: dict[str, list[FileStatRow]] = {}
    for r in shown:
        grouped.setdefault(key(r), []).append(r)
    groups: list[dict[str, Any]] = []
    for k, members in grouped.items():
        langs: Counter[str] = Counter()
        for r in members:
            langs[shown_lang(r.lang, r.path)] += r.code
        groups.append(
            {
                "key": k,
                **_totals(members),
                "symbols": sum(sum(r.kinds.values()) for r in members),
                "languages": dict(langs.most_common()),
            }
        )
    groups.sort(key=lambda g: (-g["code"], g["key"]))

    total = _totals(shown)
    by_lang: dict[str, list[FileStatRow]] = {}
    for r in shown:
        by_lang.setdefault(shown_lang(r.lang, r.path), []).append(r)
    languages: list[dict[str, Any]] = [
        {
            "lang": lang,
            "files": len(members),
            "code": sum(r.code for r in members),
            "file_share": _share(len(members), total["files"]),
            "code_share": _share(sum(r.code for r in members), total["code"]),
        }
        for lang, members in by_lang.items()
    ]
    languages.sort(key=lambda x: (-x["code"], x["lang"]))

    kinds: Counter[str] = Counter()
    for r in shown:
        kinds.update(r.kinds)
    largest = sorted(shown, key=lambda r: (-r.code, r.path))[:TOP]
    return {
        "path_prefix": prefix,
        "group_by": group_by,
        "include_tests": include_tests,
        "include_generated": include_generated,
        "app": _totals([r for r in rows if not r.is_test]),
        "tests": _totals([r for r in rows if r.is_test]),
        "generated_files": sum(r.is_generated for r in under),
        "languages": languages,
        "groups": groups[:limit],
        "truncated": len(groups) > limit,
        "symbol_kinds": dict(sorted(kinds.items())),
        "largest_files": [{"path": r.path, "lang": shown_lang(r.lang, r.path), "code": r.code} for r in largest],
        "largest_functions": [
            {
                "id": s.id,
                "name": s.name,
                "qualname": s.qualname,
                "kind": s.kind,
                "path": s.path,
                "start_line": s.start_line,
                "end_line": s.end_line,
                "lines": s.end_line - s.start_line + 1,
            }
            for s in functions
        ],
    }
