"""Jedi: precise targets for Python calls and reads (IDX-07, resolver tier 2).

An adapter: it returns facts and never touches the store. Jedi parses Python files as text in this
process; it never starts the project's interpreter. To find modules and inspect compiled ones (.so, .pyd)
it uses a helper process of our own interpreter (``create_environment(sys.executable)``), because doing
that in this process swaps the process-wide ``sys.path`` for Jedi's search path, which holds the
workspace: another server thread importing meanwhile would search the workspace too. Compiled modules
are loaded through one function, ``jedi.inference.compiled.load_module``, which runs here before the
helper does the import, and only from our interpreter's own path (``load_unsafe_extensions=False``);
the workspace is on the path Jedi searches for source only.

Two checks keep workspace code from running without trust (ADR-18):
- ``safe_for``: no entry of our own path lies inside the workspace or contains it, else the caller asks
  for trust;
- ``_guarded_load`` wraps that function and refuses, trusted or not, a module whose top-level package
  any import finder would load from the workspace (an editable install of the project into our
  environment, say). Jedi treats a refused module as one it cannot import. The helper imports afresh,
  on the path Jedi passes, so the check ignores what the server has imported and asks every finder about
  that path. The finders come from the server's ``sys.meta_path``: the helper runs the same interpreter
  with the same site setup (``.pth`` finders, the same user site), and a finder the server has but the
  helper lacks can only refuse more. The site setup can change while the server runs (``pip install -e``
  adds a ``.pth`` file), and a helper started after that would have finders the server lacks; so the
  ``.pth`` files of every site folder are fingerprinted when this module loads, and while they differ no
  compiled module is loaded at all.
"""

from __future__ import annotations

import importlib.machinery
import os
import site as pysite
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import jedi
import jedi.inference.compiled as jedi_compiled
import tree_sitter_python
from tree_sitter import Language, Node, Parser

from codeithax.core.logging import get_logger

log = get_logger("precise")

# Jedi keeps process-wide caches and is not documented as thread-safe; jobs for two workspaces share it.
_JEDI = threading.Lock()
_env: jedi.api.environment.Environment | None = None
# All the helper is given of the server's environment: what an interpreter needs to start, and what picks
# its user site (whose .pth files install import finders). Not tokens or keys, and not PYTHONPATH, which
# could put the workspace on the helper's path.
_HELPER_ENV = (
    *("PATH", "HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE"),
    *("PYTHONHOME", "PYTHONUSERBASE", "PYTHONNOUSERSITE"),
)
_HELPER_ENV_WINDOWS = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "APPDATA")


def helper_env() -> dict[str, str]:
    keep: tuple[str, ...] = (*_HELPER_ENV, *_HELPER_ENV_WINDOWS)
    if sys.flags.ignore_environment:  # the server ignored PYTHON* (-E); the helper must not use them
        keep = tuple(k for k in keep if not k.startswith("PYTHON"))
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    if sys.flags.no_user_site:
        env["PYTHONNOUSERSITE"] = "1"  # the server runs without its user site (-s); so must the helper
    return env


def _environment() -> jedi.api.environment.Environment:
    """Jedi's helper process, started once (under _JEDI) and shared by every workspace."""
    global _env
    if _env is None:
        # safe=False: Jedi's check guards against running an unknown interpreter; this is our own, and the
        # check refuses user-owned ones (uv tool, pyenv), which would silently confirm nothing.
        _env = jedi.create_environment(sys.executable, safe=False, env_vars=helper_env())
    return _env


def close_helper() -> None:
    """Stop the helper process; the next resolve starts a new one."""
    global _env
    with _JEDI:
        helper = getattr(_env, "_subprocess", None) if _env is not None else None
        if helper is not None and not helper.is_crashed:
            helper._kill()  # Jedi has no public way to stop it
        _env = None


def safe_for(root: Path) -> bool:
    """Whether Jedi can analyse ``root`` without importing anything from it: no entry of this
    interpreter's own path (where Jedi loads compiled modules from) lies inside the workspace, and the
    workspace lies inside none of them."""
    ws = root.resolve()
    for entry in sys.path:
        if not entry:
            continue  # Jedi drops the empty entry (the current folder) itself
        p = Path(entry).resolve()
        if p.is_relative_to(ws) or ws.is_relative_to(p):
            return False
    return True


def _inside(place: str, ws: Path) -> bool:
    try:
        return Path(place).resolve().is_relative_to(ws)
    except (OSError, ValueError):
        return True  # cannot tell: treat it as the workspace


def loads_from(top: str, ws: Path, search: list[str]) -> bool:
    """Whether a fresh import of the top-level module ``top`` on the path ``search`` could run a file
    from ``ws``. Every finder on ``sys.meta_path`` is asked (the path-based one about ``search``), not
    only the first that answers, so a finder order that differs in the helper cannot hide one; for a
    top-level name, finding a spec imports nothing. What the server itself has imported is ignored: the
    helper may not see the same path."""
    for finder in sys.meta_path:
        find = getattr(finder, "find_spec", None)
        if find is None:
            continue
        try:
            spec = find(top, search if finder is importlib.machinery.PathFinder else None)
        except Exception:  # a finder that fails here would fail the import too; refuse to be safe
            return True
        if spec is not None:
            places = [spec.origin or "", *list(spec.submodule_search_locations or [])]
            if any(_inside(p, ws) for p in places if p and p not in ("built-in", "frozen")):
                return True
    return False


def site_fingerprint() -> frozenset[tuple[str, int, int]]:
    """The ``.pth`` files of this interpreter's site folders (name, size, mtime): they install the
    import finders a newly started interpreter, such as the helper, gets."""
    folders = [*pysite.getsitepackages()]
    if pysite.ENABLE_USER_SITE:
        folders.append(pysite.getusersitepackages())
    found: set[tuple[str, int, int]] = set()
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if e.name.endswith(".pth"):
                        st = e.stat()
                        found.add((os.path.join(folder, e.name), st.st_size, st.st_mtime_ns))
        except OSError:
            continue
    return frozenset(found)


_SITE_AT_START = site_fingerprint()  # the site setup the server's own finders came from


_real_load = jedi_compiled.load_module
_workspace: Path | None = None  # the root being analysed; set only under _JEDI


def _guarded_load(inference_state: object, *, dotted_name: str, sys_path: list[str], **kw: object) -> object:
    ws = _workspace
    if ws is not None and site_fingerprint() != _SITE_AT_START:
        log.info("jedi: not importing %s: the site's .pth files changed since the server started", dotted_name)
        return None
    if ws is not None and loads_from(dotted_name.partition(".")[0], ws, sys_path):
        log.info("jedi: not importing %s, which would load from the workspace", dotted_name)
        return None
    return _real_load(inference_state, dotted_name=dotted_name, sys_path=sys_path, **kw)


jedi_compiled.load_module = _guarded_load


@dataclass(frozen=True, slots=True)
class CallSite:
    """A call or a read to resolve: ``col`` is the byte column where the call starts (its object, for a
    method), or where the read name or dotted name starts; ``name`` is its last part."""

    ref_id: int
    line: int
    col: int
    name: str
    read: bool = False


@dataclass(frozen=True, slots=True)
class Target:
    """Where Jedi says a call or read goes: a definition in a project file (workspace-relative path)."""

    ref_id: int
    path: str
    line: int
    name: str


_PARSER = Parser(Language(tree_sitter_python.language()))


def _last_name(node: Node | None) -> Node | None:
    """The identifier a name or a dotted name ends with: ``c`` of ``a.b.c``."""
    name = node.child_by_field_name("attribute") if node is not None and node.type == "attribute" else node
    return name if name is not None and name.type == "identifier" and name.text is not None else None


def _called_names(root: Node, sites: list[CallSite]) -> dict[int, tuple[int, int]]:
    """ref id -> (row, byte column) of the name each site calls or reads, found in the parse tree by
    where its call or its (dotted) name starts, so a name on a later line (``obj\\n.method()``) is found
    too. Sites that start at the same place with the same name (``get(x).get()``, ``x.x``) cannot be
    told apart and are left out."""
    wanted: dict[tuple[bool, int, int, str], list[int]] = {}
    for s in sites:
        wanted.setdefault((s.read, s.line - 1, s.col, s.name), []).append(s.ref_id)
    found: dict[tuple[bool, int, int, str], list[tuple[int, int]]] = {}
    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        for read, name in (
            (False, _last_name(n.child_by_field_name("function")) if n.type == "call" else None),
            (True, _last_name(n) if n.type in {"identifier", "attribute"} else None),
        ):
            if name is not None and name.text is not None:
                key = (read, n.start_point[0], n.start_point[1], name.text.decode("utf-8", "replace"))
                if key in wanted:
                    found.setdefault(key, []).append((name.start_point[0], name.start_point[1]))
    return {ids[0]: found[key][0] for key, ids in wanted.items() if len(ids) == 1 and len(found.get(key, [])) == 1}


_INSTALLED = {"site-packages", "dist-packages"}


class Answers(NamedTuple):
    """What Jedi says about the sites of one file."""

    found: list[Target]
    checked: set[int]  # the sites it looked at: one it could not place, or that made it give up, is not among them
    elsewhere: set[int]  # those it found, but outside the project or as something no edge goes to (a variable called)


class JediResolver:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._projects: dict[tuple[str, ...], jedi.Project] = {}

    def _project(self, roots: tuple[str, ...]) -> jedi.Project:
        """The import path a file is read with: ours, with the workspace's source ``roots`` before the
        installed packages (a copy of the project installed beside Code-Ithax must not answer for it) but
        after the standard library (src/json.py never captures ``import json``), and the workspace last.
        smart_sys_path would add guesses."""
        project = self._projects.get(roots)
        if project is None:
            path = [str(p) for p in _environment().get_sys_path()]
            at = next((i for i, p in enumerate(path) if Path(p).name in _INSTALLED), len(path))
            path[at:at] = [str(self.root / r) for r in roots]
            project = self._projects[roots] = jedi.Project(
                self.root,
                load_unsafe_extensions=False,
                smart_sys_path=False,
                sys_path=path,
                added_sys_path=[str(self.root)],
            )
        return project

    def resolve(self, path: str, data: bytes, sites: list[CallSite], roots: Sequence[str] = ()) -> Answers:
        """Targets for the calls and reads in one file whose definitions are in the project; those into
        the standard library, installed packages or nowhere have none (``Answers``). ``roots``: the
        folders the workspace's own modules are imported from (``SourceRoots``)."""
        global _workspace
        with _JEDI:
            _workspace = self.root
            try:
                return self._resolve(path, data, sites, tuple(roots))
            finally:
                _workspace = None

    def _resolve(self, path: str, data: bytes, sites: list[CallSite], roots: tuple[str, ...]) -> Answers:
        code = data.decode("utf-8", "replace")
        try:
            script = jedi.Script(
                code, path=str(self.root / path), project=self._project(roots), environment=_environment()
            )
        except Exception:
            log.warning("jedi could not read %s", path, exc_info=True)
            return Answers([], set(), set())
        lines = data.split(b"\n")  # the file's own bytes, so tree-sitter's byte columns line up
        out: list[Target] = []
        checked: set[int] = set()
        elsewhere: set[int] = set()
        spots = _called_names(_PARSER.parse(data).root_node, sites)
        for site in sites:
            if site.ref_id not in spots:
                continue
            row, col = spots[site.ref_id]
            column = len(lines[row][:col].decode("utf-8", "replace"))
            try:
                names = script.goto(row + 1, column, follow_imports=True)
            except Exception:  # Jedi gives up on some code; the static edge stays as it is
                log.debug("jedi could not resolve %s:%d", path, site.line, exc_info=True)
                continue
            checked.add(site.ref_id)
            for n in names:
                rel = self._relative(n.module_path)
                # A read may name a module-level variable (a "statement") or a property, which it runs; a call
                # names a function or class.
                kinds = {"function", "class", "statement", "property"} if site.read else {"function", "class"}
                if rel is not None and n.line is not None and n.type in kinds:
                    out.append(Target(site.ref_id, rel, n.line, n.name))
                    break
            else:
                if names:
                    elsewhere.add(site.ref_id)
        return Answers(out, checked, elsewhere)

    def _relative(self, module_path: Path | None) -> str | None:
        if module_path is None:
            return None
        try:
            return Path(module_path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return None
