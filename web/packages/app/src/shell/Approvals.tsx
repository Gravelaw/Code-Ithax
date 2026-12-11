import { ApiError, type components } from "@codeithax/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { must, useApi } from "../api.tsx";

type Approval = components["schemas"]["ApprovalOut"];

/** What an agent asks to do, in words: which tests, and whether with coverage (ADR-37). */
export function requestWords(a: Approval): string {
  const args = a.arguments as { test_ids?: string[] | null; with_coverage?: boolean };
  const ids = Array.isArray(args.test_ids) ? args.test_ids : null;
  const what =
    a.tool === "run_tests"
      ? ids === null
        ? "run every test"
        : `run ${ids.length} ${ids.length === 1 ? "test" : "tests"}`
      : `use ${a.tool}`;
  return `${a.client} asks to ${what}${args.with_coverage ? " with coverage" : ""}.`;
}

/** One pending request, with the tests it names and Allow and Deny. */
function Request({ ws, request, onNote }: { ws: string; request: Approval; onNote: (note: string) => void }) {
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
  return (
    <li className="cx-approval">
      <p>{requestWords(request)}</p>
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
        <Button className="cx-button" onPress={() => decide.mutate("allow")} isDisabled={decide.isPending}>
          Allow once
        </Button>
        <Button className="cx-button" onPress={() => decide.mutate("deny")} isDisabled={decide.isPending}>
          Deny
        </Button>
      </div>
    </li>
  );
}

/** Agent requests waiting for the person (ADR-37): an agent's `run_tests` under the `ask` policy waits
 * here until allowed or denied. The list is read from `GET /approvals?state=pending` and read again on
 * `approval.requested` and `approval.decided` events. */
export function Approvals({ ws }: { ws: string }) {
  const api = useApi();
  const pending = useQuery({
    queryKey: ["approvals", ws],
    queryFn: async () =>
      must((await api.GET("/api/v1/ws/{ws}/approvals", { params: { path: { ws }, query: { state: "pending" } } })).data)
        .items,
  });
  // Said beside the list, since a request answered elsewhere leaves it on the next read.
  const [note, setNote] = useState<string>();
  const items = pending.data ?? [];
  if (items.length === 0 && !note) return null;
  return (
    <section className="cx-approvals" aria-label="Agent requests">
      <h2 className="cx-rel-head">
        Agent requests <span className="cx-faint">{items.length}</span>
      </h2>
      <ul className="cx-rel-list">
        {items.map((a) => (
          <Request key={a.id} ws={ws} request={a} onNote={setNote} />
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
  );
}
