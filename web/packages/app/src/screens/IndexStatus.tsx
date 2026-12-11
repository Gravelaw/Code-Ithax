import type { components } from "@codeithax/api-client";
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  Button,
  Cell,
  Column,
  Row,
  Table,
  TableBody,
  TableHeader,
  ToggleButton,
  ToggleButtonGroup,
} from "react-aria-components";
import { must, useApi, useHello } from "../api.tsx";
import { jobWords, useLiveJob, useWorkspaceLive, watchWords } from "../live.ts";
import type { FileItem, FileStatus } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { OpenInEditor } from "./explorer/OpenInEditor.tsx";
import "./index-status.css";
import { Panes } from "./Panes.tsx";

const PAGE = 100;
const STATUSES: FileStatus[] = ["fresh", "stale", "failed", "skipped"];
const WORD: Record<FileStatus, string> = { fresh: "Fresh", stale: "Stale", failed: "Failed", skipped: "Skipped" };
const WHY: Record<FileStatus, string> = {
  fresh: "Indexed and unchanged on disk.",
  stale: "Changed or removed on disk since it was indexed. Re-index to update it.",
  failed: "The parser or indexer failed on this file.",
  skipped: "Not indexed on purpose.",
};
type Page = components["schemas"]["FileStatusOut"];

/** Status dot plus a word, never colour alone. A fresh file with parse errors reads as a warning. */
function StatusText({ file }: { file: FileItem }) {
  const warn = file.status === "fresh" && file.parse_errors > 0;
  const tone = warn
    ? "warn"
    : file.status === "fresh"
      ? "pass"
      : file.status === "skipped"
        ? "neutral"
        : file.status === "stale"
          ? "warn"
          : "fail";
  return (
    <span className="cx-status-text">
      <span className={`cx-dot cx-dot-${tone}`} aria-hidden="true" />
      {WORD[file.status]}
      {warn && ` · ${file.parse_errors} parse error${file.parse_errors === 1 ? "" : "s"}`}
    </span>
  );
}

const ENDED = ["done", "failed", "cancelled"];
type JobState = { state: string; progress?: number; detail?: string | null; result?: Record<string, unknown> | null };

/** Starts a workspace job and follows it by polling, so it works without the event stream too. */
function useJobRun(ws: string, start: () => Promise<unknown>, what: string) {
  const api = useApi();
  const client = useQueryClient();
  // Each start gets its own run number, so a reused job id never reads an old cached state.
  const [run, setRun] = useState<{ job: string; n: number }>();
  const begin = useMutation({
    mutationFn: start,
    onSuccess: (data) => setRun((r) => ({ job: (data as { job_id: string }).job_id, n: (r?.n ?? 0) + 1 })),
  });
  const state = useQuery({
    queryKey: ["job", ws, run?.job, run?.n],
    enabled: Boolean(run),
    refetchInterval: (q) => (q.state.status === "error" || ENDED.includes(String(q.state.data?.state)) ? false : 500),
    queryFn: async () => {
      const res = await api.GET("/api/v1/ws/{ws}/jobs/{job_id}", { params: { path: { ws, job_id: run?.job ?? "" } } });
      const data = must(res.data) as JobState;
      if (ENDED.includes(data.state)) await client.invalidateQueries({ queryKey: ["files"] });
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
  return { run: () => begin.mutate(), running, error, job: running ? undefined : state.data };
}

/** What a finished Jedi check did: calls and reads it confirmed, and calls it disputed (IDX-07). */
export function jediWords(done: Record<string, number>): string {
  const n = (k: string) => (typeof done[k] === "number" ? done[k] : undefined);
  const [confirmed, calls, files] = [n("confirmed"), n("calls"), n("files")];
  if (confirmed === undefined || calls === undefined || files === undefined) return "The Jedi check finished.";
  const reads = n("reads");
  const readsDone = n("confirmed_reads");
  const disputed = n("disputed") ?? 0;
  const parts = [`${confirmed} of ${calls} calls`];
  if (reads !== undefined && readsDone !== undefined && reads > 0) parts.push(`${readsDone} of ${reads} reads`);
  // Disputed calls are hidden only until the person turns on "Show disputed calls" in the Explorer.
  const tail =
    disputed > 0
      ? `; ${disputed} disputed ${disputed === 1 ? "call is" : "calls are"} hidden unless Show disputed calls is on`
      : "";
  return `Jedi confirmed ${parts.join(" and ")} in ${files} ${files === 1 ? "file" : "files"}${tail}.`;
}

function percent(p: number | undefined): string {
  return typeof p === "number" ? ` ${Math.round(p * 100)}%` : "";
}

/** Re-index, and the Jedi check of Python calls where the server offers it (IDX-07). */
function WorkspaceActions({ ws }: { ws: string }) {
  const api = useApi();
  const hello = useHello();
  const reindex = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/index", { params: { path: { ws } } })).data),
    "re-index",
  );
  const precise = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/precise", { params: { path: { ws } } })).data),
    "Jedi check",
  );
  const preciseJob = useLiveJob(ws, "precise");
  const done = precise.job?.state === "done" ? (precise.job.result as Record<string, number> | null) : undefined;
  return (
    <div className="cx-actions">
      <Button className="cx-button" onPress={reindex.run} isDisabled={reindex.running}>
        {reindex.running ? "Re-indexing the workspace" : "Re-index the workspace"}
      </Button>
      {reindex.error && (
        <p className="cx-empty" role="alert">
          {reindex.error}
        </p>
      )}
      {hello.data?.capabilities?.includes("index.precise") && (
        <>
          <p className="cx-reading">Jedi checks each Python call and marks the ones it confirms as high confidence.</p>
          <Button className="cx-button" onPress={precise.run} isDisabled={precise.running || Boolean(preciseJob)}>
            {precise.running || preciseJob
              ? `Checking calls with Jedi${percent(preciseJob?.progress)}`
              : "Check Python calls with Jedi"}
          </Button>
          {preciseJob?.detail && <p className="cx-faint">{preciseJob.detail}</p>}
          {done && (
            <p className="cx-faint" role="status">
              {jediWords(done)}
            </p>
          )}
          {precise.error && (
            <p className="cx-empty" role="alert">
              {precise.error}
            </p>
          )}
        </>
      )}
    </div>
  );
}

// The actions stay mounted while the selection changes, so a running job is not lost.
function Inspector({ ws, file }: { ws: string; file?: FileItem }) {
  return (
    <div>
      {file ? (
        <FileDetails ws={ws} file={file} />
      ) : (
        <p className="cx-empty">Select a file to see why it has its status.</p>
      )}
      <WorkspaceActions ws={ws} />
    </div>
  );
}

function FileDetails({ ws, file }: { ws: string; file: FileItem }) {
  return (
    <>
      <div className="cx-file-head">
        <h2 className="cx-file-name">{file.path}</h2>
        <OpenInEditor ws={ws} target={{ path: file.path }} />
      </div>
      <p>
        <StatusText file={file} />
      </p>
      <p className="cx-reading">
        {WHY[file.status]}
        {file.status === "fresh" &&
          file.parse_errors > 0 &&
          " The parser indexed what it could around the errors below."}
      </p>
      {file.error && <pre className="cx-code">{file.error}</pre>}
      {(file.status === "failed" || file.status === "skipped") && (
        <p className="cx-empty">Fixed it? Re-index to check. The status stays until the next index.</p>
      )}
      <dl className="cx-kv">
        <dt>Language</dt>
        <dd>{file.lang}</dd>
        <dt>Parse errors</dt>
        <dd>{file.parse_errors}</dd>
        <dt>Indexed</dt>
        <dd>{file.indexed_at}</dd>
      </dl>
    </>
  );
}

/** Per-file index status: fresh, stale, failed or skipped, with the parser error (IDX-09). */
export function IndexStatusScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const live = useWorkspaceLive(workspace);
  const watch = live.watch;
  const job = live.jobs[0];
  const ws = workspace?.id ?? "";
  const [filter, setFilter] = useState<FileStatus | "all">("all");
  const [selected, setSelected] = useState<string>();
  const pages = useInfiniteQuery({
    queryKey: ["files", ws, filter],
    enabled: Boolean(ws),
    placeholderData: keepPreviousData,
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => (last.items.length < PAGE ? undefined : all.length * PAGE),
    queryFn: async ({ pageParam }) => {
      const query = { limit: PAGE, offset: pageParam, ...(filter === "all" ? {} : { status: filter }) };
      return must((await api.GET("/api/v1/ws/{ws}/files", { params: { path: { ws }, query } })).data);
    },
  });
  const counts = pages.data?.pages[0]?.counts;
  const total = counts ? STATUSES.reduce((n, s) => n + (counts[s] ?? 0), 0) : 0;
  const shown = filter === "all" ? total : (counts?.[filter] ?? 0);
  const items = pages.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <Panes
      title="Index status"
      meta={
        counts ? (
          <>
            {`${total} files · ${counts.fresh} fresh`}
            {watch && ` · ${watchWords(watch.state, watch.reason)}`}
            {job && <span role="status">{` · ${jobWords(job)}`}</span>}
          </>
        ) : undefined
      }
      inspector={ws ? <Inspector ws={ws} file={items.find((f) => f.path === selected)} /> : null}
    >
      <ToggleButtonGroup
        aria-label="Show files"
        className="cx-segmented"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={[filter]}
        onSelectionChange={(keys) => setFilter([...keys][0] as FileStatus | "all")}
      >
        <ToggleButton id="all" className="cx-seg-item">
          All <span className="cx-faint">{total}</span>
        </ToggleButton>
        {STATUSES.map((s) => (
          <ToggleButton key={s} id={s} className="cx-seg-item">
            {WORD[s]} <span className="cx-faint">{counts?.[s] ?? 0}</span>
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {counts && total > 0 && counts.fresh === total && filter === "all" ? (
        <p className="cx-empty">All {total} files are fresh.</p>
      ) : null}
      <Table
        aria-label="Files"
        className="cx-table"
        selectionMode="single"
        selectedKeys={selected ? [selected] : []}
        onSelectionChange={(keys) => setSelected([...(keys as Set<string>)][0])}
      >
        <TableHeader>
          <Column isRowHeader>Path</Column>
          <Column>Language</Column>
          <Column>Status</Column>
          <Column>Parse errors</Column>
        </TableHeader>
        <TableBody
          items={items}
          renderEmptyState={() => (
            <p className="cx-empty">{ws ? "No files with this status." : "No workspace is open."}</p>
          )}
        >
          {(f) => (
            <Row id={f.path} className="cx-row">
              <Cell className="cx-mono">{f.path}</Cell>
              <Cell>{f.lang}</Cell>
              <Cell>
                <StatusText file={f} />
              </Cell>
              <Cell className="cx-num">{f.parse_errors}</Cell>
            </Row>
          )}
        </TableBody>
      </Table>
      {pages.hasNextPage && (
        <Button className="cx-button" onPress={() => pages.fetchNextPage()} isDisabled={pages.isFetchingNextPage}>
          Show {Math.min(PAGE, shown - items.length)} more of {shown - items.length}
        </Button>
      )}
    </Panes>
  );
}
