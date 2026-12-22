import { ApiError } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { Button, ProgressBar } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspaceLive } from "../live.ts";
import { useWorkspace } from "../workspace.ts";
import "./jobs.css";
import { Panes } from "./Panes.tsx";
import { When } from "./time.tsx";

const route = getRouteApi("/jobs");

/** A job as `GET /jobs` lists it (the store's job row). */
export type JobRow = {
  id: string;
  type: string;
  state: string;
  progress: number;
  detail: string | null;
  started_by: string;
  created_at: string;
  finished_at: string | null;
  result: Record<string, unknown> | null;
  attempt: number;
};

const NAMES: Record<string, string> = {
  index: "Index",
  precise: "Jedi check",
  "tests.discover": "Test discovery",
  "tests.run": "Test run",
  "tests.coverage": "Coverage run",
  "history.walk": "History read",
  "blocks.run": "Block run",
};

/** A job type in words, and the type itself for one the app does not name. */
export const jobName = (type: string): string => NAMES[type] ?? type;

const ACTIVE = ["queued", "running"];
const TONE: Record<string, string> = { done: "pass", failed: "fail" };
const STATE: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

/** How long a job took, from its start to its end, in words. */
export function took(job: Pick<JobRow, "created_at" | "finished_at">): string {
  if (!job.finished_at) return "";
  const ms = Date.parse(job.finished_at) - Date.parse(job.created_at);
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`;
}

/** The jobs of the open workspace (Screens.md "Jobs"; spec: Jobs): what is queued or running, with its
 * progress and Stop; those that ended among the 50 newest (`GET /jobs` lists the 50 newest of any state); and in the inspector the selected job's
 * result, its error, and Retry for one that failed or was cancelled (ADR-62). `?job=<id>` selects one.
 * Read again every second while a job runs here, and when one ends. */
export function JobsScreen() {
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const api = useApi();
  const navigate = useNavigate();
  const selected = route.useSearch().job;
  const live = useWorkspaceLive(workspace);
  const jobs = useQuery({
    queryKey: ["jobs", ws],
    enabled: Boolean(ws),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/jobs", { params: { path: { ws } } })).data) as unknown as JobRow[],
    refetchInterval: (q) =>
      live.jobs.length > 0 || (q.state.data ?? []).some((j) => ACTIVE.includes(j.state)) ? 1000 : false,
  });
  const client = useQueryClient();
  const stop = useMutation({
    mutationFn: async (id: string) =>
      must((await api.POST("/api/v1/ws/{ws}/jobs/{job_id}/cancel", { params: { path: { ws, job_id: id } } })).data),
    onSettled: () => client.invalidateQueries({ queryKey: ["jobs", ws] }),
  });
  const all = jobs.data ?? [];
  const active = all.filter((j) => ACTIVE.includes(j.state));
  const ended = all.filter((j) => !ACTIVE.includes(j.state));
  const chosen = all.find((j) => j.id === selected);
  const open = (id: string) => navigate({ to: "/jobs", resetScroll: false, search: { job: id } });
  return (
    <Panes
      picked={selected}
      title="Jobs"
      meta={jobs.data ? `${active.length} running · ${ended.length} ended` : undefined}
      inspector={
        selected ? (
          chosen ? (
            <JobDetails key={chosen.id} ws={ws} job={chosen} onOpen={open} />
          ) : jobs.data ? (
            <p className="cx-empty">This job is not among the 50 newest jobs.</p>
          ) : null
        ) : (
          <p className="cx-faint">Select a job to see its result.</p>
        )
      }
    >
      {jobs.isError && <p className="cx-empty">Could not load the jobs. {jobs.error.message}</p>}
      <section aria-label="Running jobs" className="cx-jobs-running">
        <h2 className="cx-rel-head">Running</h2>
        {jobs.data && active.length === 0 && <p className="cx-faint">Nothing is running.</p>}
        {stop.isError && <p className="cx-empty">Could not stop the job. {stop.error.message}</p>}
        <ul className="cx-rel-list">
          {active.map((j) => (
            <li key={j.id} className="cx-job-running">
              <ProgressBar
                className="cx-progress"
                aria-label={`${jobName(j.type)} progress`}
                value={j.progress * 100}
                isIndeterminate={j.state === "queued"}
              >
                {({ valueText }) => (
                  <>
                    <span className="cx-progress-meta">
                      <Button className="cx-link" onPress={() => open(j.id)}>
                        {jobName(j.type)}
                      </Button>
                      <span>{j.state === "queued" ? "Queued" : valueText}</span>
                    </span>
                    <span className="cx-progress-track">
                      <span className="cx-progress-fill" style={{ width: `${Math.round(j.progress * 100)}%` }} />
                    </span>
                  </>
                )}
              </ProgressBar>
              {j.detail && <p className="cx-faint">{j.detail}</p>}
              <Button
                className="cx-button"
                aria-label={`Stop the ${jobName(j.type).toLowerCase()}`}
                isDisabled={stop.isPending}
                onPress={() => stop.mutate(j.id)}
              >
                Stop
              </Button>
            </li>
          ))}
        </ul>
      </section>
      <section aria-label="Ended jobs">
        <h2 className="cx-rel-head">Ended</h2>
        {jobs.data && ended.length === 0 && <p className="cx-faint">No job has ended yet.</p>}
        {ended.length > 0 && (
          <table className="cx-table" aria-label="Ended jobs">
            <thead>
              <tr>
                <th>Job</th>
                <th>State</th>
                <th>Started by</th>
                <th className="cx-num">Attempt</th>
                <th>Started</th>
                <th className="cx-num">Took</th>
              </tr>
            </thead>
            <tbody>
              {ended.map((j) => (
                <tr key={j.id} aria-current={j.id === selected ? "true" : undefined}>
                  <td>
                    <Button className="cx-link" onPress={() => open(j.id)}>
                      {jobName(j.type)}
                    </Button>
                  </td>
                  <td>
                    <span className={`cx-dot cx-dot-${TONE[j.state] ?? "neutral"}`} aria-hidden="true" />{" "}
                    {STATE[j.state] ?? j.state}
                  </td>
                  <td>{j.started_by}</td>
                  <td className="cx-num">{j.attempt}</td>
                  <td>
                    <When iso={j.created_at} />
                  </td>
                  <td className="cx-num">{took(j)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </Panes>
  );
}

/** One job in the inspector: its type, state, times, attempt and detail; its error; the job it retried or
 * that retried it; Retry while it can be retried; and its result as JSON. */
function JobDetails({ ws, job, onOpen }: { ws: string; job: JobRow; onOpen: (id: string) => void }) {
  const api = useApi();
  const client = useQueryClient();
  const result = job.result ?? {};
  const retriedBy = typeof result.retried_by === "string" ? result.retried_by : undefined;
  const error = job.state === "failed" && result.error !== undefined ? String(result.error) : undefined;
  const retry = useMutation({
    mutationFn: async () =>
      must((await api.POST("/api/v1/ws/{ws}/jobs/{job_id}/retry", { params: { path: { ws, job_id: job.id } } })).data),
    onSuccess: (data) => {
      onOpen(data.job_id);
      return client.invalidateQueries({ queryKey: ["jobs", ws] });
    },
  });
  // What is left of the result once the error and the retry link are said in words.
  const { error: _e, retried_by: _r, ...rest } = result;
  return (
    <section aria-label={`Job ${jobName(job.type)}`}>
      <h2 className="cx-rel-head">{jobName(job.type)}</h2>
      <dl className="cx-job-facts">
        <dt>State</dt>
        <dd>{STATE[job.state] ?? job.state}</dd>
        <dt>Started</dt>
        <dd>
          <When iso={job.created_at} /> by {job.started_by}
        </dd>
        {job.finished_at && (
          <>
            <dt>Ended</dt>
            <dd>
              <When iso={job.finished_at} /> ({took(job)})
            </dd>
          </>
        )}
        <dt>Attempt</dt>
        <dd>{job.attempt}</dd>
        <dt>Job id</dt>
        <dd className="cx-mono">{job.id}</dd>
      </dl>
      {job.detail && <p className="cx-faint">{job.detail}</p>}
      {error && (
        <p className="cx-empty" role="alert">
          {error}
        </p>
      )}
      {retriedBy && (
        <p>
          Retried as{" "}
          <Button className="cx-link" onPress={() => onOpen(retriedBy)}>
            attempt {job.attempt + 1}
          </Button>
          .
        </p>
      )}
      {(job.state === "failed" || job.state === "cancelled") && !retriedBy && (
        <Button className="cx-button" isDisabled={retry.isPending} onPress={() => retry.mutate()}>
          Retry
        </Button>
      )}
      {retry.isError && (
        <p className="cx-empty">
          {retry.error instanceof ApiError && retry.error.problem.status === 409
            ? "This job was retried already, or a job of its kind is running: try again when it ends."
            : `Could not retry the job. ${retry.error.message}`}
        </p>
      )}
      {Object.keys(rest).length > 0 && (
        <figure className="cx-run-figure" aria-label="Result">
          <pre className="cx-run-out cx-mono">{JSON.stringify(rest, null, 2)}</pre>
        </figure>
      )}
    </section>
  );
}
