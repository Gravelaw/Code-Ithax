"""Index a generated Python or C++ project of N files and print timings (NFR-01, NFR-02, NFR-03, IDX-06).

Run: uv run python scripts/bench_index.py [--check] [--cpp] [N ...]   (default: 250 1000), or
     uv run python scripts/bench_index.py [--check] --real FOLDER ...

5300 files is about 100,000 lines, the size NFR-01 and NFR-03 are set for. ``--cpp`` generates C++ headers and
sources instead of Python modules (``make_cpp_project``).

With ``--check`` it exits 1 when a size of at least 100,000 lines misses a budget of the spec (BUDGETS):
CI runs ``--check 5300`` so a change that makes indexing or a query slower than its target fails. The
peak memory of the full index (NFR-05: under 1.5 GB for 1 million lines), summed over this process and
the parse pool's workers (TreeSampler), is printed for every size and checked from 1,000,000 lines
(``--check 50000``, about 4 minutes on 4 cores; not run in CI).

With ``--real FOLDER ...`` it measures copies of real projects instead (``bench_real``): it reads them and
runs nothing of theirs.

For each size it prints the full-index time per file, the time to re-index after one file
changes (``one_change``: a pass that walks the tree; ``one_saved``: the watcher's pass over the saved
file only), and the median time of the NFR-03 queries through the service layer: symbol search, a
2-hop focus graph (the slower of an ordinary symbol and a hub that every module calls) and project
stats. Each generated module defines functions and a class, imports
two earlier modules and calls into them, so the edge count grows with the file count as in a real
project. The point is the
scaling: per-file time should stay flat as N grows, and one changed file should cost about the
same whatever N is.
"""

from __future__ import annotations

import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from codeithax.core.models import SymbolKind
from codeithax.index.indexer import index_workspace
from codeithax.store.repo import Store

QUERY_RUNS = 7
CHANGES = 3  # changed files timed, of each kind
# The spec's targets (NFR-01 to NFR-03), checked with --check on a project of 100,000 lines or more.
BUDGETS = {"full": 60.0, "one_change": 1.0, "one_saved": 1.0, "search": 50.0, "focus2": 200.0, "stats": 300.0}
BUDGET_LINES = 100_000
MEMORY_BUDGET_MB = 1500.0  # NFR-05, for a project of MEMORY_LINES or more
MEMORY_LINES = 1_000_000


def peak_rss_mb() -> float | None:
    """The highest resident memory of this process or of one finished child so far, in MB; None where the
    platform does not say (Windows). A lifetime peak of single processes: the fallback where there is no
    /proc to sample (TreeSampler)."""
    try:
        import resource
    except ImportError:
        return None
    unit = 1 if sys.platform == "darwin" else 1024  # macOS reports bytes, Linux kilobytes
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return max(own, kids) * unit / 2**20


def tree_rss_mb(pid: int, procs: dict[int, tuple[int, int]]) -> float:
    """The summed resident memory, in MB, of ``pid`` and all its descendants, from ``procs``: process id ->
    (parent id, resident bytes)."""
    kids: dict[int, list[int]] = {}
    for p, (ppid, _) in procs.items():
        kids.setdefault(ppid, []).append(p)
    total, todo, seen = 0, [pid], set()
    while todo:
        p = todo.pop()
        if p in seen or p not in procs:
            continue
        seen.add(p)
        total += procs[p][1]
        todo += kids.get(p, [])
    return total / 2**20


def read_procs() -> dict[int, tuple[int, int]]:
    """Every process in /proc as id -> (parent id, resident bytes); processes that end while read are left out."""
    page = os.sysconf("SC_PAGE_SIZE")
    out: dict[int, tuple[int, int]] = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            stat = Path(f"/proc/{d}/stat").read_text()
            resident = int(Path(f"/proc/{d}/statm").read_text().split()[1])
        except (OSError, IndexError, ValueError):
            continue
        ppid = int(stat[stat.rindex(")") + 2 :].split()[1])  # after "pid (comm) state"
        out[int(d)] = (ppid, resident * page)
    return out


class TreeSampler:
    """Samples the summed resident memory of this process and its children (the parse pool's workers run at
    once, so their memory adds up) every ``interval`` seconds while in a ``with`` block; ``peak_mb`` is
    the highest sample, for that block only. Where there is no /proc (macOS, Windows) it falls back to
    ``peak_rss_mb`` (a lifetime peak of single processes) and ``summed`` is False."""

    def __init__(self, interval: float = 0.2, reader: Callable[[], dict[int, tuple[int, int]]] | None = None):
        self.interval = interval
        self.summed = reader is not None or os.path.isdir("/proc/self")
        self.reader = reader or read_procs
        self.peak_mb: float | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def sample(self) -> None:
        rss = tree_rss_mb(os.getpid(), self.reader())
        self.peak_mb = rss if self.peak_mb is None else max(self.peak_mb, rss)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.sample()

    def __enter__(self) -> TreeSampler:
        if self.summed:
            self.sample()
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        if self.summed:
            self._stop.set()
            self._thread.join()
            self.sample()
        else:
            self.peak_mb = peak_rss_mb()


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


def make_cpp_project(root: Path, n: int) -> None:
    """n C++ files, 20 lines each: n // 2 pairs of a header ``mI.h`` and a source ``mI.cpp``.

    Each header declares a namespace ``pI`` with three functions (two overloads of one name) and a
    class, and includes the header of module I // 2, so include chains are about log2(n) deep, as in
    a project whose headers include a few lower-level ones. Each source includes its own header and
    those of two earlier modules and of module 0, binds names with a using directive and a using
    declaration (ADR-41), and calls across them, so the scope tier and the overload checks
    (``Store._settle_cpp``) have work in every file. ``p0::f0_2`` is the hub every module calls.
    """
    src = root / "src"
    src.mkdir(parents=True)
    for i in range(max(n // 2, 1)):
        a, b = max(i - 1, 0), max(i - 7, 0)
        up = f'#include "m{i // 2}.h"' if i else "// the root of every include chain"
        header = [
            "#pragma once",
            up,
            f"namespace p{i} {{",
            f"// Functions of module {i}.",
            f"int f{i}_0(int x);",
            f"int f{i}_1(int x);",
            f"int f{i}_2(int x);",
            f"int f{i}_2(int x, int y);",
            "",
            f"class C{i} {{",
            " public:",
            "  int run();",
            "  int size() const { return 1; }",
            "",
            " private:",
            "  int value_ = 0;",
            "};",
            "",
            f"}}  // namespace p{i}",
            "",
        ]
        source = [
            f'#include "m{i}.h"',
            f'#include "m{a}.h"',
            f'#include "m{b}.h"',
            '#include "m0.h"',
            "",
            f"using namespace p{a};",
            "",
            f"namespace p{i} {{",
            f"int f{i}_0(int x) {{ return f{a}_0(x) + p{b}::f{b}_1(x) + 0; }}",
            f"int f{i}_1(int x) {{",
            "  using p0::f0_2;",
            "  return f0_2(x) + f0_2(x, 1);",
            "}",
            f"int f{i}_2(int x) {{ return f{i}_2(x, 2); }}",
            f"int f{i}_2(int x, int y) {{ return f{i}_0(x) + y; }}",
            "",
            f"int C{i}::run() {{ return f{i}_0(1) + f{i}_1(2) + size(); }}",
            "",
            f"}}  // namespace p{i}",
            "",
        ]
        (src / f"m{i}.h").write_text("\n".join(header))
        (src / f"m{i}.cpp").write_text("\n".join(source))


def age(root: Path) -> None:
    """Date every file a minute back, as files saved well before indexing are in a real project;
    otherwise every file is "racy" (changed within 2 s of being read) and the one-change pass reads
    them all again. Every file: the C++ headers and sources too."""
    old = time.time_ns() - 60_000_000_000
    for f in root.rglob("*"):
        if f.is_file():
            os.utime(f, ns=(old, old))


def _left_out(folder: str, names: list[str]) -> set[str]:
    """What a copied project leaves behind: links too, because writing to one changes the file it names."""
    return {n for n in names if n in (".git", "node_modules") or (Path(folder) / n).is_symlink()}


def bench_real(source: Path) -> dict[str, float]:
    """The same measures on a copy of a real project: its hub is the function with the most callers, and
    the file saved is the hub's own, the one the most other files depend on. Nothing of the project runs."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / source.name
        shutil.copytree(source, root, ignore=_left_out)
        age(root)
        store = Store(Path(tmp) / "data")
        with TreeSampler() as mem:
            t0 = time.perf_counter()
            index_workspace(root, store)
            full = time.perf_counter() - t0
        counts = store.counts()
        called = Counter(e[1] for e in store.edge_snapshot() if e[2] == "calls")
        by_calls = [s for s, _ in called.most_common()]
        lines = 0
        for path in store.indexed_paths():
            lines += (root / path).read_bytes().count(b"\n") + 1
        if not by_calls:
            store.close()
            print(f"{source.name}: files={counts.get('files', 0)} lines={lines} full={full:.2f}s (no calls to measure)")
            return {"lines": lines, "full": full}
        hub, middle = by_calls[0], by_calls[len(by_calls) // 2]
        rel = hub.split(":")[1]
        target = root / rel
        comment = "\n# a line more\n" if target.suffix in (".py", ".pyi") else "\n// a line more\n"
        took = []
        for paths in (None, [rel]):
            with target.open("a", encoding="utf-8") as f:
                f.write(comment)
            t0 = time.perf_counter()
            index_workspace(root, store, paths=paths)
            took.append(time.perf_counter() - t0)
        store.close()
        names = (middle, hub, hub.rsplit(".", 1)[-1].rsplit(":", 1)[-1])
        search, focus, stats = queries(root, Path(tmp) / "home", *names)
    print(
        f"{source.name}: files={counts.get('files', 0)} lines={lines} edges={counts.get('edges', 0)} "
        f"full={full:.2f}s one_change={took[0]:.3f}s one_saved={took[1]:.3f}s search={search:.1f}ms "
        f"focus2={focus:.1f}ms stats={stats:.1f}ms"
        + (f" peak_rss={mem.peak_mb:.0f}MB" if mem.peak_mb is not None else "")
        + f" (hub {hub}, {called[hub]} calls)",
        flush=True,
    )
    result = {"lines": lines, "full": full, "one_change": took[0], "one_saved": took[1]}
    result |= {"search": search, "focus2": focus, "stats": stats}
    return result | ({"rss_mb": mem.peak_mb} if mem.peak_mb is not None else {})


def bench(n: int, cpp: bool = False) -> dict[str, float]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "proj"
        (make_cpp_project if cpp else make_project)(root, n)
        age(root)
        store = Store(Path(tmp) / "data")
        with TreeSampler() as mem:
            t0 = time.perf_counter()
            index_workspace(root, store)
            full = time.perf_counter() - t0
        rss = mem.peak_mb
        edges = store.counts().get("edges", 0)
        kinds = {k: sum(1 for e in store.edge_snapshot() if e[2] == k) for k in ("calls", "imports")}
        target = root / "src" / f"m{n // 4}.cpp" if cpp else root / "pkg" / f"m{n // 2}.py"
        rel = target.relative_to(root).as_posix()
        added = "int extra{}() {{ return 1; }}\n" if cpp else "\n\ndef extra{}():\n    return 1\n"
        # A pass that walks the tree, then one as the watcher re-indexes a saved file (NFR-02: only that
        # path). The median of three changes each: timed once, one stall of a shared runner failed CI.
        walks: list[float] = []
        saves: list[float] = []
        for i in range(2 * CHANGES):
            with target.open("a") as f:
                f.write(added.format(i))
            t0 = time.perf_counter()
            index_workspace(root, store, paths=[rel] if i % 2 else None)
            (saves if i % 2 else walks).append(time.perf_counter() - t0)
        one, saved = statistics.median(walks), statistics.median(saves)
        store.close()
        lines = sum(f.read_text().count("\n") + 1 for f in root.rglob("*") if f.is_file())
        search, focus, stats = queries(root, Path(tmp) / "home", *generated_names(n, cpp))
    print(
        f"{'cpp ' if cpp else ''}files={n:6d} lines={lines:7d} edges={edges:7d} full={full:7.2f}s "
        f"per_file={1000 * full / n:6.2f}ms "
        f"one_change={one:6.3f}s one_saved={saved:6.3f}s "
        f"search={search:6.1f}ms focus2={focus:6.1f}ms stats={stats:6.1f}ms"
        + (f" peak_rss={rss:6.0f}MB" if rss is not None else ""),
        flush=True,
    )
    result = {"lines": lines, "full": full, "one_change": one, "one_saved": saved, "search": search, "focus2": focus}
    result["stats"] = stats
    return result | kinds | ({"rss_mb": rss} if rss is not None else {})


def over_budget(result: dict[str, float]) -> list[str]:
    """The budgets a run misses, as ``name=value > budget``: the time budgets, set for 100,000 lines, from
    that size up to a million lines; from a million lines the memory budget only (NFR-05)."""
    if result["lines"] < BUDGET_LINES:
        return []
    if result["lines"] < MEMORY_LINES:
        return [f"{k}={result[k]:.3f} > {b}" for k, b in BUDGETS.items() if result.get(k, 0) > b]
    rss = result.get("rss_mb")
    return [f"rss_mb={rss:.0f} > {MEMORY_BUDGET_MB:.0f}"] if rss is not None and rss > MEMORY_BUDGET_MB else []


def _median_ms(call: Callable[[], object]) -> float:
    call()  # warm the page cache and SQLite's statement cache, as a running server would be
    times = []
    for _ in range(QUERY_RUNS):
        t0 = time.perf_counter()
        call()
        times.append(1000 * (time.perf_counter() - t0))
    return statistics.median(times)


def generated_names(n: int, cpp: bool) -> tuple[str, str, str]:
    """An ordinary function's ID, a hub's (called from every module: the walk fills the 2,000-node cap,
    NFR-04) and a name to search, in a generated project of ``n`` modules."""
    if not cpp:
        return f"py:pkg/m{n // 2}.py:f{n // 2}_0", "py:pkg/m0.py:f0_2", f"f{n // 3}"
    # Tagless: queries() finds the overload-tagged ID by name.
    return f"f{n // 4}_0", "f0_2", f"f{n // 6}"


def queries(root: Path, home: Path, mid: str, hub: str, name: str) -> tuple[float, float, float]:
    """NFR-03: symbol search under 50 ms, a 2-hop focus graph under 200 ms, project stats under 300 ms."""
    os.environ["CODEITHAX_HOME"] = str(home)  # the workspace store goes there, not in the user's home
    from codeithax.services.core import Services

    services = Services(workers=1)
    try:
        wid = str(services.open_workspace(root)["id"])
        ws = services.workspaces.get(wid)
        index_workspace(ws.root, ws.store)
        mid, hub = (
            s if ":" in s else ws.store.search_symbols(s, kinds=[SymbolKind.FUNCTION])[0].id for s in (mid, hub)
        )
        return (
            _median_ms(lambda: services.search_symbols(wid, name)),
            max(
                _median_ms(lambda: services.focus_graph(wid, mid, hops=2)),
                _median_ms(lambda: services.focus_graph(wid, hub, hops=2, limit=2000)),
            ),
            _median_ms(lambda: services.project_stats(wid)),
        )
    finally:
        services.close()


def main(argv: list[str]) -> int:
    check = "--check" in argv
    cpp = "--cpp" in argv
    if "--real" in argv:
        folders = [Path(a) for a in argv if a not in ("--check", "--real")]
        missed = [f"{f.name}: {m}" for f in folders for m in over_budget(bench_real(f.resolve()))]
        for m in missed:
            print(f"over budget: {m}", file=sys.stderr)
        return 1 if check and missed else 0
    sizes = [int(a) for a in argv if a not in ("--check", "--cpp")] or [250, 1000]
    if check and not any(n * 20 >= BUDGET_LINES for n in sizes):  # a module is 20 lines
        print("--check needs a size of at least 100,000 lines (5,000 files or more)", file=sys.stderr)
        return 2
    missed = [m for n in sizes for m in over_budget(bench(n, cpp) if cpp else bench(n))]
    for m in missed:
        print(f"over budget: {m}", file=sys.stderr)
    return 1 if check and missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
