import { ApiError, type components } from "@codeithax/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { useAddress } from "./address.ts";
import { parentLabel } from "./explorer/focus/layout.ts";
import { FolderChip } from "./FolderChip.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { GraphChanges } from "./GraphChanges.tsx";
import { Panes } from "./Panes.tsx";
import { SyntaxText } from "./Syntax.tsx";
import { highlight, langOf } from "./syntax.ts";
import { num, plural } from "./words.ts";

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

/** A symbol's qualified name: its ID (core/ids.py) without the language, the file, a C++ overload tag
 * or a block path, unescaped ("py:app/a.py:Shape.area" is "Shape.area"). */
export const qualName = (id: string) => parentLabel(id);

/** Changed symbols by file, files in name order, each file's symbols in the order the server lists them. */
export function byFile<T extends { path: string }>(items: T[]): [string, T[]][] {
  const files = new Map<string, T[]>();
  for (const x of items) files.set(x.path, [...(files.get(x.path) ?? []), x]);
  return [...files].sort(([a], [b]) => a.localeCompare(b));
}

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
function DiffBlock({ diff, path }: { diff: string; path?: string }) {
  const lines = diffLines(diff);
  // Coloured as one run of code: a string or comment opened in a context line goes on into the next.
  const toks = highlight(
    lines.map((l) => (l.sign === "@" ? "" : l.text)),
    langOf(path),
  );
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
            {l.sign === "@" ? (
              l.text
            ) : (
              <>
                {`${l.sign === " " ? " " : l.sign === "+" ? "+" : "−"} `}
                <SyntaxText toks={toks[l.at]} />
              </>
            )}
          </span>
        ))}
      </pre>
    </figure>
  );
}

/** The selected symbol's change: both sides named, its diff from a revision to the working folder, and
 * where to go next. */
function SymbolChange(props: { ws: string; id: string; change?: Change; oldId?: string; listed: boolean }) {
  // `listed`: the changes list has answered, so a missing `change` means the symbol is not in it (another
  // folder, past the cut) rather than not read yet.
  // `oldId`: its ID in HEAD after an uncommitted rename or move, kept from the list even when the folder
  // shown no longer holds its row.
  const { ws, id, change, oldId, listed } = props;
  const api = useApi();
  const navigate = useNavigate();
  // Both sides: `to` empty is the working folder.
  const [draft, setDraft] = useState({ from: "HEAD", to: "" });
  const [revs, setRevs] = useState({ from: "HEAD", to: "" });
  const { from, to } = revs;
  // An uncommitted rename or move: the server finds the symbol at the revision under its old ID too.
  const moved = oldId != null;
  const oldIds = oldId != null ? [oldId] : [];
  const diff = useQuery({
    queryKey: ["symbol-diff", ws, id, from, to, oldIds],
    // Asked once the list has answered, so a rename or move not yet committed carries its old ID.
    enabled: listed,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history/diff", {
            params: {
              path: { ws },
              query: {
                id,
                from_rev: from,
                ...(to ? { to_rev: to } : {}),
                ...(oldIds.length ? { old_id: oldIds } : {}),
              },
            },
          })
        ).data,
      ),
  });
  const d = diff.data;
  const where = (side: SymbolDiff["old"]) => `${side.path}:${side.start_line}`;
  // "as area_sum" when the symbol had another name at the older revision.
  const as = (side: SymbolDiff["old"]) =>
    side.symbol_id && qualName(side.symbol_id) !== qualName(id) ? ` as ${qualName(side.symbol_id)}` : "";
  const fresh = draft.from.trim() && (draft.from.trim() !== from || draft.to.trim() !== to);
  return (
    <section aria-label="Symbol change">
      <h3 className="cx-mono">{qualName(id)}</h3>
      <form
        className="cx-note-fields"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.from.trim()) setRevs({ from: draft.from.trim(), to: draft.to.trim() });
        }}
      >
        <label className="cx-field-label">
          Compare with
          <input
            className="cx-input cx-mono"
            value={draft.from}
            onChange={(e) => setDraft({ ...draft, from: e.target.value })}
          />
        </label>
        <label className="cx-field-label">
          To
          <input
            className="cx-input cx-mono"
            value={draft.to}
            placeholder="The working folder"
            onChange={(e) => setDraft({ ...draft, to: e.target.value })}
          />
        </label>
        <Button type="submit" className="cx-button" isDisabled={!fresh}>
          Compare
        </Button>
      </form>
      <p className="cx-faint">HEAD, HEAD~N or a commit id; To left empty is the working folder.</p>
      {diff.isError && <p className="cx-empty">Could not compare. {diff.error.message}</p>}
      {!listed && <p className="cx-empty cx-wait">Loading.</p>}
      {d && (
        <>
          <p className="cx-faint">
            {d.old.text === null
              ? change?.change === "added" && !to
                ? `Not in ${from}: the symbol is new.`
                : moved
                  ? `Not in ${from}, under this ID or as ${qualName(oldId ?? "")}.`
                  : `Not in ${from} under this ID: new, or renamed or moved since then.`
              : `In ${from} at ${where(d.old)}${as(d.old)}`}
            {" · "}
            {d.new.text === null
              ? to
                ? `Not in ${to}.`
                : "Not in the working folder: it was deleted."
              : `${to ? `in ${to}` : "now"} at ${where(d.new)}${as(d.new)}`}
            {` · +${d.lines_added} −${d.lines_removed}`}
          </p>
          {d.diff ? (
            <DiffBlock diff={d.diff} path={d.new.path ?? d.old.path ?? undefined} />
          ) : (
            <p className="cx-empty">{to ? `No change from ${from} to ${to}.` : `No change since ${from}.`}</p>
          )}
        </>
      )}
      {/* Nothing to open for a deleted symbol, whether the list or the diff says so. */}
      {d && change?.change !== "deleted" && (to || d.new.text !== null) && (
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
  const navigate = useNavigate();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  // The folder asked about belongs to the workspace it was typed in.
  const [given, set] = useAddress(route.useSearch(), ws, ["in"]);
  const { symbol: selected, in: prefix = "" } = given;
  // The ID in HEAD of each renamed or moved symbol the list has shown, so narrowing the folder keeps it.
  const [oldOf, setOldOf] = useState<Record<string, string>>({});
  const [oldIn, setOldIn] = useState(ws);
  if (oldIn !== ws) {
    setOldIn(ws);
    setOldOf({});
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
  // A folder without git is not a failure: the screen says what it needs.
  const noGit = changes.error instanceof ApiError && changes.error.problem.code === "not_git";
  const chosen = c?.items.find((x) => x.symbol_id === selected);
  const chosenOld =
    chosen?.old_symbol_id != null && (chosen.change === "renamed" || chosen.change === "moved")
      ? chosen.old_symbol_id
      : undefined;
  if (selected && chosenOld && oldOf[selected] !== chosenOld) setOldOf({ ...oldOf, [selected]: chosenOld });
  // A row the list holds now decides; one it does not hold keeps what an earlier list said.
  const oldId = chosen ? chosenOld : selected ? oldOf[selected] : undefined;
  // Files opens to the changed symbol picked while Sync is on.
  useFollow(ws, selected ? { symbol: selected } : undefined);
  const side = useFilesSide(ws, { selected, within: prefix, onPath: (p) => void set({ in: p.path }) });
  return (
    <Panes
      picked={selected}
      title="Changes"
      side={side}
      meta={c ? `${plural(c.total, "symbol")} in ${plural(c.files, "file")}` : undefined}
      inspector={
        ws && selected ? (
          <SymbolChange
            key={`${ws}:${selected}`}
            ws={ws}
            id={selected}
            change={chosen}
            oldId={oldId}
            listed={Boolean(c) || changes.isError}
          />
        ) : undefined
      }
    >
      <div className="cx-note-fields">
        {!noGit && <FolderChip value={prefix} onClear={() => void set({ in: undefined })} />}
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
        {c && c.total + c.elsewhere_total + c.unread_total > 0 && (
          <Button className="cx-button" onPress={() => navigate({ to: "/impact", search: { changes: true } })}>
            {prefix ? "What all your changes affect" : "What they affect"}
          </Button>
        )}
      </div>
      {noGit && (
        <p className="cx-empty">
          This folder is not in a git repository, so there is no earlier version to compare with. Changes lists what you
          edited since your last commit: run <code>git init</code> in the folder and make a first commit to use it.
        </p>
      )}
      {changes.isError && !noGit && <p className="cx-empty">Could not read the changes. {changes.error.message}</p>}
      {c && c.head === null && (
        <p className="cx-empty">No commit to compare with: this folder has no git history yet.</p>
      )}
      {c && c.head !== null && (
        <p className="cx-faint">
          {c.items.length === 0 && c.elsewhere.length + c.unread.length > 0
            ? `No function or class changed${c.unread.length > 0 ? " in the files that could be compared" : ""} since HEAD (${c.head.slice(0, 8)}).`
            : c.items.length === 0
              ? `No uncommitted changes since HEAD (${c.head.slice(0, 8)}).`
              : `Changed since HEAD (${c.head.slice(0, 8)}), staged or not.`}
          {c.total > c.items.length &&
            ` Only the first ${num(c.items.length)} of ${num(c.total)} are listed: choose a folder to see the rest.`}
        </p>
      )}
      {c && c.elsewhere.length > 0 && (
        <section aria-label="Changed outside functions and classes">
          <p>Changed outside any function or class: a constant, an import or other code of the file itself.</p>
          <ul className="cx-rel-list">
            {c.elsewhere.map((path) => (
              <li key={path} className="cx-mono">
                {path}
              </li>
            ))}
          </ul>
          {c.elsewhere_total > c.elsewhere.length && (
            <p className="cx-faint">
              {`Only the first ${num(c.elsewhere.length)} of ${num(c.elsewhere_total)} are listed: choose a folder to see the rest.`}
            </p>
          )}
        </section>
      )}
      {c && c.unread.length > 0 && (
        <p className="cx-empty">
          Changed, but could not be read to compare: <span className="cx-mono">{c.unread.join(", ")}</span>
          {c.unread_total > c.unread.length && ` and ${num(c.unread_total - c.unread.length)} more`}
        </p>
      )}
      {/* Grouped by file, each a table: Symbol, Change, What changed (the mockup's Changes board). */}
      <ul className="cx-changes-files" aria-label="Changed symbols">
        {byFile(c?.items ?? []).map(([path, rows]) => (
          <li key={path}>
            <table className="cx-table cx-changes-table">
              <caption className="cx-rel-head">
                <span className="cx-mono">{path}</span> <span className="cx-faint">{num(rows.length)}</span>
              </caption>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Change</th>
                  <th>What changed</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((x) => {
                  const what = `+${x.lines_added} −${x.lines_removed}${x.old_symbol_id ? ` · was ${x.old_symbol_id}` : ""}`;
                  return (
                    <tr key={x.symbol_id} className={x.symbol_id === selected ? "cx-changes-chosen" : undefined}>
                      <td>
                        <button
                          type="button"
                          className="cx-link cx-mono"
                          aria-label={`${CHANGE[x.change] ?? x.change} ${qualName(x.symbol_id)} ${x.path} · ${what}`}
                          aria-current={x.symbol_id === selected ? "true" : undefined}
                          title={x.symbol_id}
                          onClick={() => set({ symbol: x.symbol_id }, true)}
                        >
                          {qualName(x.symbol_id)}
                        </button>
                      </td>
                      <td>
                        <span className="cx-tag">{CHANGE[x.change] ?? x.change}</span>
                      </td>
                      <td className="cx-faint">{what}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </li>
        ))}
      </ul>
      {/* Another workspace starts with no revisions typed and none of the last one's edges. */}
      {ws && !noGit && <GraphChanges key={ws} ws={ws} prefix={prefix} />}
    </Panes>
  );
}
