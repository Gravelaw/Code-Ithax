import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { KindTag } from "../explorer/KindTag.tsx";
import { nameOf } from "../words.ts";

const MOVE_LIMIT = 8;

/** Move a note or bookmark to another symbol (NOTE-01, ADPT-08): find it by name, pick it, and the
 * write (`PATCH` with `symbol_id`) also ends a needs-review state. */
export function MoveTo({
  ws,
  what,
  from,
  busy,
  onMove,
  onCancel,
}: {
  ws: string;
  /** "note" or "bookmark", for the words. */
  what: string;
  /** The symbol it is on now, left out of the choices. */
  from?: string | null;
  busy: boolean;
  onMove: (symbolId: string) => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const found = useQuery({
    queryKey: ["search", ws, q, "move"],
    enabled: q.length > 0,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbols", { params: { path: { ws }, query: { q, limit: 20 } } })).data)
        .items,
  });
  const choices = (found.data ?? []).filter((s) => s.id !== from).slice(0, MOVE_LIMIT);
  return (
    <section className="cx-note-form" aria-label={`Move this ${what}`}>
      <form
        className="cx-note-fields"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(draft.trim());
        }}
      >
        <label className="cx-field-label">
          Move to the function or class named
          <input className="cx-input" value={draft} onChange={(e) => setDraft(e.target.value)} />
        </label>
        <Button type="submit" className="cx-button">
          Find
        </Button>
        <Button className="cx-button" onPress={onCancel}>
          Cancel
        </Button>
      </form>
      {found.isError && <p role="alert">Could not search. {found.error.message}</p>}
      {found.data && choices.length === 0 && <p className="cx-empty">Nothing else matches “{q}”.</p>}
      {choices.length > 0 && (
        <ul className="cx-rel-list" aria-label="Places to move to">
          {choices.map((s) => (
            <li key={s.id}>
              <Button className="cx-edge-row" isDisabled={busy} onPress={() => onMove(s.id)}>
                <KindTag kind={s.kind} className="cx-tag" /> <span className="cx-mono">{nameOf(s)}</span>{" "}
                <span className="cx-faint">{s.path}</span>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
