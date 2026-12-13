"""Write the docs site's reference pages from the code: the CLI, the MCP tools and the REST routes (ADR-79).

Run after changing a command, a tool or a route: uv run python scripts/gen_reference.py
tests/unit/test_docs_site.py fails while a committed page is out of date.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "reference"
OPENAPI = ROOT / "web" / "packages" / "api-client" / "openapi.json"
HEAD = "<!-- Written by scripts/gen_reference.py from the code; do not edit by hand. -->\n\n"


def _cell(text: str | None) -> str:
    return " ".join((text or "").split()).replace("|", "\\|")


def _argument(a: argparse.Action) -> str:
    if a.option_strings:
        name = ", ".join(f"`{o}`" for o in a.option_strings)
        if a.nargs != 0 and not isinstance(a, argparse._StoreConstAction):
            name += f" `{a.metavar or a.dest.upper()}`"
    else:
        name = f"`{a.metavar or a.dest}`" + (" …" if a.nargs in ("*", "+", argparse.REMAINDER) else "")
    choices = f" One of: {', '.join(f'`{c}`' for c in a.choices)}." if a.choices else ""
    default = (
        f" Default: `{a.default}`."
        if a.option_strings and a.default not in (None, False, argparse.SUPPRESS) and a.nargs != 0
        else ""
    )
    return f"| {name} | {_cell(a.help)}{choices}{default} |"


def _commands(parser: argparse.ArgumentParser, prefix: str) -> list[str]:
    out: list[str] = []
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        helps = {c.dest: c.help for c in action._choices_actions}
        for name, sub in action.choices.items():
            out += [f"## `{prefix} {name}`", "", _cell(helps.get(name) or sub.description), ""]
            args = [a for a in sub._actions if not isinstance(a, (argparse._HelpAction, argparse._SubParsersAction))]
            if args:
                out += ["| Argument | What it does |", "|---|---|", *(_argument(a) for a in args), ""]
            out += _commands(sub, f"{prefix} {name}")
    return out


def cli_page() -> str:
    from codeithax.cli import build_parser

    lines = [
        "# Command line",
        "",
        "Every command is `codeithax <command>`; `codeithax <command> --help` lists its arguments too.",
        "",
        *_commands(build_parser(), "codeithax"),
    ]
    return HEAD + "\n".join(lines).rstrip() + "\n"


def mcp_page() -> str:
    from codeithax.mcp.server import build_mcp

    tools = asyncio.run(build_mcp(None).list_tools())  # type: ignore[arg-type]  # listing calls no backend
    lines = [
        "# MCP tools",
        "",
        "The tools an agent sees over `codeithax mcp` (stdio) or the server's MCP endpoint. A `workspace` is a",
        "workspace id or a project folder; with one workspace open it can be left out. Tools that run project",
        "code or write follow the folder's agent policy (`codeithax policy`).",
        "",
    ]
    for t in sorted(tools, key=lambda t: t.name):
        lines += [f"## `{t.name}`", "", _cell(t.description), ""]
        props: dict[str, Any] = (t.input_schema or {}).get("properties", {})
        required = set((t.input_schema or {}).get("required", []))
        if props:
            lines += ["| Parameter | Required | Description |", "|---|---|---|"]
            for name, p in props.items():
                lines.append(f"| `{name}` | {'yes' if name in required else ''} | {_cell(p.get('description'))} |")
            lines.append("")
    return HEAD + "\n".join(lines).rstrip() + "\n"


def rest_page() -> str:
    doc = json.loads(OPENAPI.read_text("utf-8"))
    lines = [
        "# REST API",
        "",
        "The local server's routes, under `http://127.0.0.1:<port>`. Every call needs the session token",
        "(`Authorization: Bearer <token>` or the UI's cookie) except `/launch` and `/api/v1/prove`; the full",
        "schema is `web/packages/api-client/openapi.json` in the repository.",
        "",
        "| Method | Path | What it does |",
        "|---|---|---|",
    ]
    for path in sorted(doc["paths"]):
        for method, op in sorted(doc["paths"][path].items()):
            text = (op.get("description") or op.get("summary") or "").strip().split("\n\n")[0]
            lines.append(f"| {method.upper()} | `{path}` | {_cell(text)} |")
    return HEAD + "\n".join(lines) + "\n"


def pages() -> dict[str, str]:
    return {"cli.md": cli_page(), "mcp-tools.md": mcp_page(), "rest-api.md": rest_page()}


def main() -> int:
    TARGET.mkdir(parents=True, exist_ok=True)
    for name, text in pages().items():
        (TARGET / name).write_text(text, "utf-8", newline="\n")
        print(f"wrote {(TARGET / name).relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
