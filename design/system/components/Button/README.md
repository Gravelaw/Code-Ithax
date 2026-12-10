# Button

Buttons start an action. Use `primary` at most once per view, for the task the view is for (Run failed, Save, Add folder).

- `secondary` is the default. `ghost` is for low-stakes actions next to content (Dismiss, Cancel).
- Label: a verb first, sentence case, no full stop: "Run with coverage", not "Coverage run".
- `kbd` shows the shortcut that does the same thing, so people learn it.
- Height is `control-height` (30px); `size="sm"` (26px) only inside dense rows.
- Never colour a button red to mean danger. Ask for confirmation in words instead.
