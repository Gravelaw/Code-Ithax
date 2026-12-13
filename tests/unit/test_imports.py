"""Import resolution tier (IDX-03): bindings from import statements decide call and import edges."""

from __future__ import annotations

from pathlib import Path

import pytest

from codeithax.index.indexer import index_workspace
from codeithax.lang.python.adapter import PythonAdapter, module_name
from codeithax.store.repo import Store


def _project(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return root


def _edges(root: Path, data: Path) -> set[tuple[str, str, str, str]]:
    st = Store(data)
    index_workspace(root, st)
    snap = st.edge_snapshot()
    st.close()
    return snap


@pytest.mark.parametrize(
    ("path", "name"),
    [("pkg/geometry.py", "pkg.geometry"), ("pkg/__init__.py", "pkg"), ("top.py", "top"), ("a/b/c.pyi", "a.b.c")],
)
def test_module_name(path: str, name: str) -> None:
    assert module_name(path) == name


def test_relative_imports_become_absolute() -> None:
    src = b"from ..base import Thing as T\nfrom . import util\nfrom .m import f\n"
    imports = PythonAdapter().extract("pkg/sub/x.py", src).imports
    assert [(i.alias, i.module, i.name) for i in imports] == [
        ("T", "pkg.base", "Thing"),
        ("util", "pkg.sub", "util"),
        ("f", "pkg.sub.m", "f"),
    ]
    init = PythonAdapter().extract("pkg/sub/__init__.py", b"from . import m\n").imports
    assert (init[0].module, init[0].name) == ("pkg.sub", "m")


def test_every_import_form_resolves(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "",
            "pkg/shapes.py": "def area(r):\n    return r\n\nclass Base:\n    pass\n",
            "pkg/app.py": (
                "import pkg.shapes as s\n"
                "from pkg import shapes\n"
                "from .shapes import area as a2\n"
                "from pkg.shapes import Base\n"
                "\n"
                "class Thing(Base):\n    pass\n"
                "\n"
                "def run():\n    s.area(1)\n    shapes.area(2)\n    a2(3)\n"
            ),
        },
    )
    edges = _edges(root, tmp_path / "d")
    area, run = "py:pkg/shapes.py:area", "py:pkg/app.py:run"
    assert (run, area, "calls", "medium") in edges
    assert ("py:pkg/app.py:Thing", "py:pkg/shapes.py:Base", "inherits", "medium") in edges
    assert ("py:pkg/app.py:<module>", "py:pkg/shapes.py:<module>", "imports", "medium") in edges
    assert ("py:pkg/app.py:<module>", area, "imports", "medium") in edges


def test_library_import_never_binds_by_name(tmp_path: Path) -> None:
    """``join`` comes from os.path, so it must not bind to an unrelated local ``join``."""
    root = _project(
        tmp_path / "p",
        {
            "util.py": "def join(a, b):\n    return a\n",
            "app.py": "from os.path import join\n\ndef run():\n    join('a', 'b')\n",
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert not any(e[0] == "py:app.py:run" and e[1] == "py:util.py:join" for e in edges)


def test_src_layout_resolves_from_the_source_root(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "src/lib/__init__.py": "",
            "src/lib/core.py": "def go():\n    pass\n",
            "src/lib/cli.py": "from lib.core import go\n\ndef main():\n    go()\n",
        },
    )
    assert ("py:src/lib/cli.py:main", "py:src/lib/core.py:go", "calls", "medium") in _edges(root, tmp_path / "d")


def test_stdlib_names_do_not_bind_to_nested_project_modules(tmp_path: Path) -> None:
    """``import logging`` is the library, not ``src/app/core/logging.py`` (module ``app.core.logging``)."""
    root = _project(
        tmp_path / "p",
        {
            "src/app/__init__.py": "",
            "src/app/core/__init__.py": "",
            "src/app/core/logging.py": "def getLogger(n):\n    pass\n",
            "src/app/main.py": "import logging\nfrom json import dumps\n\ndef run():\n    logging.getLogger('x')\n",
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert not any(
        e[1].startswith("py:src/app/core/logging.py") for e in edges if e[0].startswith("py:src/app/main.py")
    )


def test_scripts_folder_does_not_capture_library_names(tmp_path: Path) -> None:
    """``scripts/json.py`` is not a package module, so ``import json`` stays the library."""
    root = _project(
        tmp_path / "p",
        {"scripts/json.py": "def dumps(x):\n    pass\n", "app.py": "import json\n\ndef run():\n    json.dumps(1)\n"},
    )
    assert not any(e[0] == "py:app.py:run" for e in _edges(root, tmp_path / "d"))


def test_relative_import_beyond_top_level_is_dropped() -> None:
    imports = PythonAdapter().extract("pkg/x.py", b"from ...far import y\nfrom . import ok\n").imports
    assert [(i.alias, i.module) for i in imports] == [("ok", "pkg")]


def test_calls_through_an_imported_class_resolve(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "",
            "pkg/geometry.py": "class Circle:\n    @classmethod\n    def create(cls):\n        return cls()\n",
            "app.py": (
                "from pkg.geometry import Circle\nimport pkg.geometry as g\n\n"
                "def run():\n    Circle.create()\n    g.Circle.create()\n"
            ),
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert ("py:app.py:run", "py:pkg/geometry.py:Circle.create", "calls", "medium") in edges


def test_reexports_are_followed(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "from ._impl import Thing\n",
            "pkg/_impl.py": "class Thing:\n    pass\n",
            "app.py": "from pkg import Thing\n\ndef run():\n    Thing()\n",
        },
    )
    assert ("py:app.py:run", "py:pkg/_impl.py:Thing", "calls", "medium") in _edges(root, tmp_path / "d")


def test_ambiguous_module_is_not_guessed(tmp_path: Path) -> None:
    # src/ and lib/ are both source roots, so each gives its util.py the bare name "util"
    files = {
        "src/util.py": "def f():\n    pass\n",
        "app.py": "from util import f\n\ndef run():\n    f()\n",
    }
    one = _project(tmp_path / "one", files)
    assert ("py:app.py:run", "py:src/util.py:f", "calls", "medium") in _edges(one, tmp_path / "d1")
    two = _project(tmp_path / "two", {**files, "lib/util.py": "def f():\n    pass\n"})
    assert not any(e[0] == "py:app.py:run" for e in _edges(two, tmp_path / "d2"))


def test_a_stub_beside_its_module_is_not_ambiguous(tmp_path: Path) -> None:
    """``m.py`` and its stub ``m.pyi`` are one module: imports through it bind to the code in ``m.py``.
    A stub with no ``.py`` beside it still counts as a module of its own, so two files elsewhere stay
    ambiguous."""
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "from .m import f\n",
            "pkg/__init__.pyi": "from .m import f as f\n",
            "pkg/m.py": "def f():\n    pass\n",
            "pkg/m.pyi": "def f() -> None: ...\n",
            "app.py": (
                "import pkg\nfrom pkg import m\nimport pkg.m as mm\n\n"
                "def run():\n    m.f()\n    mm.f()\n\ndef top():\n    pkg.f()\n"
            ),
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert ("py:app.py:run", "py:pkg/m.py:f", "calls", "medium") in edges
    assert ("py:app.py:top", "py:pkg/m.py:f", "calls", "medium") in edges
    assert not any(e[1].startswith("py:pkg/m.pyi") for e in edges if e[0].startswith("py:app.py"))
    # src/util.py and lib/util.pyi are two modules named util, not a module and its stub
    two = _project(
        tmp_path / "two",
        {
            "src/util.py": "def f():\n    pass\n",
            "lib/util.pyi": "def f() -> None: ...\n",
            "app.py": "from util import f\n\ndef run():\n    f()\n",
        },
    )
    assert not any(e[0] == "py:app.py:run" for e in _edges(two, tmp_path / "d2"))


def test_star_imports_are_followed(tmp_path: Path) -> None:
    """``from .m import *`` re-exports m's public names, as numpy/_core/__init__.py does for np.mean: a call
    through the package, a plain call in the star-importing file, and a chain of two stars bind. A private
    name is not exported, and when two stars export one name the later import wins."""
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "from .core import *\n",
            "pkg/core/__init__.py": "from .stats import *\nfrom .other import *\n\ndef local_use():\n    mean(1)\n",
            "pkg/core/stats.py": "def mean(a):\n    pass\n\ndef median(a):\n    pass\n\ndef _hidden():\n    pass\n",
            "pkg/core/other.py": "def median(a):\n    pass\n",
            "pkg/elsewhere.py": "def _hidden():\n    pass\n",
            "app.py": (
                "import pkg\nfrom pkg import core\n\n"
                "def run():\n    pkg.mean(1)\n    core.median(2)\n    pkg._hidden()\n"
            ),
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert ("py:app.py:run", "py:pkg/core/stats.py:mean", "calls", "medium") in edges
    assert ("py:pkg/core/__init__.py:local_use", "py:pkg/core/stats.py:mean", "calls", "medium") in edges
    assert ("py:app.py:run", "py:pkg/core/other.py:median", "calls", "medium") in edges
    assert ("py:app.py:run", "py:pkg/core/stats.py:median", "calls", "medium") not in edges
    assert not any(e[0] == "py:app.py:run" and e[1] == "py:pkg/core/stats.py:_hidden" for e in edges)
    # the star import is an import edge to the module it names
    assert ("py:pkg/__init__.py:<module>", "py:pkg/core/__init__.py:<module>", "imports", "medium") in edges


def test_a_star_after_an_explicit_import_rebinds_the_name(tmp_path: Path) -> None:
    """Python binds a name to its last import: ``from .a import f`` then ``from .b import *`` calls b.f,
    the other order calls a.f. A plain private name never comes from a star."""
    files = {
        "pkg/__init__.py": "",
        "pkg/a.py": "def f():\n    pass\n\ndef _priv():\n    pass\n",
        "pkg/b.py": "def f():\n    pass\n\ndef _priv():\n    pass\n",
        "pkg/one.py": "from .a import f\nfrom .b import *\n\ndef run():\n    f()\n    _priv()\n",
        "pkg/two.py": "from .b import *\nfrom .a import f\n\ndef run():\n    f()\n",
    }
    edges = _edges(_project(tmp_path / "p", files), tmp_path / "d")
    assert ("py:pkg/one.py:run", "py:pkg/b.py:f", "calls", "medium") in edges
    assert ("py:pkg/one.py:run", "py:pkg/a.py:f", "calls", "medium") not in edges
    assert ("py:pkg/two.py:run", "py:pkg/a.py:f", "calls", "medium") in edges
    assert ("py:pkg/two.py:run", "py:pkg/b.py:f", "calls", "medium") not in edges
    assert not any(e[0] == "py:pkg/one.py:run" and e[1].endswith(":_priv") and e[3] == "medium" for e in edges)


def test_module_added_later_resolves_on_next_index(tmp_path: Path) -> None:
    root = _project(tmp_path / "p", {"app.py": "from shapes import area\n\ndef run():\n    area(1)\n"})
    st = Store(tmp_path / "d")
    index_workspace(root, st)
    assert not any(e[0] == "py:app.py:run" for e in st.edge_snapshot())
    (root / "shapes.py").write_text("def area(r):\n    return r\n")
    index_workspace(root, st)
    assert ("py:app.py:run", "py:shapes.py:area", "calls", "medium") in st.edge_snapshot()
    st.close()


@pytest.mark.parametrize(
    ("start", "added"),
    [
        # a module name becomes ambiguous when a second source root has a module with that name
        (
            {"src/util.py": "def f():\n    pass\n", "app.py": "from util import f\n\ndef run():\n    f()\n"},
            {"lib/util.py": "def f():\n    pass\n"},
        ),
        # a package under src/ gains a twin at the repository root, so lib.core becomes ambiguous
        (
            {
                "src/lib/__init__.py": "",
                "src/lib/core.py": "def go():\n    pass\n",
                "app.py": "from lib.core import go\n\ndef run():\n    go()\n",
            },
            {"lib/__init__.py": "", "lib/core.py": "def go():\n    pass\n"},
        ),
        # a re-export in another file is pointed elsewhere
        (
            {
                "pkg/__init__.py": "from ._impl import Thing\n",
                "pkg/_impl.py": "class Thing:\n    pass\n",
                "pkg/_other.py": "class Thing:\n    pass\n",
                "app.py": "from pkg import Thing\n\ndef run():\n    Thing()\n",
            },
            {"pkg/__init__.py": "from ._other import Thing\n"},
        ),
        # a folder stops being a package, which changes the module names under it
        (
            {
                "src/lib/__init__.py": "",
                "src/lib/core.py": "def go():\n    pass\n",
                "app.py": "from lib.core import go\n\ndef run():\n    go()\n",
            },
            {"src/lib/__init__.py": None},
        ),
        # a re-export added later takes over a call the name fallback had bound
        (
            {
                "pkg/__init__.py": "",
                "pkg/_impl.py": "class Thing:\n    pass\n",
                "app.py": "from pkg import Thing\n\ndef run():\n    Thing()\n",
            },
            {"pkg/__init__.py": "from ._impl import Thing\n"},
        ),
        # the end of a re-export chain gains the name, so the import tier takes over from the name fallback
        (
            {
                "pkg/__init__.py": "from ._impl import helper\n",
                "pkg/_impl.py": "",
                "other.py": "def helper():\n    pass\n",
                "app.py": "from pkg import helper\n\ndef run():\n    helper()\n",
            },
            {"pkg/_impl.py": "def helper():\n    pass\n"},
        ),
        # a module the import goes through loses the name
        (
            {
                "pkg/__init__.py": "",
                "pkg/core.py": "def go():\n    pass\n\ndef stay():\n    pass\n",
                "app.py": "from pkg import core\n\ndef run():\n    core.go()\n    core.stay()\n",
            },
            {"pkg/core.py": "def stay():\n    pass\n"},
        ),
        # a submodule binding is replaced by a name the package itself defines
        (
            {"pkg/__init__.py": "", "pkg/x.py": "", "app.py": "from pkg import x\n"},
            {"pkg/__init__.py": "def x():\n    pass\n"},
        ),
        # a plain folder's sibling module appears after the script that imports it
        (
            {"scripts/main.py": "import helper\n\ndef run():\n    helper.make_report()\n"},
            {"scripts/helper.py": "def make_report():\n    pass\n"},
        ),
        # the plain folder becomes a package, so a bare `import helper` is a library again
        (
            {
                "scripts/helper.py": "def make_report():\n    pass\n",
                "scripts/main.py": "import helper\n\ndef run():\n    helper.make_report()\n",
            },
            {"scripts/__init__.py": ""},
        ),
        # the module a star import names gains the name a call through the package uses
        (
            {
                "pkg/__init__.py": "from .stats import *\n",
                "pkg/stats.py": "",
                "other.py": "def mean():\n    pass\n",
                "app.py": "import pkg\n\ndef run():\n    pkg.mean()\n",
            },
            {"pkg/stats.py": "def mean():\n    pass\n"},
        ),
        # a stub appears beside a module the import goes through, which must not make it ambiguous
        (
            {
                "pkg/__init__.py": "",
                "pkg/m.py": "def f():\n    pass\n",
                "app.py": "from pkg import m\n\ndef run():\n    m.f()\n",
            },
            {"pkg/m.pyi": "def f() -> None: ...\n"},
        ),
        # a plain call in a star-importing file, whose star module gains the name later
        (
            {
                "pkg/__init__.py": "",
                "pkg/stats.py": "",
                "pkg/m.py": "from .stats import *\n\ndef run():\n    mean()\n",
                "other.py": "def mean():\n    pass\n",
            },
            {"pkg/stats.py": "def mean():\n    pass\n"},
        ),
    ],
    ids=[
        "add_ambiguous_module",
        "add_twin_package",
        "reexport_changes",
        "package_marker_removed",
        "reexport_added_later",
        "reexport_chain_end_gains_the_name",
        "module_loses_a_name",
        "package_name_shadows_submodule",
        "plain_folder_sibling_added_later",
        "plain_folder_becomes_a_package",
        "star_module_gains_the_name",
        "stub_added_beside_module",
        "plain_star_name_gained",
    ],
)
def test_incremental_equals_full_when_modules_change(
    tmp_path: Path, start: dict[str, str], added: dict[str, str | None]
) -> None:
    root = _project(tmp_path / "p", start)
    st = Store(tmp_path / "inc")
    index_workspace(root, st)
    for rel, text in added.items():
        if text is None:
            (root / rel).unlink()
        else:
            _project(root, {rel: text})
    index_workspace(root, st)
    assert st.edge_snapshot() == _edges(root, tmp_path / "full")
    st.close()


def test_import_of_a_dotted_module_binds_the_submodule(tmp_path: Path) -> None:
    """``import pkg.tools`` loads the submodule even when the package also defines a name ``tools``;
    ``from pkg import tools`` takes the package's attribute, as Python does."""
    root = _project(
        tmp_path / "p",
        {
            "pkg/__init__.py": "def tools():\n    pass\n",
            "pkg/tools.py": "def hammer():\n    pass\n",
            "a.py": "import pkg.tools\n\ndef run():\n    pkg.tools.hammer()\n",
            "b.py": "from pkg import tools\n",
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert ("py:a.py:<module>", "py:pkg/tools.py:<module>", "imports", "medium") in edges
    assert not any(e[0] == "py:a.py:<module>" and e[1] == "py:pkg/__init__.py:tools" for e in edges)
    assert ("py:a.py:run", "py:pkg/tools.py:hammer", "calls", "medium") in edges
    assert ("py:b.py:<module>", "py:pkg/__init__.py:tools", "imports", "medium") in edges


def test_a_sibling_in_a_plain_folder_keeps_its_low_confidence_edge(tmp_path: Path) -> None:
    """``scripts/main.py`` run as a script can ``import helper`` from its own folder. That depends on how
    it is run, so the import tier neither binds it nor marks it a library: the name fallback keeps its
    low-confidence edge."""
    root = _project(
        tmp_path / "p",
        {
            "scripts/helper.py": "def make_report():\n    pass\n",
            "scripts/main.py": "import helper\nfrom helper import make_report\n\ndef run():\n"
            "    helper.make_report()\n    make_report()\n",
        },
    )
    edges = _edges(root, tmp_path / "d")
    assert ("py:scripts/main.py:run", "py:scripts/helper.py:make_report", "calls", "low") in edges


def test_a_pass_killed_before_resolving_is_repaired_by_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Files written by a pass that died before resolving look unchanged afterwards; the next pass must
    still re-decide the imports that depend on them."""
    from codeithax.index import indexer

    start = {
        "pkg/__init__.py": "from ._impl import helper\n",
        "pkg/_impl.py": "",
        "other.py": "def helper():\n    pass\n",
        "app.py": "from pkg import helper\n\ndef run():\n    helper()\n",
    }
    root = _project(tmp_path / "p", start)
    st = Store(tmp_path / "inc")
    index_workspace(root, st)
    _project(root, {"pkg/_impl.py": "def helper():\n    pass\n"})

    def killed(*args: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(indexer, "resolve_imports", killed)
    with pytest.raises(KeyboardInterrupt):
        index_workspace(root, st)
    monkeypatch.undo()
    assert st.facts_unresolved()
    index_workspace(root, st)  # nothing changed on disk since
    assert not st.facts_unresolved()
    assert st.edge_snapshot() == _edges(root, tmp_path / "full")
    st.close()
