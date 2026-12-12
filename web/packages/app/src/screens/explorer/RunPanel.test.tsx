import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App.tsx";
import { type BlockResult, parseInputs } from "./RunPanel.tsx";

const symbol = (name: string, kind: string, lang = "py") => ({
  id: `${lang}:app/area.py:${name}`,
  kind,
  name,
  qualname: name,
  path: "app/area.py",
  lang,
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

const RETURNED: BlockResult = {
  status: "returned",
  value: { type: "int", repr: "12", json: 12 },
  error: null,
  stdout: "computing\n",
  stderr: "",
  duration_ms: 41,
  exit_code: 0,
};

type Seen = { method: string; url: URL; body: unknown };

/** A workspace whose symbol `id` the inspector shows; `results` answers each run in turn. */
function app(id: string, kind: string, results: (BlockResult | "untrusted" | "hold")[] = [], lang = "py") {
  const seen: Seen[] = [];
  let cases: { id: string; symbol_id: string; name: string; inputs: unknown; created_at: string }[] = [];
  let runs = 0;
  const jobs: Record<string, BlockResult | "hold" | "cancelled"> = {};
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const text = req.method === "GET" ? "" : await req.text();
    const body = text ? JSON.parse(text) : null;
    seen.push({ method: req.method, url, body });
    const json = (status: number, b: unknown) =>
      new Response(status === 204 ? null : JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/symbol") return json(200, symbol(id.split(":").at(-1) ?? "", kind, lang));
    if (p === "/api/v1/ws/w1/blocks/run") {
      const r = results[runs++];
      if (r === "untrusted") return json(403, { status: 403, detail: "this workspace is not trusted to run its code" });
      const job = `job${runs}`;
      jobs[job] = r as BlockResult | "hold";
      return json(202, { job_id: job });
    }
    const jobPath = p.match(/^\/api\/v1\/ws\/w1\/jobs\/([^/]+)(\/cancel)?$/);
    if (jobPath) {
      const job = jobPath[1] as string;
      if (jobPath[2]) {
        jobs[job] = "cancelled";
        return json(200, { id: job, state: "cancelling" });
      }
      const r = jobs[job];
      if (r === "hold") return json(200, { id: job, state: "running" });
      if (r === "cancelled")
        return json(200, {
          id: job,
          state: "cancelled",
          result: { ...RETURNED, status: "stopped", value: null, stdout: "", duration_ms: 900 },
        });
      return json(200, { id: job, state: "done", result: r });
    }
    if (p === "/api/v1/ws/w1/blocks/cases") {
      if (req.method === "POST") {
        const c = { id: `c${cases.length + 1}`, ...body, created_at: "2026-12-12T05:00:00Z" };
        cases = [...cases, c];
        return json(201, c);
      }
      return json(200, { items: cases });
    }
    const del = p.match(/^\/api\/v1\/ws\/w1\/blocks\/cases\/([^/]+)$/);
    if (del && req.method === "DELETE") {
      cases = cases.filter((c) => c.id !== del[1]);
      return json(204, null);
    }
    return json(404, { status: 404, detail: "not here" });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [`/explorer?symbol=${encodeURIComponent(id)}`] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history };
}

async function runTab() {
  const user = userEvent.setup();
  const inspector = await screen.findByRole("complementary", { name: "Inspector" });
  await user.click(await within(inspector).findByRole("tab", { name: "Run" }));
  return { user, panel: await within(inspector).findByRole("region", { name: "Run" }) };
}

afterEach(cleanup);

describe("block runs", () => {
  it("reads JSON inputs and says what is wrong with them", () => {
    const empty = { args: "", kwargs: "", init_args: "", init_kwargs: "" };
    expect(parseInputs({ ...empty, args: "[2, 6]", kwargs: '{"unit": "cm"}' }, false)).toEqual({
      args: [2, 6],
      kwargs: { unit: "cm" },
    });
    expect(parseInputs(empty, false)).toEqual({});
    expect(parseInputs({ ...empty, args: "[2," }, false)).toBe("Arguments are not valid JSON.");
    expect(parseInputs({ ...empty, kwargs: "[1]" }, false)).toBe(
      'Keyword arguments must be a JSON object, like {"x": 1}.',
    );
    // A function's constructor fields are not read; a method's are.
    expect(parseInputs({ ...empty, init_args: "oops" }, false)).toEqual({});
    expect(parseInputs({ ...empty, init_args: "{}" }, true)).toBe(
      "Constructor arguments must be a JSON array, like [1, 2].",
    );
  });

  it("runs a function with its inputs and limits, and shows what it returned and printed (RUN-01, -03)", async () => {
    const { seen } = app("py:app/area.py:area", "function", [RETURNED]);
    const { user, panel } = await runTab();
    expect(within(panel).queryByRole("textbox", { name: "Constructor arguments" })).toBeNull();
    await user.type(within(panel).getByRole("textbox", { name: "Arguments" }), "[[3, 4]");
    const time = within(panel).getByRole("spinbutton", { name: "Time limit (s)" });
    await user.clear(time);
    await user.type(time, "30");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Returned int in 41 ms.")).toBeTruthy();
    expect(within(panel).getByLabelText("Value").textContent).toBe("12");
    expect(within(panel).getByLabelText("Output").textContent).toBe("computing\n");
    expect(within(panel).queryByLabelText("Error output")).toBeNull();
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toEqual({
      symbol_id: "py:app/area.py:area",
      inputs: { args: [3, 4] },
      timeout_s: 30,
      max_rss_mb: 512,
    });
  });

  it("shows a raise with its phase and traceback, each limit hit, and a refusal", async () => {
    const raised: BlockResult = {
      ...RETURNED,
      status: "raised",
      value: null,
      stdout: "",
      stderr: "warning: slow\n",
      error: {
        phase: "init",
        type: "ValueError",
        message: "width must be positive",
        traceback:
          'Traceback (most recent call last):\n  File "app/area.py", line 5\nValueError: width must be positive\n',
        error_id: "e9",
        repeated: false,
      },
    };
    const { history } = app("py:app/area.py:Shape.area", "method", [
      raised,
      { ...RETURNED, status: "timeout", value: null, stdout: "" },
      { ...RETURNED, status: "memory", value: null, stdout: "" },
      { ...RETURNED, status: "crashed", value: null, stdout: "", exit_code: -11 },
      "untrusted",
    ]);
    const { user, panel } = await runTab();
    await user.type(within(panel).getByRole("textbox", { name: "Constructor arguments" }), "[[-1]");
    const run = within(panel).getByRole("button", { name: "Run" });
    await user.click(run);
    expect(
      await within(panel).findByText("Raised ValueError while making the instance: width must be positive"),
    ).toBeTruthy();
    expect(within(panel).getByLabelText("Traceback").textContent).toContain("line 5");
    expect(within(panel).getByLabelText("Error output").textContent).toBe("warning: slow\n");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Stopped at the time limit of 10 s.")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Stopped: it used more than the memory limit of 512 MB.")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("The run's process ended without an answer (exit code -11).")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(
      await within(panel).findByText("Could not start the block run. this workspace is not trusted to run its code"),
    ).toBeTruthy();
    // Bad JSON is refused before anything is sent.
    await user.type(within(panel).getByRole("textbox", { name: "Arguments" }), "[[1,");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(within(panel).getByRole("alert").textContent).toBe("Arguments are not valid JSON.");
    expect(history.location.pathname).toBe("/explorer");
  });

  it("links a traced raise to Errors", async () => {
    const raised: BlockResult = {
      ...RETURNED,
      status: "raised",
      value: null,
      error: {
        phase: "call",
        type: "KeyError",
        message: "'x'",
        traceback: "KeyError: 'x'\n",
        error_id: "e9",
        repeated: true,
      },
    };
    const { history } = app("py:app/area.py:area", "function", [raised]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText(/Seen before:/)).toBeTruthy();
    await user.click(within(panel).getByRole("link", { name: "open it on Errors" }));
    await waitFor(() => expect(history.location.pathname).toBe("/errors"));
    expect(new URLSearchParams(history.location.search).get("error")).toBe("e9");
  });

  it("stops a run that is under way", async () => {
    const { seen } = app("py:app/area.py:area", "function", ["hold"]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await user.click(await within(panel).findByRole("button", { name: "Stop" }));
    expect(await within(panel).findByText("Stopped before it finished.")).toBeTruthy();
    expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/jobs/job1/cancel")).toBe(true);
  });

  it("saves inputs as a named case, loads it, runs it and deletes it (RUN-02)", async () => {
    const { seen } = app("py:app/area.py:area", "function", [RETURNED]);
    const { user, panel } = await runTab();
    const cases = within(panel).getByRole("region", { name: "Cases" });
    expect(await within(cases).findByText(/No cases yet/)).toBeTruthy();
    await user.type(within(panel).getByRole("textbox", { name: "Arguments" }), "[[2, 6]");
    await user.type(within(cases).getByRole("textbox", { name: "Case name" }), "small");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    const list = within(cases).getByRole("list", { name: "Saved cases" });
    await within(list).findByText("small");
    expect(seen.find((x) => x.method === "POST" && x.url.pathname.endsWith("/blocks/cases"))?.body).toEqual({
      symbol_id: "py:app/area.py:area",
      name: "small",
      inputs: { args: [2, 6] },
    });
    await user.clear(within(panel).getByRole("textbox", { name: "Arguments" }));
    await user.click(within(list).getByRole("button", { name: "Load small" }));
    expect((within(panel).getByRole("textbox", { name: "Arguments" }) as HTMLInputElement).value).toBe("[2,6]");
    await user.click(within(list).getByRole("button", { name: "Run small" }));
    expect(await within(panel).findByText("Returned int in 41 ms.")).toBeTruthy();
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toMatchObject({ case_id: "c1" });
    await user.click(within(list).getByRole("button", { name: "Delete small" }));
    await user.click(within(list).getByRole("button", { name: "Keep it" }));
    await user.click(within(list).getByRole("button", { name: "Delete small" }));
    await user.click(within(list).getByRole("button", { name: "Delete this case" }));
    expect(await within(cases).findByText(/No cases yet/)).toBeTruthy();
    expect(seen.filter((x) => x.method === "DELETE").length).toBe(1);
  });

  it("offers Run only for a Python function or method", async () => {
    app("py:app/area.py:Shape", "class");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByRole("tab", { name: "History" });
    expect(within(inspector).queryByRole("tab", { name: "Run" })).toBeNull();
    cleanup();
    app("ts:app/area.py:area", "function", [], "ts");
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    await within(again).findByRole("tab", { name: "History" });
    expect(within(again).queryByRole("tab", { name: "Run" })).toBeNull();
  });
});
