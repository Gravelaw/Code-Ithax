import type { components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { said } from "../Announcer.tsx";
import { CodeBeside } from "../explorer/Beside.tsx";
import { localDate } from "../explorer/History.tsx";
import { MoveTo } from "./MoveTo.tsx";
import { Markdown } from "./markdown.tsx";

export type Note = components["schemas"]["NoteOut"];
export type SymbolBlock = components["schemas"]["SymbolBlockOut"];
export type NoteFilters = {
  id?: string;
  status?: string;
  state?: string;
  author?: string;
  tag?: string;
  prefix?: string;
  limit?: number;
};

/** Where a note's anchor stands, in words (NOTE-02, NOTE-03). */
export const ANCHOR: Record<string, string> = {
  attached: "On its symbol",
  moved: "Followed its symbol after a move or rename",
  needs_review: "Needs review: its code could not be found with confidence",
};

/** Tags as typed: split on commas, trimmed, empty ones and repeats dropped. */
export function parseTags(text: string): string[] {
  return [
    ...new Set(
      text
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
    ),
  ];
}

/** The name a symbol id ends with (`py:app/a.py:Shape.area` gives `Shape.area`); a file's own code
 * (`py:app/a.py:<module>`) goes by the file's name. */
export function symbolName(id: string): string {
  const [, path = "", ...name] = id.split(":");
  const own = name.join(":");
  return own === "<module>" ? (path.split("/").at(-1) ?? path) : own || id;
}

/** A note's first line in a list, without the Markdown marks around its words (`__` is left: in notes on code
 * it is `__init__` more often than bold). Code between backticks stays as written, and so do `x**2` and
 * `calls[name](event)`. */
export function plainLine(body: string): string {
  const code: string[] = [];
  return (body.trim().split("\n")[0] ?? "")
    .replace(/`([^`]+)`/g, (_, text: string) => `\uE000${code.push(text) - 1}\uE001`) // set aside, put back last
    .replace(/^\s*(#{1,6}|[-*+>]|\d+[.)])\s+/, "")
    .replace(/(?<![\w\])\uE001])!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/(?<!\w)(\*\*|~~)(?=\S)(.+?)(?<=\S)\1(?!\w)/g, "$2")
    .replace(/(?<![\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?![\w*])/g, "$1")
    .replace(/\uE000(\d+)\uE001/g, (_, at: string) => code[Number(at)] ?? "");
}

/** Every line from the first to the last of a block's (`block_lines`). */
function lineRange(block: number[] | null | undefined): number[] | undefined {
  const [from, to] = block ?? [];
  if (from === undefined || to === undefined) return undefined;
  return Array.from({ length: to - from + 1 }, (_, i) => from + i);
}

/** Notes, newest first, narrowed by symbol, status, anchor state, author, tag and folder (`GET /notes`). */
export function useNotes(ws: string, f: NoteFilters, enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ["notes", ws, f],
    enabled: enabled && ws !== "", // the workspace list may still be loading
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/notes", { params: { path: { ws }, query: { ...f } } })).data),
  });
}

/** Writes to notes; each refreshes every list and note that is shown. */
export function useNoteWrites(ws: string) {
  const api = useApi();
  const client = useQueryClient();
  const done = () => client.invalidateQueries({ queryKey: ["notes", ws] });
  const add = useMutation({
    meta: said("Note added"),
    mutationFn: async (v: { symbol_id: string; body: string; tags: string[]; author: string }) =>
      must((await api.POST("/api/v1/ws/{ws}/notes", { params: { path: { ws } }, body: v })).data),
    onSuccess: done,
  });
  const change = useMutation({
    meta: said("Note changed"),
    mutationFn: async (v: { id: string; body?: string; tags?: string[]; status?: string; symbol_id?: string }) => {
      const { id, ...body } = v;
      return must(
        (await api.PATCH("/api/v1/ws/{ws}/notes/{note_id}", { params: { path: { ws, note_id: id } }, body })).data,
      );
    },
    onSuccess: done,
  });
  const remove = useMutation({
    meta: said("Note deleted"),
    mutationFn: async (id: string) => {
      // The client throws on a refusal; a 204 has no body.
      await api.DELETE("/api/v1/ws/{ws}/notes/{note_id}", { params: { path: { ws, note_id: id } } });
    },
    onSuccess: done,
  });
  return { add, change, remove };
}

/** The name new notes are signed with, kept in this browser (the server keeps no accounts). */
const AUTHOR_KEY = "codeithax.note-author";
function savedAuthor(): string {
  try {
    return localStorage.getItem(AUTHOR_KEY) ?? "";
  } catch {
    return "";
  }
}

/** A note's text and tags, to write a new note or change one; a new note also asks for a name. */
export function NoteForm(props: {
  label: string;
  initial?: { body: string; tags: string[] };
  busy: boolean;
  error?: string;
  /** A new note's symbol's inner blocks, offered as places to put it (ADR-49). */
  blocks?: SymbolBlock[];
  onSave: (v: { body: string; tags: string[]; author: string; block: string }) => void;
  onCancel?: () => void;
}) {
  const [body, setBody] = useState(props.initial?.body ?? "");
  // The block path the new note goes on; empty for the whole symbol.
  const [picked, setBlock] = useState("");
  // A block no longer listed after the blocks are read again falls back to the whole symbol.
  const block = props.blocks?.some((b) => b.path === picked) ? picked : "";
  // Let go of a dropped choice, so it does not come back by itself if the block is listed again.
  useEffect(() => {
    if (props.blocks && picked && !block) setBlock("");
  }, [props.blocks, picked, block]);
  const [tags, setTags] = useState(props.initial?.tags.join(", ") ?? "");
  const [author, setAuthor] = useState(savedAuthor);
  return (
    <form
      className="cx-note-form"
      aria-label={props.label}
      onSubmit={(e) => {
        e.preventDefault();
        if (!body.trim()) return;
        if (!props.initial)
          try {
            localStorage.setItem(AUTHOR_KEY, author.trim());
          } catch {
            // A browser that keeps nothing still saves the note.
          }
        props.onSave({ body: body.trim(), tags: parseTags(tags), author: author.trim(), block });
      }}
    >
      <label className="cx-field-label">
        Note (Markdown)
        <textarea className="cx-input" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
      </label>
      <label className="cx-field-label">
        Tags, separated by commas
        <input className="cx-input" value={tags} onChange={(e) => setTags(e.target.value)} />
      </label>
      {!props.initial && props.blocks && props.blocks.length > 0 && (
        <label className="cx-field-label">
          On
          <select className="cx-input" value={block} onChange={(e) => setBlock(e.target.value)}>
            <option value="">The whole symbol</option>
            {props.blocks.map((b) => (
              <option key={b.path} value={b.path}>
                {b.start_line === b.end_line
                  ? `${b.path}, line ${b.start_line}`
                  : `${b.path}, lines ${b.start_line} to ${b.end_line}`}
              </option>
            ))}
          </select>
        </label>
      )}
      {!props.initial && (
        <label className="cx-field-label">
          Your name, shown on the note
          <input className="cx-input" value={author} onChange={(e) => setAuthor(e.target.value)} />
        </label>
      )}
      <div className="cx-actions">
        <Button type="submit" className="cx-button" isDisabled={props.busy || !body.trim()}>
          {props.busy ? "Saving" : props.label}
        </Button>
        {props.onCancel && (
          <Button className="cx-button" onPress={props.onCancel}>
            Cancel
          </Button>
        )}
      </div>
      {props.error && (
        <p className="cx-empty" role="alert">
          {props.error}
        </p>
      )}
    </form>
  );
}

/** One note in full with what can be done to it: edit, resolve or reopen, delete, and its symbol on the
 * graph. Delete asks once more, since a deleted note is gone (NOTE-03: never deleted silently). */
export function NoteView({
  ws,
  note,
  onSymbol,
  onDeleted,
}: {
  ws: string;
  note: Note;
  /** Shows the code the note is on, where nothing else does, and opens that of a name pressed in it. */
  onSymbol?: (id: string) => void;
  onDeleted?: () => void;
}) {
  const { change, remove } = useNoteWrites(ws);
  const [editing, setEditing] = useState(false);
  const [moving, setMoving] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const error = change.error?.message ?? remove.error?.message;
  if (moving)
    return (
      <>
        <MoveTo
          ws={ws}
          what="note"
          from={note.anchor_symbol}
          busy={change.isPending}
          onMove={(symbol_id) => change.mutate({ id: note.id, symbol_id }, { onSuccess: () => setMoving(false) })}
          onCancel={() => setMoving(false)}
        />
        {change.error && <p role="alert">Could not move the note. {change.error.message}</p>}
      </>
    );
  if (editing)
    return (
      <NoteForm
        label="Save note"
        initial={note}
        busy={change.isPending}
        error={change.error?.message}
        onSave={(v) =>
          change.mutate({ id: note.id, body: v.body, tags: v.tags }, { onSuccess: () => setEditing(false) })
        }
        onCancel={() => setEditing(false)}
      />
    );
  return (
    <article className="cx-note" aria-label={`Note by ${note.author || "someone"}`}>
      {note.anchor_state === "needs_review" && (
        <p className="cx-banner" role="status">
          Needs review: its code could not be found with confidence. It is kept, and this ends when its code is found
          again or the note is moved to another symbol.
        </p>
      )}
      <Markdown className="cx-note-body" text={note.body} />
      <p className="cx-faint">
        {note.status === "resolved" ? "Resolved" : "Open"} · {note.author || "someone"}
        {note.author_kind === "agent" ? " (an agent)" : ""} · {localDate(note.updated_at)}
        {note.visibility === "private" ? " · private" : ""}
      </p>
      {note.tags.length > 0 && (
        <p>
          {note.tags.map((t) => (
            <span key={t} className="cx-tag">
              {t}
            </span>
          ))}
        </p>
      )}
      {onSymbol && note.anchor_symbol && (
        <p className="cx-faint">
          On <span className="cx-mono">{symbolName(note.anchor_symbol)}</span>
          {note.anchor_state === "moved" ? ", which it followed after a move or rename" : ""}
        </p>
      )}
      {note.block_path && (
        // A note on an inner block (ADR-49): the block, and its lines as of the last index pass.
        <p className="cx-faint">
          On the block <span className="cx-mono">{note.block_path}</span>
          {note.block_lines?.length === 2 ? `, lines ${note.block_lines[0]} to ${note.block_lines[1]}` : ""}
        </p>
      )}
      {onSymbol && note.anchor_symbol && (
        // With the lines of the block it is on, if any, pointed out.
        <CodeBeside ws={ws} id={note.anchor_symbol} lines={lineRange(note.block_lines)} onSymbol={onSymbol} />
      )}
      <div className="cx-actions">
        <Button className="cx-button" onPress={() => setEditing(true)}>
          Edit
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
        <Button
          className="cx-button"
          isDisabled={change.isPending}
          onPress={() => change.mutate({ id: note.id, status: note.status === "resolved" ? "open" : "resolved" })}
        >
          {note.status === "resolved" ? "Reopen" : "Resolve"}
        </Button>
        {confirm ? (
          <>
            <Button
              className="cx-button"
              isDisabled={remove.isPending}
              onPress={() => remove.mutate(note.id, { onSuccess: onDeleted })}
            >
              Delete this note for good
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
      {error && (
        <p className="cx-empty" role="alert">
          {error}
        </p>
      )}
    </article>
  );
}

/** The selected symbol's notes, newest first, and a form to add one (NOTE-01). */
export function SymbolNotes({ ws, id }: { ws: string; id: string }) {
  const notes = useNotes(ws, { id });
  const { add } = useNoteWrites(ws);
  const api = useApi();
  // Its inner blocks, to put a note on one; a failed read leaves only the whole symbol.
  const blocks = useQuery({
    queryKey: ["symbol-blocks", ws, id],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/symbol/blocks", { params: { path: { ws }, query: { id } } })).data),
  });
  // The form is keyed by how many notes were added, so a saved note leaves an empty form behind.
  const [added, setAdded] = useState(0);
  return (
    <section aria-label="Notes">
      {notes.isError && <p className="cx-empty">Could not load the notes. {notes.error.message}</p>}
      {notes.data && notes.data.items.length === 0 && <p className="cx-empty">No notes on this symbol yet.</p>}
      {notes.data?.items.map((n) => (
        <NoteView key={n.id} ws={ws} note={n} />
      ))}
      <NoteForm
        key={added}
        label="Add note"
        busy={add.isPending}
        error={add.error?.message}
        blocks={blocks.data?.items}
        onSave={({ block, ...v }) =>
          add.mutate({ symbol_id: block ? `${id}/${block}` : id, ...v }, { onSuccess: () => setAdded((n) => n + 1) })
        }
      />
    </section>
  );
}
