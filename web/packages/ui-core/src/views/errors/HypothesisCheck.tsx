import type { components } from "@codeithax/api-client";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { type BlockResult, type Fields, parseInputs, partsOf } from "../explorer/RunPanel.tsx";
import { JobRetry } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";
import { TrustNotice } from "../TrustNotice.tsx";

type Hypothesis = components["schemas"]["HypothesisOut"];
type Verdict = "confirmed" | "ruled_out" | "inconclusive";
export type CheckResult = { hypothesis_id: string; verdict?: Verdict; decided?: boolean; run?: BlockResult };

const EMPTY: Fields = { args: "", kwargs: "", init_args: "", init_kwargs: "" };

/** What a run did, in words: what it returned, or what it raised and where. */
function ranWords(run: BlockResult | undefined): string {
  if (!run) return "";
  if (run.status === "returned") return "The call returned without an error.";
  if (run.error?.type) return `The run ${run.status} ${run.error.type}: ${run.error.message}`;
  return `The run ended: ${run.status}.`;
}

/** What a check's verdict means for the suggestion (ADR-77). */
export function verdictWords(result: CheckResult, errorType: string | null | undefined): string {
  const ran = ranWords(result.run);
  const raised = errorType ?? "the error";
  if (result.verdict === "inconclusive" && !errorType)
    return `Inconclusive: the traced error has no type to compare the run against, so the suggestion stays as it was. ${ran}`;
  // A newer check decided the suggestion first: this run's verdict is said, but the status is the newer one.
  const overtaken =
    result.decided === false && result.verdict !== "inconclusive"
      ? " A newer check had already decided this suggestion, so its status stays as that check left it."
      : "";
  if (result.verdict === "confirmed")
    return `Confirmed: the check raised ${raised}, as the traced error did. ${ran}${overtaken}`;
  if (result.verdict === "ruled_out") return `Ruled out: the check did not raise ${raised}. ${ran}${overtaken}`;
  if (result.verdict === "inconclusive")
    return `Inconclusive: the run never got far enough into the blamed code to tell, so the suggestion stays as it was. ${ran}`;
  return "The check was stopped before it told anything.";
}

/** Runs a suggestion's check (TRACE-06, ADR-77): its stored case, or inputs the user types, as a block run
 * of the symbol it blames; the result confirms or rules out the suggestion, or tells nothing. */
export function HypothesisCheck({
  ws,
  error,
  h,
}: {
  ws: string;
  error: { id: string; type?: string | null };
  h: Hypothesis;
}) {
  const api = useApi();
  const [own, setOwn] = useState(!h.case);
  const [fields, setFields] = useState<Fields>(EMPTY);
  const python = (h.symbol_id ?? "").startsWith("py:");
  const parsed = own ? parseInputs(fields, true, python) : undefined;
  const check = useJobRun(
    ws,
    async () =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/errors/{error_id}/hypotheses/{hypothesis_id}/check", {
            params: { path: { ws, error_id: error.id, hypothesis_id: h.id } },
            body: own && typeof parsed === "object" ? { inputs: parsed } : {},
          })
        ).data,
      ),
    "check",
    ["error-hypotheses"],
    undefined,
    (end) => end.state === "cancelled" || Boolean(end.result),
  );
  if (!h.symbol_id) return null;
  const done = check.job?.state === "done" ? (check.job.result as CheckResult | null) : undefined;
  const inputs = (h.case as { inputs?: unknown } | null | undefined)?.inputs;
  return (
    <div className="cx-hypothesis-check">
      {h.case && (
        <p className="cx-faint">
          {"Its check runs the blamed code with "}
          <code className="cx-mono">{JSON.stringify(inputs ?? {})}</code>
          {". "}
          <Button className="cx-link" onPress={() => setOwn((o) => !o)}>
            {own ? "Use these inputs" : "Use my own inputs"}
          </Button>
        </p>
      )}
      {!h.case && <p className="cx-faint">No ready-made check: type the inputs to call the blamed code with.</p>}
      {own && (
        <fieldset className="cx-note-fields">
          <legend className="cx-visually-hidden">Inputs for the check</legend>
          {partsOf(true, python).map(([key, , label]) => (
            <label key={key} className="cx-field-label">
              {label.startsWith("Constructor") ? `${label} (for a method)` : label}
              <input
                className="cx-input cx-mono"
                value={fields[key]}
                onChange={(e) => setFields((f) => ({ ...f, [key]: e.target.value }))}
              />
            </label>
          ))}
        </fieldset>
      )}
      {typeof parsed === "string" && (
        <p className="cx-empty" role="alert">
          {parsed}
        </p>
      )}
      <Button
        className="cx-button"
        aria-label={`Run the check of ${h.title}`}
        isDisabled={check.running || typeof parsed === "string"}
        onPress={check.run}
      >
        {check.running ? "Running the check" : "Run the check"}
      </Button>
      {done && (
        <p className="cx-faint" role="status">
          {verdictWords(done, error.type)}
        </p>
      )}
      {check.job?.state === "cancelled" && (
        <p className="cx-faint" role="status">
          The check was stopped before it told anything.
        </p>
      )}
      {check.untrusted ? (
        <TrustNotice command={check.untrusted} what="A check" />
      ) : (
        check.error && (
          <p className="cx-empty" role="alert">
            {check.error}
          </p>
        )
      )}
      {!check.untrusted && <JobRetry run={check} />}
    </div>
  );
}
