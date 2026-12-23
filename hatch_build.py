"""Hatch hooks: the README with absolute links as the PyPI description (scripts/pypi_readme.py), and the tutorial's
sample project in the wheel."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface
from hatchling.metadata.plugin.interface import MetadataHookInterface


class CustomMetadataHook(MetadataHookInterface):
    def update(self, metadata: dict[str, Any]) -> None:
        root = Path(self.root)
        spec = importlib.util.spec_from_file_location("pypi_readme", root / "scripts" / "pypi_readme.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        text = (root / "README.md").read_text(encoding="utf-8")
        metadata["readme"] = {"content-type": "text/markdown", "text": module.for_pypi(text, metadata["version"])}


class SampleProject(BuildHookInterface[Any]):
    """``examples/tinyshop`` as ``codeithax/sample/tinyshop`` (NAV-08, ADR-99)."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version != "standard":
            return
        source = Path(self.root) / "examples" / "tinyshop"
        for path in sorted(source.rglob("*")):
            rel = path.relative_to(source)
            hidden = any(part.startswith(".") or part == "__pycache__" for part in rel.parts)
            if path.is_file() and not hidden and path.name != "uv.lock":
                build_data["force_include"][str(path)] = f"codeithax/sample/tinyshop/{rel.as_posix()}"
