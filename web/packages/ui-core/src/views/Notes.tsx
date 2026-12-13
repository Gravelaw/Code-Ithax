import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { ANCHOR, type NoteFilters, NoteView, symbolName, useNotes } from "./notes/NoteParts.tsx";
import "./notes/notes.css";
import { useFolderHint } from "./folderHint.ts";
import { Panes } from "./Panes.tsx";

const route = getRouteApi("/notes");

type Status = "open" | "resolved" | "all";

/** Sharing notes through git as `.codeithax/notes/<id>.json` (NOTE-04, ADR-46): on or off, and a sync
 * after a pull that says what it read, wrote and deleted. */
function Sharing({ ws }: { ws: string }) {
  const api = useApi();
  const client = useQueryClient();
  const sharing = useQuery({
    queryKey: ["notes-sharing", ws],
    queryFn: async () => must((await api.GET("/api/v1/ws/{ws}/notes/sharing", { params: { path: { ws } } })).data),
  });
  const after = () => {
    void client.invalidateQueries({ queryKey: ["notes-sharing", ws] });
    void client.invalidateQueries({ queryKey: ["notes", ws] });
  };
  const set = useMutation({
    mutationFn: async (enabled: boolean) =>
      must((await api.PUT("/api/v1/ws/{ws}/notes/sharing", { params: { path: { ws } }, body: { enabled } })).data),
    onSuccess: after,
  });
  const sync = useMutation({
    mutationFn: async () => must((await api.POST("/api/v1/ws/{ws}/notes/sync", { params: { path: { ws } } })).data),
    onSuccess: after,
  });
  const on = sharing.data?.enabled ?? false;
  const r = sync.data;
  return (
    <div className="cx-note-sharing">
      <label className="cx-check">
        <input
          type="checkbox"
          checked={on}
          disabled={!sharing.data || set.isPending}
          onChange={(e) => set.mutate(e.target.checked)}
        />
        Share notes through git (in .codeithax/notes)
      </label>
      {on && (
        <Button className="cx-button" isDisabled={sync.isPending} onPress={() => sync.mutate()}>
          {sync.isPending ? "Reading the note files" : "Read note files now"}
        </Button>
      )}
      {r && (
        <p className="cx-faint" role="status">
          Read {r.read ?? 0}, wrote {r.written ?? 0}, deleted {r.deleted ?? 0} whose file was removed
          {r.skipped ? `, left ${r.skipped} files that are not notes` : ""}.
        </p>
      )}
      {(sharing.error ?? set.error ?? sync.error) && (
        <p className="cx-empty" role="alert">
          {(sharing.error ?? set.error ?? sync.error)?.message}
        </p>
      )}
    </div>
  );
}

/** Every note in the workspace with filters (NOTE-06; Screens.md "Notes"): status, needs review, tag,
 * author and folder or file. The inspector shows the selected note with its actions; `?note=<id>` selects
 * one, so a note is a link. */
export function NotesScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const folderHint = useFolderHint(ws);
  const navigate = useNavigate();
  const selected = route.useSearch().note;
  const [status, setStatus] = useState<Status>("open");
  const [review, setReview] = useState(false);
  const [draft, setDraft] = useState({ tag: "", author: "", prefix: "" });
  const [applied, setApplied] = useState(draft);
  const filters: NoteFilters = {
    ...(status === "all" ? {} : { status }),
    ...(review ? { state: "needs_review" } : {}),
    ...Object.fromEntries(Object.entries(applied).filter(([, v]) => v)),
  };
  const notes = useNotes(ws, filters);
  const items = notes.data?.items ?? [];
  // A note that leaves the list (resolved under Open, say) stays in the inspector.
  const api = useApi();
  const one = useQuery({
    queryKey: ["notes", ws, "one", selected],
    enabled: Boolean(ws && selected),
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/notes/{note_id}", { params: { path: { ws, note_id: selected ?? "" } } })).data,
      ),
  });
  // A note deleted, here or elsewhere, reads as 404, but the query keeps its last data: that is not shown.
  // Any other failure keeps the note on screen and says the read failed.
  const gone = one.error instanceof ApiError && one.error.problem.status === 404;
  const fetched = gone ? undefined : one.data;
  const chosen = items.find((n) => n.id === selected) ?? (fetched?.id === selected ? fetched : undefined);
  const field = (key: keyof typeof draft, label: string, hint: string) => (
    <label className="cx-field-label">
      {label}
      <input
        className="cx-input"
        value={draft[key]}
        placeholder={hint}
        onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
      />
    </label>
  );
  return (
    <Panes
      title="Notes"
      meta={notes.data ? `${notes.data.total} notes` : undefined}
      inspector={
        ws ? (
          chosen ? (
            <>
              {one.isError && !gone && (
                <p className="cx-empty" role="alert">
                  Could not read this note again. {one.error.message}
                </p>
              )}
              <NoteView
                key={chosen.id}
                ws={ws}
                note={chosen}
                showSymbol
                onDeleted={() => navigate({ to: "/notes", search: {} })}
              />
            </>
          ) : selected && one.isError && !gone ? (
            <p className="cx-empty" role="alert">
              Could not read this note. {one.error.message}
            </p>
          ) : (
            <p className="cx-empty">
              Select a note to read it, edit it or resolve it. Add notes from a symbol's Notes tab.
            </p>
          )
        ) : null
      }
    >
      {ws && <Sharing ws={ws} />}
      <div className="cx-note-filters">
        <ToggleButtonGroup
          aria-label="Status"
          className="cx-segmented"
          selectionMode="single"
          disallowEmptySelection
          selectedKeys={[status]}
          onSelectionChange={(keys) => setStatus([...keys][0] as Status)}
        >
          <ToggleButton id="open" className="cx-seg-item">
            Open
          </ToggleButton>
          <ToggleButton id="resolved" className="cx-seg-item">
            Resolved
          </ToggleButton>
          <ToggleButton id="all" className="cx-seg-item">
            All
          </ToggleButton>
        </ToggleButtonGroup>
        <ToggleButton isSelected={review} onChange={setReview} className="cx-button">
          Needs review only
        </ToggleButton>
        <form
          className="cx-note-fields"
          onSubmit={(e) => {
            e.preventDefault();
            setApplied({ tag: draft.tag.trim(), author: draft.author.trim(), prefix: draft.prefix.trim() });
          }}
        >
          {field("tag", "Tag", "for example todo")}
          {field("author", "Author", "a name")}
          {field("prefix", "Folder or file", folderHint)}
          <Button type="submit" className="cx-button">
            Filter
          </Button>
        </form>
      </div>
      {notes.isError && <p className="cx-empty">Could not load the notes. {notes.error.message}</p>}
      {notes.data && items.length === 0 && (
        <p className="cx-empty">No notes match. Add one from a symbol's Notes tab in the Explorer.</p>
      )}
      <ul className="cx-rel-list" aria-label="Notes">
        {items.map((n) => (
          <li key={n.id}>
            <button
              type="button"
              className="cx-edge-row"
              aria-pressed={n.id === selected}
              onClick={() => navigate({ to: "/notes", search: { note: n.id } })}
            >
              <span className="cx-note-line">{n.body.split("\n")[0]}</span>
              <span className="cx-faint">
                {n.anchor_symbol ? symbolName(n.anchor_symbol) : "no symbol"}
                {n.status === "resolved" ? " · resolved" : ""}
                {n.tags.length ? ` · ${n.tags.join(", ")}` : ""}
              </span>
              {n.anchor_state === "needs_review" && (
                <span className="cx-tag" title={ANCHOR.needs_review}>
                  Needs review
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </Panes>
  );
}
