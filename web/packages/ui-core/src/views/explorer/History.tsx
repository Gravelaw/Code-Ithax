import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { useLiveJob } from "../../live.ts";
import { JobRetry } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { num, plural } from "../words.ts";

type Change = components["schemas"]["HistoryChangeOut"];

/** The most changes the tab shows; a symbol with more shows its latest ones and says so. */
export const HISTORY_LIMIT = 200;

const CHANGE: Record<string, string> = {
  added: "Added",
  modified: "Changed",
  renamed: "Renamed",
  moved: "Moved",
  deleted: "Deleted",
};

/** A commit's day in the person's own time zone, as YYYY-MM-DD. */
export function localDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  const two = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
}

/** The name a symbol id ends with, for "was …" after a rename or move. */
function shortId(id: string): string {
  return id.split(":").slice(1).join(":") || id;
}

/** One change in words: what happened, when, by whom and why (the commit message's first line). */
export function changeWords(c: Change): string {
  const what = CHANGE[c.change] ?? c.change;
  const was = c.old_symbol_id && c.old_symbol_id !== c.symbol_id ? ` from ${shortId(c.old_symbol_id)}` : "";
  return `${what}${was}`;
}

/** The selected symbol's history (HIST-01, HIST-04; ADR-38): the commits that changed it, newest first,
 * followed back past renames and moves (`GET /history`). The git history is read by a `history.walk`
 * job (`POST /history/walk`), which runs no project code; until it has run, the tab offers to start it. */
export function History({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const history = useQuery({
    queryKey: ["history", ws, id],
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/history", {
            params: { path: { ws }, query: { id, limit: HISTORY_LIMIT + 1 } },
          })
        ).data,
      ),
  });
  const walk = useJobRun(
    ws,
    async () => must((await api.POST("/api/v1/ws/{ws}/history/walk", { params: { path: { ws } } })).data),
    "history read",
    ["history"],
  );
  const live = useLiveJob(ws, "history.walk");
  // What the last walk started here read: none means the whole line was read already, or it is empty.
  const lastRead = walk.job?.state === "done" ? Number(walk.job.result?.commits ?? 0) : undefined;
  const walking = walk.running || Boolean(live);
  const read = (label: string) => (
    <Button className="cx-button" onPress={walk.run} isDisabled={walking}>
      {walking ? "Reading the git history" : label}
    </Button>
  );
  if (history.isError) return <p className="cx-empty">Could not load the history. {history.error.message}</p>;
  if (!history.data) return <p className="cx-empty cx-wait">Loading the history.</p>;
  // One more than shown is asked for, so a longer timeline can say that older changes are left out.
  const { walked } = history.data;
  const more = history.data.items.length > HISTORY_LIMIT;
  const items = history.data.items.slice(0, HISTORY_LIMIT);
  return (
    <section aria-label="History">
      {walked === 0 && lastRead === 0 ? (
        <p className="cx-empty">This repository has no commits to read yet.</p>
      ) : walked === 0 ? (
        <p className="cx-empty">The git history has not been read yet. Reading it runs none of the project's code.</p>
      ) : (
        <p className="cx-faint">
          {items.length === 0
            ? `No change to this symbol in the ${plural(walked, "commit")} read.`
            : more
              ? `The ${num(items.length)} latest changes in the ${num(walked)} commits read, newest first; older ones are not shown`
              : `${plural(items.length, "change")} in the ${plural(walked, "commit")} read, newest first`}
        </p>
      )}
      {read(walked === 0 ? "Read the git history" : "Read more of the git history")}
      {walk.error && (
        <p className="cx-empty" role="alert">
          {walk.error}
        </p>
      )}
      <JobRetry run={walk} />
      {walked > 0 && lastRead === 0 && <p className="cx-faint">No commits left to read: the whole history is read.</p>}
      {items.length > 0 && (
        <ol className="cx-rel-list" aria-label="Changes">
          {items.map((c) => (
            <li key={`${c.rev}:${c.symbol_id}`} className="cx-history-row">
              <span>
                <strong>{changeWords(c)}</strong>{" "}
                <span className="cx-faint">
                  {c.time ? localDate(c.time) : "no date"} · {c.author ?? "unknown author"} ·{" "}
                  <span className="cx-mono">{c.rev.slice(0, 7)}</span> · +{c.lines_added} −{c.lines_removed}
                </span>
              </span>
              {c.message && <span className="cx-reading">{c.message.split("\n")[0]}</span>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
