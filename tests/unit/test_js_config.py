"""tsconfig paths, baseUrl and workspace packages (IDX-03)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import watchfiles

import codeithax.index.watcher as watcher_mod
from codeithax.index.ignore import IgnoreRules
from codeithax.index.indexer import index_workspace
from codeithax.index.js_config import JsConfig, _matches, is_config_file, read_js_config
from codeithax.index.watcher import Watcher
from codeithax.store.repo import Store


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _calls(store: Store, src: str) -> set[tuple[str, str]]:
    return {(d, c) for s, d, k, c in store.edge_snapshot() if s == src and k == "calls"}


TSCONFIG = """{
  // comments and trailing commas, as tsc allows
  "compilerOptions": {
    "baseUrl": ".",
    "paths": {
      "@/*": ["src/*"],
      "@/ui/*": ["src/components/*", "src/legacy/*",],
      "@utils": ["src/util/index.ts"], /* an exact alias */
      "@docs/*": ["http://not/a/path/*"],
    },
  },
}
"""


def test_paths_patterns_and_base_url(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(
        root,
        {
            "tsconfig.json": TSCONFIG,
            "src/geometry.ts": "export function square() {}\n",
            "src/legacy/button.ts": "export function press() {}\n",
            "src/util/index.ts": "export function fmt() {}\n",
            "lib/helper.ts": "export function helper() {}\n",
            "src/app.ts": (
                'import { square } from "@/geometry";\n'
                'import { press } from "@/ui/button";\n'  # longest prefix; the second target exists
                'import { fmt } from "@utils";\n'
                'import { helper } from "lib/helper";\n'  # through baseUrl
                'import { chunk } from "lodash";\n'  # a package still
                "export function run() { square(); press(); fmt(); helper(); chunk(); }\n"
            ),
        },
    )
    store = Store(tmp_path / "data")
    try:
        index_workspace(root, store)
        assert _calls(store, "ts:src/app.ts:run") == {
            ("ts:src/geometry.ts:square", "medium"),
            ("ts:src/legacy/button.ts:press", "medium"),
            ("ts:src/util/index.ts:fmt", "medium"),
            ("ts:lib/helper.ts:helper", "medium"),
        }
    finally:
        store.close()


def test_extends_and_the_nearest_config(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(
        root,
        {
            "tsconfig.base.json": '{"compilerOptions": {"paths": {"@shared/*": ["shared/*"]}}}',
            "shared/log.ts": "export function log() {}\n",
            "web/tsconfig.json": '{"extends": "../tsconfig.base"}',
            "web/main.ts": 'import { log } from "@shared/log";\nexport function a() { log(); }\n',
            "api/tsconfig.json": '{"compilerOptions": {"strict": true}}',  # its own config: no paths
            "api/main.ts": 'import { log } from "@shared/log";\nexport function b() { log(); }\n',
        },
    )
    cfg = read_js_config(root)
    assert cfg.scopes["web"][0] == ""  # paths come from the base config, relative to its folder
    store = Store(tmp_path / "data")
    try:
        index_workspace(root, store)
        assert _calls(store, "ts:web/main.ts:a") == {("ts:shared/log.ts:log", "medium")}
        assert _calls(store, "ts:api/main.ts:b") == set()  # a package for api: no name match either
    finally:
        store.close()


def test_workspace_packages(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(
        root,
        {
            "package.json": '{"name": "mono", "private": true, "workspaces": ["packages/*"]}',
            "packages/core/package.json": '{"name": "@acme/core", "main": "./dist/index.js"}',
            "packages/core/src/index.ts": "export function parse() {}\n",
            "packages/core/src/util/strings.ts": "export function trim() {}\n",
            "packages/app/package.json": '{"name": "@acme/app"}',
            "packages/app/main.js": (
                'const { parse } = require("@acme/core");\n'
                'import { trim } from "@acme/core/util/strings";\n'  # a file under the package's src/
                'import { other } from "@acme/corex";\n'  # not the package @acme/core
                "export function go() { parse(); trim(); other(); }\n"
            ),
        },
    )
    store = Store(tmp_path / "data")
    try:
        index_workspace(root, store)
        assert _calls(store, "js:packages/app/main.js:go") == {
            ("ts:packages/core/src/index.ts:parse", "medium"),
            ("ts:packages/core/src/util/strings.ts:trim", "medium"),
        }
    finally:
        store.close()


def test_a_changed_config_remaps_and_a_partial_pass_keeps_it(tmp_path: Path) -> None:
    root = tmp_path / "p"
    paths = '{"compilerOptions": {"paths": {"@/*": ["%s/*"]}}}'
    _write(
        root,
        {
            "tsconfig.json": paths % "old",
            "old/m.ts": "export function f() {}\n",
            "new/m.ts": "export function f() {}\n",
            "app.ts": 'import { f } from "@/m";\nexport function run() { f(); }\n',
        },
    )
    store = Store(tmp_path / "data")
    try:
        index_workspace(root, store)
        assert _calls(store, "ts:app.ts:run") == {("ts:old/m.ts:f", "medium")}
        (root / "app.ts").write_text('import { f } from "@/m";\nexport function run() {\n  f();\n}\n')
        index_workspace(root, store, paths=["app.ts"])  # reads no config: maps as the last full pass did
        assert _calls(store, "ts:app.ts:run") == {("ts:old/m.ts:f", "medium")}
        (root / "tsconfig.json").write_text(paths % "new")
        index_workspace(root, store)  # no source changed, but the mapping did
        assert _calls(store, "ts:app.ts:run") == {("ts:new/m.ts:f", "medium")}
        fresh = Store(tmp_path / "fresh")
        try:
            index_workspace(root, fresh)
            assert fresh.edge_snapshot() == store.edge_snapshot()
        finally:
            fresh.close()
    finally:
        store.close()


def test_pattern_choice_and_jsonc() -> None:
    paths = [("*", ["x/*"]), ("@/*", ["a/*"]), ("@/ui/*", ["b/*"]), ("@/ui/*.css", ["c/*"])]
    assert _matches(paths, "@/ui/button") == [("button", ["b/*"])]
    assert _matches(paths, "@/ui/x.css") == [("x.css", ["b/*"])]  # a tie on the prefix: the first
    assert _matches(paths, "react") == [("react", ["x/*"])]
    assert _matches([("@/*", ["a/*"]), ("@/x", ["e.ts"])], "@/x") == [("", ["e.ts"])]  # exact first
    cfg = JsConfig({"": ("", [("@docs/*", ["http://not/a/path/*"])], None)}, {})
    assert cfg.candidates("a.ts", "@docs/x") == ["/http:/not/a/path/x"]  # "//" in a string is no comment
    assert JsConfig.from_json(cfg.to_json()) == cfg
    assert cfg.resolve("a.ts", "@docs/x", {"/other"}) == "@docs/x"  # nothing indexed there: a package
    assert all(map(is_config_file, ["package.json", "tsconfig.json", "tsconfig.app.json", "jsconfig.json"]))
    assert not is_config_file("package-lock.json") and not is_config_file("config.json")


def test_jsonc_trailing_comma_before_a_comment(tmp_path: Path) -> None:
    (tmp_path / "tsconfig.json").write_text('{"compilerOptions": {"baseUrl": ".", // root\n}, /* end */\n}')
    assert read_js_config(tmp_path).scopes[""][2] == ""  # read, not dropped as invalid JSON


def test_exports_conditions_without_a_dot_key(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(
        root,
        {
            "pkg/package.json": '{"name": "pkg", "exports": {"import": "./dist/esm.mjs", "require": "./x.cjs"}}',
            "pkg/src/esm.ts": "export function f() {}\n",
        },
    )
    assert read_js_config(root).packages["pkg"][1][:3] == ["dist/esm.mjs", "src/esm.mjs", "x.cjs"]


def test_exports_string_and_dot_object(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "a/package.json": '{"name": "a", "exports": "./lib/a.js"}',
            "b/package.json": '{"name": "b", "exports": {".": {"types": "./b.d.ts", "default": "./out/b.js"}}}',
        },
    )
    packages = read_js_config(tmp_path).packages
    assert packages["a"][1][0] == "lib/a.js"
    assert packages["b"][1][:3] == ["b.d.ts", "out/b.js", "src/b.js"]


def test_jsconfig_and_an_extends_list(tmp_path: Path) -> None:
    """jsconfig.json is read like tsconfig.json, and in an ``extends`` list a later base wins."""
    _write(
        tmp_path,
        {
            "js/jsconfig.json": '{"compilerOptions": {"paths": {"~/*": ["lib/*"]}}}',
            "ts/one.json": '{"compilerOptions": {"baseUrl": "one", "paths": {"x/*": ["one/*"]}}}',
            "ts/two.json": '{"compilerOptions": {"paths": {"x/*": ["two/*"]}}}',
            "ts/tsconfig.json": '{"extends": ["./one.json", "./two"]}',
        },
    )
    cfg = read_js_config(tmp_path)
    assert cfg.scopes["js"][1] == [("~/*", ["lib/*"])]
    base, paths, base_url = cfg.scopes["ts"]
    # two.json's paths win; with a baseUrl (from one.json) the targets are relative to it, as in tsc.
    assert (base, paths, base_url) == ("ts/one", [("x/*", ["two/*"])], "ts/one")


def test_a_config_change_makes_the_watcher_run_a_full_pass(tmp_path: Path) -> None:
    root = tmp_path / "p"
    _write(root, {"a.ts": "", "tsconfig.json": "{}"})
    w = Watcher(root, lambda _paths: None)
    assert w._wanted(watchfiles.Change.modified, str(root / "tsconfig.json"))
    assert w._wanted(watchfiles.Change.modified, str(root / "pkg" / "package.json"))
    assert w._batch({(watchfiles.Change.modified, str(root / "tsconfig.json"))}) is None
    assert not w._wanted(watchfiles.Change.modified, str(root / "node_modules" / "x" / "package.json"))


def test_js_and_ts_importers_share_one_mapping(tmp_path: Path) -> None:
    """A JavaScript and a TypeScript file import through the same catch-all alias and reach the same
    module, not the decoy ``src/src/a`` that a second mapping of ``src/a`` would name."""
    root = tmp_path / "p"
    _write(
        root,
        {
            "tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"*": ["src/*"]}}}',
            "src/a.ts": "export function f() {}\n",
            "src/src/a.ts": "export function f() {}\n",  # the decoy
            "src/b.ts": 'import { f } from "a";\nexport function useB() { f(); }\n',
            "src/c.js": 'import { f } from "a";\nexport function useC() { f(); }\n',
        },
    )
    store = Store(tmp_path / "data")
    try:
        index_workspace(root, store)
        assert _calls(store, "ts:src/b.ts:useB") == {("ts:src/a.ts:f", "medium")}
        assert _calls(store, "js:src/c.js:useC") == {("ts:src/a.ts:f", "medium")}
    finally:
        store.close()


def test_a_project_reference_to_a_config_with_another_name(tmp_path: Path) -> None:
    """A reference to ``packages/core/tsconfig.lib.json`` (no tsconfig.json there) maps that folder;
    one to a folder with its own tsconfig.json leaves that config in charge."""
    _write(
        tmp_path,
        {
            "tsconfig.json": (
                '{"files": [], "references": [{"path": "./packages/core/tsconfig.lib.json"},'
                ' {"path": "./packages/app"}, {"path": "./packages/ui/build.json"}, {"path": "../outside.json"},'
                ' {"path": "/tmp/elsewhere/tsconfig.lib.json"}, {"path": "C:/x/tsconfig.json"}]}'
            ),
            "packages/core/tsconfig.lib.json": '{"compilerOptions": {"baseUrl": "src"}}',
            "packages/app/tsconfig.json": '{"compilerOptions": {"baseUrl": "."}}',
            "packages/app/tsconfig.lib.json": '{"compilerOptions": {"baseUrl": "lib"}}',
            "packages/ui/build.json": '{"references": [{"path": "../shared/settings.json"}]}',
            "packages/shared/settings.json": '{"compilerOptions": {"baseUrl": "x"}}',
        },
    )
    found: set[str] = set()
    cfg = read_js_config(tmp_path, extended=found)
    assert cfg.scopes["packages/core"][2] == "packages/core/src"
    assert cfg.scopes["packages/app"][2] == "packages/app"
    assert cfg.scopes["packages/ui"][2] is None
    assert cfg.scopes["packages/shared"][2] == "packages/shared/x"  # a reference of a referenced config
    # Configs with names the watcher does not know are watched like extended ones.
    assert found == {"packages/ui/build.json", "packages/shared/settings.json"}


def test_the_watcher_reads_extended_configs_on_a_thread_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "p"
    _write(root, {"a.ts": "", "tsconfig.json": '{"extends": "./base.json"}', "base.json": "{}"})
    seen: list[str] = []
    real = watcher_mod.extended_configs

    def spy(root: Path, rules: IgnoreRules | None = None) -> set[str]:
        seen.append(threading.current_thread().name)
        return real(root, rules)

    monkeypatch.setattr(watcher_mod, "extended_configs", spy)
    w = Watcher(root, lambda _paths: None)
    w._thread = threading.Thread(target=lambda: None)  # only the config read, not a real watch
    w.start(timeout=0)
    assert w._extended_ready.wait(5) and w._extended == {"base.json"}
    assert seen == ["configs:p"]  # read at start, not on the watcher's thread at the first change
    _write(root, {"tsconfig.json": '{"extends": "./other.json"}'})
    assert w._batch({(watchfiles.Change.modified, str(root / "tsconfig.json"))}) is None
    assert w._wanted(watchfiles.Change.added, str(root / "other.json"))  # waits for the new set
    assert seen == ["configs:p", "configs:p"]
    _write(root, {".gitignore": "x/\n"})
    w._batch({(watchfiles.Change.modified, str(root / ".gitignore"))})
    assert w._extended_ready.wait(5) and len(seen) == 3  # ignore rules changed: read again


def test_a_slow_config_read_counts_a_json_change_as_a_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    _write(root, {"tsconfig.json": '{"extends": "./base.json"}', "base.json": "{}"})
    release = threading.Event()

    def slow(root: Path, rules: IgnoreRules | None = None) -> set[str]:
        release.wait(5)
        return set()

    monkeypatch.setattr(watcher_mod, "extended_configs", slow)
    w = Watcher(root, lambda _paths: None)
    w.CONFIG_WAIT_S = 0.05
    try:
        assert w._wanted(watchfiles.Change.modified, str(root / "base.json"))  # not read yet: taken for a config
        assert w._batch({(watchfiles.Change.modified, str(root / "base.json"))}) is None
    finally:
        release.set()


def test_a_failed_config_read_counts_a_json_change_as_a_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    _write(root, {"tsconfig.json": '{"extends": "./base.json"}', "base.json": "{}"})
    calls: list[int] = []
    broken = [True]

    def failing(root: Path, rules: IgnoreRules | None = None) -> set[str]:
        calls.append(1)
        if broken[0]:
            raise OSError("disk went away")
        return {"base.json"}

    monkeypatch.setattr(watcher_mod, "extended_configs", failing)
    w = Watcher(root, lambda _paths: None)
    w._load_extended()
    assert w._extended_ready.wait(5) and len(calls) == 1
    for name in ("base.json", "other.json", "more.json"):  # failed: every .json is a config
        assert w._wanted(watchfiles.Change.modified, str(root / name))
    assert len(calls) == 1  # and no new read before CONFIG_RETRY_S
    assert w._batch({(watchfiles.Change.modified, str(root / "other.json"))}) is None  # a full pass,
    assert w._extended_ready.is_set() and len(calls) == 1  # yet no new read from a batch either
    broken[0] = False
    w.CONFIG_RETRY_S = 0.0
    assert w._wanted(watchfiles.Change.modified, str(root / "other.json"))  # starts one read
    assert w._extended_ready.wait(5) and len(calls) == 2  # which succeeds
    assert w._batch({(watchfiles.Change.modified, str(root / "other.json"))}) == {"other.json"}
    assert w._batch({(watchfiles.Change.modified, str(root / "base.json"))}) is None


def test_a_slow_config_read_holds_the_watcher_well_under_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "p"
    _write(root, {"tsconfig.json": "{}", "a.ts": "export const a = 1;\n"})
    release = threading.Event()
    calls: list[int] = []

    def slow(root: Path, rules: IgnoreRules | None = None) -> set[str]:
        calls.append(1)
        release.wait(10)
        return set()

    monkeypatch.setattr(watcher_mod, "extended_configs", slow)
    w = Watcher(root, lambda _paths: None)
    try:
        start = time.monotonic()
        jsons = [(watchfiles.Change.modified, str(root / f"x{i}.json")) for i in range(6)]
        assert all(w._wanted(c, p) for c, p in jsons)  # maybe configs, while the set is read
        changes = {(watchfiles.Change.modified, str(root / "a.ts")), *jsons}
        assert w._batch(changes) is None  # a full pass
        assert w._batch(changes) is None
        assert time.monotonic() - start < 0.8  # NFR-02: one wait of CONFIG_WAIT_S for the whole read
        assert len(calls) == 1  # and the read in flight was never restarted
        release.set()
        assert w._extended_ready.wait(5)
        assert not w._wanted(watchfiles.Change.modified, str(root / "x0.json"))  # known again: no config
        assert w._batch({(watchfiles.Change.modified, str(root / "x0.json"))}) == {"x0.json"}
        assert len(calls) == 1
    finally:
        release.set()


def test_a_config_that_changed_while_it_was_read_is_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    _write(root, {"tsconfig.json": '{"extends": "./base.json"}', "base.json": "{}"})
    release = threading.Event()
    calls: list[int] = []

    def slow(root: Path, rules: IgnoreRules | None = None) -> set[str]:
        calls.append(1)
        release.wait(10)
        return {"base.json"}

    monkeypatch.setattr(watcher_mod, "extended_configs", slow)
    w = Watcher(root, lambda _paths: None)
    w.CONFIG_WAIT_S = 0.05
    try:
        assert w._batch({(watchfiles.Change.modified, str(root / "base.json"))}) is None  # maybe a config
        assert len(calls) == 1
        release.set()
        for _ in range(100):  # the read ends, finds base.json among the configs, and starts again
            if len(calls) == 2 and w._extended_ready.is_set():
                break
            time.sleep(0.05)
        assert len(calls) == 2 and w._extended == {"base.json"}
    finally:
        release.set()
