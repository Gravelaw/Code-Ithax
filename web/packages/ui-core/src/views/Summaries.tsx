import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { useCallback, useDeferredValue, useMemo, useState } from "react";
import { Button, ToggleButton, ToggleButtonGroup } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import { useWorkspace } from "../workspace.ts";
import "./changes.css";
import { Panes } from "./Panes.tsx";
import { lineDiff, linesOf } from "./summaries/lineDiff.ts";
import { setupCommand, useLlm, WriteSummary } from "./summaries/WriteSummary.tsx";
import "./summaries/summaries.css";
import { When } from "./time.tsx";

const route = getRouteApi("/summaries");

export type Summary = components["schemas"]["SummaryOut"];
type Show = "draft" | "accepted" | "discarded" | "all";
const SHOW: [Show, string][] = [
  ["draft", "Drafts"],
  ["accepted", "Accepted"],
  ["discarded", "Discarded"],
  ["all", "All"],
];
const STATUS: Record<Summary["status"], string> = { draft: "Draft", accepted: "Accepted", discarded: "Discarded" };

/** A summary's folder in words: the project for the workspace root. */
export const placeOf = (s: Pick<Summary, "path">): string => s.path || "The project";

/** Who wrote a summary: the agent or person that saved it, and how it came (an agent's MCP call). */
export function byOf(s: Pick<Summary, "author" | "route">): string {
  const who = s.author ?? "unknown";
  return s.route ? `${who} (${s.route})` : who;
}

/** Summary drafts to review (DOC-03, DOC-05, ADR-73): agents write them with `save_summary`; nothing
 * reaches a README until the user accepts a draft here, as it is or as they edited it. */
export function SummariesScreen() {
  const api = useApi();
  const { workspace } = useWorkspace();
  const ws = workspace?.id ?? "";
  const navigate = useNavigate();
  const selected = route.useSearch().summary;
  const [show, setShow] = useState<Show>("draft");
  const list = useQuery({
    queryKey: ["summaries", ws, show],
    enabled: Boolean(ws),
    queryFn: async () =>
      must(
        (
          await api.GET("/api/v1/ws/{ws}/summaries", {
            params: { path: { ws }, query: show === "all" ? {} : { status: show } },
          })
        ).data,
      ),
  });
  const items = list.data?.items ?? [];
  // "Write one above" only while there is a form above: WriteSummary shows how to set a model up otherwise.
  const llm = useLlm();
  const canWrite = llm.data !== undefined && setupCommand(llm.data) === undefined;
  const open = useCallback(
    (summary: string) => navigate({ to: "/summaries", resetScroll: false, search: { summary } }),
    [navigate],
  );
  return (
    <Panes
      picked={selected}
      title="Summaries"
      meta="Drafts of README summaries, written by an agent or by the model you set up. Nothing is written to a README until you accept a draft."
      inspector={
        selected ? (
          <SummaryReview key={selected} ws={ws} id={selected} />
        ) : (
          <p className="cx-faint">Select a summary to review it against the README it would replace.</p>
        )
      }
    >
      {ws && <WriteSummary key={ws} ws={ws} onWritten={open} />}
      <ToggleButtonGroup
        aria-label="Show"
        className="cx-segmented"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={[show]}
        onSelectionChange={(keys) => setShow([...keys][0] as Show)}
      >
        {SHOW.map(([id, label]) => (
          <ToggleButton key={id} id={id} className="cx-seg-item">
            {label}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {list.isError && <p className="cx-empty">Could not load the summaries. {list.error.message}</p>}
      {list.data && items.length === 0 && (
        <p className="cx-empty">
          {show === "draft"
            ? canWrite
              ? "No drafts to review. Write one above, or an agent writes one with the save_summary tool."
              : "No drafts to review. An agent writes one with the save_summary tool."
            : "No summaries here."}
        </p>
      )}
      {items.length > 0 && (
        <table className="cx-table cx-summaries-table" aria-label="Summaries">
          <thead>
            <tr>
              <th>Folder</th>
              <th>README</th>
              <th>Status</th>
              <th>Written by</th>
              <th>Saved</th>
            </tr>
          </thead>
          <tbody>
            {items.map((s) => (
              <tr key={s.id} className={s.id === selected ? "cx-summaries-chosen" : undefined}>
                <td>
                  <Button
                    className="cx-link cx-mono"
                    aria-current={s.id === selected ? "true" : undefined}
                    onPress={() => open(s.id)}
                  >
                    {placeOf(s)}
                  </Button>
                  {s.stale && (
                    <span className="cx-tag" title="The code it describes changed after it was written">
                      Stale
                    </span>
                  )}
                </td>
                <td className="cx-mono">{s.doc_path}</td>
                <td>{STATUS[s.status]}</td>
                <td>{byOf(s)}</td>
                <td className="cx-faint">
                  <When iso={s.created_at} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panes>
  );
}

/** One summary: what it would change in its README, line by line, and Accept, Edit or Discard. */
function SummaryReview({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const client = useQueryClient();
  const one = useQuery({
    queryKey: ["summary", ws, id],
    queryFn: async () =>
      must(
        (await api.GET("/api/v1/ws/{ws}/summaries/{summary_id}", { params: { path: { ws, summary_id: id } } })).data,
      ),
  });
  const [draft, setDraft] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const done = () => {
    void client.invalidateQueries({ queryKey: ["summaries", ws] });
    void client.invalidateQueries({ queryKey: ["summary", ws, id] });
  };
  const accept = useMutation({
    mutationFn: async (force: boolean) =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/summaries/{summary_id}/accept", {
            params: { path: { ws, summary_id: id } },
            body: { force, ...(draft !== null && draft !== s?.markdown ? { markdown: draft } : {}) },
          })
        ).data,
      ),
    onSuccess: () => {
      setEditing(false);
      setDraft(null);
    },
    onSettled: done,
  });
  const discard = useMutation({
    mutationFn: async () =>
      must(
        (await api.POST("/api/v1/ws/{ws}/summaries/{summary_id}/discard", { params: { path: { ws, summary_id: id } } }))
          .data,
      ),
    onSettled: done,
  });
  const s = one.data;
  // The diff follows the typing a beat behind, so a long README does not slow each key press.
  const shownDraft = useDeferredValue(draft);
  const diff = useMemo(
    () => (s ? lineDiff(linesOf(s.doc), linesOf(shownDraft ?? s.markdown ?? "")) : []),
    [s, shownDraft],
  );
  if (one.isError)
    return (
      <p className="cx-empty">
        {one.error instanceof ApiError && one.error.problem.status === 404
          ? "This summary is gone."
          : `Could not load this summary. ${one.error.message}`}
      </p>
    );
  if (!s) return <p className="cx-faint">Reading the summary…</p>;
  const text = draft ?? s.markdown ?? "";
  const isDraft = s.status === "draft";
  const busy = accept.isPending || discard.isPending;
  // A refused accept because the README changed since the draft was saved can be repeated on purpose;
  // one refused because the summary was decided meanwhile cannot.
  const conflict =
    isDraft && Boolean(s.doc_changed) && accept.error instanceof ApiError && accept.error.problem.status === 409;
  const added = diff.filter((l) => l.kind === "add").length;
  const removed = diff.filter((l) => l.kind === "del").length;
  return (
    <section aria-label={`Summary of ${placeOf(s)}`} className="cx-summary">
      <h2 className="cx-rel-head">{placeOf(s)}</h2>
      <dl className="cx-job-facts">
        <dt>README</dt>
        <dd className="cx-mono">{s.doc_path}</dd>
        <dt>Status</dt>
        <dd>
          {STATUS[s.status]}
          {s.decided_at && (
            <>
              {" "}
              <When iso={s.decided_at} />
            </>
          )}
        </dd>
        <dt>Written by</dt>
        <dd>{byOf(s)}</dd>
        <dt>Saved</dt>
        <dd>
          <When iso={s.created_at} />
        </dd>
      </dl>
      {s.stale && (
        <p className="cx-banner" role="status">
          Stale: the code under {s.path || "the project"} changed after this was written, so parts of it may no longer
          be true.
        </p>
      )}
      {isDraft && s.doc_changed && (
        <p className="cx-banner" role="status">
          {s.doc_path} changed after this draft was saved. Accepting replaces it as it is now, shown below.
        </p>
      )}
      {isDraft && (
        <div className="cx-note-fields">
          <Button
            className="cx-button cx-primary"
            isDisabled={busy || !text.trim()}
            onPress={() => accept.mutate(false)}
          >
            {draft !== null && draft !== s.markdown ? "Accept your edit" : "Accept"}
          </Button>
          <Button className="cx-button" isDisabled={busy} onPress={() => setEditing((e) => !e)}>
            {editing ? "Done editing" : "Edit"}
          </Button>
          <Button className="cx-button" isDisabled={busy} onPress={() => discard.mutate()}>
            Discard
          </Button>
        </div>
      )}
      {accept.isError && isDraft && (
        <div role="alert">
          <p>Could not write the README. {accept.error.message}</p>
          {conflict && (
            <Button className="cx-button" isDisabled={busy} onPress={() => accept.mutate(true)}>
              Replace it anyway
            </Button>
          )}
        </div>
      )}
      {discard.isError && <p role="alert">Could not discard the draft. {discard.error.message}</p>}
      {isDraft && editing && (
        <label className="cx-field-label">
          Draft (Markdown)
          <textarea className="cx-input" rows={16} value={text} onChange={(e) => setDraft(e.target.value)} />
        </label>
      )}
      <figure className="cx-diff-figure" aria-label={`Changes to ${s.doc_path}`}>
        <figcaption className="cx-faint">
          {s.doc === null || s.doc === undefined
            ? `${s.doc_path} does not exist yet: every line is new.`
            : `Against ${s.doc_path} as it is now: ${added} ${added === 1 ? "line" : "lines"} added, ${removed} removed.`}
          {!isDraft && " This summary is decided; the README may have changed since."}
        </figcaption>
        <pre className="cx-diff cx-mono">
          {diff.map((l, k) => (
            <span
              // biome-ignore lint/suspicious/noArrayIndexKey: lines of one diff, in order
              key={k}
              className={l.kind === "add" ? "cx-diff-add" : l.kind === "del" ? "cx-diff-del" : undefined}
            >
              {{ same: "  ", add: "+ ", del: "- " }[l.kind]}
              {l.text}
            </span>
          ))}
        </pre>
      </figure>
    </section>
  );
}
