import { ApiError } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { jobWords, useLiveJob } from "../live.ts";
import type { TestRow } from "../model.ts";
import { useWorkspace } from "../workspace.ts";
import { OpenInEditor } from "./explorer/OpenInEditor.tsx";
import { useJobRun } from "./jobs.ts";
import { Panes } from "./Panes.tsx";
import "./explorer/explorer.css";
import "./tests.css";

const PAGE = 1000; // the server's largest page
const route = getRouteApi("/tests");
type Show = "all" | "failed" | "none";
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
export function testName(t: TestRow): { file: string; name: string } {
  const node = t.id.startsWith(`${t.framework}:`) ? t.id.slice(t.framework.length + 1) : t.id;
  const cut = node.indexOf("::");
  const file = t.file ?? (cut < 0 ? node : node.slice(0, cut));
  return { file, name: cut < 0 ? "(collecting the file)" : node.slice(cut + 2) };
}

/** The server takes at most this many test ids in one run. */
export const MAX_IDS = 1000;

const failing = (t: TestRow) => t.last_status === "failed" || t.last_status === "error";

/** Tests grouped by file in reading order, broken ones first since nothing in them can run. */
export function groupTests(tests: TestRow[], show: Show): { file: string; tests: TestRow[] }[] {
  const keep = tests.filter((t) =>
    show === "failed" ? failing(t) || t.state === "broken" : show === "none" ? t.last_status == null : true,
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
    ["tests"],
  );
  const runAll = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: {} })).data),
    "test run",
    ["tests"],
  );
  const failed = tests.filter(failing).map((t) => t.id);
  const runFailed = useJobRun(
    ws,
    async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/tests/run", { params: { path: { ws } }, body: { test_ids: failed } })).data,
      ),
    "test run",
    ["tests"],
  );
  const live = [useLiveJob(ws, "tests.discover"), useLiveJob(ws, "tests.run")].find(Boolean);
  const busy = Boolean(live) || discover.running || runAll.running || runFailed.running;
  const error = discover.error ?? runAll.error ?? runFailed.error;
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
    </div>
  );
}

/** What a test is linked to (TEST-02, TEST-03): `GET /tests/links`, which counts links made from the
 * test, its test class or its file's module (ADR-33), the same rule as a symbol's Tests tab. Each
 * symbol opens on the graph. */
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
        // A test the server no longer knows (a discovery ran in between) links to nothing; any other
        // 404, such as a closed workspace, is an error.
        if (e instanceof ApiError && e.problem.status === 404 && e.problem.detail === `no test ${id}`) return [];
        throw e;
      }
    },
  });
  if (links.isError)
    return <p className="cx-empty">Could not load what this test is linked to. {links.error.message}</p>;
  if (!links.data) return null;
  return (
    <section className="cx-rel" aria-label="Tests these">
      <h3 className="cx-rel-head">
        Tests these <span className="cx-faint">{links.data.length}</span>
      </h3>
      {links.data.length === 0 ? (
        <p className="cx-faint">No symbol is linked to this test yet.</p>
      ) : (
        <ul className="cx-rel-list">
          {links.data.map((l) => (
            <li key={l.id}>
              <button
                type="button"
                className="cx-edge-row"
                onClick={() => navigate({ to: "/explorer", search: { symbol: l.id } })}
              >
                <span className="cx-mono">{l.name}</span>
                <span className="cx-faint">{l.path}</span>
                <span className="cx-faint">{l.link_confidence} confidence</span>
              </button>
            </li>
          ))}
        </ul>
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
    ["tests"],
  );
  const params = Object.entries(test.params);
  const busy = [useLiveJob(ws, "tests.discover"), useLiveJob(ws, "tests.run")].some(Boolean);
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
        {test.symbol_id && (
          <Button
            className="cx-button"
            onPress={() => navigate({ to: "/explorer", search: { symbol: test.symbol_id ?? "" } })}
          >
            Show on graph
          </Button>
        )}
      </div>
      <LinkedSymbols ws={ws} id={test.id} />
      {again.error && (
        <p className="cx-empty" role="alert">
          {again.error}
        </p>
      )}
    </>
  );
}

/** The project's tests grouped by file with their last result (TEST-01, TEST-04, TEST-05; Screens.md "Tests"). */
export function TestsScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id;
  const [show, setShow] = useState<Show>("all");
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
  const groups = groupTests(rows, show);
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
        onSelectionChange={(keys) => setShow([...keys][0] as Show)}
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
      </ToggleButtonGroup>
      {tests.isError && <p className="cx-empty">Could not load the tests. {tests.error.message}</p>}
      {tests.data && rows.length === 0 && (
        <p className="cx-empty">No tests found yet. Find tests to look for them with the project's own Python.</p>
      )}
      {tests.data && rows.length > 0 && groups.length === 0 && (
        <p className="cx-empty">No tests match. Show all to see every test.</p>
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
