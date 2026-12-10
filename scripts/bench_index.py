"""Index a generated Python project of N files and print timings (NFR-01, NFR-02, NFR-03, IDX-06).

Run: uv run python scripts/bench_index.py [N ...]   (default: 250 1000; 5300 files is about 100,000
lines, the size NFR-01 and NFR-03 are set for)

For each size it prints the full-index time per file, the time to re-index after one file
changes, and the median time of the NFR-03 queries through the service layer: symbol search, a
2-hop focus graph (the slower of an ordinary symbol and a hub that every module calls) and project
stats. Each generated module defines functions and a class, imports
two earlier modules and calls into them, so the edge count grows with the file count as in a real
project. The point is the
scaling: per-file time should stay flat as N grows, and one changed file should cost about the
same whatever N is.
"""

from __future__ import annotations

import os
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store

QUERY_RUNS = 7


def make_project(root: Path, n: int) -> None:
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    for i in range(n):
        a, b = max(i - 1, 0), max(i - 7, 0)
        lines = [f"from pkg.m{a} import f{a}_0", f"from pkg import m{b}", "from pkg.m0 import f0_2", ""]
        for j in range(4):
            lines += [f"def f{i}_{j}(x):", f"    return f{a}_0(x) + m{b}.f{b}_1(x) + {j}", ""]
        # Every class calls f0_2, a hub with thousands of callers, as a widely used helper would have.
        lines += [f"class C{i}:", "    def run(self):", f"        return f{i}_0(1) + f{i}_3(2) + f0_2(0)", ""]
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
        lines = sum(f.read_text().count("\n") + 1 for f in root.rglob("*.py"))
        search, focus, stats = queries(root, Path(tmp) / "home", n)
    print(
        f"files={n:6d} lines={lines:7d} edges={edges:7d} full={full:7.2f}s per_file={1000 * full / n:6.2f}ms "
        f"one_change={one:6.3f}s search={search:6.1f}ms focus2={focus:6.1f}ms stats={stats:6.1f}ms"
    )


def _median_ms(call: Callable[[], object]) -> float:
    call()  # warm the page cache and SQLite's statement cache, as a running server would be
    times = []
    for _ in range(QUERY_RUNS):
        t0 = time.perf_counter()
        call()
        times.append(1000 * (time.perf_counter() - t0))
    return statistics.median(times)


def queries(root: Path, home: Path, n: int) -> tuple[float, float, float]:
    """NFR-03: symbol search under 50 ms, a 2-hop focus graph under 200 ms, project stats under 300 ms."""
    os.environ["CODEITHAX_HOME"] = str(home)  # the workspace store goes there, not in the user's home
    from codeithax.services.core import Services

    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        mid = f"py:pkg/m{n // 2}.py:f{n // 2}_0"
        hub = "py:pkg/m0.py:f0_2"  # called from every module: the walk fills the 2,000-node cap (NFR-04)
        return (
            _median_ms(lambda: services.search_symbols(wid, f"f{n // 3}")),
            max(
                _median_ms(lambda: services.focus_graph(wid, mid, hops=2)),
                _median_ms(lambda: services.focus_graph(wid, hub, hops=2, limit=2000)),
            ),
            _median_ms(lambda: services.project_stats(wid)),
        )
    finally:
        services.close()


def main(argv: list[str]) -> int:
    for n in [int(a) for a in argv] or [250, 1000]:
        bench(n)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
