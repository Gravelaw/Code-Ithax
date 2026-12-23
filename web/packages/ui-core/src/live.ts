import {
  type ApiClient,
  openEventStream,
  type ServerEvent,
  type SocketLike,
  type StreamStatus,
} from "@codeithax/api-client";
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { create } from "zustand";
import type { TestRow } from "./model.ts";
import { all, outdated } from "./queries.ts";
import { type End, sayEnd } from "./said.ts";
import { num } from "./views/words.ts";

export type WatchState = "off" | "watching" | "polling" | "stopped";
export type Job = {
  id: string;
  workspace: string;
  type: string;
  startedBy?: string;
  progress?: number;
  detail?: string;
};
type Watch = { state: WatchState; reason?: string };

type Live = {
  status: StreamStatus;
  /** By workspace, from watch.state events; until one arrives, the workspace's `watch` field applies. */
  watch: Record<string, Watch>;
  /** Running jobs by id; each knows its workspace. */
  jobs: Record<string, Job>;
};

export const useLive = create<Live>(() => ({ status: "connecting", watch: {}, jobs: {} }));

/** The open workspace's watcher state and running jobs. */
export function useWorkspaceLive(workspace?: { id: string; watch: WatchState }) {
  const live = useLive();
  const id = workspace?.id;
  return {
    status: live.status,
    watch: (id && live.watch[id]) || (workspace ? { state: workspace.watch } : undefined),
    jobs: Object.values(live.jobs).filter((j) => j.workspace === id),
  };
}

/** The running job of one type in a workspace, from the event stream. */
export function useLiveJob(workspace: string, type: string): Job | undefined {
  return useLive((s) => Object.values(s.jobs).find((j) => j.workspace === workspace && j.type === type));
}

const VERB: Record<string, string> = {
  index: "Indexing",
  precise: "Checking calls with Jedi",
  pyright: "Checking calls with Pyright",
  lsp: "Checking calls with a language server",
  scip: "Checking calls with SCIP indexers",
  summary: "Writing a summary",
  explain: "Explaining an error",
  "hypothesis.check": "Checking a suggested cause",
  suggest_calls: "Asking the model where calls go",
  "blocks.run": "Running the code",
  "tests.discover": "Finding tests",
  "tests.run": "Running tests",
  "tests.coverage": "Measuring coverage",
  "history.walk": "Reading the git history",
};

/** One phrase for a running job: what it does, how far it is, and why it started. */
export function jobWords(job: Job): string {
  const verb = VERB[job.type] ?? (job.type ? `Running ${job.type}` : "Running a job");
  const pct = typeof job.progress === "number" ? ` ${Math.round(job.progress * 100)}%` : "";
  // The watcher starts an index pass itself; every pass, the first one too, starts the check that follows it.
  const why = job.type === "index" ? " because files changed" : " after indexing";
  return `${verb}${pct}${job.startedBy === "system" ? why : ""}`;
}

/** How a job ended, said aloud (`Announcer`): the line that showed it running is gone then. */
export function endWords(type: string, end: string, result?: unknown): string {
  const verb = VERB[type] ?? (type ? `Running ${type}` : "The job");
  if (end === "job.failed") return `${verb}: failed`;
  if (end === "job.cancelled") return `${verb}: stopped`;
  const counts = type === "tests.run" ? (result as { counts?: Record<string, number> } | null)?.counts : undefined;
  const parts = Object.entries(counts ?? {})
    .filter(([, n]) => n > 0)
    .map(([state, n]) => `${num(n)} ${state === "error" ? "with an error" : state}`);
  return `${verb}: finished${parts.length ? `, ${parts.join(", ")}` : ""}`;
}

// Job ids with events since each job-list request went out: those events are newer than its answer.
const touchedSince = new Set<Set<string>>();

/** Replaces the job list with what the server says is queued or running (on connect, on resync, and
 * when an event names a job the list does not know). */
async function loadJobs(api: ApiClient, workspace: string, seen: string[] = []): Promise<void> {
  const touched = new Set(seen);
  touchedSince.add(touched);
  const res = await api
    .GET("/api/v1/ws/{ws}/jobs", { params: { path: { ws: workspace } } })
    .finally(() => touchedSince.delete(touched));
  if (!res.data) throw new Error("could not load the job list");
  const rows = (res.data ?? []) as {
    id: string;
    type: string;
    state: string;
    progress: number;
    detail: string | null;
    started_by: string;
  }[];
  const jobs: Record<string, Job> = {};
  for (const r of rows.filter((r) => r.state === "queued" || r.state === "running")) {
    jobs[r.id] = {
      id: r.id,
      workspace,
      type: r.type,
      startedBy: r.started_by,
      progress: r.progress,
      ...(r.detail ? { detail: r.detail } : {}),
    };
  }
  useLive.setState((s) => {
    // A job with events since the request keeps what the events said (it may have ended meanwhile);
    // the list only fills in what the events left out, such as the type of a job first seen mid-run.
    for (const id of touched) {
      const seen = s.jobs[id];
      if (seen) jobs[id] = { ...jobs[id], ...seen, type: seen.type || jobs[id]?.type || "" };
      else delete jobs[id];
    }
    return {
      jobs: { ...Object.fromEntries(Object.entries(s.jobs).filter(([, j]) => j.workspace !== workspace)), ...jobs },
    };
  });
}

/** After a failed reload, drops a job still known only by its id, so the next event for it asks again. */
export function forgetUntyped(id: string): void {
  useLive.setState((s) => {
    if (s.jobs[id]?.type !== "") return s;
    const { [id]: _gone, ...jobs } = s.jobs;
    return { jobs };
  });
}

const ENDED = new Set(["job.done", "job.failed", "job.cancelled"]);

/** What each server event means for cached data and the live store. `unknownJob` is told when an
 * event names a job the store has not seen and does not say its type. `here` is the workspace on screen. */
export function applyEvent(
  client: QueryClient,
  ev: ServerEvent,
  unknownJob?: (workspace: string, id: string) => void,
  here: string | undefined = ev.workspace ?? undefined,
): void {
  const ws = ev.workspace ?? undefined;
  const d = ev.data;
  if (ev.type === "index.updated") {
    const paths = Array.isArray(d.paths) ? (d.paths as string[]) : undefined;
    if (paths) {
      for (const p of paths) {
        void client.invalidateQueries({ queryKey: ["outline", ws, p] });
        void client.invalidateQueries({ queryKey: ["source", ws, p] });
      }
    } else {
      void client.invalidateQueries({ queryKey: ["outline", ws] });
      void client.invalidateQueries({ queryKey: ["source", ws] });
    }
    // Every view of edges too, whether or not a precise check follows this pass.
    for (const name of outdated("edges", "index")) void client.invalidateQueries(all(name, ws));
  } else if (ev.type === "bookmark.anchor_changed") {
    // A bookmark followed its code or lost it (ADPT-08).
    if (ws) void client.invalidateQueries({ queryKey: ["bookmarks", ws] });
  } else if (ev.type === "node_style.changed") {
    // A label, colour or tooltip changed, here or from another client (ADPT-07).
    if (ws) void client.invalidateQueries({ queryKey: ["node-styles", ws] });
  } else if (ev.type === "view.changed") {
    // A named view was saved or deleted, here or from another client (VIEW-09).
    if (ws) void client.invalidateQueries({ queryKey: ["views", ws] });
  } else if (ev.type === "rules.changed") {
    // A folder rule was added or deleted, here or from another client (STATS-10).
    if (ws) void client.invalidateQueries({ queryKey: ["stats-health", ws] });
  } else if (ev.type.startsWith("note.")) {
    // A note moved with its code, came from a pulled file or was deleted there (NOTE-02, NOTE-04).
    if (ws) void client.invalidateQueries({ queryKey: ["notes", ws] });
  } else if (ev.type === "watch.state") {
    if (!ws) return;
    const watch: Watch = { state: d.state as WatchState, ...(d.reason ? { reason: String(d.reason) } : {}) };
    useLive.setState((s) => ({ watch: { ...s.watch, [ws]: watch } }));
    void client.invalidateQueries({ queryKey: ["workspaces"] });
  } else if (ev.type === "summary.updated") {
    // An agent saved a draft, or one was accepted or discarded here or in another window (DOC-03).
    if (!ws) return;
    void client.invalidateQueries({ queryKey: ["summaries", ws] });
    for (const id of Array.isArray(d.summaries) ? d.summaries : [])
      void client.invalidateQueries({ queryKey: ["summary", ws, String(id)] });
  } else if (ev.type === "error.traced") {
    // An error was traced here, by an agent or from a test: the list and that error read again (TRACE-10).
    if (!ws) return;
    void client.invalidateQueries({ queryKey: ["errors", ws] });
    if (d.error) {
      void client.invalidateQueries({ queryKey: ["error", ws, String(d.error)] });
      void client.invalidateQueries({ queryKey: ["error-suspects", ws, String(d.error)] });
      void client.invalidateQueries({ queryKey: ["error-graph", ws, String(d.error)] });
    }
  } else if (ev.type === "error.explained") {
    // The model's guesses about an error's cause came back (TRACE-06).
    if (ws && d.error) void client.invalidateQueries({ queryKey: ["error-hypotheses", ws, String(d.error)] });
  } else if (ev.type === "hypothesis.checked") {
    // A check confirmed or ruled out a suggested cause, or told nothing (TRACE-06, ADR-77).
    if (ws && d.error) void client.invalidateQueries({ queryKey: ["error-hypotheses", ws, String(d.error)] });
  } else if (ev.type === "calls.suggested") {
    // The model's picks for a symbol's unsure calls came back (TRACE-09); edges are unchanged.
    if (ws && d.symbol) void client.invalidateQueries({ queryKey: ["call-suggestions", ws, String(d.symbol)] });
  } else if (ev.type === "approval.requested" || ev.type === "approval.decided") {
    // An agent asked to run tests, or a request was answered: the prompt reads the pending list again.
    if (ws) void client.invalidateQueries({ queryKey: ["approvals", ws] });
  } else if (ev.type === "tests.result") {
    // A test finished: its row shows the result at once; the job's end reloads the list with the message.
    const id = String(d.test_id ?? "");
    if (!id || !ws) return;
    // Only lists of rows: another query under this prefix holds something else, and is left alone.
    client.setQueriesData<TestRow[]>({ queryKey: ["tests", ws] }, (rows) =>
      !Array.isArray(rows)
        ? rows
        : rows.map((t) =>
            t.id === id
              ? {
                  ...t,
                  last_status: d.status as TestRow["last_status"],
                  last_duration_ms: typeof d.duration_ms === "number" ? d.duration_ms : t.last_duration_ms,
                  last_run_at: new Date().toISOString(),
                  // The event carries no message: an older one would read as this run's until the reload.
                  last_message: null,
                }
              : t,
          ),
    );
  } else if (ev.type.startsWith("job.")) {
    const id = String(d.id ?? "");
    if (!id || !ws) return;
    for (const t of touchedSince) t.add(id);
    const unknown = !ENDED.has(ev.type) && !d.type && !useLive.getState().jobs[id];
    const known = useLive.getState().jobs[id];
    const type = d.type ? String(d.type) : (known?.type ?? "");
    // Only what the person started here: not the server's own (after a save, for one), an agent's, one whose start
    // this page does not know, nor one of another workspace, whose result would sound like this one's. A view that
    // shows the end in a status or an alert of its own says it itself.
    if (ENDED.has(ev.type) && known?.startedBy === "user" && ws === here && !endedInPoll.has(id)) {
      const end = { state: ev.type.slice("job.".length), result: d.result as End["result"] };
      sayEnd(id, end, endWords(type, ev.type, d.result));
    }
    useLive.setState((s) => {
      const jobs = { ...s.jobs };
      if (ENDED.has(ev.type)) delete jobs[id];
      else {
        const prev = jobs[id] ?? { id, workspace: ws, type: "" };
        jobs[id] = {
          ...prev,
          ...(d.type ? { type: String(d.type) } : {}),
          ...(d.started_by ? { startedBy: String(d.started_by) } : {}),
          ...(typeof d.progress === "number" ? { progress: d.progress } : {}),
          ...(d.detail ? { detail: String(d.detail) } : {}),
        };
      }
      return { jobs };
    });
    if (unknown) unknownJob?.(ws, id);
    if (ENDED.has(ev.type)) for (const name of outdated("job")) void client.invalidateQueries(all(name, ws));
    // The Overview's "No test" marks follow discovery and coverage; its other graphs do not (VIEW-07).
    if (ENDED.has(ev.type) && type.startsWith("tests."))
      void client.invalidateQueries({ queryKey: ["modules", ws], predicate: (q) => q.queryKey.at(-1) === "untested" });
    // A precise check confirms, disputes or rebinds edges: every view of edges reads again, wherever
    // the check was started and whether or not the view that started it is still open (IDX-07).
    if (ENDED.has(ev.type) && EDGE_JOBS.has(type))
      for (const name of outdated("edges")) void client.invalidateQueries(all(name, ws));
    // A summary job saved a draft to review (DOC-01).
    if (ENDED.has(ev.type) && type === "summary") void client.invalidateQueries({ queryKey: ["summaries", ws] });
    if (ENDED.has(ev.type) && type === "suggest_calls")
      void client.invalidateQueries({ queryKey: ["call-suggestions", ws] });
    if (ENDED.has(ev.type) && (type === "explain" || type === "hypothesis.check"))
      void client.invalidateQueries({ queryKey: ["error-hypotheses", ws] });
  }
}

/** Jobs whose end a poll said: the event stream replays, once it is back, what it missed. */
export const endedInPoll = new Set<string>();

/** What a poll read of a job this page started, for a page with no event stream: JupyterLab's panel never has one,
 * and elsewhere it can be down. The running job shows and its end is said as an event would have it. */
export function polledJob(
  client: QueryClient,
  workspace: string,
  id: string,
  job: { type?: string; state: string; progress?: number; detail?: string | null; result?: unknown },
): void {
  if (useLive.getState().status === "live") return;
  const send = (type: string, data: object) =>
    applyEvent(client, { seq: 0, at: "", type, workspace, data: { id, type: job.type, ...data } });
  send("job.progress", { started_by: "user", progress: job.progress, detail: job.detail });
  if (!ENDED.has(`job.${job.state}`)) return;
  send(`job.${job.state}`, { result: job.result });
  endedInPoll.add(id);
}

/** Drops a job that nothing follows any more, where no event stream would say that it ended. */
export function dropPolled(id: string): void {
  if (useLive.getState().status === "live") return;
  useLive.setState((s) => {
    const { [id]: _gone, ...jobs } = s.jobs;
    return { jobs };
  });
}

/** The checks that confirm, dispute or rebind edges. */
const EDGE_JOBS = new Set(["precise", "pyright", "scip", "lsp"]);
/** Keeps the event stream open while the app is signed in. On connect and on resync the job list
 * is reloaded and old watcher states dropped, since events may have been missed (ADR-19). */
export function useLiveEvents(
  api: ApiClient,
  workspace: string | undefined,
  enabled: boolean,
  connect?: (url: string) => SocketLike,
): void {
  const client = useQueryClient();
  // The stream stays open across workspace changes; refreshes read the current one from here.
  const current = useRef(workspace);
  current.current = workspace;
  useEffect(() => {
    if (workspace && useLive.getState().status === "live") void loadJobs(api, workspace).catch(() => undefined);
  }, [api, workspace]);
  useEffect(() => {
    if (!enabled) return;
    const refresh = () => {
      useLive.setState({ watch: {} });
      const ws = current.current;
      if (ws) void loadJobs(api, ws).catch(() => undefined);
    };
    const stream = openEventStream({
      ...(connect ? { connect } : {}),
      onEvent: (ev) =>
        applyEvent(
          client,
          ev,
          (w, id) => void loadJobs(api, w, [id]).catch(() => forgetUntyped(id)),
          // Before the workspaces are read there is none on screen, and nothing to say.
          current.current ?? "",
        ),
      onResync: () => {
        refresh();
        void client.invalidateQueries();
      },
      onStatus: (status) => {
        useLive.setState({ status });
        if (status === "live") refresh();
      },
    });
    return () => stream.close();
  }, [api, enabled, client, connect]);
}

/** One sentence for the watcher state, shown in the status line and on Index status. */
export function watchWords(state: WatchState | undefined, reason?: string): string {
  switch (state) {
    case "watching":
      return "Watching for changes";
    case "polling":
      return "Checking for changes every second (the system refused file watches)";
    case "stopped":
      return `Not watching: saved files are not re-indexed${reason ? ` (${reason})` : ""}`;
    case "off":
      return "Not watching for changes";
    default:
      return "";
  }
}
