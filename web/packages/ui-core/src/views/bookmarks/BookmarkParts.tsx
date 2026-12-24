import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { said } from "../Announcer.tsx";
import { localDate } from "../explorer/History.tsx";
import { MoveTo } from "../notes/MoveTo.tsx";
import { pathOf } from "../notes/marks.tsx";
import { symbolName } from "../notes/NoteParts.tsx";
import { num, plural } from "../words.ts";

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

/** The workspace's bookmarks by the symbol they are on, for markers on tree rows and graph nodes. */
export function useBookmarkMarks(ws: string): Map<string, Bookmark> {
  const all = useBookmarks(ws, {});
  const out = new Map<string, Bookmark>();
  // Newest first, so a symbol bookmarked twice is marked with its latest bookmark.
  for (const b of Array.isArray(all.data?.items) ? all.data.items : [])
    if (!out.has(b.anchor_symbol)) out.set(b.anchor_symbol, b);
  return out;
}

/** A bookmark marker in words, for its label and tooltip. */
export function bookmarkWords(b: Bookmark): string {
  return `bookmarked${b.category ? ` as ${b.category}` : ""}${b.anchor_state === "needs_review" ? ", needing review" : ""}`;
}

/** A small star after a bookmarked symbol's name; in the warning colour when it needs review. */
export function BookmarkMark({ mark }: { mark?: Bookmark }) {
  if (!mark) return null;
  const words = bookmarkWords(mark);
  return (
    <span
      className={mark.anchor_state === "needs_review" ? "cx-note-mark cx-note-mark-review" : "cx-note-mark"}
      role="img"
      aria-label={words}
      title={words}
    >
      ★
    </span>
  );
}

export type BookmarkCount = { count: number; review: number };

/** How many bookmarks fall in each box, for the Overview: `boxOf` gives the box of a symbol's file. */
export function countBookmarks(items: Bookmark[], boxOf: (path: string) => string): Map<string, BookmarkCount> {
  const out = new Map<string, BookmarkCount>();
  for (const b of items) {
    const path = pathOf(b.anchor_symbol);
    if (path === undefined) continue;
    const key = boxOf(path);
    const c = out.get(key) ?? { count: 0, review: 0 };
    out.set(key, { count: c.count + 1, review: c.review + (b.anchor_state === "needs_review" ? 1 : 0) });
  }
  return out;
}

/** A bookmark count in words. */
export function countWords(c: BookmarkCount): string {
  return `${plural(c.count, "bookmark")}${c.review ? `, ${c.review} needing review` : ""}`;
}

/** A star with the number of bookmarks in a file or folder; in the warning colour when some need review. */
export function BookmarkCountMark({ count }: { count?: BookmarkCount }) {
  if (!count || count.count === 0) return null;
  const words = countWords(count);
  return (
    <span
      className={count.review ? "cx-note-mark cx-note-mark-review" : "cx-note-mark"}
      role="img"
      aria-label={words}
      title={words}
    >
      ★{num(count.count)}
    </span>
  );
}

/** Writes to bookmarks; each reads every bookmark list again. */
export function useBookmarkWrites(ws: string) {
  const api = useApi();
  const client = useQueryClient();
  const done = () => client.invalidateQueries({ queryKey: ["bookmarks", ws] });
  const add = useMutation({
    meta: said("Bookmark added"),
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
    meta: said("Bookmark changed"),
    mutationFn: async (v: { id: string; category?: string; comment?: string; symbol_id?: string }) => {
      const { id, ...body } = v;
      return must(
        (await api.PATCH("/api/v1/ws/{ws}/bookmarks/{mark_id}", { params: { path: { ws, mark_id: id } }, body })).data,
      );
    },
    onSuccess: done,
  });
  const remove = useMutation({
    meta: said("Bookmark removed"),
    mutationFn: async (id: string) => {
      // The client throws on a refusal; a 204 has no body.
      await api.DELETE("/api/v1/ws/{ws}/bookmarks/{mark_id}", { params: { path: { ws, mark_id: id } } });
    },
    onSuccess: done,
  });
  return { add, change, remove };
}

/** In the symbol inspector's heading: Bookmark, which keeps the reader where they are, or Bookmarked, which
 * opens the bookmark to give it a category or a comment. One button, so it keeps the focus as it changes. */
export function BookmarkButton({ ws, id }: { ws: string; id: string }) {
  const navigate = useNavigate();
  const marks = useBookmarks(ws, { id });
  const { add } = useBookmarkWrites(ws);
  // `id` narrows to bookmarks on this symbol or a block inside it: only its own counts here.
  const mine = (Array.isArray(marks.data?.items) ? marks.data.items : []).find((b) => b.anchor_symbol === id);
  // Added and listed: the next press after that bookmark is deleted, here or elsewhere, adds one again.
  const listed = Boolean(mine) && add.isSuccess;
  const reset = add.reset;
  useEffect(() => {
    if (listed) reset();
  }, [listed, reset]);
  // Until the bookmarks are read, or when they cannot be, there is no button.
  if (!marks.data || marks.isError) return null;
  return (
    <>
      <Button
        className="cx-button"
        // Not disabled while it is added: a disabled button loses the focus.
        onPress={() => {
          if (mine) navigate({ to: "/bookmarks", search: { mark: mine.id } });
          else if (!add.isPending && !add.isSuccess) add.mutate(id);
        }}
        aria-label={mine ? "Bookmarked: open in Bookmarks" : undefined}
      >
        {mine ? "★ Bookmarked" : "☆ Bookmark"}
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
  const client = useQueryClient();
  const list = useId();
  const { change, remove } = useBookmarkWrites(ws);
  const [category, setCategory] = useState(mark.category ?? "");
  const [comment, setComment] = useState(mark.comment ?? "");
  const [confirm, setConfirm] = useState(false);
  const [moving, setMoving] = useState(false);
  const [saved, setSaved] = useState(false);
  // Fields not touched since the last save follow the stored bookmark, so a change from elsewhere shows
  // here instead of being saved over; after a save they show what the server kept.
  const [edited, setEdited] = useState(false);
  // The stored values last seen. Only a change of those moves untouched fields; a save sets the fields from
  // its own answer, and the stale bookmark still shown until the lists catch up is no change, so it cannot
  // put the old text back.
  const synced = useRef({ category: mark.category, comment: mark.comment });
  useEffect(() => {
    if (synced.current.category === mark.category && synced.current.comment === mark.comment) return;
    synced.current = { category: mark.category, comment: mark.comment };
    if (edited) return;
    setCategory(mark.category ?? "");
    setComment(mark.comment ?? "");
  }, [edited, mark.category, mark.comment]);
  const error = change.error?.message ?? remove.error?.message;
  if (moving)
    return (
      <>
        <MoveTo
          ws={ws}
          what="bookmark"
          from={mark.anchor_symbol}
          busy={change.isPending}
          onMove={(symbol_id) => change.mutate({ id: mark.id, symbol_id }, { onSuccess: () => setMoving(false) })}
          onCancel={() => setMoving(false)}
        />
        {change.error && <p role="alert">Could not move the bookmark. {change.error.message}</p>}
      </>
    );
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
          change.mutate(
            { id: mark.id, category: category.trim(), comment },
            {
              onSuccess: (b) => {
                // Every list shows what the server kept at once, before they are read again.
                client.setQueriesData({ queryKey: ["bookmarks", ws] }, (old: { items: Bookmark[] } | undefined) =>
                  old && Array.isArray(old.items)
                    ? { ...old, items: old.items.map((x) => (x.id === b.id ? b : x)) }
                    : old,
                );
                setCategory(b.category ?? "");
                setComment(b.comment ?? "");
                setSaved(true);
                setEdited(false);
              },
            },
          );
        }}
        onChange={() => setEdited(true)}
      >
        {/* Held while a save is under way, so nothing typed then is replaced by the saved bookmark. */}
        <fieldset className="cx-style-fields" disabled={change.isPending}>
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
        </fieldset>
        <div className="cx-actions">
          <button type="submit" className="cx-button" disabled={change.isPending}>
            Save
          </button>
          <Button
            className="cx-button"
            onPress={() => navigate({ to: "/explorer", search: { symbol: mark.anchor_symbol, view: "graph" } })}
          >
            Show on graph
          </Button>
          <Button
            className="cx-button"
            isDisabled={change.isPending}
            onPress={() => {
              // A failed edit or save before this is not a failed move.
              change.reset();
              setMoving(true);
            }}
          >
            Move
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
        // Not a status: the change is said aloud as it is ("Bookmark changed").
        <p className="cx-faint">Saved.</p>
      )}
      {error && <p role="alert">Could not change the bookmark. {error}</p>}
    </article>
  );
}
