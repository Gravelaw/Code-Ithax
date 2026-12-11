"""Index a repository, by default this one, and check that every language it holds was read (build plan
principle 4, "Dogfood").

Run: uv run python scripts/dogfood.py [PATH] [--langs py,ts,js,cpp]

It prints, per language, the files, symbols, files with parser errors and files that failed, and exits 1
when a file failed or a language of ``--langs`` has no symbols. This repository holds Python, the web
client's TypeScript and JavaScript, and C++ in its test fixtures, so a run on it covers every adapter.
Parser errors are reported, not failed: C++ test macros such as Catch2's ``TEST_CASE`` are not C++ that
the grammar knows, and the file is still indexed.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store

LANGS: tuple[str, ...] = ("py", "ts", "js", "cpp")


def dogfood(root: Path, langs: tuple[str, ...] = LANGS) -> list[str]:
    """What is wrong with an index of ``root``: failed files and languages without symbols."""
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        try:
            index_workspace(root, store)
            files = store.file_rows()
            stats = store.file_stats()
        finally:
            store.close()
    symbols: dict[str, int] = {}
    for st in stats:
        symbols[st.lang] = symbols.get(st.lang, 0) + sum(st.kinds.values())
    for lang in sorted({f.lang for f in files}):
        mine = [f for f in files if f.lang == lang]
        errors = sum(f.parse_errors > 0 for f in mine)
        fails = sum(f.state == "failed" for f in mine)
        count = symbols.get(lang, 0)
        print(f"{lang:4s} files={len(mine):5d} symbols={count:6d} parse_errors={errors:3d} failed={fails:3d}")
    failed = [f"failed: {f.path}: {f.error}" for f in files if f.state == "failed"]
    return failed + [f"no {lang} symbols" for lang in langs if not symbols.get(lang)]


def main(argv: list[str]) -> int:
    langs = LANGS
    if "--langs" in argv:
        i = argv.index("--langs")
        langs = tuple(x for x in argv[i + 1].split(",") if x)
        argv = argv[:i] + argv[i + 2 :]
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[1]
    problems = dogfood(root, langs)
    for p in problems:
        print(p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
