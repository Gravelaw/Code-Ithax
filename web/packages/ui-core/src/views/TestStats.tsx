import type { components } from "@codeithax/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Input, Label, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import { useFolderHint } from "./folderHint.ts";
import { TrustNotice, trustCommandFor } from "./TrustNotice.tsx";

type Counts = components["schemas"]["TestCountsOut"];
type GroupBy = "framework" | "language" | "folder";

const LANGUAGES: Record<string, string> = {
  python: "Python",
  cpp: "C++",
  typescript: "TypeScript",
  javascript: "JavaScript",
};

/** A group's name. The server keys a folder group by the folder one level below the prefix, so the test
 * files right under the prefix carry the prefix itself; under the project root their key is "", which
 * also holds tests with no file. */
const groupName = (by: GroupBy, key: string, prefix: string) => {
  if (by === "language") return LANGUAGES[key] ?? key;
  if (by !== "folder") return key || "(unknown)";
  if (prefix === "") return key || "(top level)";
  if (key === prefix) return "(right here)";
  // A file as the filter: its tests carry the file's folder, which holds the file, not the other way round.
  // A file at the project root has no folder: its key is "".
  return key === "" || prefix.startsWith(`${key}/`) ? "(this file)" : key;
};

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

/** Test stats under a folder or file (STATS-04, STATS-05; Screens.md "Project stats"): tests by state and
 * by last result, also per framework, language or folder, the
 * share of functions a test is linked to, and the share of measured lines some test reaches
 * (`GET /tests/summary`). */
export function TestStats({ ws }: { ws: string }) {
  // Keyed on the workspace, so another workspace starts with no folder and none of the last one's numbers.
  return <WorkspaceTestStats key={ws} ws={ws} />;
}

function WorkspaceTestStats({ ws }: { ws: string }) {
  const hint = useFolderHint(ws, " (Enter to apply)");
  const api = useApi();
  const workspace = useWorkspace().data?.find((w) => w.id === ws);
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const [groupBy, setGroupBy] = useState<GroupBy>("framework");
  const summary = useQuery({
    queryKey: ["test-summary", ws, prefix, groupBy],
    placeholderData: keepPreviousData,
    // Kept with the grouping it was asked with, so groups still show under their own heading while
    // another grouping loads.
    queryFn: async () => ({
      ...must(
        (
          await api.GET("/api/v1/ws/{ws}/tests/summary", {
            params: { path: { ws }, query: { prefix, group_by: groupBy } },
          })
        ).data,
      ),
      by: groupBy,
    }),
  });
  const s = summary.data;
  // Worded from the folder the numbers are for, not the one being loaded.
  const shown = s?.path_prefix ?? prefix;
  const where = shown ? `under ${shown}` : "in the project";
  const tests = s ? s.tests.discovered : 0;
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
        <Input className="cx-input" placeholder={hint} />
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
          {tests === 0 && workspace?.trusted === false ? (
            // Beta run: "No tests found" on an untrusted workspace while Flows listed its tests. Finding
            // tests runs the project's code, so none can be found until the folder is trusted.
            <TrustNotice
              command={trustCommandFor(workspace.root)}
              what="No tests have been found yet. Finding tests"
              folder={workspace.root}
            />
          ) : tests === 0 ? (
            <p className="cx-empty">No tests found {where}. Find tests on the Tests screen.</p>
          ) : (
            <>
              <dl className="cx-kinds" aria-label="Tests by state">
                <div>
                  <dt>Found</dt>
                  <dd className="cx-num">{fmt.format(s.tests.discovered)}</dd>
                </div>
                <div>
                  <dt>Runnable</dt>
                  <dd className="cx-num">{fmt.format(s.tests.runnable)}</dd>
                </div>
                <div>
                  <dt>Broken</dt>
                  <dd className="cx-num">{fmt.format(s.tests.broken)}</dd>
                </div>
              </dl>
              <dl className="cx-kinds" aria-label="Tests by last result">
                {RESULTS.filter(([k]) => s.tests[k] > 0).map(([k, words]) => (
                  <div key={k}>
                    <dt>{words}</dt>
                    <dd className="cx-num">{fmt.format(s.tests[k])}</dd>
                  </div>
                ))}
              </dl>
            </>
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
          {tests > 0 && (
            <>
              <label className="cx-field-label">
                Group tests by{" "}
                <select className="cx-input" value={groupBy} onChange={(e) => setGroupBy(e.target.value as GroupBy)}>
                  <option value="framework">Framework</option>
                  <option value="language">Language</option>
                  <option value="folder">Folder</option>
                </select>
              </label>
              <table className="cx-table" aria-label={`Tests by ${s.by}`}>
                <thead>
                  <tr>
                    <th>{s.by[0]?.toUpperCase() + s.by.slice(1)}</th>
                    <th className="cx-num">Found</th>
                    <th className="cx-num">Runnable</th>
                    <th className="cx-num">Broken</th>
                    {RESULTS.map(([k, words]) => (
                      <th key={k} className="cx-num">
                        {words}
                      </th>
                    ))}
                    <th className="cx-num">Flaky</th>
                  </tr>
                </thead>
                <tbody>
                  {(s.groups ?? []).map((g) => (
                    <tr key={g.key}>
                      <td className="cx-mono">{groupName(s.by, g.key, s.path_prefix)}</td>
                      <td className="cx-num">{fmt.format(g.tests.discovered)}</td>
                      <td className="cx-num">{fmt.format(g.tests.runnable)}</td>
                      <td className="cx-num">{fmt.format(g.tests.broken)}</td>
                      {RESULTS.map(([k]) => (
                        <td key={k} className="cx-num">
                          {fmt.format(g.tests[k])}
                        </td>
                      ))}
                      <td className="cx-num">{fmt.format(g.tests.flaky)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </>
      )}
    </section>
  );
}
