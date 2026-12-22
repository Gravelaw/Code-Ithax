import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Button, ToggleButton } from "react-aria-components";
import { useWorkspace } from "../workspace.ts";
import { BookmarkView, useBookmarks } from "./bookmarks/BookmarkParts.tsx";
import { useClearPlace, useFilesSide, useFollow } from "./files/FilesPane.tsx";
import "./notes/notes.css";
import { useFolderHint } from "./folderHint.ts";
import { symbolName } from "./notes/NoteParts.tsx";
import { Panes } from "./Panes.tsx";

const route = getRouteApi("/bookmarks");

/** Every bookmark in the workspace (ADPT-08; Screens.md "Bookmarks"), by category, with needs review and
 * folder or file filters. The inspector edits the selected one; `?mark=<id>` selects it. */
export function BookmarksScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const hint = useFolderHint(ws);
  const navigate = useNavigate();
  const selected = route.useSearch().mark;
  const [category, setCategory] = useState("");
  const [review, setReview] = useState(false);
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const marks = useBookmarks(ws, {
    ...(category ? { category } : {}),
    ...(review ? { state: "needs_review" } : {}),
    ...(prefix ? { prefix } : {}),
  });
  // Every category, whatever the filters, for the Category choice and the editor's suggestions.
  const all = useBookmarks(ws, {});
  const categories = all.data?.categories ?? [];
  // A category no bookmark has any more (its last one changed or went) stops filtering the list.
  const gone = Boolean(category && all.data && !categories.includes(category));
  useEffect(() => {
    if (gone) setCategory("");
  }, [gone]);
  const items = marks.data?.items ?? [];
  // The selected bookmark stays in the inspector while the filters leave it out.
  const chosen = items.find((b) => b.id === selected) ?? all.data?.items.find((b) => b.id === selected);
  // Files beside the list: it opens to the selected bookmark's symbol while Sync is on, and a folder or file
  // picked there lists the bookmarks in it.
  const anchor = chosen?.anchor_symbol;
  useFollow(ws, anchor ? { symbol: anchor } : undefined);
  const clearPlace = useClearPlace();
  const side = useFilesSide(ws, {
    selected: anchor,
    onPath: (p) => {
      setDraft(p.path);
      setPrefix(p.path);
    },
  });
  return (
    <Panes
      picked={selected}
      title="Bookmarks"
      side={side}
      meta={marks.data ? `${marks.data.total} bookmarks` : undefined}
      inspector={
        ws ? (
          chosen ? (
            <BookmarkView
              key={chosen.id}
              ws={ws}
              mark={chosen}
              categories={categories}
              onDeleted={() => navigate({ to: "/bookmarks", resetScroll: false, search: {} })}
            />
          ) : (
            <p className="cx-empty">
              Select a bookmark to edit its category and comment. Bookmark a symbol from its inspector in the Explorer.
            </p>
          )
        ) : null
      }
    >
      <div className="cx-note-filters">
        <label className="cx-field-label">
          Category
          <select className="cx-input" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">Any category</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <ToggleButton isSelected={review} onChange={setReview} className="cx-button">
          Needs review only
        </ToggleButton>
        <form
          className="cx-note-fields"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.trim() !== prefix) clearPlace(); // typed over: the row picked in Files no longer filters
            setPrefix(draft.trim());
          }}
        >
          <label className="cx-field-label">
            Folder or file
            <input className="cx-input" value={draft} placeholder={hint} onChange={(e) => setDraft(e.target.value)} />
          </label>
          <Button type="submit" className="cx-button">
            Filter
          </Button>
        </form>
      </div>
      {marks.isError && <p className="cx-empty">Could not load the bookmarks. {marks.error.message}</p>}
      {marks.data && items.length === 0 && (
        <p className="cx-empty">No bookmarks match. Bookmark a symbol from its inspector in the Explorer.</p>
      )}
      <ul className="cx-rel-list" aria-label="Bookmarks">
        {items.map((b) => (
          <li key={b.id}>
            <button
              type="button"
              className="cx-edge-row"
              aria-current={b.id === selected ? "true" : undefined}
              onClick={() => navigate({ to: "/bookmarks", resetScroll: false, search: { mark: b.id } })}
            >
              <span className="cx-mono">{symbolName(b.anchor_symbol)}</span>{" "}
              <span className="cx-faint">
                {b.category ?? "no category"}
                {b.comment ? ` · ${b.comment.split("\n")[0]}` : ""}
              </span>{" "}
              {b.anchor_state === "needs_review" && <span className="cx-tag">Needs review</span>}
            </button>
          </li>
        ))}
      </ul>
    </Panes>
  );
}
