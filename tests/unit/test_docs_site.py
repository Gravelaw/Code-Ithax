"""The docs site (ADR-79): its reference pages match the code, and it builds in strict mode."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str) -> ModuleType:
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen_reference = _load("gen_reference")


def test_committed_reference_pages_are_current() -> None:
    for name, text in gen_reference.pages().items():
        committed = (gen_reference.TARGET / name).read_text("utf-8")
        assert committed == text, f"docs/reference/{name} is out of date; run: uv run python scripts/gen_reference.py"


def test_the_reference_names_every_command_tool_and_route() -> None:
    import argparse
    import asyncio
    import json

    from codeithax.cli import build_parser
    from codeithax.mcp.server import build_mcp

    pages = gen_reference.pages()
    sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    assert all(f"## `codeithax {c}`" in pages["cli.md"] for c in sub.choices)
    tools = asyncio.run(build_mcp(None).list_tools())  # type: ignore[arg-type]
    assert tools and all(f"## `{t.name}`" in pages["mcp-tools.md"] for t in tools)
    routes = json.loads(gen_reference.OPENAPI.read_text("utf-8"))["paths"]
    assert routes and all(f"`{p}`" in pages["rest-api.md"] for p in routes)


def test_every_cli_argument_has_help() -> None:
    import argparse

    from codeithax.cli import build_parser

    def walk(p: argparse.ArgumentParser, where: str) -> list[str]:
        missing = []
        for a in p._actions:
            if isinstance(a, argparse._SubParsersAction):
                for name, s in a.choices.items():
                    missing += walk(s, f"{where} {name}")
            elif not isinstance(a, (argparse._HelpAction, argparse._VersionAction)) and not a.help:
                missing.append(f"{where} {a.dest}")
        return missing

    assert walk(build_parser(), "codeithax") == []


def test_the_site_builds_strictly_and_offline(tmp_path: Path) -> None:
    """Strict mode fails on a broken link to a page; the built pages load nothing from another host."""
    env = {**os.environ, "NO_MKDOCS_2_WARNING": "1"}
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "mkdocs",
            "build",
            "--strict",
            "-q",
            "-f",
            str(ROOT / "mkdocs.yml"),
            "-d",
            str(tmp_path),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert r.returncode == 0, r.stderr[-3000:]
    for page in ("index.html", "reference/cli/index.html", "guides/first-run/index.html"):
        assert (tmp_path / page).is_file(), page
    html = (tmp_path / "index.html").read_text("utf-8")
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
