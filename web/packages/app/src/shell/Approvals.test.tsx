import { createApiClient, type SocketLike } from "@codeithax/api-client";
import { useLive } from "@codeithax/ui-core/live.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { blockRunOf, noteOf, requestWords, writtenOf } from "./Approvals.tsx";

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
function setup(state: { pending: unknown[]; answer: number; other?: unknown[] }) {
  const posts: URL[] = [];
  const sockets: FakeSocket[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    if (req.method === "POST") posts.push(url);
    const [status, body] = (() => {
      if (url.pathname === "/api/v1/hello") return [200, { version: "0.1.0" }];
      if (url.pathname === "/api/v1/ws")
        return [
          200,
          [
            { id: "w1", name: "shapes", root: "/s", watch: "off" },
            ...(state.other ? [{ id: "w2", name: "tools", root: "/t", watch: "off" }] : []),
          ],
        ];
      if (url.pathname === "/api/v1/ws/w2/approvals") return [200, { items: state.other ?? [] }];
      if (url.pathname === "/api/v1/ws/w1/errors/e1")
        return [200, { id: "e1", error_type: "TypeError", message: "bad r" }];
      if (url.pathname === "/api/v1/ws/w1/errors/gone") return [404, { status: 404, code: "not_found", detail: "" }];
      if (url.pathname === "/api/v1/ws/w1/jobs") return [200, []];
      if (url.pathname === "/api/v1/ws/w1/approvals") return [200, { items: state.pending }];
      if (url.pathname === "/api/v1/ws/w1/approvals/a1")
        return state.answer === 200
          ? [200, { ...REQUEST, state: "allowed" }]
          : state.answer === 409
            ? [409, { status: 409, code: "conflict", detail: "request a1 is expired" }]
            : [500, { status: 500, code: "internal", detail: "disk full" }];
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
    // The polite live region is there, empty, before the first request, so its arrival is read out.
    const status = screen.getByTestId("approvals-status");
    expect(status.getAttribute("role")).toBe("status");
    expect(status.textContent).toBe("");
    // An agent asks: the event makes the prompt read the pending list again.
    state.pending = [REQUEST];
    await waitFor(() => expect(sockets).toHaveLength(1));
    sockets[0]?.emit({ seq: 2, type: "approval.requested", workspace: "w1", data: REQUEST });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("claude-code asks to run 2 tests with coverage.")).toBeTruthy();
    expect(within(panel).getByText("pytest:t.py::test_b")).toBeTruthy();
    expect(screen.getByTestId("approvals-status")).toBe(status);
    expect(status.textContent).toBe("1 agent request waiting");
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

  it("shows a request for a workspace that is not open, under its name, each button described by its request", async () => {
    const state = { pending: [REQUEST] as unknown[], answer: 200, other: [] as unknown[] };
    const { sockets } = setup(state);
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    state.other = [{ ...REQUEST, id: "b2", arguments: { test_ids: null } }];
    await waitFor(() => expect(sockets).toHaveLength(1));
    sockets[0]?.emit({ seq: 2, type: "approval.requested", workspace: "w2", data: state.other[0] });
    expect(await within(panel).findByText(/tools:/)).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Allow once", description: /run every test/ })).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Deny", description: /shapes:.*run 2 tests/ })).toBeTruthy();
  });

  it("lists five test ids and how many more, and says when an answer could not be sent", async () => {
    const user = userEvent.setup();
    const ids = ["a", "b", "c", "d", "e", "f"].map((n) => `pytest:t.py::test_${n}`);
    setup({ pending: [{ ...REQUEST, arguments: { test_ids: ids } }], answer: 500 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("pytest:t.py::test_e")).toBeTruthy();
    expect(within(panel).queryByText("pytest:t.py::test_f")).toBeNull();
    expect(within(panel).getByText("and 1 more")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Allow once" }));
    expect((await within(panel).findByRole("alert")).textContent).toMatch(/Could not send the answer\. disk full/);
  });

  it("shows the note an agent asks to add, with its symbol, text and tags, before it is allowed", async () => {
    const user = userEvent.setup();
    const ask = {
      ...REQUEST,
      tool: "add_note",
      arguments: {
        symbol_id: "py:shapes:Shape.area",
        body: "Check **units**\nbefore release",
        tags: ["todo", "units"],
      },
    };
    const { posts } = setup({ pending: [ask], answer: 200 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("claude-code asks to add this note on Shape.area.")).toBeTruthy();
    expect(within(panel).getByText("py:shapes:Shape.area")).toBeTruthy();
    // The text as the agent wrote it, Markdown and line breaks included.
    expect(within(panel).getByText((_, el) => el?.textContent === "Check **units**\nbefore release")).toBeTruthy();
    expect(within(panel).getByText("todo")).toBeTruthy();
    expect(within(panel).getByText("units")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(posts.at(-1)?.searchParams.get("decision")).toBe("deny"));
  });

  it("shows the block an agent asks to run, with its inputs and limits, before it is allowed", async () => {
    const user = userEvent.setup();
    const ask = {
      ...REQUEST,
      tool: "run_block",
      arguments: {
        symbol_id: "py:shapes:Shape.area",
        inputs: { init_args: [2], args: [3, "cm"], kwargs: { exact: true } },
        timeout_s: 5,
        max_rss_mb: 256,
      },
    };
    const { posts } = setup({ pending: [ask], answer: 200 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("claude-code asks to run Shape.area with these inputs.")).toBeTruthy();
    expect(within(panel).getByText("py:shapes:Shape.area")).toBeTruthy();
    // Each part as JSON under its name, in the order a call takes them.
    const terms = within(panel)
      .getAllByRole("term")
      .map((t) => t.textContent);
    expect(terms).toEqual(["Arguments", "Keyword arguments", "Constructor arguments"]);
    const values = within(panel)
      .getAllByRole("definition")
      .map((d) => d.textContent);
    expect(values).toEqual(['[3,"cm"]', '{"exact":true}', "[2]"]);
    expect(within(panel).getByText("Limits: 5 s, 256 MB.")).toBeTruthy();
    expect(within(panel).queryByText(/too large to show exactly/)).toBeNull();
    await user.click(within(panel).getByRole("button", { name: "Allow once" }));
    await waitFor(() => expect(posts.at(-1)?.searchParams.get("decision")).toBe("allow"));
  });

  it("says when a number in a block's inputs is too large to show exactly", async () => {
    // As the server sends it: JSON text, which the browser reads with 2^53 + 1 rounded.
    const ask = JSON.parse(
      `{"id": "a9", "client": "claude-code", "tool": "run_block", "state": "pending", "created_at": "2026-12-12T08:00:00Z",
        "arguments": {"symbol_id": "py:m:f", "inputs": {"args": [9007199254740993]}, "timeout_s": 10, "max_rss_mb": 512}}`,
    );
    setup({ pending: [{ ...REQUEST, ...ask }], answer: 200 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText(/A whole number here is too large to show exactly/)).toBeTruthy();
  });

  it("says when a number in a cause's case is too large to show exactly", async () => {
    const args = JSON.parse(
      '{"error_id": "gone", "hypotheses": [{"title": "Big", "case": {"args": [9007199254740993]}}]}',
    );
    setup({ pending: [{ ...REQUEST, tool: "save_explanation", arguments: args }], answer: 200 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText(/too large to show exactly: the number the agent sent is saved/)).toBeTruthy();
    expect(within(panel).getByText("For error gone")).toBeTruthy();
  });

  it("shows every part of the causes and drafts an agent would save", async () => {
    const causes = {
      ...REQUEST,
      tool: "save_explanation",
      arguments: {
        error_id: "e1",
        hypotheses: [
          { title: "A bad radius", why: "It is text.", symbol_id: "py:m:f", check: null, case: { args: ["1"] } },
          { why: "Or the caller." },
        ],
      },
    };
    const draft = {
      ...REQUEST,
      id: "a2",
      tool: "save_summary",
      arguments: { path: "pkg", markdown: "# pkg\nShapes." },
    };
    setup({ pending: [causes, draft], answer: 200 });
    const panel = await screen.findByRole("region", { name: "Agent requests" });
    expect(within(panel).getByText("claude-code asks to save these possible causes of an error.")).toBeTruthy();
    expect(await within(panel).findByText("For TypeError: bad r")).toBeTruthy();
    expect(within(panel).getByText("A bad radius")).toBeTruthy();
    expect(panel.textContent).toContain('It is text.\nsymbol_id: py:m:f\ncase: {"args":["1"]}');
    expect(within(panel).getByText("Or the caller.")).toBeTruthy();
    expect(
      within(panel).getByText("claude-code asks to save this draft README of pkg for you to review."),
    ).toBeTruthy();
    expect(panel.textContent).toContain("# pkg\nShapes.");
    expect(within(panel).queryByText(/too large to show exactly/)).toBeNull();
    expect(writtenOf({ ...causes, arguments: { hypotheses: "x" } })).toEqual([]);
    expect(writtenOf(REQUEST)).toBeUndefined();
  });

  it("words what an agent asks", () => {
    expect(requestWords({ ...REQUEST, tool: "run_block", arguments: {} })).toBe("claude-code asks to run a block.");
    expect(blockRunOf({ symbol_id: "py:m:f", inputs: {} })).toEqual({
      symbol: "py:m:f",
      inputs: [],
      timeout: undefined,
      memory: undefined,
      inexact: false,
    });
    // 2^53 + 1 is read as 2^53: the prompt says so rather than show a number that will not run.
    expect(blockRunOf(JSON.parse('{"inputs": {"kwargs": {"n": [9007199254740993]}}}')).inexact).toBe(true);
    expect(blockRunOf({ inputs: { args: [9007199254740991, 0.1, 1e300 / 1e300] } }).inexact).toBe(false);
    expect(blockRunOf({ symbol_id: 1, inputs: "x", timeout_s: "5" })).toEqual({
      symbol: "",
      inputs: [],
      timeout: undefined,
      memory: undefined,
      inexact: false,
    });
    expect(requestWords({ ...REQUEST, arguments: { test_ids: null, with_coverage: false } })).toBe(
      "claude-code asks to run every test.",
    );
    expect(requestWords({ ...REQUEST, arguments: { test_ids: ["x"] } })).toBe("claude-code asks to run 1 test.");
    expect(requestWords({ ...REQUEST, tool: "add_note", arguments: {} })).toBe("claude-code asks to add this note.");
    expect(requestWords({ ...REQUEST, tool: "other_tool", arguments: {} })).toBe("claude-code asks to use other_tool.");
    // Arguments are the agent's: anything malformed is left out, not shown as something else.
    expect(noteOf({ symbol_id: 3, body: null, tags: ["a", 2, "b", "a"] })).toEqual({
      symbol: "",
      body: "",
      tags: ["a", "b"],
    });
    expect(noteOf(undefined)).toEqual({ symbol: "", body: "", tags: [] });
  });
});
