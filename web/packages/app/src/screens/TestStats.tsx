import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Input, Label, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";

type Counts = components["schemas"]["TestCountsOut"];

const fmt = new Intl.NumberFormat("en");
const pct = (share: number) => `${Math.round(share * 100)}%`;

/** Last results in the words the Tests screen uses, in its order. Broken tests are also counted by their
 * last result (TestCountsOut), so they are said apart, not as one more group. */
const RESULTS: [keyof Counts, string][] = [
  ["passed", "Passed"],
  ["failed", "Failed"],
  ["error", "Error"],
  ["skipped", "Skipped"],
  ["none", "Not run"],
];

/** Test stats under a folder or file (STATS-05; Screens.md "Project stats"): tests by last result, the
 * share of functions a test is linked to, and the share of measured lines some test reaches
 * (`GET /tests/summary`). */
export function TestStats({ ws }: { ws: string }) {
  // Keyed on the workspace, so another workspace starts with no folder and none of the last one's numbers.
  return <WorkspaceTestStats key={ws} ws={ws} />;
}

function WorkspaceTestStats({ ws }: { ws: string }) {
  const api = useApi();
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const summary = useQuery({
    queryKey: ["test-summary", ws, prefix],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/tests/summary", { params: { path: { ws }, query: { prefix } } })).data),
  });
  const s = summary.data;
  // Worded from the folder the numbers are for, not the one being loaded.
  const shown = s?.path_prefix ?? prefix;
  const where = shown ? `under ${shown}` : "in the project";
  const tests = s ? RESULTS.reduce((n, [k]) => n + s.tests[k], 0) : 0;
  return (
    <section className="cx-stats-block" aria-labelledby="cx-tests-title">
      <h2 id="cx-tests-title" className="cx-block-title">
        Tests
      </h2>
      <SearchField
        className="cx-field"
        value={draft}
        onChange={setDraft}
        onSubmit={() => setPrefix(draft.trim())}
        onClear={() => setPrefix("")}
      >
        <Label className="cx-field-label">Folder or file</Label>
        <Input className="cx-input" placeholder="src/app (Enter to apply)" />
      </SearchField>
      {summary.isError && <p className="cx-empty">Could not load the test stats. {summary.error.message}</p>}
      {s && (
        <>
          <div className="cx-kpis">
            <div className="cx-kpi">
              <span className="cx-kpi-label">Functions with a test</span>
              <span className="cx-kpi-value">{s.function_share == null ? "none" : pct(s.function_share)}</span>
              <span className="cx-faint">
                {s.functions === 0
                  ? `no functions ${where}`
                  : `${fmt.format(s.tested)} of ${fmt.format(s.functions)} ${where}`}
              </span>
            </div>
            <div className="cx-kpi">
              <span className="cx-kpi-label">Lines reached</span>
              <span className="cx-kpi-value">{s.line_share == null ? "not measured" : pct(s.line_share)}</span>
              <span className="cx-faint">
                {s.measured_files === 0
                  ? "Measure coverage from a test on the Tests screen"
                  : `${fmt.format(s.reached)} of ${fmt.format(s.executable)} in ${fmt.format(s.measured_files)} measured file${s.measured_files === 1 ? "" : "s"}`}
              </span>
            </div>
          </div>
          {tests === 0 ? (
            <p className="cx-empty">No tests found {where}. Find tests on the Tests screen.</p>
          ) : (
            <dl className="cx-kinds" aria-label="Tests by last result">
              {RESULTS.filter(([k]) => s.tests[k] > 0).map(([k, words]) => (
                <div key={k}>
                  <dt>{words}</dt>
                  <dd className="cx-num">{fmt.format(s.tests[k])}</dd>
                </div>
              ))}
            </dl>
          )}
          {s.tests.flaky > 0 && (
            <p className="cx-faint">
              {fmt.format(s.tests.flaky)} of these {s.tests.flaky === 1 ? "is" : "are"} flaky (passed and failed on the
              same code).
            </p>
          )}
          {s.tests.broken > 0 && (
            <p className="cx-faint">
              {fmt.format(s.tests.broken)} of these {s.tests.broken === 1 ? "is" : "are"} broken (the file fails to
              collect).
            </p>
          )}
        </>
      )}
    </section>
  );
}
