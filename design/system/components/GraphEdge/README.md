# GraphEdge

One link between two nodes, drawn as an SVG path inside a `GraphCanvas`. It answers two questions, and
neither by colour alone: **how sure is this link** (colour, weight and head) and **what sort of link is it**
(line style). The values are the `graph` group in `tokens.json`; this is the one edge-style table (spec:
"Zoom levels and edges", VIEW-06, ADR-100).

| How sure | confidence | Colour | Width | Head |
| --- | --- | --- | --- | --- |
| Confirmed (read from the code, precise, coverage or runtime evidence) | `high` | `edge-sure` | 2.5 | filled |
| Likely (heuristic, resolved through imports) | `medium` | `edge-likely` | 1.5 | filled |
| Guess (only the name matches, or an LLM suggestion) | `low` | `edge-guess` | 1.5 | hollow |

| Line | Kinds | Meaning |
| --- | --- | --- |
| solid | `calls`, `inherits`, `overrides`, `imports` | runs it or builds on it |
| dotted 2 4 | `reads`, `writes`, `references` | uses its value or its name |
| dashed 8 4 | `tests`, `covers` | a test of it |

`contains` is never drawn: nesting (file box, class box) shows it. The exact kind is in the edge's title and in
the table view.

- **One head.** Every edge ends in the same triangle, 9 by 10 px whatever the line's width, in its line's
  colour. The line stops where the head begins and the tip touches the box, so nothing covers it. Nothing is
  written on a line.
- **Heads that meet.** Equally sure edges into one side of a box share one head; others stand 9 px apart,
  the surest on top. Edges between the same two boxes leave from places of their own, and none starts under a
  head. A row is 32 px high, so four or more places on one side of a box close up to fit 18 px (6 px apart for four),
  and heads there may overlap.
- **A key under the drawing** (`EdgeKey`) names the levels and line styles that are in it, and no others.
- A **disputed** call (low confidence, and Jedi checked it and could not confirm it) is hidden unless
  the person asks for it ("Show disputed calls"). Shown, it is a guess dashed 3 3 (kept for this state alone), its title
  ends "· disputed", and list rows add "· disputed" after the resolver. A line that a folded box merges
  is dashed only when every call it stands for is disputed; its title counts the disputed ones. The
  key under the view says what the dashes mean whenever one is shown.
- A **call only the stack trace shows** (on an error path, TRACE-04: the index has no such edge) is
  dash-dotted 8 3 1 3, kept for this state alone, and its title ends "· seen only
  in the trace". Every call on the path is drawn confirmed, because the trace shows it.
- All three colours are 4.5:1 on every ground: a guess is never drawn fainter.
- Edges of the symbol in focus are drawn last, over the others. The colour is not used for that.
- On the Test map the colour is the test's result, so width and dashes alone say how sure: 2.5 confirmed, thin
  likely, dashed 6 4 a guess. Nothing is written on its lines either.
- Edges that carry no confidence (Overview, Project level) are `edge`, those of the picked box `accent`, each
  with its head in the same colour.
- `count` sets the width (thicker for more calls) and shows a `CountPill`. This is for aggregated
  Overview edges; a Focus graph line merged by a folded box keeps its kind's stroke and gives its count
  and weakest confidence in its title (ADR-31).
- Always give a `title`: hovering an edge names it in words, with its resolver and confidence:
  "compute_total calls apply_discount at line 121 · jedi · high".
- Callers sit to the left and callees to the right, so direction reads without the arrow.
- The snapshot in `bundle.js` predates this table: it knows `call`, `read`, `test`, `library` and an
  `inferred` kind. `web/ui-core` implements the table above with `kind` and `confidence` props.
