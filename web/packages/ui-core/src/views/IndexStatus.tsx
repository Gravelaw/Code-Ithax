import type { components } from "@codeithax/api-client";
import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Button, Cell, Column, Row, Table, TableBody, TableHeader } from "react-aria-components";
import { must, useApi, useHello } from "../api.tsx";
import { jobWords, useLiveJob, useWorkspaceLive, watchWords } from "../live.ts";
import type { FileItem, FileStatus } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { OpenInEditor } from "./explorer/OpenInEditor.tsx";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import { Panes } from "./Panes.tsx";
import { Segmented } from "./Segmented.tsx";
import { TrustNotice } from "./TrustNotice.tsx";
import { langName, num, plural } from "./words.ts";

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
      {warn && ` · ${plural(file.parse_errors, "parse error")}`}
    </span>
  );
}

/** What a finished Jedi or Pyright check did: calls and reads it confirmed, calls it disputed, and files it did
 * not check (`skipped`, IDX-07). A run that was stopped says so: what it recorded until then stays. */
export function checkWords(tool: string, done: Record<string, unknown>): string {
  const n = (k: string) => (typeof done[k] === "number" ? (done[k] as number) : undefined);
  const [confirmed, calls, files] = [n("confirmed"), n("calls"), n("files")];
  if (confirmed === undefined || calls === undefined || files === undefined) return `The ${tool} check finished.`;
  const reads = n("reads");
  const readsDone = n("confirmed_reads");
  const disputed = n("disputed") ?? 0;
  const parts = [`${num(confirmed)} of ${num(calls)} calls`];
  if (reads !== undefined && readsDone !== undefined && reads > 0)
    parts.push(`${num(readsDone)} of ${num(reads)} reads`);
  // Disputed calls are hidden only until the person turns on "Show calls that are not confirmed" in the Explorer.
  const skipped = n("skipped") ?? 0;
  const tail =
    (disputed > 0
      ? `; ${plural(disputed, "call it could not confirm is", "calls it could not confirm are")} hidden unless Show calls that are not confirmed is on`
      : "") + (skipped > 0 ? `; ${plural(skipped, "file was", "files were")} not checked` : "");
  const stopped = done.cancelled ? "The check was stopped. " : "";
  return `${stopped}${tool} confirmed ${parts.join(" and ")} in ${plural(files, "file")}${tail}.`;
}

function percent(p: number | undefined): string {
  return typeof p === "number" ? ` ${Math.round(p * 100)}%` : "";
}

/** Re-index, and the checks of Python calls that the server offers (IDX-07). */
function WorkspaceActions({ ws }: { ws: string }) {
  const api = useApi();
  const hello = useHello();
  const reindex = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/index", { params: { path: { ws } } })).data),
    "re-index",
  );
  const path = { params: { path: { ws } } };
  const start = {
    jedi: async () => must((await api.POST("/api/v1/ws/{ws}/precise", path)).data) as { job_id: string },
    pyright: async () => must((await api.POST("/api/v1/ws/{ws}/precise/pyright", path)).data) as { job_id: string },
  };
  return (
    <div className="cx-actions-stack">
      <Button className="cx-button cx-primary" onPress={reindex.run} isDisabled={reindex.running}>
        {reindex.running ? "Re-indexing the workspace" : "Re-index the workspace"}
      </Button>
      {reindex.error && (
        <p className="cx-empty" role="alert">
          {reindex.error}
        </p>
      )}
      <JobRetry run={reindex} />
      {hello.data?.capabilities?.includes("index.precise") && (
        <PythonCheck
          ws={ws}
          tool="Jedi"
          type="precise"
          start={start.jedi}
          because="can load compiled code from this project"
        >
          Jedi, a tool that works out what each Python name refers to, checks each call and marks the ones it confirms
          as sure.
        </PythonCheck>
      )}
      {hello.data?.capabilities?.includes("index.pyright") && (
        <PythonCheck
          ws={ws}
          tool="Pyright"
          type="pyright"
          start={start.pyright}
          because="reads the project's settings, which can run its code"
        >
          Pyright, a type checker, can check the same calls again. It confirms some that Jedi cannot, and takes longer.
          Install basedpyright or pyright first: the project's own is used, or one on your PATH.
        </PythonCheck>
      )}
    </div>
  );
}

/** A check of every Python call by one tool: what it is, the button, and how the run went. */
function PythonCheck(props: {
  ws: string;
  tool: string;
  type: string;
  start: () => Promise<{ job_id: string }>;
  /** Why it needs trust, after the tool's name. */
  because: string;
  children: ReactNode;
}) {
  const { ws, tool } = props;
  const run = useJobRun(ws, props.start, `${tool} check`, undefined, undefined, (end) => Boolean(end.result));
  const live = useLiveJob(ws, props.type);
  const ended = run.job?.state === "done" || run.job?.state === "cancelled"; // one stopped keeps what it found
  const done = ended ? (run.job?.result as Record<string, unknown> | null | undefined) : undefined;
  return (
    <>
      <p className="cx-reading">{props.children}</p>
      <Button className="cx-button" onPress={run.run} isDisabled={run.running || Boolean(live)}>
        {run.running || live
          ? `Checking calls with ${tool}${percent(live?.progress)}`
          : `Check Python calls with ${tool}`}
      </Button>
      {live?.detail && <p className="cx-faint">{live.detail}</p>}
      {done && (
        <p className="cx-faint" role="status">
          {checkWords(tool, done)}
        </p>
      )}
      {run.untrusted ? (
        <TrustNotice command={run.untrusted} what={tool} because={props.because} />
      ) : (
        run.error && (
          <p className="cx-empty" role="alert">
            {run.error}
          </p>
        )
      )}
      {!run.untrusted && <JobRetry run={run} />}
    </>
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
        <dd>{langName(file.lang)}</dd>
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
      picked={selected}
      title="Index status"
      meta={
        counts ? (
          <>
            {`${plural(total, "file")} · ${num(counts.fresh ?? 0)} fresh`}
            {watch && ` · ${watchWords(watch.state, watch.reason)}`}
            {/* Not a status of its own: the status line says it aloud. */}
            {job && ` · ${jobWords(job)}`}
          </>
        ) : undefined
      }
      inspector={ws ? <Inspector ws={ws} file={items.find((f) => f.path === selected)} /> : null}
    >
      <Segmented<FileStatus | "all">
        label="Show files"
        value={filter}
        options={[["all", "All", total], ...STATUSES.map((s) => [s, WORD[s], counts?.[s] ?? 0] as const)]}
        onChange={setFilter}
      />
      {counts && total > 0 && counts.fresh === total && filter === "all" ? (
        <p className="cx-empty">{total === 1 ? "The one file is fresh." : `All ${num(total)} files are fresh.`}</p>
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
              <Cell>{langName(f.lang)}</Cell>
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
          Show {num(Math.min(PAGE, shown - items.length))} more of {num(shown - items.length)}
        </Button>
      )}
    </Panes>
  );
}
