"""The edges one version of a file draws, for graph changes between two commits (HIST-06, ADR-56).

Facts only: each reference and import a language adapter finds, keyed by the referring symbol's ID.
A target the file itself defines is named by its ID; any other target by the name used, for the
service to resolve against the index.
"""

from __future__ import annotations

from dataclasses import dataclass

from codeithax.core.ids import SymbolIdError, make_id
from codeithax.core.logging import get_logger
from codeithax.core.models import EdgeKind, FileFacts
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
    via: str | None = None  # a bare name the file binds by an import: the module.name it is bound to


def extract(rel: str, src: bytes, ad: LanguageAdapter) -> FileFacts | None:
    """The facts of one version of a file; None when the adapter fails on it."""
    try:
        return ad.extract(rel, src)
    except Exception:  # adapters must not raise; one bad version never stops the comparison
        log.exception("history: %s failed on a version of %s", type(ad).__name__, rel)
        return None


def edges_of(rel: str, src: bytes, ad: LanguageAdapter) -> list[FileEdge] | None:
    """Every edge one version of a file draws; None when the adapter fails on it."""
    facts = extract(rel, src, ad)
    return None if facts is None else edges_from(facts, rel)


def edges_from(facts: FileFacts, rel: str) -> list[FileEdge]:
    """Every edge one version of a file draws, from the facts an adapter extracted from it."""
    binds = {imp.alias: f"{imp.module}.{imp.name}" if imp.name else imp.module for imp in facts.imports}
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
        if source is None or r.kind not in KINDS or r.receiver:  # maybe a module: the file alone cannot tell
            continue
        target = ids.get(r.local_target) if r.local_target else None
        name = f"{r.qualifier}.{r.name}" if r.qualifier else r.name
        if target is not None:
            via = None
        elif not r.qualifier:
            via = binds.get(r.name)
        else:  # on a name an import binds: import lib; lib.helper()
            bound = binds.get(r.qualifier)
            via = f"{bound}.{r.name}" if bound else None
        out.append(FileEdge(source, r.kind.name.lower(), target, name, r.line, via))
    if module is not None:
        for imp in facts.imports:
            name = f"{imp.module}.{imp.name}" if imp.name else imp.module
            out.append(FileEdge(module, "imports", None, name, imp.line))
    return out
