"""Import resolution tier (System Architecture, "Symbol resolution tiers").

Runs after a file batch is written and before the unique-name fallback. It re-decides references that
are unresolved, marked external, or bound by import or by name on an earlier pass (see
``Store.import_candidates``): all of them, or after edits to existing files only those the edits can
affect. It looks at the import bindings of the referring file:

- an IMPORTS reference names ``module.name``: bind it to the symbol ``name`` in ``module``, or to the
  module ``module.name`` itself;
- a qualified reference (``geometry.square()``) whose first part is an import binding: bind it to the
  symbol in the module the qualifier spells out;
- a plain reference (``square()``) whose name is an import binding: bind it to the imported symbol.

References that use an import binding but whose target is not indexed (a library) are marked
external, so the name fallback never binds them to an unrelated symbol with the same name. The one
exception is a module next to the referring file in a plain folder: a script may import it, so the name
fallback keeps its low-confidence edge.

A C++ ``#include`` is bound to a project file by path (``IncludeIndex``); then a C++ call its file could
not bind is looked up in the files it includes (``index/cpp_scope.py``), and the rest are left to the name
fallback.
"""

from __future__ import annotations

import posixpath
import weakref
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from codeithax.core.models import EdgeKind, SymbolKind
from codeithax.index.cpp_config import CppConfig
from codeithax.index.cpp_scope import resolve_cpp_scopes
from codeithax.index.js_config import JsConfig
from codeithax.lang.javascript.adapter import module_name as js_module_name
from codeithax.lang.python.adapter import module_name
from codeithax.store.repo import RECEIVER, Store

MODULE_NAMERS: dict[str, Callable[[str], str]] = {"py": module_name, "js": js_module_name, "ts": js_module_name}
# Languages that import each other's files: a TypeScript file imports a JavaScript one and back.
MODULE_SPACES: dict[str, tuple[str, ...]] = {"py": ("py",), "js": ("js", "ts"), "ts": ("js", "ts")}
SOURCE_ROOTS = {"src", "lib", "source", "python"}


def _source_rank(path: str) -> int:
    """TypeScript source, then JavaScript, then declarations (``.d.ts``)."""
    if path.endswith((".d.ts", ".d.mts", ".d.cts")):
        return 2
    return 0 if path.endswith((".ts", ".tsx", ".mts", ".cts")) else 1


def _packages(paths: Iterable[str]) -> set[str]:
    """The folders that are Python packages (they hold an ``__init__.py`` or its stub)."""
    return {p.rsplit("/", 1)[0] for p in paths if p.rsplit("/", 1)[-1] in {"__init__.py", "__init__.pyi"}}


def _source_root(path: str, packages: set[str]) -> str | None:
    """The folder a Python file's module name counts from: the nearest one above it that is not a package
    ("" is the workspace). None for a file outside any package, unless its folder is a conventional
    source root: scripts/json.py never captures ``import json``."""
    folder = root = path.rsplit("/", 1)[0] if "/" in path else ""
    while root and root in packages:
        root = root.rsplit("/", 1)[0] if "/" in root else ""
    return root if not root or root != folder or root.rsplit("/", 1)[-1] in SOURCE_ROOTS else None


def _top(path: str, root: str) -> str:
    """The top-level name a file is imported by from ``root``: ``calc`` for one/calc/a.py from one."""
    return path[len(root) + 1 if root else 0 :].split("/")[0].removesuffix(".pyi").removesuffix(".py")


def _dotted_path(path: str) -> str:
    """``calc.a`` for calc/a.py, ``calc`` for calc/__init__.py."""
    return path.removesuffix(".pyi").removesuffix(".py").removesuffix("/__init__").replace("/", ".")


class SourceRoots:
    """The folders Python would import a workspace's own modules from, besides the workspace itself
    (``src`` of a src layout, a nested project's folder), for Jedi's import path. ``of(path)`` lists the
    file's own root first, then the others.

    A name several roots offer (each project's ``tests``) has as many answers as there are roots that may come
    first, and nothing in the workspace says which is right. So where a file may meet such a name (``met``), its
    calls are asked about in ``orders`` that let each of those roots come first: an answer that depends on
    the order is a pick between projects, as ``ModuleIndex`` never makes one, and is not taken (``settle``).
    ``imports``: path -> the modules it imports, dotted, a relative import's counted from the workspace
    (``Store.imported_modules``)."""

    def __init__(self, paths: Collection[str], imports: Mapping[str, Collection[str]]) -> None:
        self._packages = _packages(paths)
        self._roots = {r for p in paths if (r := _source_root(p, self._packages))}
        self._paths = set(paths)
        self._imports = imports
        # Any file or folder below a root can be imported by the name it has there, a script or a folder with
        # no __init__.py too: name -> the roots ("" the workspace) that offer it, and the names its files import.
        offered: dict[str, set[str]] = {}
        self._leads: dict[str, set[str]] = {}
        for p in paths:
            for root in self._above(p):
                name = _top(p, root)
                offered.setdefault(name, set()).add(root)
                self._leads.setdefault(name, set()).update(self._names(p))
        self._shared = {name: roots for name, roots in offered.items() if len(roots) > 1}

    def _above(self, path: str) -> list[str]:
        """The roots a file lies in, the workspace first."""
        return ["", *(path[:i] for i, c in enumerate(path) if c == "/" and path[:i] in self._roots)]

    def _names(self, path: str) -> set[str]:
        """The top-level names a file's imports may mean: ``from . import a`` in ``backend/app/m.py`` is stored
        as ``backend.app`` and means ``app`` of ``backend``, so a module's name below each root counts too."""
        modules = self._imports.get(path, ())
        prefixes = [r.replace("/", ".") + "." if r else "" for r in self._above(path)]
        return {m.removeprefix(p).split(".")[0] for m in modules for p in prefixes if m.startswith(p)}

    def _own(self, path: str) -> str:
        """The file's source root ("" the workspace); for a script in no package, the nearest root it lies in
        (the folder of ``one/main.py`` beside ``one/calc/``), as Python puts a script's folder on its path."""
        root = _source_root(path, self._packages)
        return self._above(path)[-1] if root is None else root

    def clear(self, path: str, target: str) -> bool:
        """Whether a file's imports lead to ``target`` by names one root offers each, or it is in its own root."""
        reached = self._reached(path, through=False)
        return self._own(target) == self._own(path) or any(
            n in reached and n not in self._shared for n in (_top(target, r) for r in self._above(target))
        )

    @staticmethod
    def _sources(path: str) -> list[str]:
        """The files whose imports decide what Jedi meets in a file: itself, and the ``conftest.py`` files over
        it, whose fixtures a test's parameters come from."""
        return [path, *(f"{path[:i]}conftest.py" for i in [0, *(i + 1 for i, c in enumerate(path) if c == "/")])]

    def of(self, path: str) -> tuple[str, ...]:
        own = self._own(path)
        others = [r for r in sorted(self._roots) if r != own]
        return (own, *others) if own else tuple(others)

    def met(self, path: str) -> set[str]:
        """The names several roots offer that a file's imports lead to, directly or through modules they
        import."""
        return self._reached(path) & self._shared.keys()

    def _reached(self, path: str, through: bool = True) -> set[str]:
        """The names a file's imports lead to, also ``through`` the modules of a shared name or not."""
        ahead = [n for p in self._sources(path) for n in self._names(p)]
        seen: set[str] = set()
        while ahead:
            name = ahead.pop()
            if name not in seen:
                seen.add(name)
                ahead.extend(self._leads.get(name, ()) if through or name not in self._shared else ())
        return seen

    def shared(self, target: str) -> set[str]:
        """The names a file has, in the roots it lies in, that another root offers too."""
        return {n for root in self._above(target) if (n := _top(target, root)) in self._shared}

    def orders(self, path: str, names: Collection[str]) -> list[tuple[str, ...]]:
        """Orders of the roots, ``of`` first and the other way round next, in which every root that offers one of
        ``names`` comes before the others that do at least once."""
        first = self.of(path)
        out = [first, ("", *reversed(first))]
        led = {(n, self._leader(n, order)) for n in names for order in out}
        for name in sorted(names):
            for root in sorted(self._shared[name]):
                if (name, root) not in led:
                    out.append((root, *(r for r in first if r != root)))
                    led.update((n, self._leader(n, out[-1])) for n in names)
        return out

    def _leader(self, name: str, order: tuple[str, ...]) -> str:
        """The root of ``order`` that a name is found in first; the workspace, always on the path, is last."""
        return next((r for r in order if r in self._shared[name]), "")

    def settle(self, path: str, answers: Collection[str]) -> str | None:
        """Which of the files given for one site in the different orders ("": outside the workspace, or nothing an
        edge goes to) stands, if any. The only answer does,
        unless the file's own project offers the name: Python looks there first. Of several, the file's own
        project decides when an import of it, or of a module of its own it leads to, names just one."""
        if len(answers) == 1:
            (only,) = answers
            return None if only and self._outranked(path, only) else only
        named = [a for a in answers if a and self._named(path, a)]
        return named[0] if len(named) == 1 else None

    def _outranked(self, path: str, target: str) -> bool:
        """Whether a file's own root has what ``target``, in another root, was imported as: the module, also in
        a plain folder (``calc/a.py``), which Jedi passes over for a package in any order, or the package it
        should be in, where Python would stop and find no such module."""
        own = self._own(path)
        base = own + "/" if own else ""
        full = _dotted_path(target)
        short = {_dotted_path(target[len(r) + 1 :]) for r in self._above(target) if r}
        modules = {m for p in self._sources(path) for m in self._imports.get(p, ())}
        mixed = any(s == m or s.startswith(m + ".") for s in short for m in modules)
        if not mixed and any(full == m or full.startswith(m + ".") for m in self._full(path)):
            # Imported by its path from the workspace: one file, whatever the own root has. When the file imports
            # it, or a package it is in, by its short name too, the call may go through that import.
            return False
        for root in self._above(target):
            if root and root != own:
                below = target[len(root) + 1 :]
                mine = base + below
                if (mine in self._paths and self._named(path, mine)) or (
                    base + below.split("/")[0] in self._packages and self._imports_name(path, _top(target, root))
                ):
                    return True
        return False

    def _full(self, path: str) -> set[str]:
        """The modules and packages a file imports by their paths from the workspace."""
        modules = {m for p in self._sources(path) for m in self._imports.get(p, ())}
        files = {m: m.replace(".", "/") for m in modules}
        return {m for m, f in files.items() if {f"{f}.py", f"{f}/__init__.py"} & self._paths}

    def _imports_name(self, path: str, name: str) -> bool:
        return any(name in self._names(p) for p in self._sources(path))

    def _named(self, path: str, target: str) -> bool:
        """Whether ``target`` is in a file's own root and imported there, by the file or by a module of that root
        it leads to: Python looks in the file's own project first."""
        own = self._own(path)
        base = own + "/" if own else ""
        if not target.startswith(base):
            return False
        module = _dotted_path(target[len(base) :])
        ahead, seen = self._sources(path), set[str]()
        while ahead:
            at = ahead.pop()
            if at in seen:
                continue
            seen.add(at)
            for m in self._imports.get(at, ()):
                name = m.removeprefix(base.replace("/", "."))
                file = base + name.replace(".", "/")
                files = [f for f in (f"{file}.py", f"{file}/__init__.py") if f in self._paths]
                # A package stands for its modules; a plain folder (`from one import tool`) for none of them.
                if module == name or (files and module.startswith(name + ".")):
                    return True
                ahead.extend(files)
        return False


class ModuleIndex:
    """Module name -> module symbol, the way Python would find the module.

    A file's module name counts from its source root: the nearest folder above it that is not a
    package (has no ``__init__.py``). So ``src/codeithax/core/logging.py`` is ``codeithax.core.logging``,
    never ``logging``, and a library import like ``import logging`` is not bound to it. The name from the
    repository root (``src.codeithax.core.logging``) is kept too. Two files with the same name are
    ambiguous and never guessed, except a stub (``m.pyi``) beside its module (``m.py``): that is one
    module, and the ``.py`` file, which holds the code, is the one found.
    """

    def __init__(self, entries: list[tuple[str, int, int]], namer: Callable[[str], str], python: bool = True) -> None:
        self.python = python  # Python's rules: source roots, packages, dotted submodules, scripts' neighbours
        packages = _packages(p for p, _, _ in entries)
        self.by_name: dict[str, set[int]] = {}
        self.file_of: dict[int, int] = {}
        self.path_of: dict[int, str] = {}  # file id -> path
        self.paths = {p for p, _, _ in entries}
        for path, sid, file_id in entries:
            self.file_of[sid] = file_id
            self.path_of[file_id] = path
            names = {namer(path)}
            if python and (root := _source_root(path, packages)):
                names.add(namer(path[len(root) + 1 :]))
            for name in names - {""}:
                self.by_name.setdefault(name, set()).add(sid)

    def find(self, module: str) -> int | None:
        hits = self.by_name.get(module, set())
        if len(hits) > 1 and self.python:  # pkg/m.py and its stub pkg/m.pyi are one module: the code wins
            paths = {self.path_of[self.file_of[s]] for s in hits}
            hits = {s for s in hits if not (p := self.path_of[self.file_of[s]]).endswith(".pyi") or p[:-1] not in paths}
        if len(hits) > 1 and not self.python:  # foo.ts next to foo.d.ts or a built foo.js: the source wins
            best = min(_source_rank(self.path_of[self.file_of[s]]) for s in hits)
            hits = {s for s in hits if _source_rank(self.path_of[self.file_of[s]]) == best}
        return next(iter(hits)) if len(hits) == 1 else None

    def sibling(self, file_id: int, module: str) -> bool:
        """Whether ``module`` may be a file next to the referring one in a plain folder (no
        ``__init__.py``). A script run from there imports its neighbours by bare name, but only when
        run that way, so such a module is neither bound nor called a library."""
        path = self.path_of.get(file_id, "")
        if not self.python or "/" not in path or not module:
            return False
        folder = path.rsplit("/", 1)[0]
        top = module.split(".")[0]
        if f"{folder}/__init__.py" in self.paths or f"{folder}/__init__.pyi" in self.paths:
            return False
        return any(f"{folder}/{top}{end}" in self.paths for end in (".py", ".pyi", "/__init__.py"))


class IncludeIndex:
    """C++ files by path, for ``#include``. A quoted include (``"geo/vec.hpp"``) is first looked for next
    to the including file. Then, when the compilation database names include folders (``CppConfig``), in
    those: found in exactly one, it is bound; in more, it is ambiguous. An angle include (``<time.h>``)
    goes no further, so a system header never lands on a project file of the same name. Without a
    database, or for a quoted include not in its folders, the include is bound to the one project file
    whose path ends with it, as an include folder (``-I``) would find it; without a database an angle
    include must name a folder for that (``<geo/vec.hpp>``), since a bare ``<time.h>`` is most likely a
    system header. Two files that both end with it are ambiguous and never guessed; no file at all means a
    system or library header."""

    def __init__(self, entries: list[tuple[str, int, int]], config: CppConfig | None = None) -> None:
        self.config = config or CppConfig()
        self.path_of = {file_id: path for path, _, file_id in entries}
        self.by_path = {path: sid for path, sid, _ in entries}
        self.by_suffix: dict[str, set[int]] = {}
        for path, sid, _ in entries:
            parts = path.split("/")
            for i in range(len(parts)):
                self.by_suffix.setdefault("/".join(parts[i:]), set()).add(sid)

    def find(self, file_id: int, spec: str) -> tuple[int | None, bool]:
        """The file an include names, and whether it may be project code (as ``_target``)."""
        angle = spec.startswith("<") and spec.endswith(">")
        name = posixpath.normpath(spec[1:-1] if angle else spec)
        if not angle:
            here = posixpath.dirname(self.path_of.get(file_id, ""))
            near = posixpath.normpath(posixpath.join(here, name))
            if near in self.by_path:
                return self.by_path[near], True
        if self.config.database:
            # `-iquote` folders come before the others for a quoted include, as a compiler looks.
            for folders in ([] if angle else self.config.quote, self.config.angle):
                found = {
                    self.by_path[p]
                    for f in folders
                    if (p := posixpath.normpath(posixpath.join(f, name))) in self.by_path
                }
                if found:
                    return (next(iter(found)), True) if len(found) == 1 else (None, True)
            if angle:
                return None, False
        elif angle and "/" not in name:
            return None, False
        while name.startswith("../"):
            name = name[3:]
        hits = self.by_suffix.get(name, set())
        return (next(iter(hits)), True) if len(hits) == 1 else (None, bool(hits))


def _target(
    symbol: Callable[[int, str], int | None],
    modules: ModuleIndex,
    bindings: dict[int, dict[str, tuple[str, str | None]]],
    module: str,
    name: str,
    read: set[int],
    depth: int = 0,
) -> tuple[int | None, bool]:
    """Symbol ``name`` in ``module`` (following re-exports), else the module ``module.name``.

    Returns the target and whether ``module`` is project code. A name a project module does not define
    or re-export is left to the name fallback rather than marked external. Adds to ``read`` the file of
    every module whose content the answer depends on; module names alone depend only on which files
    exist, which a pass with added or removed files decides again for every ref.
    """
    msid = modules.find(module) if module else None
    if msid is None and not modules.python and module in modules.by_name:
        return None, True  # two project files with one module name: left to the name fallback
    if msid is not None:
        read.add(modules.file_of[msid])
        sid = symbol(msid, name)
        if sid is not None:
            return sid, True
        sub = modules.find(f"{module}.{name}") if modules.python else None
        if sub is not None:
            return sub, True
        head, _, tail = name.partition(".")  # `Shape.create` through `export default Shape` follows Shape
        reexport = bindings.get(modules.file_of[msid], {}).get(head)
        if reexport is not None and depth < 5:
            mod, imported = reexport
            if imported:
                member = f"{imported}.{tail}" if tail else imported
                return _target(symbol, modules, bindings, mod, member, read, depth + 1)
            if tail:
                return _target(symbol, modules, bindings, mod, tail, read, depth + 1)
            return modules.find(mod), True
        if modules.python and depth < 5 and not head.startswith("_"):
            own = bindings.get(modules.file_of[msid], {})
            found = _through_stars(symbol, modules, bindings, own, name, read, depth)
            if found is not None:
                return found, True
        return None, True
    if not module and not modules.python and name in modules.by_name and modules.find(name) is None:
        return None, True  # `import * as b from "./bar"` with two files named /bar: left to the name fallback
    sub = modules.find(name) if not module else modules.find(f"{module}.{name}") if modules.python else None
    if sub is not None:
        return sub, True
    if not modules.python:
        return None, False
    # The dotted path may run through a class: `from m import C; C.make()` gives module "m.C".
    parts = module.split(".") if module else []
    for i in range(len(parts) - 1, 0, -1):
        msid = modules.find(".".join(parts[:i]))
        if msid is not None:
            read.add(modules.file_of[msid])
            return symbol(msid, ".".join([*parts[i:], name])), True
    return None, False


def _through_stars(
    symbol: Callable[[int, str], int | None],
    modules: ModuleIndex,
    bindings: dict[int, dict[str, tuple[str, str | None]]],
    file_bindings: dict[str, tuple[str, str | None]],
    name: str,
    read: set[int],
    depth: int = 0,
) -> int | None:
    """``name`` through the ``from m import *`` of one file (Python), the last import first, as the last
    one binds a name two of them export. A star import skips names that start with an underscore;
    ``__all__`` is not read, so a public name it leaves out is still found. In a file, a star import
    after an explicit import of the name wins (``resolve_imports``); a module's own definitions and named
    re-exports win over its star imports whatever their order (a definition carries no import line)."""
    stars = [mod for alias, (mod, _) in file_bindings.items() if alias.startswith("*")]
    for mod in reversed(stars):
        found, _ = _target(symbol, modules, bindings, mod, name, read, depth + 1)
        if found is not None:
            return found
    return None


def _stars_after(file_bindings: dict[str, tuple[str, str | None]], alias: str) -> dict[str, tuple[str, str | None]]:
    """The star imports of a file bound after ``alias`` (bindings are in the order of their last binding)."""
    names = list(file_bindings)
    return {a: file_bindings[a] for a in names[names.index(alias) + 1 :] if a.startswith("*")}


_VALUES = {SymbolKind.VARIABLE, SymbolKind.CONSTANT}


def _decide(
    ref: dict[str, Any],
    target: int | None,
    local: bool,
    bound: list[tuple[int, int]],
    external: list[int],
    release: list[int],
) -> None:
    """Queue the answer for one ref. Only answers that differ from what is stored are written; a
    name-bound ref is only taken over when the import tier has an answer of its own."""
    current = ref["dst"] if ref["how"] == "import" else None
    if target is not None:
        if current != target:
            bound.append((ref["id"], target))
    elif not local:
        if ref["how"] != "external":
            external.append(ref["id"])  # a library: never bound by name
    elif ref["how"] in ("import", "external"):
        release.append(ref["id"])  # project code we could not follow: left to the name fallback


Bindings = dict[int, dict[str, tuple[str, str | None]]]
# What a name stands for: its symbol, whether it is project code, the module it goes through, and the files read.
Answer = tuple[int | None, bool, str, set[int]]

# The module tables of a store, kept between passes while its file layout stays the same (Store.layout_gen):
# building one reads every module of a language, which a saved file should not pay for (NFR-02).
_TABLES: weakref.WeakKeyDictionary[Store, tuple[int, dict[tuple[str, ...], ModuleIndex]]] = weakref.WeakKeyDictionary()


def module_index(store: Store, space: tuple[str, ...]) -> ModuleIndex:
    """The module table of a language space, built from ``Store.module_symbols`` or kept from an earlier
    pass when no file was added, removed or changed its module since."""
    gen = store.layout_gen()
    kept = _TABLES.get(store)
    if kept is None or kept[0] != gen:
        kept = _TABLES[store] = (gen, {})
    table = kept[1].get(space)
    if table is None:
        entries = [e for lang in space for e in store.module_symbols(lang)]
        table = kept[1][space] = ModuleIndex(entries, MODULE_NAMERS[space[0]], python=space == ("py",))
    return table


class _LazyBindings(Bindings):
    """The import bindings of files, read a file at a time the first time they are asked for: a partial
    pass needs only the changed files' and those of the modules their imports go through. ``on_load``
    sees each file's bindings as they are read (the JavaScript specifier mapping)."""

    def __init__(self, store: Store) -> None:
        super().__init__()
        self._store = store
        self.on_load: Callable[[int, dict[str, tuple[str, str | None]]], None] | None = None

    def _load(self, fid: int) -> dict[str, tuple[str, str | None]]:
        if not dict.__contains__(self, fid):
            got = self._store.import_bindings([fid]).get(fid, {})
            if self.on_load is not None:
                self.on_load(fid, got)
            dict.__setitem__(self, fid, got)
        return dict.__getitem__(self, fid)

    def get(self, fid: int, default: Any = None) -> Any:
        got = self._load(fid)
        return got if got or default is None else default

    def __getitem__(self, fid: int) -> dict[str, tuple[str, str | None]]:
        return self._load(fid)

    def __contains__(self, fid: object) -> bool:
        return isinstance(fid, int) and bool(self._load(fid))


def _js_remap(js: JsConfig, modules: ModuleIndex) -> Callable[[int, dict[str, tuple[str, str | None]]], None]:
    """Rewrite a JavaScript or TypeScript file's import specifiers to the project modules the project's
    config maps them to (tsconfig paths, workspace packages); files of other spaces are left alone."""
    mapped: dict[tuple[str, str], str] = {}  # (folder, specifier): files in one folder agree

    def remap(fid: int, file_bindings: dict[str, tuple[str, str | None]]) -> None:
        path = modules.path_of.get(fid)
        if path is None:
            return
        folder = posixpath.dirname(path)
        for a, (m, n) in file_bindings.items():
            key = (folder, m)
            if key not in mapped:
                mapped[key] = js.resolve(path, m, modules.by_name)
            file_bindings[a] = (mapped[key], n)

    return remap


def resolve_imports(
    store: Store, changed: Collection[str] | None = None, js: JsConfig | None = None, cpp: CppConfig | None = None
) -> int:
    """Bind what the import tables can bind. Returns the number of references bound.

    ``changed`` lists the files whose facts were rewritten, when no file was added or removed; only the
    refs they can affect are decided again (``Store.import_candidates``). None decides every ref.
    ``js`` maps JavaScript and TypeScript bare specifiers to project modules (tsconfig paths, workspace
    packages); a change to it must decide every ref again.
    """
    pending = store.import_candidates(changed)
    if not pending:
        return resolve_cpp_scopes(store, changed)
    lookup = store.symbol_in_module
    cache: dict[tuple[int, str], int | None] = {}

    def cached(msid: int, qualname: str) -> int | None:
        key = (msid, qualname)
        if key not in cache:
            cache[key] = lookup(msid, qualname)
        return cache[key]

    # A full pass reads every file's bindings at once; a partial one only those it reaches.
    bindings: Bindings = store.import_bindings() if changed is None else _LazyBindings(store)
    indexes: dict[tuple[str, ...], ModuleIndex] = {}  # one per space, so bindings are remapped once
    includes: IncludeIndex | None = None
    bound: list[tuple[int, int]] = []
    external: list[int] = []
    release: list[int] = []
    deps: list[tuple[int, int]] = []
    receivers: list[tuple[dict[str, Any], int | None]] = []
    answers: dict[tuple[int, bool, str | None, str], Answer] = {}

    def answer(file_id: int, imports: bool, qualifier: str | None, name: str, modules: ModuleIndex) -> Answer:
        file_bindings = bindings.get(file_id, {})
        target: int | None
        local: bool
        read: set[int] = set()  # files whose content this answer depends on
        via = ""  # the module the ref goes through, if any
        if imports:
            if js is not None and not modules.python:
                importer = modules.path_of.get(file_id, "")
                if qualifier:
                    qualifier = js.resolve(importer, qualifier, modules.by_name)
                else:
                    name = js.resolve(importer, name, modules.by_name)
            via = qualifier or name
            target, local = _target(cached, modules, bindings, qualifier or "", name, read)
        elif qualifier:
            head, _, rest = qualifier.partition(".")
            if head not in file_bindings:
                target, local = None, True  # a local object (self.x, obj.method): left to the name fallback
            else:
                mod, imported = file_bindings[head]
                via = mod
                if not modules.python:  # `ns.Shape.create()`: the symbol Shape.create in the module ns names
                    member = ".".join(p for p in (imported, rest, name) if p)
                    target, local = _target(cached, modules, bindings, mod, member, read)
                else:
                    base = f"{mod}.{imported}" if imported else mod
                    module = f"{base}.{rest}" if rest else base
                    target, local = _target(cached, modules, bindings, module, name, read)
        elif (
            name in file_bindings
            and (later := _stars_after(file_bindings, name) if modules.python and not name.startswith("_") else {})
            and (found := _through_stars(cached, modules, bindings, later, name, read)) is not None
        ):
            target, local = found, True  # `from a import f` then `from b import *`: b's f rebinds the name
        elif name in file_bindings:
            mod, imported = file_bindings[name]
            via = mod
            if imported:
                target, local = _target(cached, modules, bindings, mod, imported, read)
            else:
                target = modules.find(mod)
                local = target is not None
        elif modules.python and not name.startswith("_"):
            # a name no import binds by name: perhaps one a `from m import *` brought in
            target, local = _through_stars(cached, modules, bindings, file_bindings, name, read), True
        else:
            target, local = None, True  # no import binding: not this tier's ref
        return target, local, via, read

    for ref in pending:
        if ref["lang"] == "cpp" and ref["kind"] == int(EdgeKind.IMPORTS):
            includes = includes or IncludeIndex(store.module_symbols("cpp"), cpp)
            found, project = includes.find(ref["file_id"], ref["name"])
            # A file that includes itself (an include guard makes that harmless) gets no edge.
            _decide(ref, None if found == ref["src"] else found, project, bound, external, release)
            continue
        if ref["lang"] not in MODULE_NAMERS:
            continue
        space = MODULE_SPACES[ref["lang"]]
        modules = indexes.get(space)
        if modules is None:
            modules = indexes[space] = module_index(store, space)
            if js is not None and not modules.python:  # bare specifiers the project maps to its own files
                remap = _js_remap(js, modules)
                if isinstance(bindings, _LazyBindings):
                    bindings.on_load = remap
                else:
                    for fid in modules.path_of:
                        if fid in bindings:
                            remap(fid, bindings[fid])
        # A file says one name many times, and always means the same by it.
        said = (ref["file_id"], ref["kind"] == int(EdgeKind.IMPORTS), ref["qualifier"], ref["name"])
        if said not in answers:
            answers[said] = answer(*said, modules)
        target, local, via, read = answers[said]
        if target is not None and target == ref["src"]:
            target, local = None, False  # an import naming the referring symbol itself: nothing to bind
        elif target is None and not local and modules.sibling(ref["file_id"], via):
            local = True  # a neighbour in a plain folder: left to the name fallback
        if ref["hidden"] == RECEIVER:
            receivers.append((ref, target))
        else:
            _decide(ref, target, local, bound, external, release)
        deps.extend((ref["id"], f) for f in read)
    # What a method is called on is read when it is a variable. A module's or a class's use the call shows.
    kinds = store.kinds_of({target for _, target in receivers if target is not None})
    for ref, target in receivers:
        value = target if target is not None and kinds.get(target) in _VALUES else None
        if value is not None or ref["how"] == "import":
            _decide(ref, value, True, bound, external, release)
    decided = None if changed is None else [ref["id"] for ref in pending]
    store.bind_refs(bound, external, release, deps, decided)
    return len(bound) + resolve_cpp_scopes(store, changed)  # answers that changed to a binding this pass
