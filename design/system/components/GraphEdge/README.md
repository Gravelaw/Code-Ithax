# GraphEdge

One link between two nodes, drawn as an SVG path inside a `GraphCanvas`. Two independent channels, so
colour is never the only signal: **line style and end marker say what kind of link it is**, and **a
midpoint marker says how sure the index is**. The values are the `graph` group in `tokens.json`; this is
the one edge-style table (spec: "Zoom levels and edges", VIEW-06).

| kind | Line | End marker | Meaning |
| --- | --- | --- | --- |
| `calls` | solid 1.25 | filled arrow at the callee | one function calls another |
| `reads` | dotted 1.5 | open dot at the value | reads a constant, variable, argument or attribute |
| `writes` | dotted 1.5 | filled dot at the value | assigns to it |
| `references` | dotted 1.25 | none | uses a name without calling, reading or writing it |
| `tests` | dashed 6 4 | short bar at the symbol under test | a test targets or covers this code (`tests`, `covers`) |
| `inherits` | solid 1.25 | hollow triangle at the parent | `inherits`, `overrides` |
| `imports` | thin solid 1 | open arrow | imports a file, or uses a library box |

`contains` is never drawn: nesting (file box, class box) shows it.

| confidence | Marker at the midpoint | Line |
| --- | --- | --- |
| `high` (precise, coverage or runtime evidence) | none | as above |
| `medium` (heuristic, resolved through imports) | `~` badge | as above |
| `low` (heuristic guess, LLM suggestion) | `?` badge | 1px |

- A **disputed** call (low confidence, and Jedi checked it and could not confirm it) is hidden unless
  the person asks for it ("Show disputed calls"). Shown, it is dashed 3 3 with the `?` badge (dash 3 3
  is kept for this state alone; it differs from `tests`, dashed 6 4, by its filled arrow), its title
  ends "· disputed", and list rows add "· disputed" after the resolver. A line that a folded box merges
  is dashed only when every call it stands for is disputed; its title counts the disputed ones. The
  confidence legend under the view says what the dashes mean whenever one is shown.
- A **call only the stack trace shows** (on an error path, TRACE-04: the index has no such edge) is
  dash-dotted 8 3 1 3 with the filled arrow, kept for this state alone, and its title ends "· seen only
  in the trace". A call the trace proves is never drawn disputed or 1px on the path.
- The colour is always `edge` (3:1 on every ground). Low confidence is never drawn fainter.
- `selected` draws the edge in `accent`, 0.5 wider: use it for every edge of the selected node.
- `count` sets the width (thicker for more calls) and shows a `CountPill`. This is for aggregated
  Overview edges; a Focus graph line merged by a folded box keeps its kind's stroke and gives its count
  and weakest confidence in its title (ADR-31).
- Always give a `title`: hovering an edge names it in words, with its resolver and confidence:
  "compute_total calls apply_discount at line 121 · jedi · high".
- Callers sit to the left and callees to the right, so direction reads without the arrow.
- The snapshot in `bundle.js` predates this table: it knows `call`, `read`, `test`, `library` and an
  `inferred` kind. `web/ui-core` implements the table above with `kind` and `confidence` props.
