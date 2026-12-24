import { ApiError, type components } from "@codeithax/api-client";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { said } from "./Announcer.tsx";
import { ErrorPath } from "./errors/ErrorPath.tsx";
import { Hypotheses } from "./errors/Hypotheses.tsx";
import { errorMeaning } from "./errors/meaning.ts";
import { type Suspects, useSuspects } from "./errors/suspects.ts";
import { Beside } from "./explorer/Beside.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";

export type { Suspects };

import { Panes } from "./Panes.tsx";
import { When } from "./time.tsx";
import { langName, num, plural } from "./words.ts";

export type TracedError = components["schemas"]["ErrorOut"];
type Page = components["schemas"]["ErrorsOut"];
type Frame = components["schemas"]["ErrorFrameOut"];

/** The signals that rank a suspect (TRACE-05, ADR-52), in words. */
const SIGNAL: Record<string, string> = {
  coverage: "Run by failing tests",
  distance: "Near the raise",
  changed: "Changed recently",
  writes: "Writes data read there",
  untested: "No test",
};

const route = getRouteApi("/errors");
const PAGE = 100;

const SOURCE: Record<string, string> = {
  paste: "pasted",
  mcp: "from an agent",
  test: "from a test",
  block: "from a block",
};

/** On an error whose test passes again (TRACE-01): likely fixed, so it need not be looked into. */
function PassesNow({ status }: { status?: string | null }) {
  return status === "passed" ? (
    <>
      {" · "}
      <span className="cx-tag" title="The test that raised it passed the last time it ran">
        its test passes now
      </span>
    </>
  ) : null;
}

/** A test's name without its file or framework: "pytest:tests/test_a.py::test_zero" is "test_zero". */
const testName = (id: string) => id.split("::").pop() ?? id;

/** The code line a Python traceback prints under a frame (`File "f", line n, in g` then the code), as it
 * read when the error happened; undefined when the trace has none, as Node and C++ traces do not. */
export function tracedLine(raw: string, file: string, line: number): string | undefined {
  const lines = raw.split("\n");
  const head = `File "${file}", line ${line}`;
  for (let i = lines.length - 2; i >= 0; i--) {
    const here = (lines[i] ?? "").trim();
    if (here !== head && !here.startsWith(`${head},`)) continue;
    const next = lines[i + 1] ?? "";
    if (/^\s+\S/.test(next) && !next.trim().startsWith('File "')) return next.trim();
  }
  return undefined;
}

/** The line the error was raised on: the innermost frame in the project. Its code is the one the trace
 * printed when it has it, since the file may have changed since; otherwise the line as the index reads it
 * now, and the caption says so. Nothing while no frame is in an indexed file. */
function FailedLine({ ws, frames, raw }: { ws: string; frames: Frame[]; raw: string }) {
  const api = useApi();
  const last = frames.filter((f) => f.path && f.state !== "library").at(-1);
  const path = last?.path ?? "";
  const line = last?.line ?? 0;
  const traced = last ? tracedLine(raw, last.file, line) : undefined;
  const src = useQuery({
    queryKey: ["error-line", ws, path, line],
    enabled: Boolean(ws && path && line > 0 && traced === undefined),
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/source", { params: { path: { ws }, query: { path, start: line, end: line } } }))
          .data,
      ),
  });
  const text = traced ?? src.data?.lines[0];
  if (!last || text === undefined) return null;
  const now = traced === undefined ? ` (as the file reads now${src.data?.stale ? "; it changed since" : ""})` : "";
  return (
    <figure className="cx-error-line" aria-label="The line that failed">
      <figcaption className="cx-faint">{`Failed at ${path}:${line}${now}`}</figcaption>
      <pre className="cx-mono">{text.trim()}</pre>
    </figure>
  );
}

/** One traced error (`GET /errors/{id}`): the inspector, the headline and the Files pane share it. */
function useTracedError(ws: string, id: string | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["error", ws, id],
    enabled: Boolean(ws && id),
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/errors/{error_id}", { params: { path: { ws, error_id: id ?? "" } } })).data),
  });
}

/** The symbol an error was raised in: its innermost frame in the project that maps to a symbol. */
export function raisedIn(frames: Frame[]): string | undefined {
  return frames.filter((f) => f.state === "mapped" && f.symbol_id).at(-1)?.symbol_id ?? undefined;
}

/** What a frame is: in the project and mapped to a symbol, in a library, or a project file the index lacks. */
function FrameRow({ frame, onOpen }: { frame: Frame; onOpen: (id: string) => void }) {
  const where = `${frame.path ?? frame.file}:${frame.line}`;
  const tags = (
    <>
      {frame.state === "library" && <span className="cx-tag">library</span>}
      {frame.state === "unmapped" && <span className="cx-tag">not in the index</span>}
      {frame.edge_from_caller === false && (
        <span className="cx-tag" title="The index has no call from the frame above to this one">
          call not found when reading the code
        </span>
      )}
    </>
  );
  const text = (
    <>
      <span className="cx-mono">{frame.name}</span> <span className="cx-faint">{where}</span> {tags}
    </>
  );
  return frame.symbol_id ? (
    <button type="button" className="cx-edge-row" title={frame.symbol_id} onClick={() => onOpen(frame.symbol_id ?? "")}>
      {text}
    </button>
  ) : (
    <span className={frame.state === "library" ? "cx-edge-row cx-faint" : "cx-edge-row"}>{text}</span>
  );
}

/** The symbols likeliest to have caused an error, highest score first, each with the reasons behind it.
 * Worked out when asked, so a test run or a commit changes the ranking without tracing again. */
function SuspectList(props: {
  ws: string;
  id: string;
  limit: number;
  onMore: () => void;
  onOpen: (symbol: string) => void;
}) {
  const { ws, id, limit, onMore, onOpen } = props;
  const suspects = useSuspects(ws, id, limit);
  const s = suspects.data;
  return (
    <section aria-label="Suspects">
      <h3>Suspects</h3>
      {suspects.isError && <p className="cx-empty">Could not rank the suspects. {suspects.error.message}</p>}
      {s && s.items.length === 0 && <p className="cx-empty">No code to suspect for this error.</p>}
      {s && s.items.length > 0 && (
        <p className="cx-faint">
          {s.failing_tests === 0
            ? "No test is failing, so coverage does not rank them yet: run the tests to sharpen this."
            : `Ranked with ${plural(s.failing_tests, "failing test")}.`}
        </p>
      )}
      <ol className="cx-rel-list" aria-label="Suspect symbols">
        {s?.items.map((x) => (
          <li key={x.symbol_id}>
            <button type="button" className="cx-edge-row" title={x.symbol_id} onClick={() => onOpen(x.symbol_id)}>
              <span className="cx-kind-tag">{x.kind}</span> <span className="cx-mono">{x.name}</span>{" "}
              <span className="cx-faint">{`${x.path}:${x.line} · score ${x.score.toFixed(2)}`}</span>
              {!x.on_path && <span className="cx-tag">not on the path</span>}
            </button>
            <ul className="cx-faint" aria-label={`Why ${x.name}`}>
              {x.reasons.map((why) => (
                <li key={why.signal} title={why.tests.length ? why.tests.join("\n") : undefined}>
                  {`${SIGNAL[why.signal] ?? why.signal}: ${why.detail}`}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
      {s && s.items.length === limit && limit < 50 && (
        <Button className="cx-button" isDisabled={suspects.isFetching} onPress={onMore}>
          Show more suspects
        </Button>
      )}
    </section>
  );
}

/** What the headline and the path in the main pane do not say about a traced error: the line that failed,
 * its suspects, what may explain it, and its frames from the outermost call to
 * the one that raised it, each showing its code here when it maps to a symbol. */
export function ErrorView(props: {
  ws: string;
  id: string;
  suspects: number;
  onMoreSuspects: () => void;
  /** Shows the code of a frame, suspect or explanation in the inspector. */
  onSymbol: (id: string) => void;
  onDeleted: () => void;
}) {
  const { ws, id, onDeleted } = props;
  const api = useApi();
  const client = useQueryClient();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState(false);
  const err = useTracedError(ws, id);
  const remove = useMutation({
    meta: said("Error deleted"),
    mutationFn: async () => {
      await api.DELETE("/api/v1/ws/{ws}/errors/{error_id}", { params: { path: { ws, error_id: id } } });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["errors", ws] });
      onDeleted();
    },
  });
  if (err.isError)
    return err.error instanceof ApiError && err.error.problem.status === 404 ? (
      <p className="cx-empty">This error was deleted.</p>
    ) : (
      <p className="cx-empty">Could not load the error. {err.error.message}</p>
    );
  const e = err.data;
  if (!e) return <p className="cx-empty cx-wait">Loading.</p>;
  const mapped = e.frames.filter((f) => f.state === "mapped").length;
  return (
    <section aria-label="Error">
      {e.causes.length > 0 && <p className="cx-faint">{`Caused by ${e.causes.join(", then ")}`}</p>}
      <FailedLine ws={ws} frames={e.frames} raw={e.raw_trace} />
      {e.test_id && (
        <p className="cx-faint">
          {e.test_status === "passed" ? "Raised in a test that passes now: " : "Raised in the failing test "}
          <Button className="cx-link" onPress={() => navigate({ to: "/tests", search: { test: e.test_id ?? "" } })}>
            {e.test_id}
          </Button>
          {e.run_id && <span title={e.run_id}>{` in run ${e.run_id.slice(0, 8)}`}</span>}
          {e.count > 1 && " (the latest)"}
        </p>
      )}
      <SuspectList ws={ws} id={e.id} limit={props.suspects} onMore={props.onMoreSuspects} onOpen={props.onSymbol} />
      <Hypotheses ws={ws} id={e.id} errorType={e.error_type} onOpen={props.onSymbol} />
      <h3>Frames</h3>
      <p className="cx-faint">{`${num(mapped)} of ${plural(e.frames.length, "frame")} found in the project, outermost first.`}</p>
      <ol className="cx-rel-list" aria-label="Frames">
        {e.frames.map((f) => (
          <li key={f.idx}>
            <FrameRow frame={f} onOpen={props.onSymbol} />
          </li>
        ))}
      </ol>
      <details>
        <summary>Trace as pasted (secrets removed)</summary>
        <pre className="cx-mono">{e.raw_trace}</pre>
      </details>
      {confirm ? (
        <div className="cx-note-fields">
          <Button className="cx-button" isDisabled={remove.isPending} onPress={() => remove.mutate()}>
            Delete this error for good
          </Button>
          <Button className="cx-button" onPress={() => setConfirm(false)}>
            Keep it
          </Button>
        </div>
      ) : (
        <Button className="cx-button" onPress={() => setConfirm(true)}>
          Delete
        </Button>
      )}
      {remove.isError && (
        <p role="alert" className="cx-empty">
          Could not delete the error. {remove.error.message}
        </p>
      )}
    </section>
  );
}

/** The selected error as the headline of the screen: its type and message, when it was seen and where it came from.
 * Reads the inspector's query, so it costs no request of its own. */
function ErrorHeadline({ ws, id }: { ws: string; id: string }) {
  const err = useTracedError(ws, id);
  const e = err.data;
  if (!e) return null;
  return (
    <header className="cx-errors-head">
      <span className="cx-tag">{e.error_type ?? "Error"}</span>
      <h2 className="cx-mono">{e.message || "(no message)"}</h2>
      {errorMeaning(e.error_type, e.lang) && <p>{errorMeaning(e.error_type, e.lang)}</p>}
      <p className="cx-faint">
        {e.count === 1 ? "Seen once" : `Seen ${num(e.count)} times`}, last <When iso={e.last_seen} />
        {e.count > 1 && (
          <>
            , first <When iso={e.first_seen} />
          </>
        )}
        {` · ${e.lang ? langName(e.lang) : "unknown language"} · ${SOURCE[e.source] ?? e.source}`}
        {e.test_id ? ` · in ${testName(e.test_id)}` : ""}
        <PassesNow status={e.test_status} />
      </p>
    </header>
  );
}

/** Traced errors (TRACE-02, -03, -10; Screens.md "Errors"): paste a stack trace to map its frames to symbols;
 * repeats of one path are one entry with a count. `?error=<id>` selects one. */
export function ErrorsScreen() {
  const api = useApi();
  const client = useQueryClient();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const { error: selected, at: given } = route.useSearch();
  const onAt = (at?: string) =>
    void navigate({ to: "/errors", resetScroll: false, search: { error: shown, ...(at ? { at } : {}) } });
  const select = (error?: string) => navigate({ to: "/errors", resetScroll: false, search: error ? { error } : {} });
  const [draft, setDraft] = useState("");
  // The draft and the selection belong to the workspace they were made in.
  const [draftOf, setDraftOf] = useState(ws);
  // An error selected in the workspace before is not shown, and its selection is dropped.
  const [leftBehind, setLeftBehind] = useState<string>();
  if (draftOf !== ws) {
    setDraftOf(ws);
    setDraft("");
    if (draftOf) setLeftBehind(selected);
  }
  const list = useInfiniteQuery({
    queryKey: ["errors", ws],
    enabled: Boolean(ws),
    initialPageParam: 0,
    getNextPageParam: (last: Page, all: Page[]) => {
      const loaded = all.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total && last.items.length > 0 ? loaded : undefined;
    },
    queryFn: async ({ pageParam }: { pageParam: number }): Promise<Page> =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/errors", {
            params: { path: { ws }, query: { limit: PAGE, offset: pageParam } },
          })
        ).data,
      ),
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  // The one selected, or the newest: the screen opens on it (owner, 2026-12-24).
  // One that comes in later does not take the place of the one being read.
  const [first, setFirst] = useState<{ ws: string | undefined; id: string }>();
  const newest = first?.ws === ws && items.some((e) => e.id === first?.id) ? first?.id : items[0]?.id;
  if (newest !== undefined && (first?.id !== newest || first.ws !== ws)) setFirst({ ws, id: newest });
  const shown = selected && selected !== leftBehind ? selected : newest;
  const at = selected && shown === selected ? given : undefined;
  // How many suspects the shown error lists (20, then 50): the list and the path's marks share it, and
  // another error starts again at 20.
  const [suspectLimit, setSuspectLimit] = useState(20);
  const [suspectsOf, setSuspectsOf] = useState(shown);
  if (suspectsOf !== shown) {
    setSuspectsOf(shown);
    setSuspectLimit(20);
  }
  // biome-ignore lint/correctness/useExhaustiveDependencies: only a workspace change drops the selection
  useEffect(() => {
    if (leftBehind && selected === leftBehind) void navigate({ to: "/errors", resetScroll: false, search: {} });
  }, [leftBehind]);
  // The workspace the last Trace was sent to: its failure is not shown in another one.
  const [tracedIn, setTracedIn] = useState(ws);
  const current = useRef(ws);
  current.current = ws;
  const trace = useMutation({
    meta: said((d: { e: TracedError }) => `Traced: ${d.e.error_type ?? "Error"}, ${d.e.message}`),
    mutationFn: async (text: string) => ({
      ws,
      e: must(
        (await api.POST("/api/v1/ws/{ws}/errors", { params: { path: { ws } }, body: { trace: text, source: "paste" } }))
          .data,
      ),
    }),
    onSuccess: async ({ ws: tracedIn, e }) => {
      await client.invalidateQueries({ queryKey: ["errors", tracedIn] });
      await client.invalidateQueries({ queryKey: ["error", tracedIn, e.id] });
      // Traced before another workspace opened: it is not this workspace's error.
      if (current.current !== tracedIn) return;
      setDraft("");
      select(e.id);
    },
  });
  const total = list.data?.pages[0]?.total ?? 0;
  // Files beside the list: it opens to where the shown error was raised while Sync is on.
  const err = useTracedError(ws, shown);
  const frames: Frame[] = (shown && err.data?.id === shown && err.data?.frames) || [];
  const raised = at ?? raisedIn(frames);
  useFollow(ws, raised ? { symbol: raised } : undefined);
  const side = useFilesSide(ws, { selected: raised });
  const headline = useRef<HTMLDivElement>(null);
  const headlineLoads = useTracedError(ws, shown).isPending;
  return (
    <Panes
      // The error the screen opened on was not picked: the page stays at its top.
      picked={shown === selected ? shown : undefined}
      inspectorFor={at}
      pickedIn={headline}
      pickedReady={!headlineLoads}
      title="Errors"
      side={side}
      meta={list.data ? `${plural(total, "error")}` : undefined}
      inspector={
        ws ? (
          shown ? (
            <Beside
              ws={ws}
              at={at}
              onAt={onAt}
              item="the error"
              lines={frames.filter((f) => f.symbol_id === at).map((f) => f.line)}
            >
              <ErrorView
                key={shown}
                ws={ws}
                id={shown}
                suspects={suspectLimit}
                onMoreSuspects={() => setSuspectLimit(50)}
                onSymbol={onAt}
                onDeleted={() => select()}
              />
            </Beside>
          ) : undefined
        ) : undefined
      }
    >
      <div className="cx-errors-cols">
        <div className="cx-errors-side">
          <form
            className="cx-note-fields"
            onSubmit={(e) => {
              e.preventDefault();
              if (!draft.trim()) return;
              setTracedIn(ws);
              trace.mutate(draft);
            }}
          >
            <label className="cx-field-label">
              Stack trace
              <textarea
                className="cx-input cx-mono"
                // With errors to look at, the list matters more than the empty box.
                rows={items.length > 0 && !draft ? 3 : 8}
                value={draft}
                placeholder="Paste a Python traceback, a Node stack or a C++ backtrace"
                onChange={(e) => setDraft(e.target.value)}
              />
            </label>
            <Button type="submit" className="cx-button cx-primary" isDisabled={!ws || !draft.trim() || trace.isPending}>
              Trace
            </Button>
          </form>
          {trace.isError && tracedIn === ws && (
            <p role="alert" className="cx-empty">
              Could not trace it. {trace.error.message}
            </p>
          )}
          {trace.data?.e.repeated && trace.data.ws === ws && trace.data.e.id === shown && (
            <p className="cx-faint">{`Seen before: now ${plural(trace.data.e.count, "time")}.`}</p>
          )}
          {list.isError && <p className="cx-empty">Could not load the errors. {list.error.message}</p>}
          {list.data && items.length === 0 && (
            <p className="cx-empty">No errors yet. Paste a stack trace above to map it to the code.</p>
          )}
          <ul className="cx-rel-list" aria-label="Errors list">
            {items.map((e) => (
              <li key={e.id}>
                <button
                  type="button"
                  className="cx-edge-row"
                  aria-current={e.id === shown ? "true" : undefined}
                  onClick={() => select(e.id)}
                >
                  <span className="cx-tag">{e.error_type ?? "Error"}</span>{" "}
                  <span className="cx-mono cx-error-message">{e.message ?? ""}</span>{" "}
                  <span className="cx-faint">
                    {e.count > 1 ? `×${num(e.count)} · ` : ""}last <When iso={e.last_seen} />
                    {e.test_id ? ` · in ${testName(e.test_id)}` : ""}
                  </span>
                  <PassesNow status={e.test_status} />
                </button>
              </li>
            ))}
          </ul>
          {list.hasNextPage && (
            <Button
              className="cx-button"
              isDisabled={list.isFetchingNextPage}
              onPress={() => void list.fetchNextPage()}
            >
              {`Show more (${num(items.length)} of ${num(total)})`}
            </Button>
          )}
        </div>
        <div className="cx-errors-main" ref={headline}>
          {shown && ws ? (
            <>
              <ErrorHeadline ws={ws} id={shown} />
              <ErrorPath key={shown} ws={ws} id={shown} suspects={suspectLimit} onOpen={onAt} />
            </>
          ) : (
            <p className="cx-empty">Select an error, or trace a new one, to see the path it took.</p>
          )}
        </div>
      </div>
    </Panes>
  );
}
