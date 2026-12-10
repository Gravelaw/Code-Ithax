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

/** Replaces the job list with what the server says is queued or running (on connect and resync). */
async function loadJobs(api: ApiClient, workspace: string): Promise<void> {
  const res = await api.GET("/api/v1/ws/{ws}/jobs", { params: { path: { ws: workspace } } });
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
  useLive.setState((s) => ({
    jobs: { ...Object.fromEntries(Object.entries(s.jobs).filter(([, j]) => j.workspace !== workspace)), ...jobs },
  }));
}

const ENDED = new Set(["job.done", "job.failed", "job.cancelled"]);

/** What each server event means for cached data and the live store. */
export function applyEvent(client: QueryClient, ev: ServerEvent): void {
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
    for (const key of ["files", "symbol", "search", "workspaces"]) void client.invalidateQueries({ queryKey: [key] });
  } else if (ev.type === "watch.state") {
    if (!ws) return;
    const watch: Watch = { state: d.state as WatchState, ...(d.reason ? { reason: String(d.reason) } : {}) };
    useLive.setState((s) => ({ watch: { ...s.watch, [ws]: watch } }));
    void client.invalidateQueries({ queryKey: ["workspaces"] });
  } else if (ev.type.startsWith("job.")) {
    const id = String(d.id ?? "");
    if (!id || !ws) return;
    useLive.setState((s) => {
      const jobs = { ...s.jobs };
      if (ENDED.has(ev.type)) delete jobs[id];
      else {
        const prev = jobs[id] ?? { id, workspace: ws, type: String(d.type ?? "job") };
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
    if (ENDED.has(ev.type)) void client.invalidateQueries({ queryKey: ["files"] });
  }
}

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
      onEvent: (ev) => applyEvent(client, ev),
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
