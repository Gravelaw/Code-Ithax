import { ApiError, type components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { Fragment, useState } from "react";
import { Button, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { jobWords, useLiveJob } from "../live.ts";
import type { TestRow } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { OpenInEditor } from "./explorer/OpenInEditor.tsx";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import { Panes } from "./Panes.tsx";
import { TestGaps } from "./TestGaps.tsx";
import { TestRuns, useFlakyTests } from "./TestRuns.tsx";
import { TestUnreached } from "./TestUnreached.tsx";
import { TrustNotice, trustCommandFor } from "./TrustNotice.tsx";
import "./explorer/explorer.css";
import "./tests.css";

const PAGE = 1000; // the server's largest page
const route = getRouteApi("/tests");
type Show = "all" | "failed" | "none" | "flaky";
type Tone = "pass" | "fail" | "warn" | "neutral";

/** A test's last result as a word and a dot tone; a test that cannot be collected is broken. */
export function testStatus(t: TestRow): { word: string; tone: Tone } {
  if (t.state === "broken") return { word: "Broken", tone: "fail" };
  switch (t.last_status) {
    case "passed":
      return { word: "Passed", tone: "pass" };
    case "failed":
      return { word: "Failed", tone: "fail" };
    case "error":
      return { word: "Error", tone: "fail" };
    case "skipped":
      return { word: "Skipped", tone: "warn" };
    default:
      return { word: "Not run", tone: "neutral" };
  }
}

/** The file a test is in, and its name inside that file. Ids are `framework:file::Class::test[param]`;
 * a file that failed to collect is `framework:file`, with no test name. */
export function testName(t: Pick<TestRow, "id" | "framework" | "file">): { file: string; name: string } {
  const node = t.id.startsWith(`${t.framework}:`) ? t.id.slice(t.framework.length + 1) : t.id;
  const cut = node.indexOf("::");
  const file = t.file ?? (cut < 0 ? node : node.slice(0, cut));
  return { file, name: cut < 0 ? "(collecting the file)" : node.slice(cut + 2) };
}

/** The server takes at most this many test ids in one run. */
export const MAX_IDS = 1000;

const failing = (t: TestRow) => t.last_status === "failed" || t.last_status === "error";

/** Tests grouped by file in reading order, broken ones first since nothing in them can run. */
export function groupTests(
  tests: TestRow[],
  show: Show,
  flaky: Set<string> = new Set(),
): { file: string; tests: TestRow[] }[] {
  const keep = tests.filter((t) =>
    show === "failed"
      ? failing(t) || t.state === "broken"
      : show === "none"
        ? t.last_status == null
        : show === "flaky"
          ? flaky.has(t.id)
          : true,
  );
  const byFile = new Map<string, TestRow[]>();
  for (const t of keep) {
    const f = testName(t).file;
    byFile.set(f, [...(byFile.get(f) ?? []), t]);
  }
  const broken = (g: TestRow[]) => g.some((t) => t.state === "broken");
  return [...byFile]
    .map(([file, rows]) => ({ file, tests: rows.sort((a, b) => (a.line ?? 0) - (b.line ?? 0)) }))
    .sort((a, b) => Number(broken(b.tests)) - Number(broken(a.tests)) || a.file.localeCompare(b.file));
}

export function StatusDot({ test }: { test: TestRow }) {
  const s = testStatus(test);
  return (
    <span className="cx-status-text">
      <span className={`cx-dot cx-dot-${s.tone}`} aria-hidden="true" />
      {s.word}
    </span>
  );
}

function duration(ms: number | null): string {
  if (ms == null) return "";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** Find tests, run them all or only the failing ones, and say what the run is doing. */
function TestActions({ ws, tests }: { ws: string; tests: TestRow[] }) {
  const api = useApi();
  const discover = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/tests/discover", { params: { path: { ws } } })).data),
    "test discovery",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
  const runAll = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: {} })).data),
    "test run",
    ["tests", "test-gaps", "tests-flaky", "test-history"],
  );
  const failed = tests.filter(failing).map((t) => t.id);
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
  // A run with a problem to show comes first; a cancelled one has none but can still be retried.
  const runs = [discover, runAll, runFailed];
  const shown = runs.find((r) => r.error) ?? runs.find((r) => r.retry);
  // Untrusted: say how to trust it, up front and in place of the refusal, until the workspace is trusted.
  const { workspace } = useWorkspace();
  const refused = runs.find((r) => r.untrusted)?.untrusted;
  const trust =
    workspace?.trusted === true
      ? undefined
      : (refused ?? (workspace?.trusted === false ? trustCommandFor(workspace.root) : undefined));
  const error = shown?.untrusted ? undefined : shown?.error;
  return (
    <div className="cx-tests-actions">
      <Button className="cx-button" onPress={discover.run} isDisabled={busy}>
        Find tests
      </Button>
      <Button className="cx-button" onPress={runAll.run} isDisabled={busy || tests.length === 0}>
        Run all tests
      </Button>
      <Button
        className="cx-button"
        onPress={runFailed.run}
        isDisabled={busy || failed.length === 0 || failed.length > MAX_IDS}
      >
        Run failed tests{failed.length > 0 ? ` (${failed.length})` : ""}
      </Button>
      {failed.length > MAX_IDS && (
        <span className="cx-faint">More than {MAX_IDS} tests failed: run all tests instead.</span>
      )}
      {live && (
        <span className="cx-faint" role="status">
          {jobWords(live)}
        </span>
      )}
      {error && (
        <p className="cx-empty" role="alert">
          {error}
        </p>
      )}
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
 * opens on the graph. */
function LinkedSymbols({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const navigate = useNavigate();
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
        Tests these <span className="cx-faint">{rows.length}</span>
      </h3>
      {rows.length === 0 ? (
        <p className="cx-faint">No symbol is linked to this test yet.</p>
      ) : (
        <ul className="cx-rel-list">
          {rows.map((r) => {
            const c = ran.get(r.id);
            const pct = c ? Math.round(c.line_ratio * 100) : undefined;
            return (
              <li key={r.id}>
                <button
                  type="button"
                  className="cx-edge-row"
                  onClick={() => navigate({ to: "/explorer", search: { symbol: r.id } })}
                >
                  <span className="cx-mono">{r.name}</span>
                  {r.path && <span className="cx-faint">{r.path}</span>}
                  {r.confidence && <span className="cx-faint">{r.confidence} confidence</span>}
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

/** One test: its last result and message, where it is, and a button to run it again (TEST-04, TEST-05). */
function TestDetails({ ws, test }: { ws: string; test: TestRow }) {
  const api = useApi();
  const navigate = useNavigate();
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
        {test.symbol_id && (
          <Button
            className="cx-button"
            onPress={() => navigate({ to: "/explorer", search: { symbol: test.symbol_id ?? "" } })}
          >
            Show on graph
          </Button>
        )}
      </div>
      <TestRuns ws={ws} id={test.id} />
      <LinkedSymbols ws={ws} id={test.id} />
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
  const [show, setShow] = useState<Show | "gaps" | "unreached">("all");
  const navigate = useNavigate();
  const selected = route.useSearch().test;
  const setSelected = (test: string) => navigate({ to: "/tests", search: { test } });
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
  const flakyQuery = useFlakyTests(ws);
  const flaky = flakyQuery.data ?? new Set<string>();
  // Until the flaky list is read, the Flaky view cannot say that no test is flaky.
  const flakyUnknown = show === "flaky" && !flakyQuery.data;
  // Coverage gaps and unreached lines replace the list of tests (TEST-07).
  const groups = show === "gaps" || show === "unreached" ? [] : groupTests(rows, show, flaky);
  const chosen = rows.find((t) => t.id === selected);
  const count = (f: (t: TestRow) => boolean) => rows.filter(f).length;
  return (
    <Panes
      title="Tests"
      meta={
        tests.data
          ? `${rows.length} tests · ${count((t) => t.last_status === "passed")} passed · ${count(failing)} failed · ${count((t) => t.last_status == null)} not run`
          : undefined
      }
      inspector={
        ws ? (
          chosen ? (
            // Keyed by test, so a run started for one test never shows on another.
            <TestDetails key={chosen.id} ws={ws} test={chosen} />
          ) : (
            <p className="cx-empty">Select a test to see its last result.</p>
          )
        ) : null
      }
    >
      {ws && <TestActions ws={ws} tests={rows} />}
      <ToggleButtonGroup
        aria-label="Show"
        className="cx-segmented"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={[show]}
        onSelectionChange={(keys) => setShow([...keys][0] as Show | "gaps" | "unreached")}
      >
        <ToggleButton id="all" className="cx-seg-item">
          All
        </ToggleButton>
        <ToggleButton id="failed" className="cx-seg-item">
          Failed
        </ToggleButton>
        <ToggleButton id="none" className="cx-seg-item">
          Not run
        </ToggleButton>
        <ToggleButton id="flaky" className="cx-seg-item">
          Flaky
        </ToggleButton>
        <ToggleButton id="gaps" className="cx-seg-item">
          Coverage gaps
        </ToggleButton>
        <ToggleButton id="unreached" className="cx-seg-item">
          Unreached lines
        </ToggleButton>
      </ToggleButtonGroup>
      {ws && show === "gaps" && <TestGaps ws={ws} />}
      {ws && show === "unreached" && <TestUnreached ws={ws} />}
      {tests.isError && <p className="cx-empty">Could not load the tests. {tests.error.message}</p>}
      {tests.data && rows.length === 0 && show !== "gaps" && show !== "unreached" && (
        <p className="cx-empty">No tests found yet. Find tests to look for them with the project's own Python.</p>
      )}
      {flakyUnknown && flakyQuery.isError && (
        <p className="cx-empty" role="alert">
          Could not load the flaky tests. {flakyQuery.error.message}
        </p>
      )}
      {flakyUnknown && !flakyQuery.isError && ws && <p className="cx-empty">Reading the flaky tests…</p>}
      {tests.data &&
        rows.length > 0 &&
        groups.length === 0 &&
        show !== "gaps" &&
        show !== "unreached" &&
        !flakyUnknown && (
          <p className="cx-empty">
            {show === "flaky"
              ? "No flaky tests: none has passed and failed on the same code."
              : "No tests match. Show all to see every test."}
          </p>
        )}
      {groups.map((g) => {
        const broken = g.tests.find((t) => t.state === "broken");
        return (
          <section key={g.file} className="cx-tests-file" aria-label={g.file}>
            <h2 className="cx-rel-head">
              {g.file} <span className="cx-faint">{g.tests.length}</span>
            </h2>
            {broken?.collect_error && (
              <p className="cx-banner" role="status">
                This file could not be collected, so its tests cannot run. {broken.collect_error.split("\n")[0]}
              </p>
            )}
            <ul className="cx-rel-list">
              {g.tests.map((t) => (
                <li key={t.id}>
                  <button
                    type="button"
                    className="cx-edge-row"
                    aria-pressed={t.id === selected}
                    onClick={() => setSelected(t.id)}
                  >
                    <span className="cx-mono">{testName(t).name}</span>
                    <StatusDot test={t} />
                    {flaky.has(t.id) && <span className="cx-tag">Flaky</span>}
                    <span className="cx-faint">{duration(t.last_duration_ms)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </Panes>
  );
}
