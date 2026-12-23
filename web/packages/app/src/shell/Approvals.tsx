import { ApiError, type components } from "@codeithax/api-client";
import { must, useApi } from "@codeithax/ui-core/api.tsx";
import type { Workspace } from "@codeithax/ui-core/model.ts";
import { symbolName } from "@codeithax/ui-core/views/notes/NoteParts.tsx";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button } from "react-aria-components";
import "@codeithax/ui-core/views/a11y.css";
import { plural } from "@codeithax/ui-core/views/words.ts";

type Approval = components["schemas"]["ApprovalOut"];

/** What an agent asks to do, in words: which tests, and whether with coverage (ADR-37), which symbol a
 * note goes on, which block it runs (ADR-58), or what it wrote (ADR-73, ADR-96). */
export function requestWords(a: Approval): string {
  const args = a.arguments as { test_ids?: string[] | null; with_coverage?: boolean; symbol_id?: unknown };
  if (a.tool === "run_block")
    return typeof args.symbol_id === "string" && args.symbol_id
      ? `${a.client} asks to run ${symbolName(args.symbol_id)} with these inputs.`
      : `${a.client} asks to run a block.`;
  if (a.tool === "add_note")
    return typeof args.symbol_id === "string" && args.symbol_id
      ? `${a.client} asks to add this note on ${symbolName(args.symbol_id)}.`
      : `${a.client} asks to add this note.`;
  if (a.tool === "save_explanation") return `${a.client} asks to save these possible causes of an error.`;
  if (a.tool === "save_summary") {
    const path = (a.arguments as { path?: unknown }).path;
    const of = typeof path === "string" && path ? path : "the project";
    return `${a.client} asks to save this draft README of ${of} for you to review.`;
  }
  const ids = Array.isArray(args.test_ids) ? args.test_ids : null;
  const what =
    a.tool === "run_tests" ? (ids === null ? "run every test" : `run ${plural(ids.length, "test")}`) : `use ${a.tool}`;
  return `${a.client} asks to ${what}${args.with_coverage ? " with coverage" : ""}.`;
}

/** The note an agent's add_note would write: its symbol, text and tags, as far as they are well formed. */
export function noteOf(args: unknown): { symbol: string; body: string; tags: string[] } {
  const a = (args ?? {}) as { symbol_id?: unknown; body?: unknown; tags?: unknown };
  return {
    symbol: typeof a.symbol_id === "string" ? a.symbol_id : "",
    body: typeof a.body === "string" ? a.body : "",
    // Each tag once, as the server keeps them.
    tags: Array.isArray(a.tags) ? [...new Set(a.tags.filter((t): t is string => typeof t === "string"))] : [],
  };
}

/** What an agent wrote, as titled texts: the draft of a save_summary, or each cause of a save_explanation
 * with every part of it, so nothing is saved unseen. */
export function writtenOf(a: Approval): { title?: string; text: string }[] | undefined {
  const args = a.arguments as { markdown?: unknown; hypotheses?: unknown };
  if (a.tool === "save_summary") return [{ text: typeof args.markdown === "string" ? args.markdown : "" }];
  if (a.tool !== "save_explanation") return undefined;
  return (Array.isArray(args.hypotheses) ? args.hypotheses : []).map((given: unknown) => {
    const { title, why, ...rest } = (given ?? {}) as Record<string, unknown>;
    const more = Object.entries(rest)
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
    return {
      title: typeof title === "string" ? title : undefined,
      text: [...(typeof why === "string" ? [why] : []), ...more].join("\n"),
    };
  });
}

const PARTS = [
  ["args", "Arguments"],
  ["kwargs", "Keyword arguments"],
  ["init_args", "Constructor arguments"],
  ["init_kwargs", "Constructor keyword arguments"],
] as const;

/** The run an agent's run_block would start (ADR-58): its symbol, each part of its inputs as JSON, and its
 * limits, as far as they are well formed. A named case's inputs arrive filled in. */
export function blockRunOf(args: unknown): {
  symbol: string;
  inputs: { label: string; json: string }[];
  timeout?: number;
  memory?: number;
  inexact: boolean;
} {
  const a = (args ?? {}) as { symbol_id?: unknown; inputs?: unknown; timeout_s?: unknown; max_rss_mb?: unknown };
  const given = a.inputs && typeof a.inputs === "object" ? (a.inputs as Record<string, unknown>) : {};
  return {
    symbol: typeof a.symbol_id === "string" ? a.symbol_id : "",
    inputs: PARTS.filter(([key]) => given[key] !== undefined).map(([key, label]) => ({
      label,
      json: JSON.stringify(given[key]),
    })),
    timeout: typeof a.timeout_s === "number" ? a.timeout_s : undefined,
    memory: typeof a.max_rss_mb === "number" ? a.max_rss_mb : undefined,
    inexact: PARTS.some(([key]) => unsafe(given[key])),
  };
}

/** Whether a value holds a whole number past JavaScript's exact range: the browser read it rounded, while
 * the run gets the agent's exact value. */
function unsafe(v: unknown): boolean {
  if (typeof v === "number") return Number.isInteger(v) && !Number.isSafeInteger(v);
  if (Array.isArray(v)) return v.some(unsafe);
  return v !== null && typeof v === "object" && Object.values(v).some(unsafe);
}

/** Which traced error an agent's causes are for: its type and message, or its id when it cannot be read. */
function ForError({ ws, id }: { ws: string; id: string }) {
  const api = useApi();
  const error = useQuery({
    queryKey: ["error", ws, id],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/errors/{error_id}", { params: { path: { ws, error_id: id } } })).data),
  });
  const { error_type: type, message } = error.data ?? {};
  return <p className="cx-mono cx-faint">For {type ? `${type}: ${message}` : `error ${id}`}</p>;
}

/** One pending request, with the tests it names or the note it adds, and Allow and Deny. */
function Request({
  ws,
  where,
  request,
  onNote,
}: {
  ws: string;
  where?: string;
  request: Approval;
  onNote: (note: string) => void;
}) {
  const label = useId();
  const api = useApi();
  const client = useQueryClient();
  const decide = useMutation({
    mutationFn: async (decision: "allow" | "deny") =>
      must(
        (
          await api.POST("/api/v1/ws/{ws}/approvals/{approval_id}", {
            params: { path: { ws, approval_id: request.id }, query: { decision } },
          })
        ).data,
      ),
    onError: (e) =>
      onNote(
        e instanceof ApiError && e.problem.status === 409
          ? "This request was already answered or has expired."
          : `Could not send the answer. ${e.message}`,
      ),
    onSettled: () => client.invalidateQueries({ queryKey: ["approvals", ws] }),
  });
  const ids = (request.arguments as { test_ids?: string[] | null }).test_ids;
  const note = request.tool === "add_note" ? noteOf(request.arguments) : undefined;
  const block = request.tool === "run_block" ? blockRunOf(request.arguments) : undefined;
  const written = writtenOf(request);
  const errorId = (request.arguments as { error_id?: unknown }).error_id;
  return (
    <li className="cx-approval">
      <p id={label}>
        {where && <span className="cx-faint">{where}: </span>}
        {requestWords(request)}
      </p>
      {note && (
        // The note in full, so it is never allowed unseen (Markdown shown as text).
        <div className="cx-approval-note">
          {note.symbol && <p className="cx-mono cx-faint">{note.symbol}</p>}
          <p className="cx-note-body">{note.body || "(no text)"}</p>
          {note.tags.length > 0 && (
            <p>
              Tags:{" "}
              {note.tags.map((t) => (
                <span key={t} className="cx-tag">
                  {t}
                </span>
              ))}
            </p>
          )}
        </div>
      )}
      {written && (
        // In full, as text, so it is never allowed unseen.
        <div className="cx-approval-note">
          {typeof errorId === "string" && <ForError ws={ws} id={errorId} />}
          {written.map((w, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a request's texts never change or move.
            <div key={i}>
              {w.title && <strong>{w.title}</strong>}
              <p className="cx-note-body">{w.text || "(no text)"}</p>
            </div>
          ))}
          {unsafe(request.arguments) && (
            <p className="cx-faint">
              A whole number here is too large to show exactly: the number the agent sent is saved, which may differ in
              its last digits.
            </p>
          )}
        </div>
      )}
      {block && (
        // What would run, in full, so a run is never allowed unseen.
        <div className="cx-approval-note">
          {block.symbol && <p className="cx-mono cx-faint">{block.symbol}</p>}
          {block.inputs.length === 0 ? (
            <p>No inputs: it is called with no arguments.</p>
          ) : (
            <dl className="cx-approval-inputs">
              {block.inputs.map((p) => (
                <div key={p.label}>
                  <dt>{p.label}</dt>
                  <dd className="cx-mono">{p.json}</dd>
                </div>
              ))}
            </dl>
          )}
          {block.inexact && (
            <p className="cx-faint">
              A whole number here is too large to show exactly: the run gets the number the agent sent, which may differ
              in its last digits.
            </p>
          )}
          {(block.timeout !== undefined || block.memory !== undefined) && (
            <p className="cx-faint">
              Limits: {block.timeout ?? "default"} s, {block.memory ?? "default"} MB.
            </p>
          )}
        </div>
      )}
      {Array.isArray(ids) && ids.length > 0 && (
        <ul className="cx-approval-tests">
          {ids.slice(0, 5).map((id) => (
            <li key={id} className="cx-mono">
              {id}
            </li>
          ))}
          {ids.length > 5 && <li className="cx-faint">and {ids.length - 5} more</li>}
        </ul>
      )}
      <div className="cx-approval-actions">
        {/* Each button is described by its request, so Allow once and Deny say which request they answer. */}
        <Button
          className="cx-button"
          aria-describedby={label}
          onPress={() => decide.mutate("allow")}
          isDisabled={decide.isPending}
        >
          Allow once
        </Button>
        <Button
          className="cx-button"
          aria-describedby={label}
          onPress={() => decide.mutate("deny")}
          isDisabled={decide.isPending}
        >
          Deny
        </Button>
      </div>
    </li>
  );
}

/** Agent requests waiting for the person (ADR-37): an agent's `run_tests`, `add_note`, `run_block`,
 * `save_summary` or `save_explanation` under the `ask` policy waits here until allowed or denied. Every open workspace's pending list is read from
 * `GET /approvals?state=pending`, and read again on `approval.requested` and `approval.decided` events,
 * so a request for a workspace that is not on screen is shown too, under its name. */
export function Approvals({ workspaces }: { workspaces: Workspace[] }) {
  const api = useApi();
  const lists = useQueries({
    queries: workspaces.map((w) => ({
      queryKey: ["approvals", w.id],
      queryFn: async () =>
        must(
          (
            await api.GET("/api/v1/ws/{ws}/approvals", {
              params: { path: { ws: w.id }, query: { state: "pending" } },
            })
          ).data,
        ).items,
    })),
  });
  // Said beside the list, since a request answered elsewhere leaves it on the next read.
  const [note, setNote] = useState<string>();
  const items = workspaces.flatMap((w, i) => (lists[i]?.data ?? []).map((a) => ({ ws: w, request: a })));
  // Mounted while the list is empty too: a live region that arrives with its text is seldom read out.
  const status = (
    <p className="cx-visually-hidden" role="status" data-testid="approvals-status">
      {items.length === 0 ? "" : `${plural(items.length, "agent request")} waiting`}
    </p>
  );
  if (items.length === 0 && !note) return <>{status}</>;
  return (
    <>
      {status}
      <section className="cx-approvals" aria-label="Agent requests">
        <h2 className="cx-rel-head">
          Agent requests <span className="cx-faint">{items.length}</span>
        </h2>
        <ul className="cx-rel-list">
          {items.map(({ ws, request }) => (
            <Request
              key={`${ws.id}:${request.id}`}
              ws={ws.id}
              where={workspaces.length > 1 ? ws.name : undefined}
              request={request}
              onNote={setNote}
            />
          ))}
        </ul>
        {note && (
          <p className="cx-faint" role="alert">
            {note}{" "}
            <Button className="cx-button" onPress={() => setNote(undefined)}>
              Dismiss
            </Button>
          </p>
        )}
      </section>
    </>
  );
}
