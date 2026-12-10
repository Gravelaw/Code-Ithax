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


def test_src_layout_resolves_by_suffix(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "src/lib/core.py": "def go():\n    pass\n",
            "src/lib/cli.py": "from lib.core import go\n\ndef main():\n    go()\n",
        },
    )
    assert ("py:src/lib/cli.py:main", "py:src/lib/core.py:go", "calls", "medium") in _edges(root, tmp_path / "d")


def test_ambiguous_module_is_not_guessed(tmp_path: Path) -> None:
    root = _project(
        tmp_path / "p",
        {
            "a/util.py": "def f():\n    pass\n",
            "b/util.py": "def f():\n    pass\n",
            "app.py": "from util import f\n\ndef run():\n    f()\n",
        },
    )
    assert not any(e[0] == "py:app.py:run" for e in _edges(root, tmp_path / "d"))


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
        # a suffix match becomes ambiguous when a second module with the same suffix appears
        (
            {"a/util.py": "def f():\n    pass\n", "app.py": "from util import f\n\ndef run():\n    f()\n"},
            {"b/util.py": "def f():\n    pass\n"},
        ),
        # a suffix match is replaced by an exact one
        (
            {"src/lib/core.py": "def go():\n    pass\n", "app.py": "from lib.core import go\n\ndef run():\n    go()\n"},
            {"lib/core.py": "def go():\n    pass\n"},
        ),
        # a submodule binding is replaced by a name the package itself defines
        (
            {"pkg/__init__.py": "", "pkg/x.py": "", "app.py": "from pkg import x\n"},
            {"pkg/__init__.py": "def x():\n    pass\n"},
        ),
    ],
    ids=["add_ambiguous_module", "add_exact_module", "package_name_shadows_submodule"],
)
def test_incremental_equals_full_when_modules_change(
    tmp_path: Path, start: dict[str, str], added: dict[str, str]
) -> None:
    root = _project(tmp_path / "p", start)
    st = Store(tmp_path / "inc")
    index_workspace(root, st)
    _project(root, added)
    index_workspace(root, st)
    assert st.edge_snapshot() == _edges(root, tmp_path / "full")
    st.close()
