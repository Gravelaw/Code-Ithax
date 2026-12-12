import type { components } from "@codeithax/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import "./changes.css";
import "./notes/notes.css";
import { Panes } from "./Panes.tsx";

type Change = components["schemas"]["UncommittedChangeOut"];
export type Uncommitted = components["schemas"]["UncommittedOut"];
export type SymbolDiff = components["schemas"]["SymbolDiffOut"];

const route = getRouteApi("/changes");
const LIMIT = 1000;

/** How a symbol changed since the last commit, in words (ADR-54). */
const CHANGE: Record<string, string> = {
  added: "added",
  modified: "modified",
  deleted: "deleted",
  renamed: "renamed",
  moved: "moved",
};

/** A symbol's qualified name: its ID without the language and the file ("py:app/a.py:Shape.area" is
 * "Shape.area"). */
export const qualName = (id: string, path: string) => {
  const at = id.indexOf(`:${path}:`);
  return at >= 0 ? id.slice(at + path.length + 2) : (id.split(":").at(-1) ?? id);
};

/** A diff's lines, each marked: `+` added, `-` removed, `@` a hunk header, ` ` context. Headers of the
 * whole diff (`---`, `+++` before the first hunk) are left out: the panel names both sides. */
export function diffLines(diff: string): { at: number; sign: "+" | "-" | "@" | " "; text: string }[] {
  const all = diff.split("\n");
  if (all.at(-1) === "") all.pop();
  // Only the headers before the first hunk: a removed "-- comment" reads "--- comment" inside one.
  const firstHunk = all.findIndex((x) => x.startsWith("@@"));
  const body = all.filter(
    (l, i) => !(i < (firstHunk < 0 ? all.length : firstHunk) && (l.startsWith("--- ") || l.startsWith("+++ "))),
  );
  return body.map((l, at) => {
    const c = l[0];
    if (c === "+" || c === "-") return { at, sign: c, text: l.slice(1) };
    if (c === "@") return { at, sign: "@" as const, text: l };
    return { at, sign: " " as const, text: l.slice(1) };
  });
}

/** One symbol's diff (HIST-03, DiffBlock): removed lines on `fail-soft`, added on `add-soft`, each with its
 * sign so colour is not the only signal. */
function DiffBlock({ diff }: { diff: string }) {
  const lines = diffLines(diff);
  return (
    <figure className="cx-diff-figure" aria-label="Diff">
      <pre className="cx-diff cx-mono">
        {lines.map((l) => (
          <span
            key={l.at}
            className={
              l.sign === "+"
                ? "cx-diff-add"
                : l.sign === "-"
                  ? "cx-diff-del"
                  : l.sign === "@"
                    ? "cx-diff-hunk"
                    : undefined
            }
          >
            {l.sign === "@" ? l.text : `${l.sign === " " ? " " : l.sign === "+" ? "+" : "−"} ${l.text}`}
          </span>
        ))}
      </pre>
    </figure>
  );
}

/** The selected symbol's change: both sides named, its diff from a revision to the working folder, and
 * where to go next. */
function SymbolChange(props: { ws: string; id: string; change?: Change; listed: boolean }) {
  // `listed`: the changes list has answered, so a missing `change` means the symbol is not in it (another
  // folder, past the cut) rather than not read yet.
  const { ws, id, change, listed } = props;
  const api = useApi();
  const navigate = useNavigate();
  const [draft, setDraft] = useState("HEAD");
  const [from, setFrom] = useState("HEAD");
  const diff = useQuery({
    queryKey: ["symbol-diff", ws, id, from],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/history/diff", { params: { path: { ws }, query: { id, from_rev: from } } }))
          .data,
      ),
  });
  const d = diff.data;
  const moved = change?.old_symbol_id != null && (change.change === "renamed" || change.change === "moved");
  const where = (side: SymbolDiff["old"]) => `${side.path}:${side.start_line}`;
  return (
    <section aria-label="Symbol change">
      <h3 className="cx-mono">{qualName(id, change?.path ?? d?.new.path ?? d?.old.path ?? "")}</h3>
      <form
        className="cx-note-fields"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim()) setFrom(draft.trim());
        }}
      >
        <label className="cx-field-label">
          Compare with
          <input className="cx-input cx-mono" value={draft} onChange={(e) => setDraft(e.target.value)} />
        </label>
        <Button type="submit" className="cx-button" isDisabled={!draft.trim() || draft.trim() === from}>
          Compare
        </Button>
      </form>
      <p className="cx-faint">HEAD, HEAD~N or a commit id, against the working folder.</p>
      {diff.isError && <p className="cx-empty">Could not compare. {diff.error.message}</p>}
      {d && !listed && <p className="cx-empty">Loading.</p>}
      {d && listed && moved && d.old.text === null && (
        // The server follows renames only through the walked history, so an uncommitted rename or move is
        // not found at the revision: say what it was rather than call it new.
        <p className="cx-empty">
          {`${change?.change === "moved" ? "Moved" : "Renamed"} since HEAD from ${change?.old_symbol_id}: the diff across an uncommitted ${change?.change === "moved" ? "move" : "rename"} is not shown yet.`}
        </p>
      )}
      {d && listed && !(moved && d.old.text === null) && (
        <>
          <p className="cx-faint">
            {d.old.text === null
              ? change
                ? `Not in ${from}: the symbol is new.`
                : `Not in ${from} under this ID: new, or renamed or moved since then.`
              : `In ${from} at ${where(d.old)}`}
            {" · "}
            {d.new.text === null ? "Not in the working folder: it was deleted." : `now at ${where(d.new)}`}
            {` · +${d.lines_added} −${d.lines_removed}`}
          </p>
          {d.diff ? <DiffBlock diff={d.diff} /> : <p className="cx-empty">{`No change since ${from}.`}</p>}
        </>
      )}
      {/* Nothing to open for a deleted symbol, whether the list or the diff says so. */}
      {d && change?.change !== "deleted" && d.new.text !== null && (
        <div className="cx-note-fields">
          <Button className="cx-button" onPress={() => navigate({ to: "/explorer", search: { symbol: id } })}>
            Open on Explorer
          </Button>
          <Button className="cx-button" onPress={() => navigate({ to: "/impact", search: { symbol: id } })}>
            Impact
          </Button>
        </div>
      )}
    </section>
  );
}

/** What changed since the last commit (HIST-02, -03; Screens.md "Changes"): the symbols the working folder
 * added, modified, deleted, renamed or moved since HEAD, each with lines added and removed; the selected
 * one's diff in the inspector. `?symbol=<id>` selects one. */
export function ChangesScreen() {
  const api = useApi();
  const client = useQueryClient();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const selected = route.useSearch().symbol;
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  // The folder asked about belongs to the workspace it was typed in.
  const [prefixOf, setPrefixOf] = useState(ws);
  if (prefixOf !== ws) {
    setPrefixOf(ws);
    setDraft("");
    setPrefix("");
  }
  const changes = useQuery({
    queryKey: ["uncommitted", ws, prefix],
    enabled: Boolean(ws),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history/uncommitted", {
            params: { path: { ws }, query: { prefix, limit: LIMIT } },
          })
        ).data,
      ),
  });
  const c = changes.data;
  const chosen = c?.items.find((x) => x.symbol_id === selected);
  return (
    <Panes
      title="Changes"
      meta={
        c
          ? `${c.total} ${c.total === 1 ? "symbol" : "symbols"} in ${c.files} ${c.files === 1 ? "file" : "files"}`
          : undefined
      }
      inspector={
        ws && selected ? (
          <SymbolChange
            key={`${ws}:${selected}`}
            ws={ws}
            id={selected}
            change={chosen}
            listed={Boolean(c) || changes.isError}
          />
        ) : (
          <p className="cx-empty">Select a changed symbol to see its diff.</p>
        )
      }
    >
      <form
        className="cx-note-fields"
        onSubmit={(e) => {
          e.preventDefault();
          setPrefix(draft.trim());
        }}
      >
        <label className="cx-field-label">
          Folder or file
          <input
            className="cx-input cx-mono"
            value={draft}
            placeholder="All of the workspace"
            onChange={(e) => setDraft(e.target.value)}
          />
        </label>
        <Button type="submit" className="cx-button" isDisabled={!ws}>
          Show
        </Button>
        <Button
          className="cx-button"
          isDisabled={!ws || changes.isFetching}
          onPress={() => {
            // Both read the files on disk: an edit not yet indexed changes the list and the open diff alike.
            void client.invalidateQueries({ queryKey: ["uncommitted", ws] });
            void client.invalidateQueries({ queryKey: ["symbol-diff", ws] });
          }}
        >
          Refresh
        </Button>
      </form>
      {changes.isError && <p className="cx-empty">Could not read the changes. {changes.error.message}</p>}
      {c && c.head === null && (
        <p className="cx-empty">No commit to compare with: this folder has no git history yet.</p>
      )}
      {c && c.head !== null && (
        <p className="cx-faint">
          {c.items.length === 0
            ? `No uncommitted changes since HEAD (${c.head.slice(0, 8)}).`
            : `Changed since HEAD (${c.head.slice(0, 8)}), staged or not.`}
          {c.truncated &&
            ` Only the first ${c.items.length} of ${c.total} are listed: choose a folder to see the rest.`}
        </p>
      )}
      <ul className="cx-rel-list" aria-label="Changed symbols">
        {c?.items.map((x) => (
          <li key={x.symbol_id}>
            <button
              type="button"
              className="cx-edge-row"
              aria-pressed={x.symbol_id === selected}
              title={x.symbol_id}
              onClick={() => navigate({ to: "/changes", search: { symbol: x.symbol_id } })}
            >
              <span className="cx-tag">{CHANGE[x.change] ?? x.change}</span>{" "}
              <span className="cx-mono">{qualName(x.symbol_id, x.path)}</span>{" "}
              <span className="cx-faint">{`${x.path} · +${x.lines_added} −${x.lines_removed}`}</span>
              {x.old_symbol_id && <span className="cx-faint">{` · was ${x.old_symbol_id}`}</span>}
            </button>
          </li>
        ))}
      </ul>
    </Panes>
  );
}
