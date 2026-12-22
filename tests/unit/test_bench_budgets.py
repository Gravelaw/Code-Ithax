"""The benchmark's budget check (NFR-01 to NFR-03): what makes CI's timed job fail."""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest


def _load(name: str) -> ModuleType:
    """Import scripts/<name>.py without adding scripts/ to sys.path for the whole session."""
    path = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load("bench_index")
FAST = {"lines": 106_000, "full": 9.0, "one_change": 0.2, "one_saved": 0.1, "search": 0.3, "focus2": 155.0}
FAST["stats"] = 94.0


def test_the_budgets_are_the_spec_targets() -> None:
    assert bench.BUDGETS == {
        "full": 60.0, "one_change": 1.0, "one_saved": 1.0, "search": 50.0, "focus2": 200.0, "stats": 300.0
    }  # fmt: skip


def test_a_run_within_budget_passes() -> None:
    assert bench.over_budget(FAST) == []


@pytest.mark.parametrize("key", ["full", "one_change", "one_saved", "search", "focus2", "stats"])
def test_each_budget_can_fail(key: str) -> None:
    slow = FAST | {key: bench.BUDGETS[key] * 1.01}
    assert [m.split("=")[0] for m in bench.over_budget(slow)] == [key]


def test_a_small_run_is_not_judged() -> None:
    assert bench.over_budget(FAST | {"lines": 99_999, "full": 600.0}) == []


def test_memory_is_judged_from_a_million_lines() -> None:
    big = FAST | {"lines": 1_000_001, "rss_mb": 1501.0}
    assert bench.over_budget(big) == ["rss_mb=1501 > 1500"]  # NFR-05
    assert bench.over_budget(big | {"rss_mb": 622.0, "full": 83.0, "focus2": 829.0}) == []  # times: 100k only
    assert bench.over_budget(FAST | {"rss_mb": 9000.0}) == []  # 100,000 lines: not judged on memory
    assert bench.over_budget(big | {"rss_mb": None}) == []  # a platform that does not say


def test_peak_memory_is_read_where_the_platform_says() -> None:
    rss = bench.peak_rss_mb()
    if sys.platform == "win32":
        assert rss is None
    else:
        assert rss is not None and 10 < rss < 100_000


def test_tree_memory_sums_a_process_and_its_descendants() -> None:
    mb = 2**20
    procs = {10: (1, 100 * mb), 11: (10, 50 * mb), 12: (10, 50 * mb), 13: (11, 25 * mb), 20: (1, 999 * mb)}
    assert bench.tree_rss_mb(10, procs) == 225.0  # the parent and three workers; not the unrelated 20
    assert bench.tree_rss_mb(11, procs) == 75.0
    assert bench.tree_rss_mb(99, procs) == 0.0


def test_the_sampler_keeps_the_peak_of_its_own_block(monkeypatch: pytest.MonkeyPatch) -> None:
    mb, me = 2**20, os.getpid()
    samples = iter([{me: (1, 100 * mb)}, {me: (1, 100 * mb), 7: (me, 400 * mb), 8: (me, 400 * mb)}])
    last = {me: (1, 120 * mb)}
    with bench.TreeSampler(interval=3600, reader=lambda: next(samples, last)) as mem:
        mem.sample()  # the workers run: 900 MB in all, though no single process passes 400
    assert mem.summed and mem.peak_mb == 900.0
    with bench.TreeSampler(interval=3600, reader=lambda: {me: (1, 120 * mb)}) as again:
        pass
    assert again.peak_mb == 120.0  # a later block does not report the earlier peak


def test_the_sampler_reads_this_process_where_there_is_proc() -> None:
    with bench.TreeSampler(interval=0.01) as mem:
        time.sleep(0.05)
    if mem.summed:
        assert mem.peak_mb is not None and 10 < mem.peak_mb < 100_000
    else:
        assert mem.peak_mb is None or mem.peak_mb > 10  # the lifetime fallback


def test_check_refuses_a_size_too_small_to_judge(capsys: pytest.CaptureFixture[str]) -> None:
    assert bench.main(["--check", "250"]) == 2
    assert "100,000 lines" in capsys.readouterr().err


def test_a_module_is_twenty_lines(tmp_path: Path) -> None:
    bench.make_project(tmp_path, 10)  # the size check in main counts 20 lines a module
    lines = sum(f.read_text().count("\n") + 1 for f in (tmp_path / "pkg").glob("m*.py"))
    assert lines == 200


def test_check_fails_a_run_over_budget(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(bench, "bench", lambda n: FAST | {"focus2": 250.0})
    assert bench.main(["--check", "5300"]) == 1
    assert "over budget: focus2=250.000 > 200.0" in capsys.readouterr().err
    assert bench.main(["5300"]) == 0  # without --check a miss is printed, not fatal
    monkeypatch.setattr(bench, "bench", lambda n: FAST)
    assert bench.main(["--check", "5300"]) == 0


def test_a_cpp_file_is_twenty_lines(tmp_path: Path) -> None:
    bench.make_cpp_project(tmp_path, 10)  # five headers and five sources, as the size check counts
    files = sorted((tmp_path / "src").iterdir())
    assert len(files) == 10
    assert sum(f.read_text().count("\n") + 1 for f in files) == 200


def test_the_cpp_benchmark_binds_its_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEITHAX_HOME", str(tmp_path / "home"))
    result = bench.bench(16, cpp=True)
    assert result["lines"] == 326 and result["focus2"] >= 0  # 320 and the lines the six changes add
    assert result["one_saved"] >= 0
    # Every call of the generated sources is bound (9 a module), and every include: a source includes
    # its own header and those of modules i - 1, i - 7 and 0, a header that of module i // 2.
    includes = sum(len({i, max(i - 1, 0), max(i - 7, 0), 0}) + (i > 0) for i in range(8))
    assert (result["calls"], result["imports"]) == (8 * 9, includes)


def test_every_generated_file_is_dated_back(tmp_path: Path) -> None:
    bench.make_cpp_project(tmp_path / "cpp", 4)
    bench.make_project(tmp_path / "py", 2)
    bench.age(tmp_path)
    files = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert {f.suffix for f in files} == {".h", ".cpp", ".py"}
    assert all(f.stat().st_mtime_ns < time.time_ns() - 50_000_000_000 for f in files)  # none is racy


def test_a_real_project_is_measured_on_a_copy(
    py_small: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CODEITHAX_HOME", str(py_small.parent / "home"))
    before = {f: f.read_bytes() for f in py_small.rglob("*") if f.is_file()}
    assert bench.main(["--check", "--real", str(py_small)]) == 0  # under 100,000 lines: not judged
    assert "files=" in capsys.readouterr().out
    assert {f: f.read_bytes() for f in py_small.rglob("*") if f.is_file()} == before
    monkeypatch.setattr(bench, "bench_real", lambda f: FAST | {"one_saved": 2.0})
    assert bench.main(["--check", "--real", str(py_small)]) == 1
    assert f"over budget: {py_small.name}: one_saved=2.000 > 1.0" in capsys.readouterr().err


def test_a_real_project_with_links_leaves_the_linked_files_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CODEITHAX_HOME", str(tmp_path / "home"))
    shared = tmp_path / "shared.py"
    shared.write_text("def f():\n    return 1\n\n\ndef g():\n    return f()\n")
    project = tmp_path / "proj"
    project.mkdir()
    (project / "own.py").write_text("x = 1\n")
    try:
        (project / "a.py").symlink_to(shared)
    except OSError:
        pytest.skip("this account may not make links")
    before = (shared.read_bytes(), shared.stat().st_mtime_ns)
    assert bench.main(["--real", str(project), str(project)]) == 0  # no calls left: the next is still measured
    assert capsys.readouterr().out.count("proj: files=1 lines=2") == 2
    assert (shared.read_bytes(), shared.stat().st_mtime_ns) == before
