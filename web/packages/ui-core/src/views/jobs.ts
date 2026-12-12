import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { must, useApi } from "../api.tsx";

const ENDED = ["done", "failed", "cancelled"];
type JobState = { state: string; progress?: number; detail?: string | null; result?: Record<string, unknown> | null };

/** Starts a workspace job and follows it by polling, so it works without the event stream too. */
export function useJobRun(
  ws: string,
  start: () => Promise<unknown>,
  what: string,
  refresh: string[] = ["files"],
  onStarted?: (job: string) => void,
) {
  const api = useApi();
  const client = useQueryClient();
  // Each start gets its own run number, so a reused job id never reads an old cached state.
  const [run, setRun] = useState<{ job: string; n: number }>();
  const begin = useMutation({
    mutationFn: start,
    onSuccess: (data) => {
      const job = (data as { job_id: string }).job_id;
      setRun((r) => ({ job, n: (r?.n ?? 0) + 1 }));
      onStarted?.(job);
    },
  });
  const state = useQuery({
    queryKey: ["job", ws, run?.job, run?.n],
    enabled: Boolean(run),
    refetchInterval: (q) => (q.state.status === "error" || ENDED.includes(String(q.state.data?.state)) ? false : 500),
    queryFn: async () => {
      const res = await api.GET("/api/v1/ws/{ws}/jobs/{job_id}", { params: { path: { ws, job_id: run?.job ?? "" } } });
      const data = must(res.data) as JobState;
      // What the job changed is read again once it ends.
      if (ENDED.includes(data.state))
        await Promise.all(refresh.map((key) => client.invalidateQueries({ queryKey: [key] })));
      return data;
    },
  });
  const running = begin.isPending || (Boolean(run) && !state.isError && !ENDED.includes(String(state.data?.state)));
  const failed = state.data?.state === "failed" ? state.data.result?.error : undefined;
  const error = begin.isError
    ? `Could not start the ${what}. ${begin.error.message}`
    : state.isError
      ? `Lost track of the ${what} job. ${state.error.message} Reload to see the latest status.`
      : state.data?.state === "failed"
        ? `The ${what} failed${failed ? `: ${String(failed)}` : ""}. See Jobs for its log.`
        : undefined;
  // The job of the current start only: none while a new start waits for its job id.
  return {
    run: () => begin.mutate(),
    running,
    error,
    job: running ? undefined : state.data,
    id: begin.isPending ? undefined : run?.job,
  };
}
