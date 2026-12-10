"""Import resolution tier (System Architecture, "Symbol resolution tiers").

Runs after a file batch is written and before the unique-name fallback. For each unresolved reference
it looks at the import bindings of the referring file:

- an IMPORTS reference names ``module.name``: bind it to the symbol ``name`` in ``module``, or to the
  module ``module.name`` itself;
- a qualified reference (``geometry.square()``) whose first part is an import binding: bind it to the
  symbol in the module the qualifier spells out;
- a plain reference (``square()``) whose name is an import binding: bind it to the imported symbol.

References that use an import binding but whose target is not indexed (a library) are marked
external, so the name fallback never binds them to an unrelated symbol with the same name.
"""

from __future__ import annotations

from collections.abc import Callable

from codeithax.core.models import EdgeKind
from codeithax.lang.python.adapter import module_name
from codeithax.store.repo import Store

MODULE_NAMERS: dict[str, Callable[[str], str]] = {"py": module_name}


class ModuleIndex:
    """Module name -> module symbol, with suffix matching for source roots such as ``src/``."""

    def __init__(self, entries: list[tuple[str, int]], namer: Callable[[str], str]) -> None:
        self.exact: dict[str, int] = {}
        self.by_suffix: dict[str, list[int]] = {}
        for path, sid in entries:
            name = namer(path)
            if not name:
                continue
            self.exact[name] = sid
            parts = name.split(".")
            for i in range(1, len(parts)):
                self.by_suffix.setdefault(".".join(parts[i:]), []).append(sid)

    def find(self, module: str) -> int | None:
        if module in self.exact:
            return self.exact[module]
        hits = self.by_suffix.get(module, [])
        return hits[0] if len(hits) == 1 else None  # ambiguous or missing: do not guess


def _target(store: Store, modules: ModuleIndex, module: str, name: str) -> int | None:
    """Symbol ``name`` in ``module``, else the module ``module.name``."""
    if module:
        msid = modules.find(module)
        if msid is not None:
            sid = store.symbol_in_module(msid, name)
            if sid is not None:
                return sid
    return modules.find(f"{module}.{name}" if module else name)


def resolve_imports(store: Store) -> int:
    """Bind what the import tables can bind. Returns the number of references bound."""
    pending = store.pending_refs()
    if not pending:
        return 0
    bindings = store.import_bindings()
    indexes: dict[str, ModuleIndex] = {}
    bound: list[tuple[int, int]] = []
    external: list[int] = []
    for ref in pending:
        namer = MODULE_NAMERS.get(ref["lang"])
        if namer is None:
            continue
        modules = indexes.get(ref["lang"])
        if modules is None:
            modules = indexes[ref["lang"]] = ModuleIndex(store.module_symbols(ref["lang"]), namer)
        file_bindings = bindings.get(ref["file_id"], {})
        name, qualifier = ref["name"], ref["qualifier"]
        target: int | None
        if ref["kind"] == int(EdgeKind.IMPORTS):
            target = _target(store, modules, qualifier or "", name)
        elif qualifier:
            head, _, rest = qualifier.partition(".")
            if head not in file_bindings:
                continue  # a local object (self.x, obj.method): left to the name fallback
            mod, imported = file_bindings[head]
            base = f"{mod}.{imported}" if imported else mod
            module = f"{base}.{rest}" if rest else base
            target = _target(store, modules, module, name)
        elif name in file_bindings:
            mod, imported = file_bindings[name]
            target = _target(store, modules, mod, imported) if imported else modules.find(mod)
        else:
            continue
        if target is None:
            external.append(ref["id"])
        else:
            bound.append((ref["id"], target))
    store.bind_refs(bound, external)
    return len(bound)
