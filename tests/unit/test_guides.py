"""The user guides (docs/guides) name only commands and MCP tools that exist, spelled as they parse."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from codeithax.cli import build_parser
from codeithax.mcp.server import LocalBackend, build_mcp
from codeithax.services.core import Services

ROOT = Path(__file__).resolve().parents[2]
GUIDES = sorted((ROOT / "docs" / "guides").glob("*.md"))
NOT_TOOLS = {"startup_timeout_sec"}  # config keys in the guides, not tool names


def _commands(text: str) -> list[str]:
    """Every `codeithax ...` command: lines of code blocks, and inline code spans."""
    found = []
    for line in re.findall(r"^(codeithax [^\n]*)$", text, re.M):
        found.append(line.split("  #", 1)[0].strip())
    found += re.findall(r"`(codeithax [^`]*)`", text)
    return found


def test_there_are_guides() -> None:
    assert {g.name for g in GUIDES} >= {"first-run.md", "mcp-setup.md"}


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: p.name)
def test_every_command_in_a_guide_parses(guide: Path) -> None:
    commands = _commands(guide.read_text("utf-8"))
    assert commands
    parser = build_parser()
    for command in commands:
        try:
            parser.parse_args(shlex.split(command)[1:])
        except SystemExit as e:  # argparse exits on an unknown command or flag (and on --help)
            pytest.fail(f"{guide.name}: `{command}` does not parse ({e.code})")


async def test_every_tool_the_mcp_guide_names_exists() -> None:
    text = (ROOT / "docs" / "guides" / "mcp-setup.md").read_text("utf-8")
    named = {w for w in re.findall(r"`([a-z]+(?:_[a-z]+)+)`", text)} - NOT_TOOLS
    services = Services(workers=1, watch=False)
    try:
        tools = {t.name for t in await build_mcp(LocalBackend(services)).list_tools()}
    finally:
        services.close()
    assert named and named <= tools, named - tools
