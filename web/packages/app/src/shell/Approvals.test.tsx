import { createApiClient, type SocketLike } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { useLive } from "../live.ts";
import { requestWords } from "./Approvals.tsx";

class FakeSocket implements SocketLike {
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  send() {}
  close() {}
  emit(msg: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(msg) }));
  }
}

const REQUEST = {
  id: "a1",
  client: "claude-code",
  tool: "run_tests",
  arguments: { test_ids: ["pytest:t.py::test_a", "pytest:t.py::test_b"], with_coverage: true },
  state: "pending" as const,
  created_at: "2026-12-11T07:00:00Z",
  decided_at: null,
  decided_by: null,
};

/** The app with one workspace; `pending` is what GET /approvals answers, `answer` the POST's status. */
function setup(state: { pending: unknown[]; answer: number }) {
  const posts: URL[] = [];
  const sockets: FakeSocket[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    if (req.method === "POST") posts.push(url);
    const [status, body] = (() => {
      if (url.pathname === "/api/v1/hello") return [200, { version: "0.1.0" }];
      if (url.pathname === "/api/v1/ws") return [200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]];
      if (url.pathname === "/api/v1/ws/w1/jobs") return [200, []];
      if (url.pathname === "/api/v1/ws/w1/approvals") return [200, { items: state.pending }];
      if (url.pathname === "/api/v1/ws/w1/approvals/a1")
        return state.answer === 200
          ? [200, { ...REQUEST, state: "allowed" }]
          : [409, { status: 409, code: "conflict", detail: "request a1 is expired" }];
      return [200, { items: [], counts: { fresh: 0, stale: 0, failed: 0, skipped: 0 } }];
    })();
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const connect = () => {
    const s = new FakeSocket();
    sockets.push(s);
    queueMicrotask(() => s.onopen?.());
    return s;
  };
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App
        api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}
        history={createMemoryHistory({ initialEntries: ["/index-status"] })}
        events={connect}
      />
    </QueryClientProvider>,
  );
  return { posts, sockets };
}

afterEach(() => {
  cleanup();
  useLive.setState({ status: "connecting", watch: {}, jobs: {} });
});

describe("agent requests", () => {
  it("shows a pending request with its tests, allows it once, and goes when answered", async () => {
    const user = userEvent.setup();
    const state = { pending: [] as unknown[], answer: 200 };
    const { posts, sockets } = setup(state);
    await screen.findByText("Server 0.1.0");
    expect(screen.queryByRole("region", { name: "Agent requests" })).toBeNull();
    // An agent asks: the event makes the prompt read the pending list again.
    state.pending = [REQUEST];
    await waitFor(() => expect(sockets).toHaveLength(1));
    sockets[0]?.emit({ seq: 2, type: "approval.requested", workspace: "w1", data: REQUEST });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("claude-code asks to run 2 tests with coverage.")).toBeTruthy();
    expect(within(panel).getByText("pytest:t.py::test_b")).toBeTruthy();
    state.pending = [];
    await user.click(within(panel).getByRole("button", { name: "Allow once" }));
    await waitFor(() => expect(posts.at(-1)?.searchParams.get("decision")).toBe("allow"));
    expect(posts.at(-1)?.pathname).toBe("/api/v1/ws/w1/approvals/a1");
    await waitFor(() => expect(screen.queryByRole("region", { name: "Agent requests" })).toBeNull());
  });

  it("says when a request was already answered or has expired", async () => {
    const user = userEvent.setup();
    const state = { pending: [REQUEST] as unknown[], answer: 409 };
    setup(state);
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    state.pending = [];
    await user.click(within(panel).getByRole("button", { name: "Deny" }));
    expect((await within(panel).findByRole("alert")).textContent).toMatch(
      /This request was already answered or has expired\./,
    );
    await user.click(within(panel).getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Agent requests" })).toBeNull());
  });

  it("words what an agent asks", () => {
    expect(requestWords({ ...REQUEST, arguments: { test_ids: null, with_coverage: false } })).toBe(
      "claude-code asks to run every test.",
    );
    expect(requestWords({ ...REQUEST, arguments: { test_ids: ["x"] } })).toBe("claude-code asks to run 1 test.");
    expect(requestWords({ ...REQUEST, tool: "add_note", arguments: {} })).toBe("claude-code asks to use add_note.");
  });
});
