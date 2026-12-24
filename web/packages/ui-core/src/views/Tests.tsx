import { ApiError, type components } from "@codeithax/api-client";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { Fragment, useEffect, useState } from "react";
import { Button, Input, Menu, MenuItem, MenuTrigger, Popover, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { jobWords, useLiveJob } from "../live.ts";
import type { TestRow } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { among, useAddress, useTyped } from "./address.ts";
import { Beside, CodeBeside } from "./explorer/Beside.tsx";
import { unsure } from "./explorer/Evidence.tsx";
import { OpenInEditor } from "./explorer/OpenInEditor.tsx";
import { FolderFilter } from "./FolderFilter.tsx";
import { useFilesSide, useFollow } from "./files/FilesPane.tsx";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import { Panes } from "./Panes.tsx";
import { Segmented } from "./Segmented.tsx";
import { TestGaps } from "./TestGaps.tsx";
import { TestMap } from "./TestMap.tsx";
import { TestRuns, useFlakyTests } from "./TestRuns.tsx";
import { TestUnreached } from "./TestUnreached.tsx";
import { TrustNotice, trustCommandFor } from "./TrustNotice.tsx";
import { MAX_IDS, StatusDot, testName } from "./testRow.tsx";
import { When } from "./time.tsx";
import { msText, num, plural } from "./words.ts";

const PAGE = 1000; // the server's largest page
const route = getRouteApi("/tests");
const SHOWS = ["all", "failed", "flaky", "broken", "none"] as const;
type Show = (typeof SHOWS)[number];
const VIEWS = ["list", "map", "gaps", "unreached"] as const;
/** The views beside the list, which is what most people come for. */
const MORE_VIEWS = [
  ["map", "Map of tests and functions"],
  ["gaps", "Functions without a test"],
  ["unreached", "Lines no test reaches"],
] as const;
/** The workspaces whose tests were looked for by opening the screen: once each, by query client (one a page). */
const lookedIn = new WeakMap<QueryClient, Set<string>>();

const failing = (t: TestRow) => t.last_status === "failed" || t.last_status === "error";

const broken = (t: TestRow) => t.state === "broken";

/** Whether a test is in a view: Failed (failed or error), Flaky, Broken (its file could not be
 * collected) or Not run (never run, and not broken). */
export function inView(t: TestRow, show: Show, flaky: Set<string>): boolean {
  switch (show) {
    case "failed":
      return failing(t) && !broken(t);
    case "flaky":
      return flaky.has(t.id);
    case "broken":
      return broken(t);
    case "none":
      return t.last_status == null && !broken(t);
    default:
      return true;
  }
}

/** Tests grouped by file in reading order, filtered by view and by a part of their name or file (any
 * case). Files that could not be collected come last, so the tests that can run are seen first. */
export function groupTests(
  tests: TestRow[],
  show: Show,
  flaky: Set<string> = new Set(),
  name = "",
): { file: string; tests: TestRow[] }[] {
  const q = name.trim().toLowerCase();
  const keep = tests.filter((t) => {
    if (!inView(t, show, flaky)) return false;
    if (!q) return true;
    const n = testName(t);
    return n.name.toLowerCase().includes(q) || n.file.toLowerCase().includes(q);
  });
  const byFile = new Map<string, TestRow[]>();
  for (const t of keep) {
    const f = testName(t).file;
    byFile.set(f, [...(byFile.get(f) ?? []), t]);
  }
  const brokenFile = (g: TestRow[]) => g.some(broken);
  return [...byFile]
    .map(([file, rows]) => ({ file, tests: rows.sort((a, b) => (a.line ?? 0) - (b.line ?? 0)) }))
    .sort((a, b) => Number(brokenFile(a.tests)) - Number(brokenFile(b.tests)) || a.file.localeCompare(b.file));
}

/** How many tests are drawn before the rest of the files start folded, and how many of one file's tests are
 * drawn before "Show more": a project's thousands of tests at once make every click slow (NFR-15). */
export const DRAWN = 100;

/** `openAtFirst`, decided once for each workspace and filter: results that arrive later and other picks fold
 * nothing, and a pick opens its file. */
function useFirstOpen(key: string, groups: { file: string; tests: TestRow[] }[], selected?: string): Set<string> {
  const [first, setFirst] = useState({ key: "", files: new Set<string>() });
  const same = first.key === key;
  const picked = groups.find((g) => g.tests.some((t) => t.id === selected))?.file;
  if (groups.length > 0 && !same) setFirst({ key, files: openAtFirst(groups, selected) });
  else if (same && picked && !first.files.has(picked)) setFirst({ key, files: new Set(first.files).add(picked) });
  return first.files;
}

type Folds = Record<string, boolean>;

/** Files the person folded or unfolded in this workspace; the others follow useFirstOpen. A test picked in a
 * folded file, on the Map say, takes that file's fold back, so the pick can be seen. */
export function useFolds(ws: string | undefined, groups: { file: string; tests: TestRow[] }[], selected?: string) {
  // `reveal`: the last pick, until the list shows its file (it is not drawn on the Map).
  const [folds, setFolds] = useState({ ws, selected, reveal: undefined as string | undefined, by: {} as Folds });
  const picked = folds.reveal && groups.find((g) => g.tests.some((t) => t.id === folds.reveal));
  if (folds.ws !== ws) setFolds({ ws, selected, reveal: undefined, by: {} });
  else if (folds.selected !== selected) setFolds({ ...folds, selected, reveal: selected });
  else if (picked) {
    const { [picked.file]: _open, ...by } = folds.by;
    setFolds({ ...folds, reveal: undefined, by });
  }
  const fold = (file: string, open: boolean) => setFolds((f) => ({ ...f, by: { ...f.by, [file]: open } }));
  return [folds.by, fold] as const;
}

/** The files that start open: failing ones and the picked test's, then the others in order while the tests
 * drawn stay within DRAWN. The rest start folded, with their counts. */
export function openAtFirst(groups: { file: string; tests: TestRow[] }[], selected?: string): Set<string> {
  const open = new Set<string>();
  let drawn = 0;
  const add = (g: { file: string; tests: TestRow[] }) => {
    open.add(g.file);
    drawn += Math.min(g.tests.length, DRAWN);
  };
  for (const g of groups) if (g.tests.some((t) => t.id === selected)) add(g);
  for (const g of groups) if (!open.has(g.file) && drawn < DRAWN && g.tests.some(failing)) add(g);
  for (const g of groups) {
    if (open.has(g.file)) continue;
    if (drawn > 0 && drawn + g.tests.length > DRAWN) break;
    add(g);
  }
  return open;
}

function duration(ms: number | null): string {
  return ms == null ? "" : msText(ms);
}

type NotInstalled = { framework: string; folder: string };

/** What discovery did not look at: projects below the workspace folder whose packages are not installed
 * (ADR-88), so a list without their tests does not read as "they have none". */
export function notInstalledText(items: NotInstalled[]): string | undefined {
  if (items.length === 0) return undefined;
  const named = items.slice(0, 3).map((i) => `${i.folder} (${i.framework})`);
  const more = items.length > 3 ? ` and ${num(items.length - 3)} more` : "";
  return `Tests in ${named.join(", ")}${more} were not looked for: the packages there are not installed. Install them, then find tests again.`;
}

/** Why a test file could not be read, in one line: pytest's own reason rather than its first line, which only
 * says that importing the file failed. The last block of its `E` lines is the error that stopped it (one before
 * it was handled); that error's name opens a line, `E   some.Name: message`, where a longer message goes on
 * further in. A syntax error shows the source first, so there the last such line is it. A bare `assert` has no name:
 * its first line is `E   assert 1 == 2`. */
export function brokenCause(text: string): string {
  const blocks = text.match(/(?:^E\b.*(?:\n|$))+/gm) ?? [];
  const named = [...(blocks.at(-1) ?? "").matchAll(/^E {3}([A-Za-z_][\w.]*(?::.*)?)$/gm)].map((m) => m[1] ?? "");
  const syntax = named.findLast((l) => /^(SyntaxError|IndentationError|TabError)\b/.test(l));
  const bare = blocks.at(-1)?.match(/^E +(.*)$/m)?.[1];
  return (syntax ?? named[0] ?? bare ?? text.split("\n")[0] ?? "").trim();
}

/** What an empty list says: not looked yet, looked and found none, or that some could not be looked for, which
 * the line above the list names (`notInstalledText`) or which needs a Python. */
export function emptyText(job: { state: string; result?: Record<string, unknown> | null } | undefined): string {
  if (job?.state !== "done") return "No tests found yet. Find tests to look for them with the project's own tools.";
  if (((job.result?.not_installed as unknown[] | undefined) ?? []).length > 0)
    return "No tests found where the app could look.";
  const pytest = job.result?.python ? "pytest, " : "";
  const none = pytest ? "" : " Python tests were not looked for: no Python environment of the project was found.";
  return `Looked for tests and found none.${none} It looks for the tests that ${pytest}Vitest, Jest, Mocha, GoogleTest, Catch2 and CTest would run: check that the project uses one of them and that its test files are named as that tool expects.`;
}

type Discovery = ReturnType<typeof useDiscovery>;
/** Find tests, followed by the screen: whether it has looked decides what an empty list says. */
function useDiscovery(ws: string) {
  const api = useApi();
  return useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/tests/discover", { params: { path: { ws } } })).data),
    "test discovery",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
}

/** Find tests, run them all or only the failing ones, and say what the run is doing. */
function TestActions(props: { ws: string; tests: TestRow[]; read: boolean; discover: Discovery }) {
  const { ws, tests, discover } = props;
  const api = useApi();
  const runAll = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: {} })).data),
    "test run",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
  // As the Failed tab counts them: a file that cannot be collected is not re-run as a failure.
  const failed = tests.filter((t) => failing(t) && !broken(t)).map((t) => t.id);
  const runFailed = useJobRun(
    ws,
    async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: { test_ids: failed } })).data,
      ),
    "test run",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
  const live = [useLiveJob(ws, "tests.discover"), useLiveJob(ws, "tests.run"), useLiveJob(ws, "tests.coverage")].find(
    Boolean,
  );
  const busy = Boolean(live) || discover.running || runAll.running || runFailed.running;
  // The run whose problem is shown, which Retry starts again.
  // A run with a problem to show comes first, the one started last before the others; a cancelled one has none
  // but can still be retried.
  const runs = [discover, runAll, runFailed].sort((a, b) => b.order - a.order);
  const shown = runs.find((r) => r.error) ?? runs.find((r) => r.retry);
  // Untrusted: say how to trust it, up front and in place of the refusal, until the workspace is trusted.
  const { workspace } = useWorkspace();
  const refused = runs.find((r) => r.untrusted)?.untrusted;
  const trust =
    workspace?.trusted === true
      ? undefined
      : (refused ?? (workspace?.trusted === false ? trustCommandFor(workspace.root) : undefined));
  const error = shown?.untrusted ? undefined : shown?.error;
  const left = notInstalledText((discover.job?.result?.not_installed as NotInstalled[] | undefined) ?? []);
  return (
    <div className="cx-tests-actions">
      {/* The one primary button is the next step: Find tests once the list has come and holds none, Run failed tests while any
          failed, else Run all tests. */}
      <Button
        className={props.read && tests.length === 0 ? "cx-button cx-primary" : "cx-button"}
        onPress={discover.run}
        isDisabled={busy}
      >
        Find tests
      </Button>
      <Button
        className={tests.length > 0 && failed.length === 0 ? "cx-button cx-primary" : "cx-button"}
        onPress={runAll.run}
        isDisabled={busy || tests.length === 0}
      >
        Run all tests
      </Button>
      <Button
        className={failed.length > 0 ? "cx-button cx-primary" : "cx-button"}
        onPress={runFailed.run}
        isDisabled={busy || failed.length === 0 || failed.length > MAX_IDS}
      >
        Run failed tests{failed.length > 0 ? ` (${num(failed.length)})` : ""}
      </Button>
      {failed.length > MAX_IDS && (
        <span className="cx-faint">More than {num(MAX_IDS)} tests failed: run all tests instead.</span>
      )}
      {live && (
        // Not a status of its own: the status line, or the panel's root, says it aloud, and would say it twice.
        <span className="cx-faint">{jobWords(live)}</span>
      )}
      {error && (
        // A new element for each run: the same words twice in a row are read twice.
        <p key={shown?.order} className="cx-empty" role="alert">
          {error}
        </p>
      )}
      {left && !busy && <p className="cx-faint">{left}</p>}
      {shown && !busy && !shown.untrusted && <JobRetry run={shown} />}
      {trust && <TrustNotice command={trust} what="Finding and running tests" folder={workspace?.root} />}
    </div>
  );
}

/** Whether an API error is the server's `unknown_test` problem: a test it no longer knows, because a
 * discovery ran in between, has no links and no coverage rather than an error. */
function unknownTest(e: unknown): boolean {
  return e instanceof ApiError && e.problem.code === "unknown_test";
}

type Covered = components["schemas"]["CoveredSymbolOut"];

/** What a test is linked to (TEST-02, TEST-03): `GET /tests/links`, which counts links made from the
 * test, its test class or its file's module (ADR-33), the same rule as a symbol's Tests tab, with a
 * thin bar for the share of each symbol's lines the test ran (`GET /tests/coverage`). Each symbol
 * shows its code in the inspector. */
function LinkedSymbols({ ws, id, onSymbol }: { ws: string; id: string; onSymbol: (id: string) => void }) {
  const api = useApi();
  const links = useQuery({
    queryKey: ["test-links", ws, id],
    retry: false,
    queryFn: async () => {
      try {
        return must(
          (await api.GET("/api/v1/ws/{ws}/tests/links", { params: { path: { ws }, query: { test: id } } })).data,
        ).items;
      } catch (e) {
        if (unknownTest(e)) return [];
        throw e;
      }
    },
  });
  const coverage = useQuery({
    queryKey: ["test-coverage", ws, id],
    retry: false,
    queryFn: async () => {
      try {
        return must(
          (await api.GET("/api/v1/ws/{ws}/tests/coverage", { params: { path: { ws }, query: { test: id } } })).data,
        );
      } catch (e) {
        if (unknownTest(e)) return { test_id: id, run_id: null, measured: false, items: [] };
        throw e;
      }
    },
  });
  if (links.isError)
    return <p className="cx-empty">Could not load what this test is linked to. {links.error.message}</p>;
  if (!links.data) return null;
  const ran = new Map<string, Covered>((coverage.data?.items ?? []).map((c) => [c.symbol_id, c]));
  const linked = new Set(links.data.map((l) => l.id));
  // Coverage makes covers links (ADR-34), so a covered symbol missing from the links is rare: shown by id.
  const rows = [
    ...links.data.map((l) => ({ id: l.id, name: l.name, path: l.path, confidence: l.link_confidence })),
    ...[...ran.keys()].filter((s) => !linked.has(s)).map((s) => ({ id: s, name: s, path: "", confidence: undefined })),
  ];
  return (
    <section className="cx-rel" aria-label="Tests these">
      <h3 className="cx-rel-head">
        Tests these <span className="cx-faint">{num(rows.length)}</span>
      </h3>
      {rows.length === 0 ? (
        <p className="cx-faint">No code is linked to this test yet.</p>
      ) : (
        <ul className="cx-rel-list">
          {rows.map((r) => {
            const c = ran.get(r.id);
            const pct = c ? Math.round(c.line_ratio * 100) : undefined;
            return (
              <li key={r.id}>
                <button type="button" className="cx-edge-row" onClick={() => onSymbol(r.id)}>
                  <span className="cx-mono">{r.name}</span>
                  {r.path && <span className="cx-faint">{r.path}</span>}
                  {r.confidence && <span className="cx-faint">{unsure(r)}</span>}
                  {pct !== undefined && (
                    <span className="cx-cover">
                      <span className="cx-cover-bar" aria-hidden="true">
                        <span style={{ width: `${pct}%` }} />
                      </span>
                      <span className="cx-faint">{pct}% of its lines run</span>
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {coverage.isError ? (
        <p className="cx-faint">Could not load this test's coverage. {coverage.error.message}</p>
      ) : (
        coverage.data &&
        (!coverage.data.measured ? (
          <p className="cx-faint">Coverage not measured yet.</p>
        ) : (
          coverage.data.items.length === 0 && <p className="cx-faint">The last coverage run reached no project code.</p>
        ))
      )}
    </section>
  );
}

/** From a failing test to the error it raised (TRACE-01), when its trace could be read: its path through the
 * code and what may have caused it are on Errors. */
function TestError({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const errors = useQuery({
    queryKey: ["errors", ws, "test", id],
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/errors", {
            params: { path: { ws }, query: { limit: 1, test_id: id } },
          })
        ).data,
      ),
  });
  // An older server ignores `test_id`: its latest error may be another test's.
  const error = errors.data?.items.find((e) => e.test_id === id);
  if (!error) return null;
  return (
    <p>
      <Button className="cx-link" onPress={() => navigate({ to: "/errors", search: { error: error.id } })}>
        See the path to this error
      </Button>
    </p>
  );
}

/** One test: its last result and message, where it is, and a button to run it again (TEST-04, TEST-05). */
function TestDetails({ ws, test, onSymbol }: { ws: string; test: TestRow; onSymbol: (id: string) => void }) {
  const api = useApi();
  const { file, name } = testName(test);
  const again = useJobRun(
    ws,
    async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: { test_ids: [test.id] } })).data,
      ),
    "test run",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
  const measure = useJobRun(
    ws,
    async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/tests/coverage", { params: { path: { ws } }, body: { test_ids: [test.id] } }))
          .data,
      ),
    "coverage run",
    ["test-coverage", "test-links", "test-gaps", "test-unreached"],
  );
  const params = Object.entries(test.params);
  const busy = [useLiveJob(ws, "tests.discover"), useLiveJob(ws, "tests.run"), useLiveJob(ws, "tests.coverage")].some(
    Boolean,
  );
  return (
    <>
      <div className="cx-file-head">
        <h2 className="cx-file-name">{name}</h2>
        {/* A test with a symbol opens at its line; without one, or when the index lacks it, at the file. */}
        {test.symbol_id ? (
          <OpenInEditor ws={ws} target={file ? { id: test.symbol_id, path: file } : { id: test.symbol_id }} />
        ) : (
          file && <OpenInEditor ws={ws} target={{ path: file }} />
        )}
      </div>
      <p>
        <StatusDot test={test} />
        {test.last_duration_ms != null && <span className="cx-faint"> · {duration(test.last_duration_ms)}</span>}
      </p>
      {test.collect_error && <pre className="cx-code">{test.collect_error}</pre>}
      {test.last_message && <pre className="cx-code">{test.last_message}</pre>}
      {failing(test) && <TestError ws={ws} id={test.id} />}
      {test.symbol_id && <CodeBeside ws={ws} id={test.symbol_id} onSymbol={onSymbol} />}
      <dl className="cx-kv">
        <dt>File</dt>
        <dd>
          {file}
          {test.line ? `:${test.line}` : ""}
        </dd>
        <dt>Framework</dt>
        <dd>{test.framework}</dd>
        {params.length > 0 && (
          <>
            <dt>Parameters</dt>
            <dd>{params.map(([k, v]) => `${k}=${v}`).join(", ")}</dd>
          </>
        )}
        {test.last_run_at && (
          <>
            <dt>Last run</dt>
            <dd>{new Date(test.last_run_at).toLocaleString()}</dd>
          </>
        )}
      </dl>
      <div className="cx-tests-actions">
        <Button className="cx-button" onPress={again.run} isDisabled={again.running || busy || test.state === "broken"}>
          {again.running ? "Running this test" : "Run this test"}
        </Button>
        <Button
          className="cx-button"
          onPress={measure.run}
          isDisabled={measure.running || busy || test.state === "broken"}
        >
          {measure.running ? "Measuring coverage" : "Measure coverage"}
        </Button>
      </div>
      <TestRuns ws={ws} id={test.id} />
      <LinkedSymbols ws={ws} id={test.id} onSymbol={onSymbol} />
      {[again, measure].map((r) => (
        <Fragment key={r.what}>
          {r.error && (
            <p className="cx-empty" role="alert">
              {r.error}
            </p>
          )}
          <JobRetry run={r} />
        </Fragment>
      ))}
    </>
  );
}

/** The project's tests grouped by file with their last result (TEST-01, TEST-04, TEST-05; Screens.md "Tests"). */
export function TestsScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id;
  const [search, set] = useAddress(route.useSearch(), ws ?? "", ["in", "at"]);
  const prefix = search.in ?? "";
  const discover = useDiscovery(ws ?? "");
  const show = among(SHOWS, search.show, "all");
  const view = among(VIEWS, search.view, "list");
  const filter = useTyped(search.name ?? "", ws ?? "", (text) => set({ name: text || undefined }));
  const name = filter.value;
  const selected = search.test;
  const at = search.at;
  const setSelected = (test: string, at?: string) => void set({ test, at }, true);
  const onAt = (id?: string) => void set({ at: id }, true);
  // A function of the other views is no test's: its code shows on its own.
  const onSymbol = (id: string) => void set({ test: undefined, at: id }, true);
  const tests = useQuery({
    queryKey: ["tests", ws],
    enabled: Boolean(ws),
    queryFn: async (): Promise<TestRow[]> => {
      const all: TestRow[] = [];
      for (let offset = 0; ; offset += PAGE) {
        const res = await api.GET("/api/v1/ws/{ws}/tests", {
          params: { path: { ws: ws ?? "" }, query: { limit: PAGE, offset } },
        });
        const data = must(res.data);
        all.push(...data.items);
        if (all.length >= data.total || data.items.length === 0) return all;
      }
    },
  });
  const rows = tests.data ?? [];
  // A trusted project's tests are looked for as the screen opens, not after a press (owner, 2026-12-24). Finding
  // them runs project code, so never without trust (ADR-18), and only once: a project without tests has none.
  const client = useQueryClient();
  const running = useLiveJob(ws ?? "", "tests.discover") !== undefined;
  const look = Boolean(ws) && workspace?.trusted === true && tests.data?.length === 0 && !running;
  // biome-ignore lint/correctness/useExhaustiveDependencies: when it is time to look, not when the job's state changes
  useEffect(() => {
    if (!look || !ws) return;
    const seen = lookedIn.get(client) ?? new Set();
    lookedIn.set(client, seen);
    if (seen.has(ws)) return;
    seen.add(ws);
    discover.run();
  }, [look, ws]);
  const flakyQuery = useFlakyTests(ws);
  const flaky = flakyQuery.data ?? new Set<string>();
  // The map, coverage gaps and unreached lines replace the list of tests (TEST-07).
  const listed = view === "list";
  // Until the flaky list is read, the Flaky filter cannot say that no test is flaky.
  const flakyUnknown = listed && show === "flaky" && !flakyQuery.data;
  const within = prefix ? rows.filter((t) => t.file === prefix || t.file?.startsWith(`${prefix}/`)) : rows;
  const groups = listed ? groupTests(within, show, flaky, name) : [];
  const first = useFirstOpen(JSON.stringify([ws, show, name, prefix]), groups, selected);
  const [folds, fold] = useFolds(ws, groups, selected);
  // Each result's count in the folder picked, on its tab (the name filter does not change them).
  const counts = Object.fromEntries(SHOWS.map((v) => [v, within.filter((t) => inView(t, v, flaky)).length])) as Record<
    Show,
    number
  >;
  const chosen = rows.find((t) => t.id === selected);
  const count = (f: (t: TestRow) => boolean) => rows.filter(f).length;
  // Files opens to the test picked while Sync is on.
  const target = at ?? selected;
  useFollow(ws, target ? { symbol: target } : undefined);
  const side = useFilesSide(ws, { selected: target });
  return (
    <Panes
      picked={selected ?? at}
      inspectorFor={at}
      title="Tests"
      side={side}
      meta={
        tests.data
          ? `${plural(rows.length, "test")} · ${num(count((t) => t.last_status === "passed"))} passed · ${num(counts.failed)} failed · ${num(counts.none)} not run${counts.broken ? ` · ${num(counts.broken)} broken` : ""}`
          : undefined
      }
      inspector={
        ws ? (
          chosen || at ? (
            <Beside ws={ws} at={at} onAt={onAt} item={chosen && "the test"}>
              {/* Keyed by test, so a run started for one test never shows on another. */}
              {chosen && <TestDetails key={chosen.id} ws={ws} test={chosen} onSymbol={onAt} />}
            </Beside>
          ) : undefined
        ) : undefined
      }
    >
      {ws && <TestActions ws={ws} tests={rows} read={tests.data !== undefined} discover={discover} />}
      <div className="cx-note-fields">
        {listed ? (
          <MenuTrigger>
            <Button className="cx-button">More views ▾</Button>
            <Popover className="cx-popover" placement="bottom start">
              <Menu aria-label="More views" className="cx-menu" onAction={(to) => void set({ view: String(to) }, true)}>
                {MORE_VIEWS.map(([id, label]) => (
                  <MenuItem key={id} id={id} className="cx-menu-item">
                    {label}
                  </MenuItem>
                ))}
              </Menu>
            </Popover>
          </MenuTrigger>
        ) : (
          <button type="button" className="cx-link" onClick={() => void set({ view: undefined, at: undefined }, true)}>
            ← Back to the list of tests
          </button>
        )}
        {!listed && <h2 className="cx-rel-head">{MORE_VIEWS.find(([id]) => id === view)?.[1]}</h2>}
        {/* The other views narrow to the folder even while no tests are found. */}
        {(rows.length > 0 || !listed) && (
          <FolderFilter ws={ws} value={prefix} onChange={(p) => void set({ in: p || undefined })} />
        )}
      </div>
      {listed && rows.length > 0 && (
        <div className="cx-tests-filters">
          <SearchField aria-label="Filter tests by name" className="cx-field cx-tests-filter" {...filter}>
            <Input className="cx-input" placeholder="Filter by test or file name" />
          </SearchField>
          <Segmented<Show>
            label="Show"
            value={show}
            options={[
              ["all", "All", counts.all],
              ["failed", "Failed", counts.failed],
              ["flaky", "Flaky", flakyQuery.data ? counts.flaky : undefined],
              ["broken", "Broken", counts.broken],
              ["none", "Not run", counts.none],
            ]}
            onChange={(to) => void set({ show: to === "all" ? undefined : to })}
          />
        </div>
      )}
      {ws && view === "gaps" && <TestGaps ws={ws} prefix={prefix} onSymbol={onSymbol} />}
      {ws && view === "unreached" && <TestUnreached ws={ws} prefix={prefix} onSymbol={onSymbol} />}
      {ws && view === "map" && (
        <TestMap ws={ws} prefix={prefix} live={rows} selected={selected} onSelect={setSelected} onSymbol={onSymbol} />
      )}
      {tests.isError && <p className="cx-empty">Could not load the tests. {tests.error.message}</p>}
      {tests.data && rows.length === 0 && listed && <p className="cx-empty">{emptyText(discover.job)}</p>}
      {flakyUnknown && flakyQuery.isError && (
        <p className="cx-empty" role="alert">
          Could not load the flaky tests. {flakyQuery.error.message}
        </p>
      )}
      {flakyUnknown && !flakyQuery.isError && ws && <p className="cx-empty cx-wait">Reading the flaky tests…</p>}
      {tests.data && rows.length > 0 && groups.length === 0 && listed && !flakyUnknown && (
        <p className="cx-empty">
          {within.length === 0
            ? `No tests in ${prefix}.`
            : name.trim()
              ? `No test or file name here contains “${name.trim()}”.`
              : show === "flaky"
                ? `No flaky tests${prefix && ` in ${prefix}`}: none has passed and failed on the same code.`
                : "No tests match. Show all to see every test."}
        </p>
      )}
      {groups.length > 0 && (
        <table className="cx-table cx-tests-table" aria-label="Tests by file">
          <thead>
            <tr>
              <th>Test</th>
              <th>Result</th>
              <th>Covers</th>
              <th className="cx-num">Time</th>
              <th>Last run</th>
            </tr>
          </thead>
          {groups.map((g) => {
            const open = folds[g.file] ?? first.has(g.file);
            return (
              <TestFile
                key={g.file}
                file={g.file}
                tests={g.tests}
                open={open}
                onFold={() => fold(g.file, !open)}
                flaky={flaky}
                selected={selected}
                onSelect={setSelected}
                onOpen={setSelected}
              />
            );
          })}
        </table>
      )}
    </Panes>
  );
}

/** What a test covers (TEST-02, `covers` on GET /tests): its strongest two linked symbols, each showing
 * its code in the inspector, then how many more. */
function Covers({ test, onOpen }: { test: TestRow; onOpen: (symbol: string) => void }) {
  const c = test.covers;
  // A server from before `covers` sends none: say nothing rather than "Nothing linked".
  if (!c) return null;
  if (c.count === 0) return <span className="cx-faint">Nothing linked</span>;
  const more = c.count - c.first.length;
  return (
    <span className="cx-tests-covers">
      {c.first.map((s) => (
        <button key={s.id} type="button" className="cx-link cx-mono" title={s.id} onClick={() => onOpen(s.id)}>
          {s.name}
        </button>
      ))}
      {more > 0 && <span className="cx-faint">{`+${num(more)} more`}</span>}
    </span>
  );
}

/** One file's part of the table (Screens.md "Tests"): a row that folds it, with how many tests it has and how
 * many failed, then a row for each test: name, result, what it covers, time and when it last ran. A file that
 * could not be collected is one row with its collect error. */
function TestFile(props: {
  file: string;
  tests: TestRow[];
  open: boolean;
  onFold: () => void;
  flaky: Set<string>;
  selected?: string;
  onSelect: (id: string) => void;
  /** Selects the test with the code of a symbol it covers in the inspector. */
  onOpen: (test: string, symbol: string) => void;
}) {
  const { file, tests, open, onFold, flaky, selected, onSelect, onOpen } = props;
  const [limit, setLimit] = useState(DRAWN);
  const failed = tests.filter((t) => failing(t) && !broken(t)).length;
  // A picked test is never among the rows left out.
  const shown = Math.max(limit, tests.findIndex((t) => t.id === selected) + 1);
  return (
    <tbody aria-label={file}>
      <tr className="cx-tests-file">
        <th colSpan={5} scope="rowgroup">
          <button type="button" className="cx-tests-fold" aria-expanded={open} onClick={onFold}>
            <span aria-hidden="true">{open ? "▾" : "▸"}</span> <span className="cx-mono">{file}</span>{" "}
            <span className="cx-faint">{num(tests.length)}</span>
            {failed > 0 && <span className="cx-tests-failed">{` ${num(failed)} failed`}</span>}
          </button>
        </th>
      </tr>
      {open &&
        tests.slice(0, shown).map((t) => (
          <tr key={t.id} className={t.id === selected ? "cx-tests-chosen" : undefined}>
            <td>
              <button
                type="button"
                className="cx-link cx-mono"
                aria-current={t.id === selected ? "true" : undefined}
                onClick={() => onSelect(t.id)}
              >
                {testName(t).name}
                {flaky.has(t.id) && <span className="cx-tag">Flaky</span>}
              </button>
              {broken(t) && t.collect_error && (
                <div className="cx-faint cx-tests-error">{brokenCause(t.collect_error)}</div>
              )}
            </td>
            <td>
              <StatusDot test={t} />
            </td>
            <td>{!broken(t) && <Covers test={t} onOpen={(symbol) => onOpen(t.id, symbol)} />}</td>
            <td className="cx-num">{duration(t.last_duration_ms)}</td>
            <td className="cx-faint">{t.last_run_at ? <When iso={t.last_run_at} /> : ""}</td>
          </tr>
        ))}
      {open && tests.length > shown && (
        <tr>
          <td colSpan={5}>
            <button type="button" className="cx-link" onClick={() => setLimit(shown + DRAWN)}>
              {`Show ${num(Math.min(DRAWN, tests.length - shown))} more of ${num(tests.length)} tests`}
            </button>
          </td>
        </tr>
      )}
    </tbody>
  );
}
