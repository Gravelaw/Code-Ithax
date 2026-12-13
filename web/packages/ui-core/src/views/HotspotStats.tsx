import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { Button, Input, Label, SearchField } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useLiveJob } from "../live.ts";
import { parentLabel } from "./explorer/focus/layout.ts";
import { localDate } from "./explorer/History.tsx";
import { useFolderHint } from "./folderHint.ts";
import { JobRetry } from "./JobRetry.tsx";
import { useJobRun } from "./jobs.ts";

/** How many hotspots the block lists; the count is always whole. */
export const HOTSPOT_LIMIT = 20;
/** The windows a person can pick, in walked commits. */
export const WINDOWS = [100, 500, 2000] as const;

const fmt = new Intl.NumberFormat("en");

/** Hotspots (HIST-05, ADR-55; Screens.md "Project stats"): symbols that change often and are large,
 * scored by their changes over the newest walked commits times their lines now (`GET /history/hotspots`).
 * Before the git history has been read, the block offers to read it (`POST /history/walk`). */
export function HotspotStats({ ws }: { ws: string }) {
  // Keyed on the workspace, so another workspace starts with no folder and none of the last one's rows.
  return <WorkspaceHotspots key={ws} ws={ws} />;
}

function WorkspaceHotspots({ ws }: { ws: string }) {
  const hint = useFolderHint(ws, " (Enter to apply)");
  const api = useApi();
  const navigate = useNavigate();
  const [draft, setDraft] = useState("");
  const [prefix, setPrefix] = useState("");
  const [commits, setCommits] = useState<number>(500);
  const hot = useQuery({
    queryKey: ["hotspots", ws, prefix, commits],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history/hotspots", {
            params: { path: { ws }, query: { commits, prefix, limit: HOTSPOT_LIMIT } },
          })
        ).data,
      ),
  });
  const walk = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/history/walk", { params: { path: { ws } } })).data),
    "history read",
    ["history", "hotspots"],
  );
  const live = useLiveJob(ws, "history.walk");
  const walking = walk.running || Boolean(live);
  const h = hot.data;
  const where = prefix ? `under ${prefix}` : "in the project";
  return (
    <section className="cx-stats-block" aria-labelledby="cx-hotspots-title">
      <h2 id="cx-hotspots-title" className="cx-block-title">
        Hotspots
      </h2>
      <div className="cx-note-fields">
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
        <label className="cx-field-label">
          Over the latest{" "}
          <select className="cx-input" value={commits} onChange={(e) => setCommits(Number(e.target.value))}>
            {WINDOWS.map((n) => (
              <option key={n} value={n}>{`${fmt.format(n)} commits`}</option>
            ))}
          </select>
        </label>
      </div>
      {hot.isError && <p className="cx-empty">Could not load the hotspots. {hot.error.message}</p>}
      {h && h.walked === 0 && (
        <>
          <p className="cx-empty">
            The git history has not been read yet, so nothing is scored. Reading it runs none of the project's code.
          </p>
          <Button className="cx-button" onPress={walk.run} isDisabled={walking}>
            {walking ? "Reading the git history" : "Read the git history"}
          </Button>
          {walk.error && <p className="cx-empty">{walk.error}</p>}
          <JobRetry run={walk} />
        </>
      )}
      {h && h.walked > 0 && (
        <>
          <p className="cx-faint">
            {h.total === 0
              ? `No symbol ${where} changed in the latest ${fmt.format(Math.min(h.commits, h.walked))} commits read.`
              : `Score: changes in the latest ${fmt.format(Math.min(h.commits, h.walked))} commits read times lines now, highest first.`}
          </p>
          {h.items.length > 0 && (
            <table className="cx-table">
              <caption className="cx-faint">{`Hotspots ${where}`}</caption>
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>File</th>
                  <th>Changes</th>
                  <th>Lines</th>
                  <th>Churn</th>
                  <th>Last changed</th>
                  <th>Score</th>
                </tr>
              </thead>
              <tbody>
                {h.items.map((s) => (
                  <tr key={s.symbol_id}>
                    <td>
                      <button
                        type="button"
                        className="cx-link cx-mono"
                        title={s.symbol_id}
                        onClick={() => navigate({ to: "/explorer", search: { symbol: s.symbol_id } })}
                      >
                        {parentLabel(s.symbol_id)}
                      </button>
                    </td>
                    <td className="cx-mono">{`${s.path}:${s.start_line}`}</td>
                    <td>{fmt.format(s.changes)}</td>
                    <td>{fmt.format(s.lines)}</td>
                    <td>{fmt.format(s.churn)}</td>
                    <td>{s.last_changed ? localDate(s.last_changed) : "no date"}</td>
                    <td>{fmt.format(s.score)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {h.total > h.items.length && <p className="cx-faint">and {fmt.format(h.total - h.items.length)} more</p>}
        </>
      )}
    </section>
  );
}
