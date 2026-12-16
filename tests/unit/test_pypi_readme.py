"""The README as PyPI shows it (scripts/pypi_readme.py): no link that only works inside the repository."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from hatchling.metadata.core import ProjectMetadata
from hatchling.plugin.manager import PluginManager


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "pypi_readme.py"
    spec = importlib.util.spec_from_file_location("scripts_pypi_readme", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


readme = _load()
REPO = "https://github.com/Gravelaw/Code-Ithax"
RAW = "https://raw.githubusercontent.com/Gravelaw/Code-Ithax"


def test_links_go_to_the_tag_and_images_to_the_raw_file() -> None:
    text = (
        "![shot](docs/media/explorer.png)\n"
        'See the [guide](docs/guides/first-run.md#install) and [the ADRs](./docs/adr "decisions").\n'
        "[ref]: AGENTS.md\n"
    )
    out = readme.for_pypi(text, "0.2.0")
    assert f"![shot]({RAW}/v0.2.0/docs/media/explorer.png)" in out
    assert f"[guide]({REPO}/blob/v0.2.0/docs/guides/first-run.md#install)" in out
    assert f'[the ADRs]({REPO}/blob/v0.2.0/docs/adr "decisions")' in out
    assert f"[ref]: {REPO}/blob/v0.2.0/AGENTS.md" in out
    assert readme.relative_links(out) == []


def test_absolute_links_anchors_and_code_are_left_alone() -> None:
    text = (
        "[site](https://gravelaw.github.io/Code-Ithax/), [top](#quick-start), [mail](mailto:a@b.c), <https://x.org>\n"
    )
    assert readme.relative_links(text) == []
    assert readme.for_pypi(text, "1.0.0") == text


def test_the_real_readme_has_relative_links_that_all_become_absolute() -> None:
    text = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
    assert readme.relative_links(text), "the README links into the repository, which is what this fixes"
    assert readme.relative_links(readme.for_pypi(text, "0.0.1")) == []


def test_code_is_left_alone_and_angle_bracket_targets_are_unwrapped() -> None:
    text = (
        "Inline `[x](docs/a.md)` stays.\n\n```md\n[y](docs/b.md)\n![z](docs/c.png)\n```\n\n"
        "[r]: <docs/d.md>\n[s](docs/e.md)\n"
    )
    assert readme.relative_links(text) == ["docs/e.md", "docs/d.md"]
    out = readme.for_pypi(text, "0.1.0")
    assert "`[x](docs/a.md)`" in out and "[y](docs/b.md)\n![z](docs/c.png)" in out
    assert f"[r]: {REPO}/blob/v0.1.0/docs/d.md" in out and f"[s]({REPO}/blob/v0.1.0/docs/e.md)" in out
    assert readme.relative_links(out) == []


def test_the_build_hook_gives_the_wheel_the_rewritten_readme() -> None:
    # What hatchling writes to METADATA: hatch_build.py runs scripts/pypi_readme.py over the README.
    root = Path(__file__).resolve().parents[2]
    core = ProjectMetadata(str(root), PluginManager()).core
    assert core.readme_content_type == "text/markdown"
    assert readme.relative_links(core.readme) == []
    assert f"{RAW}/v{core.version}/docs/media/" in core.readme and f"{REPO}/blob/v{core.version}/docs/" in core.readme
