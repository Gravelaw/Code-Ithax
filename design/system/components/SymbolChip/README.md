# SymbolChip

A compact graph node for one symbol or file, with a kind tag before the name: fn, class, const, var, attr, test. Used inside `FileBox` at the File level and for reads and tests at the Function level.

- `state="focus"` marks the selected symbol; `state="fail"` a raise point. A status dot before the name marks failing tests.
- Pass `onClick` when clicking dives in (zoom to the next level); it then renders as a real button.
- `kind="file"` drops the tag and is 36px tall, for the Project level.
- Set `x` and `y` to place it inside a `GraphCanvas`.
