import { createApiClient } from "@codeithax/api-client";
import { suggestWords } from "@codeithax/ui-core/views/explorer/CallSuggestions.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App.tsx";
import { openTab } from "./inspectorTabs.ts";

const LLM = { route: "local", model: "qwen", base_url: "http://127.0.0.1:11434/v1", cli: "codeithax llm set" };

const PICK = {
  id: "c1",
  batch: "b1",
  name: "scale",
  line: 5,
  target: "py:app/geo.py:scale",
  why: "Only app/geo.py defines scale with two arguments.",
  author: "local:qwen",
  route: "local",
  created_at: "2026-12-13T10:00:00Z",
  suggestion: true,
  target_exists: true,
};

/** The inspector on area; `start` answers the request to suggest: a job that saves one more pick, or a refusal. */
function app(opts: { llm?: Record<string, unknown>; items?: unknown[]; start?: "done" | "refused" | "untrusted" }) {
  const path = "app/area.py";
  const seen: { method: string; url: URL }[] = [];
  let items = opts.items ?? [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    seen.push({ method: req.method, url });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/llm") return json(200, opts.llm ?? { route: null, cli: "codeithax llm set" });
    if (p === "/api/v1/ws/w1/symbol")
      return json(200, {
        id: `py:${path}:area`,
        kind: "function",
        name: "area",
        qualname: "area",
        path,
        lang: "py",
        start_line: 3,
        end_line: 9,
        signature: null,
        docstring: null,
        parent_id: null,
        is_test: false,
        children: [],
        callers: [],
        callees: [],
      });
    if (p === "/api/v1/ws/w1/symbol/call-suggestions")
      return json(200, { symbol_id: url.searchParams.get("id"), items });
    if (p === "/api/v1/ws/w1/symbol/suggest-calls") {
      if (opts.start === "untrusted")
        return json(403, {
          status: 403,
          code: "untrusted_workspace",
          detail: "this workspace is not trusted",
          command: "codeithax trust /s",
        });
      if (opts.start === "refused")
        return json(400, {
          status: 400,
          code: "bad_request",
          detail: "no low-confidence or unbound call of this symbol has a candidate to pick",
        });
      return json(202, { job_id: "s1" });
    }
    if (p === "/api/v1/ws/w1/jobs/s1") {
      items = [
        {
          ...PICK,
          id: "c2",
          batch: "b2",
          name: "log",
          line: 7,
          target: "py:app/old%3Av1.py:log",
          target_exists: false,
        },
        ...items,
      ];
      return json(200, {
        id: "s1",
        state: "done",
        result: { symbol_id: "py:app/area.py:area", calls: 3, suggestions: 1, batch: "b2" },
      });
    }
    return json(404, { status: 404, detail: "not here" });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({
    initialEntries: [`/explorer?symbol=${encodeURIComponent(`py:${path}:area`)}`],
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history };
}

async function relations() {
  const user = userEvent.setup();
  const inspector = await screen.findByRole("complementary", { name: "Inspector" });
  await openTab(user, inspector, /^Relations/);
  return { user, inspector };
}

afterEach(cleanup);

describe("suggested call targets (TRACE-09, ADR-78)", () => {
  it("says what a request found", () => {
    expect(suggestWords({ calls: 3, suggestions: 2 })).toBe("The model suggested targets for 2 of 3 calls.");
    expect(suggestWords({ calls: 3, suggestions: 0 })).toBe(
      "The model picked no target for the 3 calls it was asked about.",
    );
    expect(suggestWords({ calls: 1420, suggestions: 1001 })).toBe(
      "The model suggested targets for 1,001 of 1,420 calls.",
    );
    expect(suggestWords({ calls: 1, suggestions: 1 })).toBe("The model suggested targets for 1 of 1 call.");
    expect(suggestWords({})).toBe("The request was stopped before the model answered.");
  });

  it("stays out of the way with no model and nothing suggested", async () => {
    const { seen } = app({});
    const { inspector } = await relations();
    await waitFor(() => expect(seen.some((s) => s.url.pathname.endsWith("/call-suggestions"))).toBe(true));
    await waitFor(() => expect(seen.some((s) => s.url.pathname === "/api/v1/llm")).toBe(true));
    expect(within(inspector).queryByRole("region", { name: "Suggested call targets" })).toBeNull();
  });

  it("lists picks tagged Suggestion, opens a target, and asks the model again on request", async () => {
    const { seen, history } = app({ llm: LLM, items: [PICK], start: "done" });
    const { user, inspector } = await relations();
    const section = await within(inspector).findByRole("region", { name: "Suggested call targets" });
    expect(section.textContent).toContain(
      "to the local model at http://127.0.0.1:11434/v1. The answers are guesses and change no edge.",
    );
    const list = await within(section).findByRole("list", { name: "Suggested targets" });
    expect(within(list).getByRole("listitem").textContent).toMatch(
      /^Suggestion scale at line 5 may call scale in app\/geo\.pyOnly app\/geo\.py defines scale with two arguments\.local:qwen · /,
    );
    await user.click(within(section).getByRole("button", { name: "Suggest targets with qwen" }));
    expect((await within(section).findByRole("status")).textContent).toBe(
      "The model suggested targets for 1 of 3 calls.",
    );
    const start = seen.find((s) => s.url.pathname.endsWith("/suggest-calls"));
    expect([start?.method, start?.url.searchParams.get("id")]).toEqual(["POST", "py:app/area.py:area"]);
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    const gone = within(list).getAllByRole("listitem")[0] as HTMLElement;
    expect(gone.textContent).toContain("log at line 7 may call log (no longer in the index) in app/old:v1.py");
    expect(within(gone).queryByRole("button")).toBeNull();
    expect(within(list).getAllByText("Suggestion")).toHaveLength(2);
    await user.click(within(list).getByRole("button", { name: "scale" }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/geo.py:scale"));
  });

  it("says when the ChatGPT plan is used, and where to manage it (ADR-95)", async () => {
    app({ llm: { ...LLM, route: "subscription", provider: "chatgpt", signed_in: true } });
    const { inspector } = await relations();
    const section = await within(inspector).findByRole("region", { name: "Suggested call targets" });
    expect(section.textContent).toContain("to OpenAI, on your ChatGPT plan. The answers are guesses");
    expect(within(section).getByRole("link", { name: "Manage usage" })).toBeTruthy();
  });

  it("asks for trust before sending code from an untrusted folder", async () => {
    app({ llm: LLM, start: "untrusted" });
    const { user, inspector } = await relations();
    const section = await within(inspector).findByRole("region", { name: "Suggested call targets" });
    await user.click(within(section).getByRole("button", { name: "Suggest targets with qwen" }));
    expect((await within(section).findByRole("note", { name: "Trust this workspace" })).textContent).toMatch(
      /^Asking the model about calls sends what the index knows of the project to the model, so .*codeithax trust \/s/,
    );
  });

  it("says why nothing was sent when no call needs a target", async () => {
    app({ llm: LLM, start: "refused" });
    const { user, inspector } = await relations();
    const section = await within(inspector).findByRole("region", { name: "Suggested call targets" });
    await user.click(within(section).getByRole("button", { name: "Suggest targets with qwen" }));
    expect((await within(section).findByRole("alert")).textContent).toBe(
      "Could not start the suggestion of call targets. no low-confidence or unbound call of this symbol has a candidate to pick",
    );
  });
});
