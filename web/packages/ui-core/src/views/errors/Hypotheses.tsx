import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { AskAgent } from "../AskAgent.tsx";
import { JobProblem } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { setupCommand, useLlm, whereTo } from "../summaries/WriteSummary.tsx";
import { When } from "../time.tsx";
import { HypothesisCheck } from "./HypothesisCheck.tsx";

type Hypothesis = components["schemas"]["HypothesisOut"];

const STATUS: Record<Hypothesis["status"], string> = {
  pending: "Not checked yet",
  confirmed: "Confirmed",
  ruled_out: "Ruled out",
};

/** A symbol ID's name as people read it: its qualified name, without the language and file. */
export const symbolName = (id: string): string => id.split(":").slice(2).join(":") || id;

/** What the model guessed about an error's cause (TRACE-06, ADR-76), each item labelled a suggestion,
 * newest explanation first; and Explain with the model set up by `codeithax llm`, on request only. */
export function Hypotheses(props: {
  ws: string;
  id: string;
  errorType?: string | null;
  onOpen: (symbol: string) => void;
}) {
  const { ws, id, onOpen } = props;
  const api = useApi();
  const llm = useLlm();
  const list = useQuery({
    queryKey: ["error-hypotheses", ws, id],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/errors/{error_id}/hypotheses", { params: { path: { ws, error_id: id } } }))
          .data,
      ),
  });
  const explain = useJobRun(
    ws,
    async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/errors/{error_id}/explain", { params: { path: { ws, error_id: id } } })).data,
      ),
    "explanation",
    ["error-hypotheses"],
    undefined,
    (end) => !end.result?.batch,
  );
  const items = list.data?.items ?? [];
  const setup = llm.data ? setupCommand(llm.data) : undefined;
  const ended = explain.job?.state;
  const result = ended === "done" ? (explain.job?.result as { batch?: string; deleted?: boolean } | null) : undefined;
  return (
    <section aria-label="Possible causes" className="cx-hypotheses">
      <h3>Possible causes</h3>
      {llm.data && setup && (
        <p className="cx-faint">
          A language model can suggest what went wrong here.{" "}
          {llm.data.route ? "No API key is stored for the model." : "No model is set up to explain errors."} Run{" "}
          <code className="cx-mono">{setup}</code> in a terminal on this computer, then reload. Or use the agent you
          already pay for, below.
        </p>
      )}
      {llm.data && !setup && (
        <>
          <Button className="cx-button" isDisabled={explain.running} onPress={explain.run}>
            {explain.running
              ? `Explaining with ${llm.data.model}`
              : `${items.length > 0 ? "Explain again" : "Explain"} with ${llm.data.model}`}
          </Button>
          <p className="cx-faint">
            Sends the error with secrets removed, its path and the top five suspects with their code and latest change
            to {whereTo(llm.data)}. What comes back are guesses to check, not findings.
          </p>
        </>
      )}
      <AskAgent
        ask={(root) =>
          `Use code-ithax to explain error ${id} in ${root}: read get_error_context, then save the likely causes with save_explanation.`
        }
        saves="You are asked here before it saves its guesses, which then show below."
      />
      {llm.isError && (
        <p className="cx-empty" role="alert">
          Could not read the model settings, so no explanation can start. {llm.error.message}
        </p>
      )}
      {result?.deleted && (
        <p className="cx-faint" role="status">
          The error was deleted while the model answered, so nothing was saved.
        </p>
      )}
      {(ended === "cancelled" || (ended === "done" && !result?.batch && !result?.deleted)) && (
        <p className="cx-faint" role="status">
          The explanation was stopped before the model answered.
        </p>
      )}
      <JobProblem
        run={explain}
        what="Explaining an error"
        because="sends what the index knows of the project to the model"
      />
      {list.isError && <p className="cx-empty">Could not load the possible causes. {list.error.message}</p>}
      {list.data && items.length === 0 && !setup && (
        <p className="cx-faint">No explanation yet. The model's guesses would show here, each to be checked.</p>
      )}
      {items.length > 0 && (
        <ol className="cx-rel-list" aria-label="Suggested causes">
          {items.map((h) => (
            <li key={h.id} className="cx-hypothesis">
              <p>
                <span className="cx-tag" title="Written by a language model: check it before acting on it">
                  Suggestion
                </span>{" "}
                <strong>{h.title}</strong>
              </p>
              <p>{h.text}</p>
              {h.symbol_id && (
                <p className="cx-faint">
                  {"Blames "}
                  <Button className="cx-link cx-mono" onPress={() => onOpen(h.symbol_id ?? "")}>
                    {symbolName(h.symbol_id)}
                  </Button>
                </p>
              )}
              {h.check && <p className="cx-faint">{`To check: ${h.check}`}</p>}
              <HypothesisCheck ws={ws} error={{ id, type: props.errorType }} h={h} />
              <p className="cx-faint">
                {STATUS[h.status]}
                {h.checked_at && (
                  <>
                    {" by a check "}
                    <When iso={h.checked_at} />
                    {h.check_status && ` (the run ${h.check_status})`}
                  </>
                )}
                {h.author && ` · ${h.author}`}
                {h.created_at && (
                  <>
                    {" · "}
                    <When iso={h.created_at} />
                  </>
                )}
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
