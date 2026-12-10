"""Index a generated Python project of N files and print timings (NFR-01, IDX-06).

Run: uv run python scripts/bench_index.py [N ...]   (default: 250 1000)

For each size it prints the full-index time per file, and the time to re-index after one file
changes. Each generated module defines functions and a class, imports two earlier modules and calls
into them, so the edge count grows with the file count as in a real project. The point is the
scaling: per-file time should stay flat as N grows, and one changed file should cost about the
same whatever N is.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store


def make_project(root: Path, n: int) -> None:
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    for i in range(n):
        a, b = max(i - 1, 0), max(i - 7, 0)
        lines = [f"from pkg.m{a} import f{a}_0", f"from pkg import m{b}", ""]
        for j in range(4):
            lines += [f"def f{i}_{j}(x):", f"    return f{a}_0(x) + m{b}.f{b}_1(x) + {j}", ""]
        lines += [f"class C{i}:", "    def run(self):", f"        return f{i}_0(1) + f{i}_3(2)", ""]
        (pkg / f"m{i}.py").write_text("\n".join(lines))


def bench(n: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "proj"
        make_project(root, n)
        # Files saved well before indexing, as in a real project; otherwise every file is "racy"
        # (changed within 2 s of being read) and the one-change pass re-reads them all.
        old = time.time_ns() - 60_000_000_000
        for f in root.rglob("*.py"):
            os.utime(f, ns=(old, old))
        store = Store(Path(tmp) / "data")
        t0 = time.perf_counter()
        index_workspace(root, store)
        full = time.perf_counter() - t0
        edges = store.counts().get("edges", 0)
        target = root / "pkg" / f"m{n // 2}.py"
        target.write_text(target.read_text() + "\n\ndef extra():\n    return 1\n")
        t0 = time.perf_counter()
        index_workspace(root, store)
        one = time.perf_counter() - t0
        store.close()
    print(f"files={n:6d} edges={edges:7d} full={full:7.2f}s per_file={1000 * full / n:6.2f}ms one_change={one:6.3f}s")


def main(argv: list[str]) -> int:
    for n in [int(a) for a in argv] or [250, 1000]:
        bench(n)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
