import { getRouteApi } from "@tanstack/react-router";
import { useEffect } from "react";
import { ToggleButton } from "react-aria-components";
import { useWorkspace } from "../workspace.ts";
import { useAddress } from "./address.ts";
import { BookmarkView, useBookmarks } from "./bookmarks/BookmarkParts.tsx";
import { Beside } from "./explorer/Beside.tsx";
import { FolderFilter } from "./FolderFilter.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { symbolName } from "./notes/NoteParts.tsx";
import { Panes } from "./Panes.tsx";
import { plural } from "./words.ts";

const route = getRouteApi("/bookmarks");

/** Every bookmark in the workspace (ADPT-08; Screens.md "Bookmarks"), by category, with needs review and
 * folder or file filters. The inspector edits the selected one; `?mark=<id>` selects it. */
export function BookmarksScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const [given, set] = useAddress(route.useSearch(), ws, ["category", "in", "at"]);
  const { mark: selected, at, category = "", review = false, in: prefix = "" } = given;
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
    if (gone) void set({ category: undefined });
  }, [gone, set]);
  const items = marks.data?.items ?? [];
  // The selected bookmark stays in the inspector while the filters leave it out.
  const chosen = items.find((b) => b.id === selected) ?? all.data?.items.find((b) => b.id === selected);
  // Files beside the list: it opens to the selected bookmark's symbol while Sync is on.
  const anchor = chosen && (at ?? chosen.anchor_symbol);
  const onAt = (id?: string) => void set({ at: id }, true);
  useFollow(ws, anchor ? { symbol: anchor } : undefined);
  const side = useFilesSide(ws, { selected: anchor });
  return (
    <Panes
      picked={selected}
      inspectorFor={at}
      title="Bookmarks"
      side={side}
      meta={marks.data ? plural(marks.data.total, "bookmark") : undefined}
      inspector={
        ws ? (
          chosen ? (
            <Beside ws={ws} at={at} onAt={onAt} item="the bookmark">
              <BookmarkView
                key={chosen.id}
                ws={ws}
                mark={chosen}
                categories={categories}
                onSymbol={onAt}
                onDeleted={() => set({ mark: undefined }, true)}
              />
            </Beside>
          ) : undefined
        ) : undefined
      }
    >
      <div className="cx-note-filters">
        <label className="cx-field-label">
          Category
          <select
            className="cx-input"
            value={category}
            onChange={(e) => void set({ category: e.target.value || undefined })}
          >
            <option value="">Any category</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <ToggleButton
          isSelected={review}
          onChange={(is) => void set({ review: is || undefined })}
          className="cx-button"
        >
          Needs review only
        </ToggleButton>
        <FolderFilter ws={ws} value={prefix} onChange={(p) => void set({ in: p || undefined })} />
      </div>
      {marks.isError && <p className="cx-empty">Could not load the bookmarks. {marks.error.message}</p>}
      {marks.data && items.length === 0 && (
        <p className="cx-empty">No bookmarks match. Open a function or class and press Bookmark to add one.</p>
      )}
      <ul className="cx-rel-list" aria-label="Bookmarks">
        {items.map((b) => (
          <li key={b.id}>
            <button
              type="button"
              className="cx-edge-row"
              aria-current={b.id === selected ? "true" : undefined}
              onClick={() => set({ mark: b.id, at: undefined }, true)}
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
