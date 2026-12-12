import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import type { Workspace } from "../model.ts";
import { useChosenWorkspace, useWorkspace } from "../workspace.ts";
import { Panes } from "./Panes.tsx";
import "./workspaces.css";

const route = getRouteApi("/workspaces");

export type WorkspaceDetail = components["schemas"]["WorkspaceDetailOut"];

const LANG: Record<string, string> = {
  py: "Python",
  python: "Python",
  js: "JavaScript",
  ts: "TypeScript",
  cpp: "C++",
  c: "C",
  ipynb: "notebooks",
};
/** A language code in words. */
export const langName = (lang: string): string => LANG[lang] ?? lang;

/** A size on disk in words. */
export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  if (n < 1024 * 1024 * 1024) return `${Math.round(n / (1024 * 1024))} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/** How long ago, in words, for "Indexed 2 min ago". */
export function ago(iso: string, now = Date.now()): string {
  const s = Math.round((now - Date.parse(iso)) / 1000);
  if (!Number.isFinite(s)) return iso;
  if (s < 60) return `${Math.max(s, 0)} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86_400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86_400)} days ago`;
}

/** The mode in words: structural, or which precise checks the index has had. */
export function modeWords(p: WorkspaceDetail["precise"]): string {
  const by = [...(p.jedi ? ["Jedi"] : []), ...(p.scip_at ? ["SCIP"] : [])];
  return by.length ? `precise · ${by.join(", ")}` : "structural";
}

/** How many times the facts are read while waiting for a re-index (2 s apart): a pass that fails or is
 * stopped never moves the index time, so the waiting ends after about 10 minutes. */
export const REINDEX_POLLS = 300;

/** A re-index being waited for: the index time it started from, and how many reads of the facts the
 * query had made by then, so each Re-index gets its own REINDEX_POLLS reads. */
export type Waiting = { from: string | null; reads: number };

/** Whether to read the facts again in 2 s: while a re-index is waited for, its index time has not moved
 * on, and fewer than REINDEX_POLLS reads were made since that Re-index. */
export function pollsAgain(indexedAt: string | null | undefined, reads: number, waiting?: Waiting): boolean {
  return waiting !== undefined && indexedAt === waiting.from && reads - waiting.reads < REINDEX_POLLS;
}

function useDetail(id: string | undefined, waiting?: Waiting) {
  const api = useApi();
  return useQuery({
    queryKey: ["workspace", id],
    enabled: Boolean(id),
    retry: false,
    // After Re-index, read again every 2 s until the index time moves on from where it started (events
    // reach this window only for the workspace it shows).
    refetchInterval: (q) =>
      pollsAgain((q.state.data as WorkspaceDetail | undefined)?.indexed_at, q.state.dataUpdateCount, waiting)
        ? 2000
        : false,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}", { params: { path: { ws: id ?? "" } } })).data) as WorkspaceDetail,
  });
}

/** The workspaces the server has open (Screens.md "Workspaces"): each one's folder, files, symbols and
 * watch state, which one this window shows, and Add folder; the selected one's facts in the inspector
 * with Open, Re-index and Remove (ADR-71). `?ws=<id>` selects one. */
export function WorkspacesScreen() {
  const api = useApi();
  const client = useQueryClient();
  const navigate = useNavigate();
  const { data: all, workspace: open, isError, error } = useWorkspace();
  const selected = route.useSearch().ws;
  const [root, setRoot] = useState("");
  const [removed, setRemoved] = useState<{ name: string; left: string[] }>();
  const [indexError, setIndexError] = useState<string>();
  const add = useMutation({
    mutationFn: async (path: string) => must((await api.POST("/api/v1/ws", { body: { root: path } })).data),
    onSuccess: async (w) => {
      setRoot("");
      setIndexError(undefined);
      await client.invalidateQueries({ queryKey: ["workspaces"] });
      navigate({ to: "/workspaces", search: { ws: w.id } });
      // Opening a folder starts no index pass (the CLI starts one after it), so start it here; the folder
      // is added whether or not this starts.
      try {
        await api.POST("/api/v1/ws/{ws}/index", { params: { path: { ws: w.id } } });
      } catch (e) {
        setIndexError(e instanceof Error ? e.message : String(e));
      }
    },
  });
  const chosen = (all ?? []).find((w) => w.id === selected);
  return (
    <Panes
      title="Workspaces"
      meta={all ? `${all.length} open · each is a folder with its own index; nothing leaves this machine` : undefined}
      inspector={
        chosen ? (
          <WorkspaceDetails
            key={chosen.id}
            ws={chosen}
            isOpen={chosen.id === open?.id}
            onRemoved={(name, left) => setRemoved({ name, left })}
          />
        ) : selected && all ? (
          <p className="cx-empty">This workspace is not open on the server any more.</p>
        ) : (
          <p className="cx-faint">Select a workspace to see its index and sub-projects.</p>
        )
      }
    >
      {isError && <p className="cx-empty">Could not load the workspaces. {error.message}</p>}
      {removed && (
        <p className="cx-faint" role="status">
          Removed {removed.name}.
          {removed.left.length > 0 && ` These files could not be deleted: ${removed.left.join(", ")}.`}
        </p>
      )}
      {all && all.length === 0 && <p className="cx-empty">No workspace is open. Add a folder below.</p>}
      {all && all.length > 0 && (
        <table className="cx-table" aria-label="Workspaces">
          <thead>
            <tr>
              <th>Workspace</th>
              <th className="cx-num">Files</th>
              <th className="cx-num">Symbols</th>
              <th>Watching</th>
              <th>Trusted</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {all.map((w) => (
              <tr key={w.id} aria-current={w.id === selected ? "true" : undefined}>
                <td>
                  <Button className="cx-link" onPress={() => navigate({ to: "/workspaces", search: { ws: w.id } })}>
                    {w.name}
                  </Button>
                  <span className="cx-faint cx-ws-root">{w.root}</span>
                </td>
                <td className="cx-num">{(w.counts.files ?? 0).toLocaleString()}</td>
                <td className="cx-num">{(w.counts.symbols ?? 0).toLocaleString()}</td>
                <td>{WATCH[w.watch] ?? w.watch}</td>
                <td>{w.trusted ? "Yes" : "No"}</td>
                <td>{w.id === open?.id && <span className="cx-tag">Open now</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form
        className="cx-ws-add"
        onSubmit={(e) => {
          e.preventDefault();
          if (root.trim()) add.mutate(root.trim());
        }}
      >
        <label className="cx-field-label">
          Add folder
          <input
            className="cx-input"
            value={root}
            placeholder="~/code/project"
            onChange={(e) => setRoot(e.target.value)}
          />
        </label>
        <Button type="submit" className="cx-button" isDisabled={add.isPending || !root.trim()}>
          {add.isPending ? "Adding" : "Add"}
        </Button>
      </form>
      {indexError !== undefined && (
        <p className="cx-empty" role="alert">
          Added, but indexing did not start: {indexError}. Re-index starts it.
        </p>
      )}
      {add.isError && (
        <p className="cx-empty" role="alert">
          Could not add the folder. {add.error.message}
        </p>
      )}
      <p className="cx-faint">
        A new folder is indexed at once. Running its tests or code needs trust: run `codeithax trust FOLDER`.
      </p>
    </Panes>
  );
}

const WATCH: Record<string, string> = {
  watching: "Watching",
  polling: "Polling",
  off: "Off",
  stopped: "Stopped",
};

/** One workspace's facts (`GET /ws/{ws}`): files, symbols, mode, index size and when it was indexed,
 * languages and sub-projects; Open in this window, Re-index, and Remove (with Also delete notes). */
function WorkspaceDetails({
  ws,
  isOpen,
  onRemoved,
}: {
  ws: Workspace;
  isOpen: boolean;
  onRemoved: (name: string, left: string[]) => void;
}) {
  const api = useApi();
  const client = useQueryClient();
  const navigate = useNavigate();
  const choose = useChosenWorkspace((s) => s.choose);
  // The re-index being waited for, if any.
  const [waiting, setWaiting] = useState<Waiting>();
  const detail = useDetail(ws.id, waiting);
  const [confirm, setConfirm] = useState(false);
  const [purge, setPurge] = useState(false);
  const reindex = useMutation({
    mutationFn: async () => must((await api.POST("/api/v1/ws/{ws}/index", { params: { path: { ws: ws.id } } })).data),
    onSuccess: () =>
      setWaiting({
        from: detail.data?.indexed_at ?? null,
        reads: client.getQueryState(["workspace", ws.id])?.dataUpdateCount ?? 0,
      }),
  });
  const remove = useMutation({
    mutationFn: async (): Promise<string[]> => {
      try {
        await api.DELETE("/api/v1/ws/{ws}", { params: { path: { ws: ws.id }, query: purge ? { purge: true } : {} } });
        return [];
      } catch (e) {
        // A purge that could not delete every file still closed the workspace: 409 naming the files left.
        const left = e instanceof ApiError ? (e.problem as { left?: unknown }).left : undefined;
        if (e instanceof ApiError && e.problem.status === 409 && Array.isArray(left)) return left.map(String);
        throw e;
      }
    },
    onSuccess: async (left) => {
      onRemoved(ws.name, left);
      if (isOpen) choose(undefined);
      await client.invalidateQueries({ queryKey: ["workspaces"] });
      navigate({ to: "/workspaces", search: {} });
    },
  });
  const d = detail.data;
  return (
    <div className="cx-ws-detail">
      <h2 className="cx-symbol-name">{ws.name}</h2>
      <p className="cx-faint">
        {ws.root}
        {d?.git_branch ? ` · git ${d.git_branch}` : d ? " · no git" : ""}
      </p>
      {detail.isError && (
        <p className="cx-empty">
          {detail.error instanceof ApiError && detail.error.problem.status === 404
            ? "This workspace is not open on the server any more."
            : `Could not load this workspace. ${detail.error.message}`}
        </p>
      )}
      {d && (
        <>
          <dl className="cx-kv">
            <dt>Files</dt>
            <dd>{(d.counts.files ?? 0).toLocaleString()}</dd>
            <dt>Symbols</dt>
            <dd>{(d.counts.symbols ?? 0).toLocaleString()}</dd>
            <dt>Mode</dt>
            <dd>{modeWords(d.precise)}</dd>
            <dt>Index on disk</dt>
            <dd>{bytes(d.index_bytes)}</dd>
            <dt>Indexed</dt>
            <dd>{d.indexed_at ? ago(d.indexed_at) : "Not yet"}</dd>
            <dt>Languages</dt>
            <dd>
              {d.languages.length
                ? d.languages.map((l) => `${langName(l.lang)} (${l.files.toLocaleString()})`).join(", ")
                : "None indexed"}
            </dd>
          </dl>
          <h3 className="cx-rel-head">Sub-projects</h3>
          {d.subprojects.length === 0 ? (
            <p className="cx-faint">None found: no pyproject, package.json, tsconfig or CMake project.</p>
          ) : (
            <ul className="cx-rel-list" aria-label="Sub-projects">
              {d.subprojects.map((p) => (
                <li key={`${p.root}:${p.kind}`} className="cx-ws-sub">
                  <span className="cx-mono">{p.root === "." ? "(root)" : p.root}</span>
                  <span className="cx-faint">
                    {p.kind}
                    {p.langs.length ? ` · ${p.langs.map(langName).join(", ")}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <div className="cx-actions">
        <Button
          className="cx-button"
          isDisabled={isOpen}
          onPress={() => {
            choose(ws.id);
            navigate({ to: "/explorer" });
          }}
        >
          {isOpen ? "Open now" : "Open"}
        </Button>
        <Button className="cx-button" isDisabled={reindex.isPending} onPress={() => reindex.mutate()}>
          Re-index
        </Button>
        <Button className="cx-button" onPress={() => setConfirm(true)}>
          Remove
        </Button>
      </div>
      {reindex.isSuccess && <p className="cx-faint">Re-indexing. Jobs shows its progress.</p>}
      {reindex.isError && <p className="cx-empty">Could not start re-indexing. {reindex.error.message}</p>}
      {confirm && (
        <section className="cx-ws-remove" aria-label="Remove this workspace">
          <p>
            Removing a workspace closes it and deletes its index. Its notes, test runs and settings stay, and come back
            if the folder is added again.
          </p>
          <label className="cx-ws-check">
            <input type="checkbox" checked={purge} onChange={(e) => setPurge(e.target.checked)} />
            Also delete its notes, test runs and settings
          </label>
          <div className="cx-actions">
            <Button className="cx-button" isDisabled={remove.isPending} onPress={() => remove.mutate()}>
              {purge ? "Remove and delete everything" : "Remove"}
            </Button>
            <Button className="cx-button cx-ghost" onPress={() => setConfirm(false)}>
              Cancel
            </Button>
          </div>
          {remove.isError && (
            <p className="cx-empty" role="alert">
              Could not remove it. {remove.error.message}
            </p>
          )}
        </section>
      )}
    </div>
  );
}
