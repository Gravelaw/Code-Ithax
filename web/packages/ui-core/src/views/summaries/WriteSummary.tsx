import type { components } from "@codeithax/api-client";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../../api.tsx";
import { AskAgent } from "../AskAgent.tsx";
import { JobProblem } from "../JobRetry.tsx";
import { useJobRun } from "../jobs.ts";

type Llm = components["schemas"]["LlmOut"];

const PROVIDER: Record<string, string> = { anthropic: "Anthropic", openai: "OpenAI" };

/** Where the folder's code goes when a summary is written (ADR-75): a provider's API, or a local model. */
export function whereTo(llm: Llm): string {
  if (llm.route === "local") return llm.base_url ? `the local model at ${llm.base_url}` : "a local model";
  const provider = PROVIDER[llm.provider ?? ""] ?? llm.provider ?? "the provider";
  return llm.base_url ? `${provider}'s API at ${llm.base_url}` : `${provider}'s API`;
}

/** What has to be set up before a summary can be written, as a command; undefined when it is ready. */
export function setupCommand(llm: Llm): string | undefined {
  if (!llm.route) return llm.cli;
  if (llm.route === "api_key" && llm.key_stored === false) return `codeithax llm key --provider ${llm.provider}`;
  return undefined;
}

/** The LLM route set by `codeithax llm` (GET /llm), shared by summaries and error explanations. */
export function useLlm() {
  const api = useApi();
  return useQuery({ queryKey: ["llm"], queryFn: async () => must((await api.GET("/api/v1/llm")).data) });
}

/** Writes a summary draft of a folder with the model set up by `codeithax llm` (DOC-01, DOC-04, DOC-07;
 * ADR-75): a `summary` job whose result names the draft, which then opens for review. Nothing reaches a
 * README until the draft is accepted. */
export function WriteSummary({ ws, onWritten }: { ws: string; onWritten: (id: string) => void }) {
  const api = useApi();
  const [folder, setFolder] = useState("");
  const llm = useLlm();
  const write = useJobRun(
    ws,
    async () =>
      must((await api.POST("/api/v1/ws/{ws}/summaries", { params: { path: { ws } }, body: { path: folder } })).data),
    "summary",
    ["summaries"],
  );
  const result = write.job?.state === "done" ? (write.job.result as { summary_id?: string } | null) : undefined;
  const written = result?.summary_id;
  // Each draft opens once, when its job ends.
  const opened = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (written && opened.current !== written) {
      opened.current = written;
      onWritten(written);
    }
  }, [written, onWritten]);
  if (llm.isError)
    return <p className="cx-faint">Could not read the model setting for summaries. {llm.error.message}</p>;
  if (!llm.data) return null;
  const setup = setupCommand(llm.data);
  return (
    <section className="cx-write-summary" aria-label="Write a summary">
      {setup ? (
        <p className="cx-faint">
          {llm.data.route
            ? "No API key is stored for the model that writes summaries."
            : "No model is set up to write summaries."}{" "}
          Run <code className="cx-mono">{setup}</code> in a terminal on this computer, then reload.
        </p>
      ) : (
        <>
          <div className="cx-note-fields">
            <label className="cx-field-label">
              Folder
              <input
                className="cx-input cx-mono"
                value={folder}
                placeholder="empty for the whole project"
                onChange={(e) => setFolder(e.target.value)}
              />
            </label>
            <Button className="cx-button" isDisabled={write.running} onPress={write.run}>
              {write.running ? `Writing with ${llm.data.model}` : `Write with ${llm.data.model}`}
            </Button>
          </div>
          <p className="cx-faint">
            Sends what the index knows of the folder (its outline with signatures and docstrings, links, tests and
            stats) and its current README to {whereTo(llm.data)}. The answer is saved as a draft for you to review.
          </p>
        </>
      )}
      <AskAgent
        ask={(root) => {
          const what = !setup && folder.trim() ? `the folder ${folder.trim()} of ${root}` : `the project ${root}`;
          return `Use code-ithax to write a README for ${what}: read get_summary_context, then save it with save_summary.`;
        }}
        saves="You are asked here before it saves its draft, which you then review below."
      />
      {(write.job?.state === "cancelled" || (write.job?.state === "done" && !written)) && (
        <p className="cx-faint" role="status">
          The summary was stopped before a draft was saved.
        </p>
      )}
      <JobProblem
        run={write}
        what="Writing a summary"
        because="sends what the index knows of the project to the model"
      />
    </section>
  );
}
