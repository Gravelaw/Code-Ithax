# GraphEdge

One link between two nodes, drawn as an SVG path inside a `GraphCanvas`. Line style says what kind of link it is, so colour is never the only signal.

| kind | Line | Meaning |
| --- | --- | --- |
| `call` | solid, arrow at the callee | one function calls another |
| `read` | dotted, ends in a dot | reads or writes a constant, variable, argument or attribute |
| `test` | dashed, no arrow | a test covers this code |
| `library` | thin solid | uses code outside the workspace |
| `inferred` | faint dotted, with a ? | heuristic or LLM-suggested, not confirmed yet |

- `selected` draws the edge in `accent`: use it for every edge of the selected node.
- `count` sets the width (thicker for more calls) and shows a `CountPill`.
- Always give a `title`: hovering an edge names it in words, e.g. "compute_total calls apply_discount at line 121".
- Callers sit to the left and callees to the right, so direction reads without the arrow.
