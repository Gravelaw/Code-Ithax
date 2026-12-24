import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useLiveJob } from "../live.ts";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";
import { num, pct, plural } from "./words.ts";

type Snapshot = components["schemas"]["StatsSnapshotOut"];

/** How many snapshots the block asks for: the latest commits the server kept a snapshot for. */
export const TREND_LIMIT = 200;

type Series = {
  label: string;
  value: (s: Snapshot) => number | null;
  show: (v: number) => string;
};

/** The lines, each read from a snapshot; null where a snapshot has no value (a share with nothing to
 * divide), which leaves a gap rather than a zero. */
const SERIES: Series[] = [
  { label: "Code lines", value: (s) => s.app.code, show: num },
  { label: "Functions and classes", value: (s) => s.symbols, show: num },
  { label: "Tests found", value: (s) => s.test_counts?.discovered ?? null, show: num },
  {
    label: "Failing tests",
    value: (s) => (s.test_counts ? s.test_counts.failed + s.test_counts.error : null),
    show: num,
  },
  { label: "Functions with a test", value: (s) => s.function_share, show: pct },
  { label: "Lines reached", value: (s) => s.line_share, show: pct },
];

const W = 160;
const H = 36;

/** One series as an SVG polyline over the snapshots, oldest at the left. A run of missing values breaks
 * the line, and a value alone between gaps is a dot. The y axis spans the series' own lowest to highest value. */
export function sparkPath(values: (number | null)[]): string {
  const known = values.filter((v): v is number => v != null);
  if (known.length === 0) return "";
  const lo = Math.min(...known);
  const hi = Math.max(...known);
  const x = (i: number) => (values.length === 1 ? W / 2 : (i * W) / (values.length - 1));
  const y = (v: number) => (hi === lo ? H / 2 : H - 2 - ((v - lo) * (H - 4)) / (hi - lo));
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v == null) {
      pen = false;
      return;
    }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)} `;
    // A value with no neighbour would be a lone moveto, which draws nothing: a tiny step lets the round
    // cap show it as a dot.
    if (!pen && values[i + 1] == null) d += "h0.01 ";
    pen = true;
  });
  return d.trim();
}

const shortRev = (rev: string) => rev.slice(0, 7);

/** Offers to add the commits from before the first index, which a read of the git history counts (ADR-42). */
function Earlier({ ws }: { ws: string }) {
  const api = useApi();
  const walk = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/history/walk", { params: { path: { ws } } })).data),
    "history read",
    ["history", "hotspots", "stats-trend"],
    undefined,
    (end) => end.state === "done" && !end.result?.trend,
  );
  const live = useLiveJob(ws, "history.walk");
  const walking = walk.running || Boolean(live);
  // A clone without its history (`--depth 1`), or without the files of its older commits, has none to count.
  if (walk.job?.state === "done" && !walk.job.result?.trend)
    return (
      <p className="cx-faint" role="status">
        The git history was read, and this clone holds no earlier commit that could be counted.
      </p>
    );
  return (
    <>
      <p className="cx-faint">
        Any commits from before the first index are not here yet: reading the git history adds them.
      </p>
      <Button className="cx-button" onPress={walk.run} isDisabled={walking}>
        {walking ? "Reading the git history" : "Add earlier commits"}
      </Button>
      {walk.error && (
        <p className="cx-empty" role="alert">
          {walk.error}
        </p>
      )}
      <JobRetry run={walk} />
    </>
  );
}

/** How the project changed over its recent commits (STATS-08; Screens.md "Project stats"): one small line
 * per measure over the stats snapshots, oldest first (`GET /stats/trend`), with the first and latest
 * values in words and every snapshot in a table. */
export function StatsTrend({ ws, prefix = "" }: { ws: string; prefix?: string }) {
  const api = useApi();
  const trend = useQuery({
    queryKey: ["stats-trend", ws],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/stats/trend", { params: { path: { ws }, query: { limit: TREND_LIMIT } } }))
          .data,
      ),
  });
  const items = trend.data?.items ?? [];
  const first = items[0];
  const last = items.at(-1);
  // Counted from the git history (ADR-42): the commit's files were read, its tests never looked at.
  const past = items.filter((s) => !s.test_counts).length;
  return (
    <section className="cx-stats-block" aria-labelledby="cx-trend-title">
      <h2 id="cx-trend-title" className="cx-block-title">
        Trend
      </h2>
      {prefix && <p className="cx-faint">Of the whole project: snapshots are not kept per folder.</p>}
      {trend.isError && <p className="cx-empty">Could not load the trend. {trend.error.message}</p>}
      {trend.data && items.length === 0 && (
        <p className="cx-empty">No snapshots yet: one is kept for each commit the index sees, and after test runs.</p>
      )}
      {first && last && (
        <>
          <p className="cx-faint">
            {items.length === 1
              ? `One snapshot, at commit ${shortRev(last.rev)}. The lines start with the next commit.`
              : `${num(items.length)} snapshots, from commit ${shortRev(first.rev)} to ${shortRev(last.rev)}${
                  items.length >= TREND_LIMIT ? ` (the latest ${TREND_LIMIT})` : ""
                }.`}
          </p>
          {past > 0 && (
            <p className="cx-faint">
              {`${plural(past, "commit")} from before the first index ${past === 1 ? "was" : "were"} counted from the git history, which says nothing of tests.`}
            </p>
          )}
          {trend.data?.uncounted && <Earlier ws={ws} />}
          <ul className="cx-trend" aria-label="Trend lines">
            {SERIES.map((series) => {
              const values = items.map(series.value);
              const from = values.find((v) => v != null);
              const to = [...values].reverse().find((v) => v != null);
              const words =
                to == null
                  ? "none yet"
                  : from == null || items.length === 1 || from === to
                    ? series.show(to)
                    : `${series.show(from)} to ${series.show(to)}`;
              return (
                <li key={series.label} className="cx-trend-item">
                  <span className="cx-kpi-label">{series.label}</span>
                  <svg
                    className="cx-spark"
                    viewBox={`0 0 ${W} ${H}`}
                    width={W}
                    height={H}
                    aria-hidden="true"
                    focusable="false"
                  >
                    <path d={sparkPath(values)} />
                  </svg>
                  <span className="cx-num">{words}</span>
                </li>
              );
            })}
          </ul>
          <details>
            <summary>Every snapshot</summary>
            <table className="cx-table" aria-label="Snapshots">
              <thead>
                <tr>
                  <th>Commit</th>
                  <th>Date</th>
                  {SERIES.map((series) => (
                    <th key={series.label} className="cx-num">
                      {series.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {items.map((s) => (
                  <tr key={`${s.rev} ${s.taken_at}`}>
                    <td className="cx-mono">{shortRev(s.rev)}</td>
                    <td>{new Date(s.taken_at).toLocaleString()}</td>
                    {SERIES.map((series) => {
                      const v = series.value(s);
                      return (
                        <td key={series.label} className="cx-num">
                          {v != null ? series.show(v) : s.test_counts ? "none" : "not known"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </section>
  );
}
