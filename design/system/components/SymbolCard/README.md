# SymbolCard

A graph node for one symbol: name in `mono`, path below. States: `plain`, `focus` (selected), `raise` (where an error was raised), `suspect` (likely root cause).

- `call` shows the exact call on a callee card: the line and the arguments passed, e.g. "line 121 · (invoice, subtotal)". Use it at the Function level so readers see what flows between files.
- A status dot before the name marks failing tests.
- Place cards in a `GraphCanvas` and join them with `GraphEdge`s. Every graph has a list alternative.
