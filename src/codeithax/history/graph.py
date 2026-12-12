"""The edges one version of a file draws, for graph changes between two commits (HIST-06, ADR-56).

Facts only: each reference and import a language adapter finds, keyed by the referring symbol's ID.
A target the file itself defines is named by its ID; any other target by the name used, for the
service to resolve against the index.
"""

from __future__ import annotations

from dataclasses import dataclass

from codeithax.core.ids import SymbolIdError, make_id
from codeithax.core.logging import get_logger
from codeithax.core.models import EdgeKind
from codeithax.lang.base import LanguageAdapter

log = get_logger("history")

KINDS = {EdgeKind.IMPORTS, EdgeKind.CALLS, EdgeKind.REFERENCES, EdgeKind.READS, EdgeKind.WRITES, EdgeKind.INHERITS}


@dataclass(frozen=True, slots=True)
class FileEdge:
    source: str  # the referring symbol's ID
    kind: str  # imports|calls|references|reads|writes|inherits
    target: str | None  # the target's ID, when this file defines it
    name: str  # the name used (qualifier.name), or the imported module (module.name)
    line: int


def edges_of(rel: str, src: bytes, ad: LanguageAdapter) -> list[FileEdge] | None:
    """Every edge one version of a file draws; None when the adapter fails on it."""
    try:
        facts = ad.extract(rel, src)
    except Exception:  # adapters must not raise; one bad version never stops the comparison
        log.exception("history: %s failed on a version of %s", type(ad).__name__, rel)
        return None
    ids: dict[str, str] = {}
    module = None
    for d in facts.definitions:
        try:
            ids[d.key] = make_id(facts.lang, rel, d.qualname, d.overload)
        except SymbolIdError:
            continue
        if module is None and d.kind.name == "MODULE":
            module = ids[d.key]
    out: list[FileEdge] = []
    for r in facts.references:
        source = ids.get(r.src_qualname)
        if source is None or r.kind not in KINDS:
            continue
        target = ids.get(r.local_target) if r.local_target else None
        name = f"{r.qualifier}.{r.name}" if r.qualifier else r.name
        out.append(FileEdge(source, r.kind.name.lower(), target, name, r.line))
    if module is not None:
        for imp in facts.imports:
            name = f"{imp.module}.{imp.name}" if imp.name else imp.module
            out.append(FileEdge(module, "imports", None, name, imp.line))
    return out
