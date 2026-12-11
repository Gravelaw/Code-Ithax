"""Where a JavaScript or TypeScript bare import goes inside the workspace (IDX-03).

A specifier that is not relative (``@/ui/button``, ``@acme/core``) names a package, unless the project
maps it to its own files:

- ``tsconfig.json`` (or ``jsconfig.json``) ``compilerOptions.paths`` and ``baseUrl``, for the files in
  that config's folder and below. ``extends`` of another config file in the workspace is followed. A
  project reference to a config with another name (``tsconfig.lib.json``) is read for its folder when
  that folder has no ``tsconfig.json``; ``include`` and ``files`` are not read, so a config covers its
  whole folder;
- workspace packages: every ``package.json`` with a ``name`` (npm, Yarn and pnpm workspaces all
  link their packages by that name). The package's entry is its ``exports``/``module``/``main``/``types``
  file, or the same path under ``src/`` (``dist/index.js`` is built from ``src/index.ts``), or its
  ``src/index`` or ``index`` file.

The configs are read once per full index pass and kept in index.db, so a pass over a few files maps
imports the same way the last full pass did. A change to one of these files makes the watcher run a
full pass (``is_config_file``, or ``extended_configs`` for a base config with another name), and a
changed mapping decides every import again.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codeithax.core.logging import get_logger
from codeithax.index.ignore import IgnoreRules
from codeithax.lang.javascript.adapter import module_name

log = get_logger("index")

_BUILD_DIRS = ("dist/", "lib/", "build/", "out/")
_COMMENTS = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.S)
_TRAILING_COMMAS = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', re.S)


def is_config_file(name: str) -> bool:
    """Whether a file with this name can change how bare imports map (see the module doc)."""
    return name in {"package.json", "jsconfig.json"} or (name.startswith("tsconfig") and name.endswith(".json"))


def _strings_only(m: re.Match[str]) -> str:
    return m.group(0) if m.group(0).startswith('"') else ""


def _load_jsonc(path: Path) -> dict[str, Any] | None:
    """A JSON file that may hold comments and trailing commas, as tsconfig files do."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        # Comments first: a comma before a comment and then a brace is still a trailing comma.
        data = json.loads(_TRAILING_COMMAS.sub(_strings_only, _COMMENTS.sub(_strings_only, text)))
    except (OSError, ValueError) as e:
        log.info("cannot read %s: %s", path, e)
        return None
    return data if isinstance(data, dict) else None


def _rel(folder: str, *parts: str) -> str:
    """A workspace-relative path; "" is the workspace root, and a path out of it is "../..."."""
    joined = posixpath.normpath(posixpath.join(folder, *parts))
    return "" if joined == "." else joined


@dataclass
class JsConfig:
    # folder -> (base folder for ``paths`` targets, [(pattern, [targets])], baseUrl folder or None)
    scopes: dict[str, tuple[str, list[tuple[str, list[str]]], str | None]] = field(default_factory=dict)
    packages: dict[str, tuple[str, list[str]]] = field(default_factory=dict)  # name -> (folder, entries)

    def to_json(self) -> str:
        return json.dumps({"scopes": self.scopes, "packages": self.packages}, sort_keys=True)

    @classmethod
    def from_json(cls, text: str | None) -> JsConfig:
        if not text:
            return cls()
        data = json.loads(text)
        scopes = {k: (v[0], [(p, list(t)) for p, t in v[1]], v[2]) for k, v in data["scopes"].items()}
        packages = {k: (v[0], list(v[1])) for k, v in data["packages"].items()}
        return cls(scopes, packages)

    def candidates(self, importer: str, spec: str) -> list[str]:
        """Module names a bare specifier may name, best first: ``paths`` patterns, then ``baseUrl``,
        then workspace packages."""
        out: list[str] = []
        folder = posixpath.dirname(importer)
        while folder not in self.scopes and folder:
            folder = posixpath.dirname(folder)
        if folder in self.scopes:  # the nearest config governs, even one that maps nothing
            base, paths, base_url = self.scopes[folder]
            for star, targets in _matches(paths, spec):
                out += [module_name(_rel(base, t.replace("*", star, 1))) for t in targets]
            if base_url is not None:
                out.append(module_name(_rel(base_url, spec)))
        parts = spec.split("/")
        pkg = "/".join(parts[:2] if spec.startswith("@") else parts[:1])  # a package name has no other "/"
        if pkg in self.packages:
            pfolder, entries = self.packages[pkg]
            if spec == pkg:
                out += [module_name(_rel(pfolder, e)) for e in entries]
            else:
                sub = spec[len(pkg) + 1 :]
                out += [module_name(_rel(pfolder, sub)), module_name(_rel(pfolder, "src", sub))]
        return [m for m in out if not m.startswith("/..")]

    def resolve(self, importer: str, spec: str, known: Collection[str]) -> str:
        """The module a bare specifier names: the first candidate the index knows, else the specifier
        itself (a package)."""
        if spec.startswith("/") or not (self.scopes or self.packages):
            return spec
        return next((m for m in self.candidates(importer, spec) if m in known), spec)


def _matches(paths: list[tuple[str, list[str]]], spec: str) -> list[tuple[str, list[str]]]:
    """TypeScript's pick: an exact pattern, else the matching ``*`` pattern with the longest prefix (the
    first of those in the file)."""
    for pattern, targets in paths:
        if "*" not in pattern and pattern == spec:
            return [("", targets)]
    best: tuple[int, str, list[str]] | None = None
    for pattern, targets in paths:
        head, star, tail = pattern.partition("*")
        fits = star and spec.startswith(head) and spec.endswith(tail) and len(spec) >= len(head) + len(tail)
        if fits and (best is None or len(head) > best[0]):
            best = (len(head), spec[len(head) : len(spec) - len(tail)], targets)
    return [(best[1], best[2])] if best else []


def _compiler_options(
    root: Path, rel: str, depth: int = 0, extended: set[str] | None = None
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    """(baseUrl folder, folder that ``paths`` is relative to, paths) of a config, following ``extends``
    to other files in the workspace; each file reached that way is added to ``extended``."""
    data = _load_jsonc(root / rel) if depth < 8 else None
    if data is None:
        return None, None, None
    folder = posixpath.dirname(rel)
    base_url: str | None = None
    paths_base: str | None = None
    paths: dict[str, Any] | None = None
    parents = data.get("extends")
    for parent in [parents] if isinstance(parents, str) else parents if isinstance(parents, list) else []:
        if isinstance(parent, str) and parent.startswith(("./", "../")):
            target = _rel(folder, parent if parent.endswith(".json") else parent + ".json")
            if target.startswith(".."):
                continue
            if extended is not None:
                extended.add(target)  # even while missing: creating it changes the mappings
            if (root / target).is_file():
                b, pb, p = _compiler_options(root, target, depth + 1, extended)
                if b is not None:
                    base_url = b
                if p is not None:
                    paths, paths_base = p, pb
    options = data.get("compilerOptions")
    if isinstance(options, dict):
        if isinstance(options.get("baseUrl"), str):
            base_url = _rel(folder, options["baseUrl"])
        if isinstance(options.get("paths"), dict):
            paths, paths_base = options["paths"], folder
    return base_url, paths_base, paths


def _entries(data: dict[str, Any]) -> list[str]:
    """A package's entry files, best first, with their ``src/`` counterparts for built ones."""
    found: list[str] = []
    exports = data.get("exports")
    if isinstance(exports, dict) and not any(k.startswith(".") for k in exports):
        dot: Any = exports  # conditions without subpaths stand for ".": {"import": ..., "require": ...}
    else:
        dot = exports.get(".") if isinstance(exports, dict) else exports
    if isinstance(dot, dict):
        found += [v for k in ("source", "types", "import", "require", "default") if isinstance(v := dot.get(k), str)]
    elif isinstance(dot, str):
        found.append(dot)
    found += [v for k in ("source", "types", "typings", "module", "main") if isinstance(v := data.get(k), str)]
    out: list[str] = []
    for e in found:
        e = e.removeprefix("./")
        out.append(e)
        for d in _BUILD_DIRS:
            if e.startswith(d):
                out.append("src/" + e[len(d) :])
    return [*dict.fromkeys(out), "src/index", "index"]


def _scope(root: Path, rel: str, extended: set[str] | None) -> tuple[str, list[tuple[str, list[str]]], str | None]:
    """A config's scope entry: (base folder for ``paths`` targets, patterns, baseUrl folder)."""
    rel_dir = posixpath.dirname(rel)
    base_url, paths_base, paths = _compiler_options(root, rel, extended=extended)
    pairs = [
        (p, [t for t in ts if isinstance(t, str)])
        for p, ts in (paths or {}).items()  # in file order: tsc breaks ties by it
        if isinstance(ts, list)
    ]
    # ``paths`` targets are relative to baseUrl, else to the config that sets ``paths``.
    base = base_url if base_url is not None else paths_base if paths_base is not None else rel_dir
    return base, pairs, base_url


def _references(root: Path, rel: str) -> list[str]:
    """The config files a config's project ``references`` name: a folder means its tsconfig.json."""
    data = _load_jsonc(root / rel)
    refs = data.get("references") if data else None
    out: list[str] = []
    for ref in refs if isinstance(refs, list) else []:
        path = ref.get("path") if isinstance(ref, dict) else None
        # Inside the workspace only, as for ``extends``: no absolute or Windows paths.
        if isinstance(path, str) and path and not path.startswith("/") and "\\" not in path and ":" not in path:
            target = _rel(posixpath.dirname(rel), path)
            target = target if target.endswith(".json") else _rel(target, "tsconfig.json")
            if not target.startswith(".."):
                out.append(target)
    return out


def read_js_config(root: Path, rules: IgnoreRules | None = None, extended: set[str] | None = None) -> JsConfig:
    """The workspace's tsconfig/jsconfig path mappings and named packages, outside ignored folders. The
    base configs reached through ``extends``, and configs with other names that a project reference
    names, are added to ``extended``."""
    rules = rules or IgnoreRules(root)
    cfg = JsConfig()
    read: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        prefix = rel_dir + "/" if rel_dir else ""
        dirnames[:] = sorted(d for d in dirnames if not rules.match(prefix + d, is_dir=True))
        names = set(filenames)
        for name in ("tsconfig.json", "jsconfig.json"):
            if name in names and not rules.match(prefix + name, is_dir=False):
                cfg.scopes[rel_dir] = _scope(root, prefix + name, extended)
                read.append(prefix + name)
                break  # a folder with both: tsc reads tsconfig.json
        if "package.json" in names and not rules.match(prefix + "package.json", is_dir=False):
            data = _load_jsonc(root / (prefix + "package.json"))
            if data and isinstance(data.get("name"), str) and data["name"] not in cfg.packages:
                cfg.packages[data["name"]] = (rel_dir, _entries(data))
    # A project reference may name a config with another name (packages/core/tsconfig.lib.json): it governs
    # its folder when that folder has no tsconfig.json or jsconfig.json of its own.
    seen = set(read)
    while read:
        for target in _references(root, read.pop(0)):
            if target in seen:
                continue
            seen.add(target)
            if extended is not None and not is_config_file(posixpath.basename(target)):
                extended.add(target)  # even while missing: creating it changes the mappings
            folder = posixpath.dirname(target)
            if folder in cfg.scopes or rules.ignored(target) or not (root / target).is_file():
                continue
            cfg.scopes[folder] = _scope(root, target, extended)
            read.append(target)
    return cfg


def extended_configs(root: Path, rules: IgnoreRules | None = None) -> set[str]:
    """Workspace-relative paths of the base configs that a tsconfig/jsconfig reaches through ``extends``
    (``configs/base.json``), and of configs with other names that a project reference names: a change to
    one changes the mappings as a change to the config would."""
    found: set[str] = set()
    read_js_config(root, rules, found)
    return found
