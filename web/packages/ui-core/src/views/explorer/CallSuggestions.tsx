import { useQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { symbolName } from "../errors/Hypotheses.tsx";
import { JobProblem } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { pathOf } from "../notes/marks.tsx";
import { PlanInUse, setupCommand, useLlm, whereTo } from "../summaries/WriteSummary.tsx";
import { When } from "../time.tsx";
import { num, plural } from "../words.ts";

type Done = { suggestions?: number; batch?: string; calls?: number };

/** What a finished `suggest_calls` job did (TRACE-09). */
export function suggestWords(done: Done | null | undefined): string {
  if (!done || done.suggestions === undefined) return "The request was stopped before the model answered.";
  if (done.suggestions === 0)
    return `The model picked no target for the ${plural(done.calls ?? 0, "call")} it was asked about.`;
  return `The model suggested targets for ${num(done.suggestions)} of ${plural(done.calls ?? done.suggestions, "call")}.`;
}

/** The model's guesses at where a symbol's unsure calls go (TRACE-09, ADR-78): calls bound only by a bare
 * name, or not bound, each with the indexed candidates of that name. On request only; the answers are kept
 * apart from the graph, each tagged a suggestion, and never change an edge. */
export function CallSuggestions({ ws, id, onSelect }: { ws: string; id: string; onSelect: (id: string) => void }) {
  const api = useApi();
  const llm = useLlm();
  const list = useQuery({
    queryKey: ["call-suggestions", ws, id],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/symbol/call-suggestions", { params: { path: { ws }, query: { id } } })).data,
      ),
  });
  const suggest = useJobRun(
    ws,
    async () =>
      must((await api.POST("/api/v1/ws/{ws}/symbol/suggest-calls", { params: { path: { ws }, query: { id } } })).data),
    "suggestion of call targets",
    ["call-suggestions"],
  );
  const items = list.data?.items ?? [];
  const ready = llm.data && !setupCommand(llm.data);
  // Nothing to show and no model to ask: the section stays out of the way.
  if (!ready && items.length === 0) return null;
  const ended = suggest.job?.state;
  return (
    <section aria-label="Suggested call targets" className="cx-call-suggestions">
      <h3 className="cx-rel-head">Suggested call targets</h3>
      {ready && llm.data && (
        <>
          <Button className="cx-button" isDisabled={suggest.running} onPress={suggest.run}>
            {suggest.running ? `Asking ${llm.data.model}` : `Suggest targets with ${llm.data.model}`}
          </Button>
          <p className="cx-faint">
            For calls the index bound only by name, or could not bind: sends this symbol's code, those calls and the
            signatures of the functions they could reach, with secrets removed, to {whereTo(llm.data)}. The answers are
            guesses and change no edge.
          </p>
          <PlanInUse llm={llm.data} />
        </>
      )}
      {(ended === "done" || ended === "cancelled") && (
        <p className="cx-faint" role="status">
          {suggestWords(ended === "done" ? (suggest.job?.result as Done | null) : null)}
        </p>
      )}
      <JobProblem
        run={suggest}
        what="Asking the model about calls"
        because="sends what the index knows of the project to the model"
      />
      {list.isError && <p className="cx-empty">Could not load the suggested targets. {list.error.message}</p>}
      {items.length > 0 && (
        <ol className="cx-rel-list" aria-label="Suggested targets">
          {items.map((s) => (
            <li key={s.id}>
              <p>
                <span className="cx-tag" title="Picked by a language model: not an edge of the graph">
                  Suggestion
                </span>{" "}
                <span className="cx-mono">{s.name}</span>
                {s.line !== null && <span className="cx-faint">{` at line ${s.line}`}</span>}
                {" may call "}
                {s.target_exists ? (
                  <Button className="cx-link cx-mono" onPress={() => onSelect(s.target)}>
                    {symbolName(s.target)}
                  </Button>
                ) : (
                  <span className="cx-mono" title={s.target}>
                    {`${symbolName(s.target)} (no longer in the index)`}
                  </span>
                )}
                {/* Several candidates share the call's name: the file tells them apart. */}
                <span className="cx-faint">{` in ${pathOf(s.target) ?? ""}`}</span>
              </p>
              <p className="cx-faint">{s.why}</p>
              <p className="cx-faint">
                {s.author ?? "the model"} · <When iso={s.created_at} />
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
