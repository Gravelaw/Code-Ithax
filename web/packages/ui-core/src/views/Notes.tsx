import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button, Input, SearchField, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { useClearPlace, useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { ANCHOR, type Note, type NoteFilters, NoteView, symbolName, useNotes } from "./notes/NoteParts.tsx";
import "./notes/notes.css";
import { Panes } from "./Panes.tsx";
import { When } from "./time.tsx";

const route = getRouteApi("/notes");

type Show = "open" | "review" | "resolved" | "all";

/** What each tab asks the server for. */
const SHOW: Record<Show, NoteFilters> = {
  open: { status: "open" },
  review: { status: "open", state: "needs_review" },
  resolved: { status: "resolved" },
  all: {},
};
const SHOW_WORDS: [Show, string][] = [
  ["open", "Open"],
  ["review", "Needs review"],
  ["resolved", "Resolved"],
  ["all", "All"],
];

/** Whether a note holds every word of a search, in its text, tags, author, symbol or file (any case). */
export function noteMatches(n: Note, search: string): boolean {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const hay = [n.body, n.tags.join(" "), n.author ?? "", n.anchor_symbol ?? ""].join("\n").toLowerCase();
  return words.every((w) => hay.includes(w));
}

/** The file of a note's symbol (`py:app/a.py:Shape.area` is in `app/a.py`) and its line, when known. */
function placeOf(n: Note): string {
  if (!n.anchor_symbol) return "no symbol";
  const file = n.anchor_symbol.split(":")[1] ?? "";
  const line = n.block_lines?.[0];
  return `${file}${line ? `:${line}` : ""}`;
}

/** One note in the list, as a card: its first line, then its symbol and place, author, when, and whether
 * it is shared. */
function NoteCard({ n }: { n: Note }) {
  return (
    <>
      <span className="cx-note-line">{n.body.split("\n")[0]}</span>
      <span className="cx-note-meta cx-faint">
        {n.anchor_symbol && <span className="cx-mono">{symbolName(n.anchor_symbol)}</span>}
        <span className="cx-mono">{placeOf(n)}</span>
        <span>{n.author ?? (n.author_kind === "agent" ? "an agent" : "no author")}</span>
        <When iso={n.updated_at} />
        <span>{n.visibility === "private" ? "Private" : "Shared"}</span>
        {n.status === "resolved" && <span>Resolved</span>}
      </span>
      {(n.tags.length > 0 || n.anchor_state === "needs_review") && (
        <span className="cx-note-tags">
          {n.tags.map((t) => (
            <span key={t} className="cx-tag">
              {t}
            </span>
          ))}
          {n.anchor_state === "needs_review" && (
            <span className="cx-tag" title={ANCHOR.needs_review}>
              Needs review
            </span>
          )}
        </span>
      )}
    </>
  );
}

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
  const navigate = useNavigate();
  const selected = route.useSearch().note;
  const [show, setShow] = useState<Show>("open");
  const [search, setSearch] = useState("");
  // A folder or file picked in Files: the notes on symbols in it (the tabs count those too).
  const [prefix, setPrefix] = useState("");
  const [prefixOf, setPrefixOf] = useState(ws);
  if (prefixOf !== ws) {
    setPrefixOf(ws);
    setPrefix("");
  }
  const under = prefix ? { prefix } : {};
  const notes = useNotes(ws, { ...SHOW[show], ...under });
  // Each tab's count: `limit=0` asks only for the total.
  const counts = {
    open: useNotes(ws, { ...SHOW.open, ...under, limit: 0 }, Boolean(ws)).data?.total,
    review: useNotes(ws, { ...SHOW.review, ...under, limit: 0 }, Boolean(ws)).data?.total,
    resolved: useNotes(ws, { ...SHOW.resolved, ...under, limit: 0 }, Boolean(ws)).data?.total,
    all: useNotes(ws, { ...SHOW.all, ...under, limit: 0 }, Boolean(ws)).data?.total,
  };
  // The server sends every match (no limit), so searching them here misses none.
  const items = (notes.data?.items ?? []).filter((n) => noteMatches(n, search));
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
  // Files beside the list: it opens to the selected note's symbol while Sync is on, and a folder or file
  // picked there lists the notes in it.
  const anchor = chosen?.anchor_symbol ?? undefined;
  useFollow(ws, anchor ? { symbol: anchor } : undefined);
  const clearPlace = useClearPlace();
  const side = useFilesSide(ws, { selected: anchor, onPath: (p) => setPrefix(p.path) });
  return (
    <Panes
      picked={selected}
      title="Notes"
      side={side}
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
                onDeleted={() => navigate({ to: "/notes", resetScroll: false, search: {} })}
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
          aria-label="Show"
          className="cx-segmented"
          selectionMode="single"
          disallowEmptySelection
          selectedKeys={[show]}
          onSelectionChange={(keys) => setShow([...keys][0] as Show)}
        >
          {SHOW_WORDS.map(([id, label]) => (
            <ToggleButton key={id} id={id} className="cx-seg-item">
              {label}
              {counts[id] !== undefined && <span className="cx-seg-count">{` ${counts[id]}`}</span>}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
        <SearchField aria-label="Search notes" className="cx-field cx-note-search" value={search} onChange={setSearch}>
          <Input className="cx-input" placeholder="Search text, tags, authors, symbols and files" />
        </SearchField>
        {prefix && (
          <span className="cx-note-fields">
            <span className="cx-tag cx-mono">{`In ${prefix}`}</span>
            <Button
              className="cx-button"
              onPress={() => {
                setPrefix("");
                clearPlace();
              }}
            >
              All folders
            </Button>
          </span>
        )}
      </div>
      {notes.isError && <p className="cx-empty">Could not load the notes. {notes.error.message}</p>}
      {notes.data && items.length === 0 && (
        <p className="cx-empty">
          {search.trim()
            ? `No note here holds “${search.trim()}”.`
            : "No notes match. Add one from a symbol's Notes tab in the Explorer."}
        </p>
      )}
      <ul className="cx-note-cards" aria-label="Notes">
        {items.map((n) => (
          <li key={n.id}>
            <button
              type="button"
              className="cx-note-card"
              aria-current={n.id === selected ? "true" : undefined}
              onClick={() => navigate({ to: "/notes", resetScroll: false, search: { note: n.id } })}
            >
              <NoteCard n={n} />
            </button>
          </li>
        ))}
      </ul>
    </Panes>
  );
}
