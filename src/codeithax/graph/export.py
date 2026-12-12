"""The focus and module graphs as files: JSON, GraphML, DOT and Mermaid (WS-03, ADR-67).

Pure functions over the graph the services layer returns (``nodes``, ``edges``, ``truncated``); the same
graph always gives the same text (nodes sorted by ID, edges by source, target and kind; an edge to a
node the graph does not list is left out, so every format holds the same edges). Every format
keeps each node's ID and its other fields; a label is the symbol's name (a module's path) in the focus
graph, or the folder, file or cluster in the module graph. Text from the code (names, paths) is
escaped for each format, so it can never end a string, open a tag or start a directive.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from xml.etree import ElementTree as ET

FORMATS = ("json", "graphml", "dot", "mermaid")
MEDIA_TYPES = {
    "json": "application/json",
    "graphml": "application/graphml+xml",
    "dot": "text/vnd.graphviz",
    "mermaid": "text/vnd.mermaid",
}
EXTENSIONS = {"json": "json", "graphml": "graphml", "dot": "dot", "mermaid": "mmd"}

Graph = Mapping[str, Any]


def _sorted(graph: Graph) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = sorted((dict(n) for n in graph["nodes"]), key=lambda n: str(n["id"]))
    ids = {str(n["id"]) for n in nodes}
    edges = sorted(
        (dict(e) for e in graph["edges"] if str(e["src"]) in ids and str(e["dst"]) in ids),
        key=lambda e: (str(e["src"]), str(e["dst"]), str(e["kind"])),
    )
    return nodes, edges


def _label(node: Mapping[str, Any]) -> str:
    """A focus node's name (a module's path, so it never reads like a function of the same name); a
    module graph node's folder, file or cluster name."""
    if node.get("kind") == "module" and node.get("path"):
        return str(node["path"])
    return str(node.get("name") or node["id"])


def to_json(graph: Graph) -> str:
    nodes, edges = _sorted(graph)
    rest = {k: v for k, v in graph.items() if k not in {"nodes", "edges"}}
    return json.dumps({**rest, "nodes": nodes, "edges": edges}, indent=2, sort_keys=True) + "\n"


_XML_TYPES: dict[type, str] = {bool: "boolean", int: "long", float: "double", str: "string"}


def _keys(items: Sequence[Mapping[str, Any]], skip: set[str]) -> dict[str, str]:
    """Each field the items carry (not None), with its GraphML type, in first-seen order."""
    out: dict[str, str] = {}
    for item in items:
        for k, v in item.items():
            if k not in skip and v is not None and k not in out:
                out[k] = _XML_TYPES.get(type(v), "string")
    return out


_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_value(v: Any) -> str:
    """A value as XML 1.0 text: characters XML cannot hold (control characters a file name may have)
    become U+FFFD."""
    return ("true" if v else "false") if isinstance(v, bool) else _NOT_XML.sub("\ufffd", str(v))


def to_graphml(graph: Graph) -> str:
    nodes, edges = _sorted(graph)
    ET.register_namespace("", "http://graphml.graphdrawing.org/xmlns")
    ns = "{http://graphml.graphdrawing.org/xmlns}"
    root = ET.Element(f"{ns}graphml")
    node_keys = {"label": "string", **_keys(nodes, {"id"})}
    edge_keys = _keys(edges, {"src", "dst"})
    for where, keys in (("node", node_keys), ("edge", edge_keys)):
        for name, kind in keys.items():
            ET.SubElement(
                root, f"{ns}key", {"id": f"{where[0]}_{name}", "for": where, "attr.name": name, "attr.type": kind}
            )
    ET.SubElement(
        root, f"{ns}key", {"id": "g_truncated", "for": "graph", "attr.name": "truncated", "attr.type": "boolean"}
    )
    g = ET.SubElement(root, f"{ns}graph", {"edgedefault": "directed"})
    ET.SubElement(g, f"{ns}data", {"key": "g_truncated"}).text = _xml_value(bool(graph.get("truncated")))
    for n in nodes:
        el = ET.SubElement(g, f"{ns}node", {"id": _xml_value(n["id"])})
        for name, v in {"label": _label(n), **n}.items():
            if name in node_keys and v is not None:
                ET.SubElement(el, f"{ns}data", {"key": f"n_{name}"}).text = _xml_value(v)
    for i, e in enumerate(edges):
        el = ET.SubElement(
            g, f"{ns}edge", {"id": f"e{i}", "source": _xml_value(e["src"]), "target": _xml_value(e["dst"])}
        )
        for name, v in e.items():
            if name in edge_keys and v is not None:
                ET.SubElement(el, f"{ns}data", {"key": f"e_{name}"}).text = _xml_value(v)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _dot_string(s: str) -> str:
    """A DOT double-quoted string: backslashes and quotes escaped, line breaks as ``\\n``."""
    s = s.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + re.sub(r"\r\n|\r|\n", r"\\n", s) + '"'


def _edge_disputed(e: Mapping[str, Any]) -> bool:
    d = e.get("disputed")
    return bool(d) and (d is True or (isinstance(d, int) and d >= int(e.get("count", 1))))


def _edge_text(e: Mapping[str, Any]) -> str:
    count = e.get("count")
    return f"{e['kind']} ×{count}" if isinstance(count, int) and count > 1 else str(e["kind"])


def to_dot(graph: Graph) -> str:
    nodes, edges = _sorted(graph)
    lines = ["digraph codeithax {", "  rankdir=LR;", "  node [shape=box];"]
    if graph.get("truncated"):
        lines.append("  // truncated: the limit cut the graph short")
    for n in nodes:
        lines.append(f"  {_dot_string(str(n['id']))} [label={_dot_string(_label(n))}];")
    for e in edges:
        style = ", style=dashed" if _edge_disputed(e) else ""
        src, dst = _dot_string(str(e["src"])), _dot_string(str(e["dst"]))
        lines.append(f"  {src} -> {dst} [label={_dot_string(_edge_text(e))}{style}];")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _mermaid_text(s: str) -> str:
    """Text inside a Mermaid ``"..."`` label: every character that could end the label or be read as
    markup becomes an entity code (``#quot;``, ``#lt;``, ...); line breaks become spaces."""
    s = re.sub(r"[\r\n]+", " ", s)
    return "".join(f"#{ord(c)};" if c in '"#<>&`|[]{}()\\' else c for c in s)


def to_mermaid(graph: Graph) -> str:
    nodes, edges = _sorted(graph)
    names = {str(n["id"]): f"n{i}" for i, n in enumerate(nodes)}
    lines = ["flowchart LR"]
    if graph.get("truncated"):
        lines.append("  %% truncated: the limit cut the graph short")
    for n in nodes:
        lines.append(f'  {names[str(n["id"])]}["{_mermaid_text(_label(n))}"]')
    for e in edges:
        src, dst = names[str(e["src"])], names[str(e["dst"])]
        arrow = "-.->" if _edge_disputed(e) else "-->"
        lines.append(f'  {src} {arrow}|"{_mermaid_text(_edge_text(e))}"| {dst}')
    return "\n".join(lines) + "\n"


WRITERS: dict[str, Callable[[Graph], str]] = {
    "json": to_json,
    "graphml": to_graphml,
    "dot": to_dot,
    "mermaid": to_mermaid,
}


def export(graph: Graph, fmt: str) -> str:
    return WRITERS[fmt](graph)
