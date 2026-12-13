import { useQuery } from "@tanstack/react-query";
import { must, useApi } from "../api.tsx";
import { When } from "./time.tsx";

/** How many runs the inspector shows (the server's default page). */
export const RUNS_SHOWN = 50;

const WORDS: Record<string, string> = {
  passed: "Passed",
  failed: "Failed",
  error: "Error",
  skipped: "Skipped",
};

/** The ids of the tests that passed and failed on the same code (TEST-06; `GET /tests?last=flaky`). */
export function useFlakyTests(ws: string | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["tests-flaky", ws],
    enabled: Boolean(ws),
    queryFn: async (): Promise<Set<string>> => {
      const ids = new Set<string>();
      for (let offset = 0; ; offset += 1000) {
        const data = must(
          (
            await api.GET("/api/v1/ws/{ws}/tests", {
              params: { path: { ws: ws ?? "" }, query: { last: "flaky", limit: 1000, offset } },
            })
          ).data,
        );
        for (const t of data.items) ids.add(t.id);
        if (ids.size >= data.total || data.items.length === 0) return ids;
      }
    },
  });
}

/** One test's runs, newest first, each with the code it ran on, and whether it is flaky (TEST-06;
 * `GET /tests/history`). The code version is a digest of the indexed files (ADR-40), not a git commit:
 * two runs with one version ran on the same code. */
export function TestRuns({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const history = useQuery({
    queryKey: ["test-history", ws, id],
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/tests/history", {
            params: { path: { ws }, query: { test: id, limit: RUNS_SHOWN } },
          })
        ).data,
      ),
  });
  return (
    <section className="cx-rel" aria-label="Run history">
      <h3 className="cx-rel-head">Run history</h3>
      {history.isError && <p className="cx-empty">Could not load the run history. {history.error.message}</p>}
      {history.data && (
        <>
          {history.data.flaky && (
            <p className="cx-banner" role="status">
              Flaky: this test has passed and failed on the same code.
            </p>
          )}
          {history.data.runs.length === 0 ? (
            <p className="cx-empty">This test has not run yet.</p>
          ) : (
            <ol className="cx-rel-list" aria-label="Runs">
              {history.data.runs.map((r) => (
                <li key={r.run_id} className="cx-history-row">
                  <span>
                    <strong>{WORDS[r.status] ?? r.status}</strong>{" "}
                    <span className="cx-faint">
                      <When iso={r.started_at} />
                      {r.duration_ms != null &&
                        ` · ${r.duration_ms < 1000 ? `${r.duration_ms} ms` : `${(r.duration_ms / 1000).toFixed(1)} s`}`}
                      {" · "}
                      {r.code_rev ? (
                        <>
                          code version <span className="cx-mono">{r.code_rev.slice(0, 7)}</span>
                        </>
                      ) : (
                        "code version not recorded"
                      )}
                    </span>
                  </span>
                  {r.message && r.status !== "passed" && <span className="cx-reading">{r.message.split("\n")[0]}</span>}
                </li>
              ))}
            </ol>
          )}
          {history.data.runs.length >= RUNS_SHOWN && (
            <p className="cx-faint">The {RUNS_SHOWN} latest runs are shown.</p>
          )}
        </>
      )}
    </section>
  );
}
