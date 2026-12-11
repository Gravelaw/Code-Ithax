import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useId, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { localDate } from "../explorer/History.tsx";
import { symbolName } from "../notes/NoteParts.tsx";

export type Bookmark = components["schemas"]["BookmarkOut"];
export type BookmarkFilters = { id?: string; category?: string; state?: string; prefix?: string };

/** Bookmarks, newest first, with every category in use (`GET /bookmarks`, ADPT-08). */
export function useBookmarks(ws: string, f: BookmarkFilters) {
  const api = useApi();
  return useQuery({
    queryKey: ["bookmarks", ws, f],
    enabled: Boolean(ws),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/bookmarks", { params: { path: { ws }, query: { ...f } } })).data),
  });
}

/** Writes to bookmarks; each reads every bookmark list again. */
export function useBookmarkWrites(ws: string) {
  const api = useApi();
  const client = useQueryClient();
  const done = () => client.invalidateQueries({ queryKey: ["bookmarks", ws] });
  const add = useMutation({
    mutationFn: async (symbol_id: string) =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/bookmarks", {
            params: { path: { ws } },
            body: { symbol_id, category: "", comment: "" },
          })
        ).data,
      ),
    onSuccess: done,
  });
  const change = useMutation({
    mutationFn: async (v: { id: string; category: string; comment: string }) =>
      must(
        (
          await api.PATCH("/api/v1/ws/{ws}/bookmarks/{mark_id}", {
            params: { path: { ws, mark_id: v.id } },
            body: { category: v.category, comment: v.comment },
          })
        ).data,
      ),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: async (id: string) => {
      // The client throws on a refusal; a 204 has no body.
      await api.DELETE("/api/v1/ws/{ws}/bookmarks/{mark_id}", { params: { path: { ws, mark_id: id } } });
    },
    onSuccess: done,
  });
  return { add, change, remove };
}

/** In the symbol inspector's heading: Bookmark, or Bookmarked linking to the bookmark. */
export function BookmarkButton({ ws, id }: { ws: string; id: string }) {
  const navigate = useNavigate();
  const marks = useBookmarks(ws, { id });
  const { add } = useBookmarkWrites(ws);
  // `id` narrows to bookmarks on this symbol or a block inside it: only its own counts here.
  const mine = (Array.isArray(marks.data?.items) ? marks.data.items : []).find((b) => b.anchor_symbol === id);
  // Until the bookmarks are read, or when they cannot be, there is no button.
  if (!marks.data || marks.isError) return null;
  if (mine)
    return (
      <Button
        className="cx-button"
        onPress={() => navigate({ to: "/bookmarks", search: { mark: mine.id } })}
        aria-label="Bookmarked: open in Bookmarks"
      >
        ★ Bookmarked
      </Button>
    );
  return (
    <>
      <Button
        className="cx-button"
        isDisabled={add.isPending}
        onPress={() => add.mutate(id, { onSuccess: (b) => navigate({ to: "/bookmarks", search: { mark: b.id } }) })}
      >
        ☆ Bookmark
      </Button>
      {add.isError && <span role="alert">Could not add the bookmark. {add.error.message}</span>}
    </>
  );
}

/** One bookmark: its symbol, category and comment to edit, Show on graph, and Delete after a confirm. */
export function BookmarkView({
  ws,
  mark,
  categories,
  onDeleted,
}: {
  ws: string;
  mark: Bookmark;
  categories: string[];
  onDeleted: () => void;
}) {
  const navigate = useNavigate();
  const list = useId();
  const { change, remove } = useBookmarkWrites(ws);
  const [category, setCategory] = useState(mark.category ?? "");
  const [comment, setComment] = useState(mark.comment ?? "");
  const [confirm, setConfirm] = useState(false);
  const [saved, setSaved] = useState(false);
  const error = change.error?.message ?? remove.error?.message;
  return (
    <article className="cx-note" aria-label={`Bookmark on ${symbolName(mark.anchor_symbol)}`}>
      {mark.anchor_state === "needs_review" && (
        <p className="cx-banner" role="status">
          Needs review: its code could not be found with confidence. It is kept, and this ends when its code is found
          again.
        </p>
      )}
      <p>
        <span className="cx-mono">{symbolName(mark.anchor_symbol)}</span>
        <span className="cx-faint">
          {" "}
          · {mark.anchor_state === "moved" ? "followed its symbol after a move or rename · " : ""}
          {localDate(mark.updated_at)}
        </span>
      </p>
      <form
        className="cx-note-form"
        onSubmit={(e) => {
          e.preventDefault();
          setSaved(false);
          change.mutate({ id: mark.id, category: category.trim(), comment }, { onSuccess: () => setSaved(true) });
        }}
      >
        <label className="cx-field-label">
          Category
          <input
            className="cx-input"
            list={list}
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            placeholder="for example To refactor"
          />
          <datalist id={list}>
            {categories.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
        </label>
        <label className="cx-field-label">
          Comment
          <textarea className="cx-input" rows={4} value={comment} onChange={(e) => setComment(e.target.value)} />
        </label>
        <div className="cx-actions">
          <button type="submit" className="cx-button" disabled={change.isPending}>
            Save
          </button>
          <Button
            className="cx-button"
            onPress={() => navigate({ to: "/explorer", search: { symbol: mark.anchor_symbol } })}
          >
            Show on graph
          </Button>
          {confirm ? (
            <>
              <Button
                className="cx-button"
                isDisabled={remove.isPending}
                onPress={() => remove.mutate(mark.id, { onSuccess: onDeleted })}
              >
                Delete this bookmark
              </Button>
              <Button className="cx-button" onPress={() => setConfirm(false)}>
                Keep it
              </Button>
            </>
          ) : (
            <Button className="cx-button" onPress={() => setConfirm(true)}>
              Delete
            </Button>
          )}
        </div>
      </form>
      {saved && !error && (
        <p className="cx-faint" role="status">
          Saved.
        </p>
      )}
      {error && <p role="alert">Could not change the bookmark. {error}</p>}
    </article>
  );
}
