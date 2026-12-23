import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { must, useApi } from "../api.tsx";
import { dropPolled, polledJob } from "../live.ts";
import { all, type QueryName } from "../queries.ts";
import { type End, starting, tell } from "../said.ts";
import { untrustedCommand } from "./TrustNotice.tsx";

const ENDED = ["done", "failed", "cancelled"];
type JobState = {
  type?: string;
  state: string;
  progress?: number;
  detail?: string | null;
  result?: Record<string, unknown> | null;
};

let begun = 0;

/** Starts a workspace job and follows it by polling, so it works without the event stream too. The view shows
 * `error` with `role="alert"`; `says` holds for the other ends that it says in a status of its own, which are then
 * not said a second time (`Announcer`). */
export function useJobRun(
  ws: string,
  start: () => Promise<unknown>,
  what: string,
  refresh: QueryName[] = ["files"],
  onStarted?: (job: string) => void,
  says?: (end: End) => boolean,
) {
  const api = useApi();
  const client = useQueryClient();
  // Each start gets its own run number, so a reused job id never reads an old cached state.
  const [run, setRun] = useState<{ job: string; n: number }>();
  // Its place among every start on this page: the latest is the one to show where several share a line.
  const [order, setOrder] = useState(0);
  const own = useRef(says);
  own.current = says;
  // What this view says of its job's end, from the moment the id is known until it goes or starts another.
  const untell = useRef<() => void>(undefined);
  const mounted = useRef(true);
  // The job polled now, until its end was read: a later read of an ended job is no news.
  const polled = useRef<string>(undefined);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      untell.current?.();
      if (polled.current) dropPolled(polled.current);
    };
  }, []);
  const follow = async <T>(request: () => Promise<T>): Promise<T> => {
    setOrder(++begun);
    const settled = starting();
    try {
      const answer = await request();
      untell.current?.();
      untell.current = mounted.current
        ? tell((answer as { job_id: string }).job_id, (end) => end.state === "failed" || Boolean(own.current?.(end)))
        : undefined;
      polled.current = (answer as { job_id: string }).job_id;
      return answer;
    } finally {
      settled();
    }
  };
  const begin = useMutation({
    mutationFn: () => follow(start),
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
      if (mounted.current && run && polled.current === run.job) {
        polledJob(client, ws, run.job, data);
        if (ENDED.includes(data.state)) polled.current = undefined;
      }
      // What the job changed is read again once it ends.
      if (ENDED.includes(data.state)) await Promise.all(refresh.map((key) => client.invalidateQueries(all(key, ws))));
      return data;
    },
  });
  // A job whose state cannot be read any more does not go on as running.
  const lost = state.isError;
  useEffect(() => {
    if (lost && polled.current) dropPolled(polled.current);
  }, [lost]);
  // Retry (POST /jobs/{id}/retry): the ended job again, with what it was started with, followed as a new run.
  const again = useMutation({
    mutationFn: (job: string) =>
      follow(async () =>
        must((await api.POST("/api/v1/ws/{ws}/jobs/{job_id}/retry", { params: { path: { ws, job_id: job } } })).data),
      ),
    onSuccess: (data) => setRun((r) => ({ job: data.job_id, n: (r?.n ?? 0) + 1 })),
  });
  const running =
    begin.isPending ||
    again.isPending ||
    (Boolean(run) && !state.isError && !ENDED.includes(String(state.data?.state)));
  const failed = state.data?.state === "failed" ? state.data.result?.error : undefined;
  const error = begin.isError
    ? `Could not start the ${what}. ${begin.error.message}`
    : again.isError
      ? again.error instanceof ApiError && again.error.problem.status === 409
        ? `This ${what} was retried already or has not ended.`
        : `Could not retry the ${what}. ${again.error.message}`
      : state.isError
        ? `Lost track of the ${what} job. ${state.error.message} Reload to see the latest status.`
        : state.data?.state === "failed"
          ? `The ${what} failed${failed ? `: ${String(failed)}` : ""}. See Jobs for its result.`
          : undefined;
  // A failed or cancelled job of the current start can be tried again, once (the server refuses a second).
  const retryable =
    !running && !begin.isError && !again.isError && ["failed", "cancelled"].includes(String(state.data?.state));
  // The job of the current start only: none while a new start waits for its job id.
  return {
    run: () => {
      again.reset();
      begin.mutate();
    },
    retry: retryable && run ? () => again.mutate(run.job) : undefined,
    what,
    order,
    running,
    error,
    /** The `codeithax trust` command, when the start was refused because the workspace is not trusted. */
    untrusted: begin.isError ? untrustedCommand(begin.error) : undefined,
    job: running ? undefined : state.data,
    id: begin.isPending || again.isPending ? undefined : run?.job,
  };
}
