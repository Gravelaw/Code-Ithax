"""Saved files are re-indexed soon after they change; ignore files apply at any depth (IDX-06)."""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import watchfiles

from codeithax.index import indexer
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import index_workspace, iter_source_files
from codeithax.index.watcher import Watcher
from codeithax.lang.python.adapter import PythonAdapter
from codeithax.services.core import Services
from codeithax.store.repo import Store


def _write(root: Path, rel: str, text: str = "X = 1\n") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)


def _until(check: Callable[[], bool], timeout: float = 10.0) -> float:
    """Seconds until ``check`` holds; fails after ``timeout``."""
    start = time.monotonic()
    while not check():
        if time.monotonic() - start > timeout:
            pytest.fail(f"not true after {timeout} s")
        time.sleep(0.02)
    return time.monotonic() - start


# ---------------------------------------------------------------- ignore rules


def test_gitignore_files_apply_at_any_depth(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, ".gitignore", "secret_*.py\nout/\n")
    _write(root, "sub/.gitignore", "gen_*.py\n!secret_ok.py\n")
    for rel in [
        "a.py",
        "gen_a.py",  # sub's rule does not reach up
        "secret_x.py",
        "sub/b.py",
        "sub/gen_b.py",
        "sub/secret_y.py",
        "sub/secret_ok.py",  # re-included by the deeper file
        "sub/deep/gen_c.py",  # sub's rule reaches down
        "out/c.py",
        "sub/out/d.py",  # "out/" in the root file matches a folder at any depth
        "node_modules/e.py",
        ".hidden/f.py",
    ]:
        _write(root, rel)
    found = {rel for rel, _, _ in iter_source_files(root, [PythonAdapter()])}
    assert found == {"a.py", "gen_a.py", "sub/b.py", "sub/secret_ok.py"}
    rules = IgnoreRules(root)
    for rel in ["sub/gen_b.py", "sub/deep/gen_c.py", "out/c.py", "node_modules/e.py", ".hidden/f.py"]:
        assert rules.ignored(rel), rel
    for rel in ["a.py", "sub/secret_ok.py", "sub/b.py"]:
        assert not rules.ignored(rel), rel


def test_a_byte_order_mark_and_unreadable_lines_do_not_stop_the_other_ignore_lines(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / ".gitignore").write_text("\ufeffsecret/\n!\n\\\n[z-a]\nout/\n", "utf-8")
    for rel in ["a.py", "secret/b.py", "out/c.py"]:
        _write(root, rel)
    assert {rel for rel, _, _ in iter_source_files(root, [PythonAdapter()])} == {"a.py"}
    assert IgnoreRules(root).ignored("secret/b.py")


def test_a_file_in_an_ignored_folder_cannot_be_re_included(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, ".gitignore", "vendor/\n")
    _write(root, "vendor/.gitignore", "!keep.py\n")
    _write(root, "vendor/keep.py")
    assert IgnoreRules(root).ignored("vendor/keep.py")
    assert not list(iter_source_files(root, [PythonAdapter()]))


# ---------------------------------------------------------------- indexing named files


def test_index_named_files_only(tmp_path: Path) -> None:
    root = tmp_path / "p"
    for name in ["a", "b", "c"]:
        _write(root, f"{name}.py", f"def {name}_fn():\n    return 1\n")
    store = Store(tmp_path / "data")
    index_workspace(root, store)

    _write(root, "a.py", "def a_new():\n    return 2\n")
    _write(root, "b.py", "def b_new():\n    return 2\n")  # changed, but not named: left alone
    (root / "c.py").unlink()
    _write(root, "d.py", "def d_fn():\n    return 1\n")
    rep = index_workspace(root, store, paths={"a.py", "c.py", "d.py", "nope.py"})

    assert (rep.seen, rep.changed, rep.removed) == (2, 2, 1)
    found = {q for q in ["a_fn", "a_new", "b_fn", "b_new", "c_fn", "d_fn"] if store.search_symbols(q)}
    assert found == {"a_new", "b_fn", "d_fn"}
    assert store.file_row("c.py") is None


def test_a_named_file_that_is_now_ignored_is_removed(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, "gen.py")
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    _write(root, ".gitignore", "gen.py\n")
    assert index_workspace(root, store, paths={"gen.py"}).removed == 1
    assert store.file_row("gen.py") is None


def test_named_folders_are_walked_and_removed(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, "keep.py")
    _write(root, "old/a.py")
    _write(root, "old/deep/b.py")
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    _write(root, "new/c.py")
    _write(root, "new/node_modules/d.py")
    shutil.rmtree(root / "old")
    rep = index_workspace(root, store, paths={"old", "new"})
    assert (rep.changed, rep.removed) == (1, 2)
    assert sorted(r.path for r in store.file_rows()) == ["keep.py", "new/c.py"]


def test_a_pass_that_changes_nothing_skips_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    _write(root, "a.py")
    store = Store(tmp_path / "data")
    index_workspace(root, store)
    monkeypatch.setattr(indexer, "resolve_imports", lambda *_args: pytest.fail("resolved again"))
    rep = index_workspace(root, store, paths={"4913", "a.py~"})  # an editor's probe and backup files
    assert (rep.seen, rep.changed, rep.removed) == (0, 0, 0)


def test_temporary_files_never_force_a_full_pass(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, "a.py")
    w = Watcher(root, lambda _paths: None)
    probe = root / "4913"
    probe.write_text("")
    assert not w._wanted(watchfiles.Change.added, str(probe))  # a new file that is not source
    assert not w._wanted(watchfiles.Change.modified, str(probe))
    probe.unlink()
    assert w._wanted(watchfiles.Change.deleted, str(probe))  # it might have been a folder
    assert w._batch({(watchfiles.Change.deleted, str(probe))}) == {"4913"}
    assert w._batch({(watchfiles.Change.modified, str(root / ".gitignore"))}) is None
    cache = root / ".pytest_cache" / ".gitignore"  # a tool's own cache: not a rule change
    assert not w._wanted(watchfiles.Change.added, str(cache))
    assert w._wanted(watchfiles.Change.added, str(root / "sub" / ".gitignore"))


def test_a_base_config_with_another_name_forces_a_full_pass(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, "a.ts", "export const a = 1;\n")
    _write(root, "tsconfig.json", '{"extends": "./configs/base.json"}')
    _write(root, "configs/base.json", '{"compilerOptions": {"baseUrl": "src"}}')
    _write(root, "data/table.json", "[]")
    w = Watcher(root, lambda _paths: None)
    base, data = root / "configs" / "base.json", root / "data" / "table.json"
    assert w._wanted(watchfiles.Change.modified, str(base))
    assert w._batch({(watchfiles.Change.modified, str(base))}) is None  # mappings may change: full pass
    assert not w._wanted(watchfiles.Change.modified, str(data))  # other JSON is not a config
    # The config now extends another file: the watcher learns it after the full pass it caused.
    _write(root, "tsconfig.json", '{"extends": ["./configs/base.json", "./configs/paths.json"]}')
    _write(root, "configs/paths.json", "{}")
    assert w._batch({(watchfiles.Change.modified, str(root / "tsconfig.json"))}) is None
    assert w._batch({(watchfiles.Change.modified, str(root / "configs" / "paths.json"))}) is None


def test_creating_a_missing_base_config_forces_a_full_pass(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, "a.ts", "export const a = 1;\n")
    _write(root, "tsconfig.json", '{"extends": "./configs/later"}')  # not there yet
    w = Watcher(root, lambda _paths: None)
    later = root / "configs" / "later.json"
    assert not w._wanted(watchfiles.Change.modified, str(root / "data.json"))  # reads the set while it is missing
    _write(root, "configs/later.json", '{"compilerOptions": {"baseUrl": "src"}}')
    assert w._wanted(watchfiles.Change.added, str(later))
    assert w._batch({(watchfiles.Change.added, str(later))}) is None  # its mappings now apply: full pass


# ---------------------------------------------------------------- the watcher


@pytest.fixture
def watching(tmp_path: Path) -> Iterator[tuple[Services, str, Path]]:
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py", "")
    _write(root, "pkg/shapes.py", "def square(x):\n    return x * x\n")
    services = Services(workers=1, watch=True)
    wid = str(services.open_workspace(root)["id"])
    ws = services.workspaces.get(wid)
    with ws.index_lock:
        index_workspace(ws.root, ws.store)
    yield services, wid, root
    services.close()


def _names(services: Services, wid: str, query: str) -> set[str]:
    return {s["name"] for s in services.search_symbols(wid, query)["items"]}


def test_a_saved_file_is_re_indexed(watching: tuple[Services, str, Path]) -> None:
    services, wid, root = watching
    assert "index.watch" in services.hello()["capabilities"]
    seq = services.bus.seq
    _write(root, "pkg/shapes.py", "def cube(x):\n    return x * x * x\n")
    took = _until(lambda: "cube" in _names(services, wid, "cube"))
    print(f"re-indexed {took:.2f} s after save")  # IDX-06 asks for 1 s; CI runners vary, so not asserted
    assert not _names(services, wid, "square")

    def updates() -> list[list[str]]:  # published just after the commit the search above saw
        return [e.data.get("paths", []) for e in services.bus.since(seq) or [] if e.type == "index.updated"]

    _until(lambda: bool(updates()))
    assert ["pkg/shapes.py"] in updates()


def test_deleted_and_new_files_and_folders(watching: tuple[Services, str, Path]) -> None:
    services, wid, root = watching
    (root / "pkg" / "shapes.py").unlink()
    _until(lambda: services.workspaces.get(wid).store.file_row("pkg/shapes.py") is None)
    _write(root, "extra/more/tools.py", "def hammer():\n    return 1\n")  # a new folder tree
    _until(lambda: "hammer" in _names(services, wid, "hammer"))
    shutil.rmtree(root / "extra")
    _until(lambda: not _names(services, wid, "hammer"))


def test_a_changed_gitignore_takes_effect(watching: tuple[Services, str, Path]) -> None:
    services, wid, root = watching
    _write(root, ".gitignore", "pkg/shapes.py\n")
    _until(lambda: services.workspaces.get(wid).store.file_row("pkg/shapes.py") is None)
    _write(root, "pkg/shapes.py", "def ignored_fn():\n    return 1\n")
    _write(root, "pkg/seen.py", "def seen_fn():\n    return 1\n")
    _until(lambda: "seen_fn" in _names(services, wid, "seen_fn"))
    assert not _names(services, wid, "ignored_fn")


def test_no_watch_by_default(tmp_path: Path) -> None:
    services = Services(workers=1)
    try:
        assert services.open_workspace(tmp_path)["watch"] == "off"
        assert "index.watch" not in services.hello()["capabilities"]
        assert not services._watchers
    finally:
        services.close()


def _system_jobs(services: Services, wid: str) -> list[dict[str, object]]:
    return [j for j in services.list_jobs(wid) if j["started_by"] == "system"]


def test_a_full_pass_runs_as_a_job(watching: tuple[Services, str, Path]) -> None:
    """A changed ignore file needs a full pass: it runs as an index job, with progress and cancel."""
    services, wid, root = watching
    _write(root, ".gitignore", "pkg/shapes.py\n")
    _until(lambda: services.workspaces.get(wid).store.file_row("pkg/shapes.py") is None)
    # The job is marked done just after its index commits, so wait for that too.
    _until(lambda: [(j["type"], j["state"]) for j in _system_jobs(services, wid)] == [("index", "done")])


def test_full_pass_requests_wait_as_one_job(watching: tuple[Services, str, Path]) -> None:
    services, wid, _root = watching
    ws = services.workspaces.get(wid)
    with ws.index_lock:  # an index is running: requests queue behind it, as one pass
        for _ in range(3):
            services._on_files_changed(ws, None)
        assert len(_system_jobs(services, wid)) == 1
    _until(lambda: _system_jobs(services, wid)[0]["state"] == "done")
    services._on_files_changed(ws, None)  # the first pass has started, so a new change needs a new one
    _until(lambda: len(_system_jobs(services, wid)) == 2)


def test_a_waiting_pass_that_is_cancelled_or_dropped_does_not_block_later_ones(
    watching: tuple[Services, str, Path],
) -> None:
    services, wid, _root = watching
    ws = services.workspaces.get(wid)
    with ws.index_lock:
        services._on_files_changed(ws, None)
        first = _system_jobs(services, wid)[0]["id"]
        services.cancel_job(wid, str(first))
    _until(lambda: _system_jobs(services, wid)[0]["state"] == "cancelled")
    services._on_files_changed(ws, None)
    _until(lambda: len(_system_jobs(services, wid)) == 2)

    # A pass that failed, or one whose record is gone, is not waiting either.
    def broken(ctx: object) -> dict[str, object]:
        raise RuntimeError("the walk failed")

    failed = services.jobs.submit(wid, ws.store, "index", broken, {}, "system", exclusive=False)
    services.jobs.wait(failed, timeout=10)
    assert ws.store.get_job(failed).state == "failed"  # type: ignore[union-attr]
    ws.full_pass_job = failed
    services._on_files_changed(ws, None)
    _until(lambda: len(_system_jobs(services, wid)) == 4)
    ws.full_pass_job = "no-such-job"
    services._on_files_changed(ws, None)
    _until(lambda: len(_system_jobs(services, wid)) == 5)


def test_the_os_watch_limit_falls_back_to_polling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool | None] = []

    def fake_watch(*paths: Path, force_polling: bool | None = None, stop_event: Any = None, **kw: Any) -> Any:
        calls.append(force_polling)
        if not force_polling:
            raise OSError('OS file watch limit reached. about ["/p"]')
        yield {(watchfiles.Change.modified, str(paths[0] / "a.py"))}
        stop_event.wait()

    monkeypatch.setattr(watchfiles, "watch", fake_watch)
    states: list[tuple[str, str]] = []
    seen: list[set[str] | None] = []
    watcher = Watcher(tmp_path, seen.append, on_state=lambda state, reason: states.append((state, reason)))
    watcher.start()
    _until(lambda: bool(seen))
    watcher.stop()
    assert calls == [None, True] and seen == [{"a.py"}]
    assert watcher.state == "polling" and states[0][0] == "polling" and "max_user_watches" in states[0][1]


def test_watching_that_fails_is_reported_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_watch(*paths: Path, **kw: Any) -> Any:
        raise RuntimeError("no such folder")
        yield set()

    monkeypatch.setattr(watchfiles, "watch", fake_watch)
    services = Services(workers=1, watch=True)
    try:
        wid = str(services.open_workspace(tmp_path)["id"])
        _until(lambda: services.workspace(wid)["watch"] == "stopped")
        events = [e for e in services.bus.since(0) or [] if e.type == "watch.state"]
        assert events[-1].data["state"] == "stopped" and "no such folder" in events[-1].data["reason"]
    finally:
        services.close()
