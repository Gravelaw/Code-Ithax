import { openEventStream, type ServerEvent, type SocketLike, type StreamStatus } from "@codeithax/api-client";
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { create } from "zustand";

export type WatchState = "off" | "watching" | "polling" | "stopped";
export type Job = { id: string; type: string; startedBy?: string; progress?: number; detail?: string };

type Live = {
  status: StreamStatus;
  /** From watch.state events; until one arrives, the workspace's own `watch` field applies. */
  watch?: { state: WatchState; reason?: string };
  jobs: Record<string, Job>;
};

export const useLive = create<Live>(() => ({ status: "connecting", jobs: {} }));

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
    useLive.setState({ watch: { state: d.state as WatchState, reason: (d.reason as string | null) ?? undefined } });
    void client.invalidateQueries({ queryKey: ["workspaces"] });
  } else if (ev.type.startsWith("job.")) {
    const id = String(d.id ?? "");
    if (!id) return;
    useLive.setState((s) => {
      const jobs = { ...s.jobs };
      if (ENDED.has(ev.type)) delete jobs[id];
      else {
        const prev = jobs[id] ?? { id, type: String(d.type ?? "job") };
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

/** Keeps the event stream open while the app is signed in. */
export function useLiveEvents(enabled: boolean, connect?: (url: string) => SocketLike): void {
  const client = useQueryClient();
  useEffect(() => {
    if (!enabled) return;
    const stream = openEventStream({
      ...(connect ? { connect, url: "ws://test/api/v1/events" } : {}),
      onEvent: (ev) => applyEvent(client, ev),
      onResync: () => void client.invalidateQueries(),
      onStatus: (status) => useLive.setState({ status }),
    });
    return () => stream.close();
  }, [enabled, client, connect]);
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
