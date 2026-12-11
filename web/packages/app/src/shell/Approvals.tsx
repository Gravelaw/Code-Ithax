import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";
import type { Workspace } from "../model.ts";
import { symbolName } from "../screens/notes/NoteParts.tsx";

type Approval = components["schemas"]["ApprovalOut"];

/** What an agent asks to do, in words: which tests, and whether with coverage (ADR-37), or which symbol a
 * note goes on. */
export function requestWords(a: Approval): string {
  const args = a.arguments as { test_ids?: string[] | null; with_coverage?: boolean; symbol_id?: unknown };
  if (a.tool === "add_note")
    return typeof args.symbol_id === "string" && args.symbol_id
      ? `${a.client} asks to add this note on ${symbolName(args.symbol_id)}.`
      : `${a.client} asks to add this note.`;
  const ids = Array.isArray(args.test_ids) ? args.test_ids : null;
  const what =
    a.tool === "run_tests"
      ? ids === null
        ? "run every test"
        : `run ${ids.length} ${ids.length === 1 ? "test" : "tests"}`
      : `use ${a.tool}`;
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

/** Agent requests waiting for the person (ADR-37): an agent's `run_tests` under the `ask` policy waits
 * here until allowed or denied. Every open workspace's pending list is read from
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
      {items.length === 0 ? "" : `${items.length} agent request${items.length === 1 ? "" : "s"} waiting`}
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
