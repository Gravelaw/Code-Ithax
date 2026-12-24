import { createApiClient } from "@codeithax/api-client";
import { type Suspects, type TracedError, tracedLine } from "@codeithax/ui-core/views/Errors.tsx";
import { verdictWords } from "@codeithax/ui-core/views/errors/HypothesisCheck.tsx";
import type { ErrorGraph } from "@codeithax/ui-core/views/errors/pathLayout.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { App } from "../App.tsx";
import { aloud, aloudAtEnd } from "../aloud.ts";

const TRACE = `Traceback (most recent call last):
  File "/s/main.py", line 9, in main
    run()
  File "/s/app/area.py", line 3, in area
    return w / h
ZeroDivisionError: division by zero
`;

const frame = (idx: number, over: Partial<TracedError["frames"][number]>): TracedError["frames"][number] => ({
  idx,
  file: "/s/main.py",
  path: "main.py",
  line: 9,
  name: "main",
  state: "mapped",
  symbol_id: "py:main.py:main",
  is_library: false,
  edge_from_caller: null,
  ...over,
});

const ZERO: TracedError = {
  id: "e1",
  error_type: "ZeroDivisionError",
  message: "division by zero",
  causes: ["KeyError"],
  count: 3,
  first_seen: "2026-12-10T09:00:00Z",
  last_seen: "2026-12-11T10:30:00Z",
  lang: "python",
  source: "paste",
  path_fingerprint: "f1",
  raw_trace: TRACE,
  frames: [
    frame(0, {}),
    frame(1, {
      file: "/s/app/area.py",
      path: "app/area.py",
      line: 3,
      name: "area",
      symbol_id: "py:app/area.py:area",
      edge_from_caller: false,
    }),
    frame(2, {
      file: "/usr/lib/python3.12/json/decoder.py",
      path: null,
      line: 40,
      name: "decode",
      state: "library",
      symbol_id: null,
      is_library: true,
    }),
    frame(3, { file: "/s/gen/out.py", path: "gen/out.py", line: 2, name: "emit", state: "unmapped", symbol_id: null }),
  ],
};

/** area raised; run, which calls it, is on the path; reset writes the width area reads. */
const SUSPECTS: Suspects = {
  error_id: "e1",
  failing_tests: 2,
  weights: { coverage: 0.4, distance: 0.25, changed: 0.15, writes: 0.15, untested: 0.05 },
  items: [
    {
      symbol_id: "py:app/area.py:area",
      name: "area",
      kind: "function",
      path: "app/area.py",
      line: 2,
      on_path: true,
      score: 0.65,
      reasons: [
        {
          signal: "coverage",
          value: 1,
          weight: 0.4,
          detail: "run by 2 of 2 failing tests and 0 passing",
          tests: ["pytest:tests/test_area.py::test_zero", "pytest:tests/test_area.py::test_flat"],
        },
        { signal: "distance", value: 1, weight: 0.25, detail: "raised the error", tests: [] },
      ],
    },
    {
      symbol_id: "py:app/area.py:reset",
      name: "reset",
      kind: "function",
      path: "app/area.py",
      line: 8,
      on_path: false,
      score: 0.2,
      reasons: [
        { signal: "writes", value: 1, weight: 0.15, detail: "writes w, read where the error was raised", tests: [] },
        { signal: "untested", value: 1, weight: 0.05, detail: "no test runs it", tests: [] },
      ],
    },
  ],
};

const gnode = (id: string, name: string, role: string, step: number | null, line: number | null) => ({
  id,
  name,
  kind: "function",
  path: id.split(":")[1] ?? "",
  parent: null,
  role,
  step,
  line,
});
const gedge = (src: string, dst: string, over: Partial<ErrorGraph["edges"][number]> = {}) => ({
  src,
  dst,
  kind: "calls",
  confidence: "medium" as string | null,
  resolver: "naming",
  line: null as number | null,
  disputed: false,
  on_path: false,
  indexed: true,
  ...over,
});

/** main calls area in the trace, but the index has no such call; cli calls main; a test covers area, which
 * reads w. */
const GRAPH: ErrorGraph = {
  error_id: "e1",
  path: ["py:main.py:main", "py:app/area.py:area"],
  gaps: [],
  truncated: true,
  nodes: [
    gnode("py:main.py:main", "main", "path", 0, 9),
    gnode("py:app/area.py:area", "area", "path", 1, 3),
    gnode("py:cli.py:cli", "cli", "caller", null, null),
    gnode("py:app/area.py:w", "w", "data", null, null),
    gnode("pytest:tests/test_area.py::test_zero", "test_zero", "test", null, null),
  ],
  edges: [
    gedge("py:main.py:main", "py:app/area.py:area", {
      on_path: true,
      indexed: false,
      resolver: "trace",
      confidence: null,
      line: 9,
    }),
    gedge("py:cli.py:cli", "py:main.py:main", { line: 4 }),
    gedge("py:app/area.py:area", "py:app/area.py:w", { kind: "reads", confidence: "high", resolver: "treesitter" }),
    gedge("pytest:tests/test_area.py::test_zero", "py:app/area.py:area", {
      kind: "covers",
      confidence: "high",
      resolver: "coverage",
    }),
  ],
};

type Seen = { url: URL; method: string; body: unknown };

const HYPOTHESIS = {
  id: "h1",
  batch: "b1",
  title: "h is zero for a flat shape",
  text: "area divides by h, and a flat shape has no height.",
  check: "Run test_flat with h=0 and see it raise.",
  symbol_id: "py:app/area.py:area",
  status: "pending",
  author: "anthropic:claude-x",
  route: "api_key",
  created_at: "2026-12-13T09:00:00Z",
  suggestion: true,
};
const LLM = {
  route: "api_key",
  model: "claude-x",
  provider: "anthropic",
  key_stored: true,
  cli: "codeithax llm setup",
};

function app(
  path: string,
  opts: {
    held?: TracedError[];
    total?: number;
    traceFails?: boolean;
    listFails?: boolean;
    deleteFails?: boolean;
    suspects?: Suspects | 500;
    graph?: ErrorGraph | 500;
    llm?: Record<string, unknown>;
    hypotheses?: unknown[];
    explain?: "done" | "busy" | "cancelled" | "deleted" | "failed" | "untrusted";
    llmFails?: boolean;
    check?: "confirmed" | "ruled_out" | "inconclusive" | "untrusted";
  } = {},
) {
  const seen: Seen[] = [];
  const held = opts.held ?? [ZERO];
  const workspaces = [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const text = req.method === "POST" ? await req.text() : "";
    const body = text ? JSON.parse(text) : undefined;
    seen.push({ url, method: req.method, body });
    const json = (status: number, b: unknown) =>
      new Response(status === 204 ? null : JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, workspaces);
    if (p === "/api/v1/ws/w2/errors") return json(200, { items: [], total: 0 });
    if (p === "/api/v1/ws/w1/source" && url.searchParams.get("path") === "gen/out.py")
      return json(200, {
        path: "gen/out.py",
        lang: "py",
        start_line: 2,
        end_line: 2,
        total_lines: 4,
        lines: ["    return 1 / 0"],
        stale: false,
      });
    if (p === "/api/v1/llm" && opts.llmFails) return json(500, { status: 500, detail: "keyring locked" });
    if (p === "/api/v1/llm") return json(200, opts.llm ?? { route: null, cli: "codeithax llm setup" });
    let hypotheses = opts.hypotheses ?? [];
    const guessed = p.match(/^\/api\/v1\/ws\/w1\/errors\/([^/]+)\/(hypotheses|explain)$/);
    if (guessed?.[2] === "hypotheses") return json(200, { error_id: guessed[1], items: hypotheses });
    if (guessed?.[2] === "explain") {
      if (opts.explain === "untrusted")
        return json(403, {
          status: 403,
          code: "untrusted_workspace",
          detail: "this workspace is not trusted",
          command: "codeithax trust /s",
        });
      if (opts.explain === "busy")
        return json(409, {
          status: 409,
          code: "busy",
          detail: "the model is busy with another request; try again when it ends",
        });
      if (opts.explain === "done") {
        hypotheses = [{ ...HYPOTHESIS, id: "h2", title: "w is reset to zero" }, ...hypotheses];
        opts.hypotheses = hypotheses;
      }
      return json(202, { job_id: "x1" });
    }
    const checking = p.match(/^\/api\/v1\/ws\/w1\/errors\/e1\/hypotheses\/([^/]+)\/check$/);
    if (checking) {
      if (opts.check === "untrusted")
        return json(403, {
          status: 403,
          code: "untrusted_workspace",
          detail: "Running a check needs a trusted workspace",
          command: "codeithax trust /s",
        });
      return json(202, { job_id: "c1" });
    }
    if (p === "/api/v1/ws/w1/jobs/c1") {
      const hid = (seen.find((x) => x.url.pathname.endsWith("/check"))?.url.pathname.split("/") ?? []).at(-2);
      const verdict = opts.check ?? "confirmed";
      const run =
        verdict === "ruled_out"
          ? { status: "returned", value: { type: "float", repr: "1.0", json: 1 }, error: null }
          : verdict === "inconclusive"
            ? {
                status: "raised",
                value: null,
                error: { phase: "call", type: "TypeError", message: "area() missing 1 argument" },
              }
            : {
                status: "raised",
                value: null,
                error: { phase: "call", type: "ZeroDivisionError", message: "division by zero" },
              };
      if (verdict !== "inconclusive")
        opts.hypotheses = (opts.hypotheses ?? []).map((h) =>
          (h as { id: string }).id === hid
            ? { ...(h as object), status: verdict, check_status: run.status, checked_at: "2026-12-13T09:59:00Z" }
            : h,
        );
      return json(200, { id: "c1", state: "done", result: { hypothesis_id: hid, verdict, run } });
    }
    if (p === "/api/v1/ws/w1/jobs/x1")
      return opts.explain === "failed"
        ? json(200, {
            id: "x1",
            state: "failed",
            result: { error: "the model gave no hypotheses", cause: "environment" },
          })
        : opts.explain === "deleted"
          ? json(200, { id: "x1", state: "done", result: { error_id: "e1", deleted: true } })
          : opts.explain === "cancelled"
            ? json(200, { id: "x1", state: "cancelled", result: null })
            : json(200, { id: "x1", state: "done", result: { error_id: "e1", batch: "b2", hypotheses: 1 } });
    if (p === "/api/v1/ws/w1/errors" && req.method === "GET") {
      if (opts.listFails) return json(500, { status: 500, detail: "store busy" });
      const limit = Number(url.searchParams.get("limit") ?? 100);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const items = held.map(({ frames: _f, raw_trace: _r, ...summary }) => summary);
      return json(200, { items: items.slice(offset, offset + limit), total: opts.total ?? items.length });
    }
    if (p === "/api/v1/ws/w1/errors" && req.method === "POST") {
      if (opts.traceFails) return json(400, { status: 400, detail: "no stack trace found" });
      const known = held.find((e) => e.id === "e1");
      if (known) known.count += 1;
      return json(201, { ...(known ?? ZERO), repeated: Boolean(known) });
    }
    const drawn = p.match(/^\/api\/v1\/ws\/w1\/errors\/([^/]+)\/graph$/);
    if (drawn) {
      if (opts.graph === 500) return json(500, { status: 500, detail: "store busy" });
      if (!held.some((e) => e.id === drawn[1])) return json(404, { status: 404, detail: `no error ${drawn[1]}` });
      return json(
        200,
        opts.graph ?? { error_id: drawn[1], path: [], gaps: [], nodes: [], edges: [], truncated: false },
      );
    }
    const why = p.match(/^\/api\/v1\/ws\/w1\/errors\/([^/]+)\/suspects$/);
    if (why) {
      if (opts.suspects === 500) return json(500, { status: 500, detail: "store busy" });
      const all = opts.suspects ?? { ...SUSPECTS, items: [] };
      const limit = Number(url.searchParams.get("limit") ?? 20);
      return json(200, { ...all, error_id: why[1], items: all.items.slice(0, limit) });
    }
    const one = p.match(/^\/api\/v1\/ws\/w1\/errors\/(.+)$/);
    if (one) {
      const at = held.findIndex((e) => e.id === one[1]);
      if (at < 0) return json(404, { status: 404, detail: "no error" });
      if (req.method === "DELETE") {
        if (opts.deleteFails) return json(500, { status: 500, detail: "store busy" });
        held.splice(at, 1);
        return json(204, null);
      }
      return json(200, held[at]);
    }
    return json(404, { status: 404 });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history, held, client, workspaces };
}

beforeEach(() => {
  Element.prototype.scrollIntoView = () => {}; // jsdom has none, and picking an error scrolls to it
});
afterEach(cleanup);

describe("errors", () => {
  it("lists the model's guesses as suggestions, each blaming a symbol, and explains again on request (TRACE-06)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/errors?error=e1", { llm: LLM, hypotheses: [HYPOTHESIS], explain: "done" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const causes = await within(inspector).findByRole("region", { name: "Possible causes" });
    const list = await within(causes).findByRole("list", { name: "Suggested causes" });
    const item = within(list).getByRole("listitem");
    expect(item.textContent).toMatch(
      /^Suggestion h is zero for a flat shapearea divides by h, and a flat shape has no height\.Blames areaTo check: Run test_flat with h=0 and see it raise\.No ready-made check/,
    );
    expect(
      item.textContent?.endsWith(`Not checked yet · anthropic:claude-x · ${item.querySelector("time")?.textContent}`),
    ).toBe(true);
    expect(causes.textContent).toContain("and latest change to Anthropic's API. What comes back are guesses to check");
    await user.click(within(causes).getByRole("button", { name: "Explain again with claude-x" }));
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
    expect(within(list).getAllByText("Suggestion")).toHaveLength(2);
    expect(within(list).getAllByRole("listitem")[0]?.textContent).toContain("w is reset to zero");
    expect(seen.find((x) => x.url.pathname.endsWith("/explain"))?.method).toBe("POST");
    await user.click(within(list).getAllByRole("button", { name: "area" })[0] as HTMLElement);
    await waitFor(() => expect(history.location.search).toContain("at="));
    expect(history.location.pathname).toBe("/errors");
  });

  it("says how to set up a model, when it is busy, and when an explanation was stopped (TRACE-06)", async () => {
    const user = userEvent.setup();
    app("/errors?error=e1");
    const causes = await screen.findByRole("region", { name: "Possible causes" });
    await waitFor(() =>
      expect(causes.textContent).toMatch(
        /No model is set up to explain errors\. Run codeithax llm setup .* Or use the agent you/,
      ),
    );
    expect(within(causes).queryByRole("button", { name: /^Explain/ })).toBeNull();
    // Without a model here, the person's own agent can explain it on their plan (ADR-96).
    await user.click(await within(causes).findByText(/^Use the plan of your own agent/));
    const words = within(causes).getByText(/^Use code-ithax to explain error e1 in /);
    expect(words.textContent).toContain("save_explanation");
    await user.click(within(causes).getByRole("button", { name: "Copy" }));
    expect(await within(causes).findByRole("button", { name: "Copied" })).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe(words.textContent);
    cleanup();
    app("/errors?error=e1", { llm: LLM, explain: "busy" });
    const busy = await screen.findByRole("region", { name: "Possible causes" });
    expect(await within(busy).findByText(/^No explanation yet/)).toBeTruthy();
    await user.click(await within(busy).findByRole("button", { name: "Explain with claude-x" }));
    expect((await within(busy).findByRole("alert")).textContent).toBe(
      "Could not start the explanation. the model is busy with another request; try again when it ends",
    );
    cleanup();
    app("/errors?error=e1", { llm: LLM, explain: "cancelled" });
    const stopped = await screen.findByRole("region", { name: "Possible causes" });
    await user.click(await within(stopped).findByRole("button", { name: "Explain with claude-x" }));
    expect((await within(stopped).findByRole("status")).textContent).toBe(
      "The explanation was stopped before the model answered.",
    );
    // Said once, by that status; a finished one has no status, so the undrawn line says it.
    expect(aloudAtEnd("x1", "explain", "cancelled")).toBe("");
    expect(aloudAtEnd("x1", "explain", "done", { batch: "b2" })).toBe("Explaining an error: finished");
    expect(within(stopped).getByRole("button", { name: "Retry the explanation" })).toBeTruthy();
    cleanup();
    app("/errors?error=e1", { llm: LLM, explain: "deleted" });
    const gone = await screen.findByRole("region", { name: "Possible causes" });
    await user.click(await within(gone).findByRole("button", { name: "Explain with claude-x" }));
    expect((await within(gone).findByRole("status")).textContent).toBe(
      "The error was deleted while the model answered, so nothing was saved.",
    );
    cleanup();
    app("/errors?error=e1", { llm: LLM, explain: "failed" });
    const failed = await screen.findByRole("region", { name: "Possible causes" });
    await user.click(await within(failed).findByRole("button", { name: "Explain with claude-x" }));
    expect((await within(failed).findByRole("alert")).textContent).toBe(
      "The explanation failed: the model gave no hypotheses. See Jobs for its result.",
    );
    expect(aloudAtEnd("x1", "explain", "failed")).toBe("");
    expect(within(failed).getByRole("button", { name: "Retry the explanation" })).toBeTruthy();
    cleanup();
    app("/errors?error=e1", { llm: LLM, explain: "untrusted" });
    const untrusted = await screen.findByRole("region", { name: "Possible causes" });
    await user.click(await within(untrusted).findByRole("button", { name: "Explain with claude-x" }));
    expect((await within(untrusted).findByRole("note", { name: "Trust this workspace" })).textContent).toMatch(
      /^Explaining an error sends what the index knows of the project to the model, so .*codeithax trust \/s/,
    );
    cleanup();
    app("/errors?error=e1", { llmFails: true });
    const unread = await screen.findByRole("region", { name: "Possible causes" });
    expect((await within(unread).findByRole("alert")).textContent).toBe(
      "Could not read the model settings, so no explanation can start. keyring locked",
    );
  });

  it("runs a suggestion's stored check and says it confirmed the cause (TRACE-06, ADR-77)", async () => {
    const user = userEvent.setup();
    const withCase = { ...HYPOTHESIS, case: { symbol_id: "py:app/area.py:area", inputs: { args: [2, 0] } } };
    const { seen } = app("/errors?error=e1", { llm: LLM, hypotheses: [withCase], check: "confirmed" });
    const causes = await screen.findByRole("region", { name: "Possible causes" });
    const item = within(await within(causes).findByRole("list", { name: "Suggested causes" })).getByRole("listitem");
    expect(item.textContent).toContain('Its check runs the blamed code with {"args":[2,0]}.');
    expect(within(item).queryByRole("textbox", { name: "Arguments" })).toBeNull();
    await user.click(within(item).getByRole("button", { name: "Run the check of h is zero for a flat shape" }));
    expect((await within(item).findByRole("status")).textContent).toBe(
      "Confirmed: the check raised ZeroDivisionError, as the traced error did. The run raised ZeroDivisionError: division by zero",
    );
    const post = seen.find((x) => x.url.pathname.endsWith("/hypotheses/h1/check"));
    expect([post?.method, post?.body]).toEqual(["POST", {}]);
    await waitFor(() => expect(item.textContent).toContain("Confirmed by a check"));
    expect(item.textContent).toContain("(the run raised)");
    expect(aloudAtEnd("c1", "hypothesis.check", "done", { verdict: "confirmed" })).toBe("");
  });

  it("checks with the user's own inputs, says what is wrong with them, and when a check tells nothing", async () => {
    const user = userEvent.setup();
    const { seen } = app("/errors?error=e1", { llm: LLM, hypotheses: [HYPOTHESIS], check: "inconclusive" });
    const causes = await screen.findByRole("region", { name: "Possible causes" });
    const item = within(await within(causes).findByRole("list", { name: "Suggested causes" })).getByRole("listitem");
    const run = within(item).getByRole("button", { name: "Run the check of h is zero for a flat shape" });
    await user.type(within(item).getByRole("textbox", { name: "Arguments" }), "[[3, 0");
    expect(within(item).getByRole("alert").textContent).toBe("Arguments are not valid JSON.");
    expect(
      run.hasAttribute("disabled") || run.getAttribute("aria-disabled") === "true" || run.hasAttribute("data-disabled"),
    ).toBe(true);
    await user.type(within(item).getByRole("textbox", { name: "Arguments" }), "]");
    await user.click(run);
    expect((await within(item).findByRole("status")).textContent).toMatch(
      /^Inconclusive: the run never got far enough into the blamed code to tell, so the suggestion stays as it was\. The run raised TypeError/,
    );
    expect(seen.find((x) => x.url.pathname.endsWith("/check"))?.body).toEqual({ inputs: { args: [3, 0] } });
    expect(item.textContent).toContain("Not checked yet");
  });

  it("switches a stored check to the user's own inputs and back, and says when the cause is ruled out", async () => {
    const user = userEvent.setup();
    const withCase = { ...HYPOTHESIS, case: { symbol_id: "py:app/area.py:area", inputs: { args: [2, 0] } } };
    const { seen } = app("/errors?error=e1", { llm: LLM, hypotheses: [withCase], check: "ruled_out" });
    const causes = await screen.findByRole("region", { name: "Possible causes" });
    const item = within(await within(causes).findByRole("list", { name: "Suggested causes" })).getByRole("listitem");
    await user.click(within(item).getByRole("button", { name: "Use my own inputs" }));
    await user.click(within(item).getByRole("button", { name: "Use these inputs" }));
    expect(within(item).queryByRole("textbox", { name: "Arguments" })).toBeNull();
    await user.click(within(item).getByRole("button", { name: "Use my own inputs" }));
    await user.type(within(item).getByRole("textbox", { name: "Arguments" }), "[[1, 1]");
    await user.click(within(item).getByRole("button", { name: "Run the check of h is zero for a flat shape" }));
    expect((await within(item).findByRole("status")).textContent).toBe(
      "Ruled out: the check did not raise ZeroDivisionError. The call returned without an error.",
    );
    expect(seen.find((x) => x.url.pathname.endsWith("/check"))?.body).toEqual({ inputs: { args: [1, 1] } });
    await waitFor(() => expect(item.textContent).toContain("Ruled out by a check"));
  });

  it("says when a check cannot tell for an untyped error, or a newer check decided first", () => {
    const raised = { status: "raised", error: { type: "KeyError", message: "'w'" } } as never;
    expect(verdictWords({ hypothesis_id: "h1", verdict: "inconclusive", run: raised }, null)).toBe(
      "Inconclusive: the traced error has no type to compare the run against, so the suggestion stays as it was. The run raised KeyError: 'w'",
    );
    expect(verdictWords({ hypothesis_id: "h1", verdict: "inconclusive", run: raised }, "ZeroDivisionError")).toMatch(
      /^Inconclusive: the run never got far enough/,
    );
    expect(
      verdictWords({ hypothesis_id: "h1", verdict: "ruled_out", decided: false, run: raised }, "ZeroDivisionError"),
    ).toBe(
      "Ruled out: the check did not raise ZeroDivisionError. The run raised KeyError: 'w' A newer check had already decided this suggestion, so its status stays as that check left it.",
    );
  });

  it("asks for trust before a check runs project code", async () => {
    const user = userEvent.setup();
    app("/errors?error=e1", { llm: LLM, hypotheses: [HYPOTHESIS], check: "untrusted" });
    const causes = await screen.findByRole("region", { name: "Possible causes" });
    const item = within(await within(causes).findByRole("list", { name: "Suggested causes" })).getByRole("listitem");
    await user.type(within(item).getByRole("textbox", { name: "Arguments" }), "[[3, 0]");
    await user.click(within(item).getByRole("button", { name: "Run the check of h is zero for a flat shape" }));
    const note = await within(item).findByRole("note", { name: "Trust this workspace" });
    expect(note.textContent).toContain("codeithax trust /s");
    expect(within(item).queryByRole("button", { name: /^Retry/ })).toBeNull();
  });

  it("shows the code the trace printed on the failing line, not the file as it reads now", async () => {
    const { seen } = app("/errors?error=e1", { held: [{ ...ZERO, frames: ZERO.frames.slice(0, 2) }] });
    const failed = await screen.findByRole("figure", { name: "The line that failed" });
    expect(failed.textContent).toBe("Failed at app/area.py:3return w / h");
    expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/source")).toBe(false);
  });

  it("finds a frame's code line in a Python trace only right under that frame", () => {
    expect(tracedLine(TRACE, "/s/main.py", 9)).toBe("run()");
    expect(tracedLine(TRACE, "/s/app/area.py", 3)).toBe("return w / h");
    expect(tracedLine(TRACE, "/s/app/area.py", 4)).toBeUndefined();
    // No code under the frame: the next frame line is not taken for it.
    expect(
      tracedLine('  File "/a.py", line 1, in f\n  File "/b.py", line 2, in g\n    x()\n', "/a.py", 1),
    ).toBeUndefined();
    expect(tracedLine("    at f (/a.js:1:2)", "/a.js", 1)).toBeUndefined();
  });

  it("traces a pasted stack trace, groups a repeat, and maps its frames to symbols (TRACE-02, -03, -10)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/errors");
    const list = await screen.findByRole("list", { name: "Errors list" });
    await within(list).findByRole("button");
    expect(within(list).getByRole("button").textContent).toMatch(/^ZeroDivisionError division by zero ×3 · last /);
    const box = screen.getByRole("textbox", { name: "Stack trace" }) as HTMLTextAreaElement;
    expect(box.rows).toBe(3); // small beside a list of errors, until something is pasted
    await user.click(box);
    await user.paste(TRACE);
    await user.click(screen.getByRole("button", { name: "Trace" }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("error")).toBe("e1"));
    expect(seen.find((x) => x.method === "POST")?.body).toEqual({ trace: TRACE, source: "paste" });
    expect(await screen.findByText("Seen before: now 4 times.")).toBeTruthy();
    expect(aloud()).toBe("Traced: ZeroDivisionError, division by zero");
    expect((screen.getByRole("textbox", { name: "Stack trace" }) as HTMLTextAreaElement).value).toBe("");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const frames = await within(inspector).findByRole("list", { name: "Frames" });
    expect(
      within(frames)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([
      "main main.py:9 ",
      "area app/area.py:3 call not found when reading the code",
      "decode /usr/lib/python3.12/json/decoder.py:40 library",
      "emit gen/out.py:2 not in the index",
    ]);
    expect(within(inspector).getByText("2 of 4 frames found in the project, outermost first.")).toBeTruthy();
    expect(within(inspector).getByText("Caused by KeyError")).toBeTruthy();
    // The line it failed on: the innermost frame in the project. The trace does not print its code, so it is
    // read from the index, and the caption says it is today's code.
    const failed = await within(inspector).findByRole("figure", { name: "The line that failed" });
    expect(failed.textContent).toBe("Failed at gen/out.py:2 (as the file reads now)return 1 / 0");
    expect(seen.find((x) => x.url.pathname === "/api/v1/ws/w1/source")?.url.searchParams.get("start")).toBe("2");
    // A common Python error says what it means, for someone new to the language.
    expect(screen.getByText("A number was divided by zero.")).toBeTruthy();
    // Said once, in the headline: the inspector repeats neither the message nor when it was seen.
    expect(inspector.textContent).not.toContain("Seen 4 times");
    expect(within(inspector).queryByText("division by zero")).toBeNull();
    const seenLine = screen.getByText(
      (_, el) =>
        /^Seen 4 times, last .* ago, first .* ago · Python · pasted$/.test(el?.textContent ?? "") &&
        el?.tagName === "P",
    );
    // Each time says how long ago, with the full date and time on hover.
    expect([...seenLine.querySelectorAll("time")].map((t) => Boolean(t.getAttribute("title")))).toEqual([true, true]);
    // The selected error's message is the screen's headline, beside the list of errors.
    const headline = screen.getByRole("heading", { level: 2, name: "division by zero" });
    expect(headline.closest(".cx-errors-main")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Errors list" }).closest(".cx-errors-side")).toBeTruthy();
    // Tracing is the task this screen is for: its one primary button.
    expect(screen.getByRole("button", { name: "Trace" }).className).toContain("cx-primary");
    // Only mapped frames are buttons.
    expect(within(frames).getAllByRole("button")).toHaveLength(2);
    await user.click(within(frames).getByRole("button", { name: /area/ }));
    // Its code shows beside the list, which stays (Beside.test.tsx shows the code itself).
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("at")).toBe("py:app/area.py:area"));
    expect(history.location.pathname).toBe("/errors");
  });

  it("opens on the newest error, in an address without one, and leaves the page at its top", async () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    const older = { ...ZERO, id: "e0", message: "an older one" };
    const { history, held, client } = app("/errors", { held: [ZERO, older] });
    expect(await screen.findByRole("heading", { level: 2, name: "division by zero" })).toBeTruthy();
    const list = screen.getByRole("list", { name: "Errors list" });
    expect(
      within(list)
        .getByRole("button", { name: /division by zero/ })
        .getAttribute("aria-current"),
    ).toBe("true");
    expect(history.location.search).toBe("");
    expect(scrolled).not.toHaveBeenCalled();
    // One traced while it is read goes first in the list, and leaves this one open.
    held.unshift({ ...ZERO, id: "e2", message: "a later one" });
    await act(() => client.invalidateQueries({ queryKey: ["errors"] }));
    expect(await within(list).findByRole("button", { name: /a later one/ })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "division by zero" })).toBeTruthy();
    // A line's code shows beside it, at an address that names the error, since a newer one may come.
    const frames = await screen.findByRole("list", { name: "Frames" });
    await userEvent.click(within(frames).getByRole("button", { name: /area/ }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("error")).toBe("e1"));
  });

  it("goes to the picked error's headline when it is under the list, and stays when it is beside it (NFR-11)", async () => {
    const user = userEvent.setup();
    const scrolled: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      // Only once the headline is there: before its data came, the part was short and grew out of view.
      if (this.querySelector(".cx-errors-head")) scrolled.push(this.className);
      else scrolled.push("too early");
    };
    // One column: the list ends at 500 and the headline starts there. Two: both start at the top.
    let top = 500;
    const box = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return { top: this.classList.contains("cx-errors-main") ? top : 0, bottom: 500 } as DOMRect;
    });
    onTestFinished(() => box.mockRestore());
    app("/errors");
    const list = await screen.findByRole("list", { name: "Errors list" });
    await user.click(await within(list).findByRole("button"));
    await screen.findByRole("complementary", { name: "Inspector" });
    await waitFor(() => expect(scrolled).toEqual(["cx-errors-main"]));
    // The same one again, with the page scrolled elsewhere since.
    await user.click(within(list).getByRole("button"));
    expect(scrolled).toEqual(["cx-errors-main", "cx-errors-main"]);
    top = 0;
    await user.click(within(list).getByRole("button"));
    expect(scrolled).toHaveLength(2);
  });

  it("deletes an error, and says when one is gone or none are traced", async () => {
    const user = userEvent.setup();
    const { history, seen } = app("/errors?error=e1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    // Delete asks first; Keep it leaves the error.
    await user.click(await within(inspector).findByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Keep it" }));
    expect(seen.some((x) => x.method === "DELETE")).toBe(false);
    await user.click(within(inspector).getByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Delete this error for good" }));
    await waitFor(() => expect(history.location.search).toBe(""));
    expect(aloud()).toBe("Error deleted");
    expect(seen.some((x) => x.method === "DELETE" && x.url.pathname.endsWith("/errors/e1"))).toBe(true);
    expect(await screen.findByText(/No errors yet/)).toBeTruthy();
    cleanup();
    app("/errors?error=gone");
    expect(await screen.findByText("This error was deleted.")).toBeTruthy();
  });

  it("pages through many errors by offset", async () => {
    const user = userEvent.setup();
    const held = Array.from({ length: 130 }, (_, i) => ({ ...ZERO, id: `e${i}`, message: `m${i}`, count: 1 }));
    const { seen } = app("/errors", { held });
    const list = await screen.findByRole("list", { name: "Errors list" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(100));
    await user.click(screen.getByRole("button", { name: "Show more (100 of 130)" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(130));
    // The rail's count asks for one error (limit=1); the list pages by 100.
    const pages = seen.filter(
      (x) => x.method === "GET" && x.url.pathname === "/api/v1/ws/w1/errors" && x.url.searchParams.get("limit") !== "1",
    );
    expect(pages.map((x) => x.url.searchParams.get("offset"))).toEqual(["0", "100"]);
  });

  it("keeps the trace and the selection when the text holds no stack trace", async () => {
    const user = userEvent.setup();
    const { history } = app("/errors?error=e1", { traceFails: true });
    await user.click(await screen.findByRole("textbox", { name: "Stack trace" }));
    await user.paste("just a log line");
    await user.click(screen.getByRole("button", { name: "Trace" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Could not trace it. no stack trace found");
    expect((screen.getByRole("textbox", { name: "Stack trace" }) as HTMLTextAreaElement).value).toBe("just a log line");
    expect(new URLSearchParams(history.location.search).get("error")).toBe("e1");
  });

  it("says when the errors cannot be read, or one cannot be deleted", async () => {
    const user = userEvent.setup();
    app("/errors", { listFails: true });
    expect(await screen.findByText("Could not load the errors. store busy")).toBeTruthy();
    cleanup();
    const { history } = app("/errors?error=e1", { deleteFails: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Delete" }));
    await user.click(within(inspector).getByRole("button", { name: "Delete this error for good" }));
    expect((await within(inspector).findByRole("alert")).textContent).toBe("Could not delete the error. store busy");
    expect(new URLSearchParams(history.location.search).get("error")).toBe("e1");
  });

  it("drops the draft and the selection in another workspace", async () => {
    const user = userEvent.setup();
    const { seen, history, client, workspaces } = app("/errors?error=e1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByRole("list", { name: "Frames" });
    await user.click(screen.getByRole("textbox", { name: "Stack trace" }));
    await user.paste(TRACE);
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(history.location.search).toBe(""));
    expect(await screen.findByText(/No errors yet/)).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "Stack trace" }) as HTMLTextAreaElement).value).toBe("");
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
    expect(screen.getByText("Select an error, or trace a new one, to see the path it took.")).toBeTruthy();
    // w1's error was never asked of w2.
    expect(seen.some((x) => x.url.pathname.startsWith("/api/v1/ws/w2/errors/"))).toBe(false);
  });

  it("leaves a failed trace's message behind in another workspace", async () => {
    const user = userEvent.setup();
    const { client, workspaces } = app("/errors", { traceFails: true });
    await user.click(await screen.findByRole("textbox", { name: "Stack trace" }));
    await user.paste("just a log line");
    await user.click(screen.getByRole("button", { name: "Trace" }));
    expect(await screen.findByText(/Could not trace it/)).toBeTruthy();
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    expect(await screen.findByText(/No errors yet/)).toBeTruthy();
    expect(screen.queryByText(/Could not trace it/)).toBeNull();
  });

  it("names a C++ error's language, and its frames without source", async () => {
    const cpp: TracedError = {
      ...ZERO,
      error_type: "SEGV",
      message: "AddressSanitizer: SEGV on unknown address",
      causes: [],
      count: 1,
      lang: "cpp",
      frames: [
        frame(0, {
          file: "<libc.so.6>",
          path: null,
          line: 0,
          name: "__libc_start_main",
          state: "library",
          symbol_id: null,
          is_library: true,
        }),
      ],
    };
    app("/errors?error=e1", { held: [cpp] });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await screen.findByText(/· C\+\+ · pasted$/)).toBeTruthy();
    expect(within(within(inspector).getByRole("list", { name: "Frames" })).getByRole("listitem").textContent).toBe(
      "__libc_start_main <libc.so.6>:0 library",
    );
  });

  it("ranks the suspects of an error with the reasons for each, each opening on the graph (TRACE-05)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/errors?error=e1", { suspects: SUSPECTS });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const list = await within(inspector).findByRole("list", { name: "Suspect symbols" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(2));
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["function area app/area.py:2 · score 0.65", "function reset app/area.py:8 · score 0.20not on the path"]);
    expect(
      within(within(list).getByRole("list", { name: "Why area" }))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Run by failing tests: run by 2 of 2 failing tests and 0 passing", "Near the raise: raised the error"]);
    expect(
      within(within(list).getByRole("list", { name: "Why reset" }))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Writes data read there: writes w, read where the error was raised", "No test: no test runs it"]);
    expect(within(inspector).getByText("Ranked with 2 failing tests.")).toBeTruthy();
    // A coverage reason names the failing tests that ran the symbol in its tooltip.
    expect(
      within(list)
        .getByText(/^Run by failing tests:/)
        .getAttribute("title"),
    ).toBe("pytest:tests/test_area.py::test_zero\npytest:tests/test_area.py::test_flat");
    expect(
      within(list)
        .getByText(/^Near the raise:/)
        .getAttribute("title"),
    ).toBeNull();
    const asked = seen.find((x) => x.url.pathname.endsWith("/errors/e1/suspects"));
    expect(asked?.url.searchParams.get("limit")).toBe("20");
    // Fewer than asked for: nothing more to show.
    expect(within(inspector).queryByRole("button", { name: "Show more suspects" })).toBeNull();
    await user.click(within(list).getByRole("button", { name: /reset/ }));
    // Its code shows beside the list, which stays (Beside.test.tsx shows the code itself).
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("at")).toBe("py:app/area.py:reset"));
    expect(history.location.pathname).toBe("/errors");
  });

  it("asks for more suspects when a full page came back, and says when none or no failing test", async () => {
    const user = userEvent.setup();
    const many: Suspects = {
      ...SUSPECTS,
      failing_tests: 0,
      items: Array.from({ length: 30 }, (_, i) => ({
        ...(SUSPECTS.items[0] as Suspects["items"][number]),
        symbol_id: `py:app/area.py:f${i}`,
        name: `f${i}`,
      })),
    };
    const { seen } = app("/errors?error=e1", { suspects: many });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const list = await within(inspector).findByRole("list", { name: "Suspect symbols" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(20));
    expect(within(inspector).getByText(/No test is failing, so coverage does not rank them yet/)).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Show more suspects" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(30));
    expect(
      seen.filter((x) => x.url.pathname.endsWith("/suspects")).map((x) => x.url.searchParams.get("limit")),
    ).toEqual(["20", "50"]);
    cleanup();
    app("/errors?error=e1");
    expect(await screen.findByText("No code to suspect for this error.")).toBeTruthy();
    cleanup();
    app("/errors?error=e1", { suspects: { ...SUSPECTS, failing_tests: 1 } });
    expect(await screen.findByText("Ranked with 1 failing test.")).toBeTruthy();
    cleanup();
    app("/errors?error=e1", { suspects: 500 });
    expect(await screen.findByText("Could not rank the suspects. store busy")).toBeTruthy();
  });

  it("draws the error's path from the entry to the raise, with callers, data, tests and suspects (TRACE-04)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/errors?error=e1", { graph: GRAPH, suspects: SUSPECTS });
    const pathOnly = await screen.findByRole("figure", { name: /^Error path/ });
    // The path alone first: the entry and the raise, no callers, data or tests.
    await waitFor(() =>
      expect(
        within(pathOnly)
          .getAllByRole("button")
          .map((b) => b.getAttribute("aria-label")),
      ).toEqual([
        "1 function main in main.py:9, step 1 of 2",
        "2 function area suspect 1 in app/area.py:3, step 2 of 2, raised the error",
      ]),
    );
    // Each name starts with the words the box shows, spaced as it shows them (2.5.3, label in name).
    for (const b of within(pathOnly).getAllByRole("button"))
      expect(b.getAttribute("aria-label")?.startsWith(`${b.textContent?.trim()} in `)).toBe(true);
    // The path alone says nothing of what was left out beside each step: none of it is shown.
    expect(
      screen.getByText(/^2 steps from where the trace enters the project to the raise\./).textContent,
    ).not.toContain("Only the strongest few");
    await user.click(screen.getByRole("button", { name: "Show what calls, uses and tests each step" }));
    const figure = await screen.findByRole("figure", { name: /^Error path/ });
    const labels = () =>
      within(figure)
        .getAllByRole("button")
        .map((b) => b.getAttribute("aria-label"));
    await waitFor(() =>
      expect(labels()).toContain("2 function area suspect 1 in app/area.py:3, step 2 of 2, raised the error"),
    );
    expect(labels()).toEqual([
      "1 function main in main.py:9, step 1 of 2",
      "function cli in cli.py, calls it",
      "2 function area suspect 1 in app/area.py:3, step 2 of 2, raised the error",
      "function w in app/area.py, data it uses",
      "function test_zero in tests/test_area.py, tests it",
    ]);
    const lines = [...figure.querySelectorAll("path[data-kind]")];
    expect(lines.map((l) => l.querySelector("title")?.textContent)).toEqual([
      "main calls area at line 9 · seen only in the trace",
      "cli calls main at line 4 · likely",
      "area reads w · sure",
      "test_zero covers area · sure",
    ]);
    // The trace confirms the path's call; seen nowhere else, it is dash-dotted.
    expect(lines[0]?.getAttribute("class")).toBe("cx-fedge cx-fedge-runs cx-fedge-sure cx-fedge-trace");
    expect(lines[1]?.getAttribute("class")).toBe("cx-fedge cx-fedge-runs cx-fedge-likely");
    expect(lines[1]?.getAttribute("marker-end")).toBe("url(#cx-path-head-likely)");
    // Read and test lines are confirmed too, and what they mean is said under the drawing.
    const key = screen.getByRole("list", { name: "What the arrows mean" });
    expect(
      within(key)
        .getAllByRole("listitem")
        .map((l) => l.textContent?.split(":")[0]),
    ).toEqual(["Sure", "Likely", "calls, inherits or imports", "reads, writes or names it", "tests"]);
    expect(screen.getByText(/2 steps from where the trace enters the project to the raise/).textContent).toContain(
      "Dash-dotted calls are seen only in the trace, not in the index. Only the strongest few beside each step are shown.",
    );
    expect(seen.find((x) => x.url.pathname.endsWith("/errors/e1/graph"))).toBeTruthy();
    // Suspects are asked for once, by the Suspects list, and marked on the path from its answer.
    expect(seen.filter((x) => x.url.pathname.endsWith("/errors/e1/suspects"))).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const table = screen.getByRole("table");
    expect(
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((r) => r.textContent),
    ).toEqual([
      "maincalls (on the path)areaseen only in the trace",
      "clicallsmainlikely",
      "areareadswsure",
      "test_zerocoversareasure",
    ]);
    await user.click(screen.getByRole("button", { name: "Show as graph" }));
    const again = await screen.findByRole("figure", { name: /^Error path/ });
    await user.click(within(again).getByRole("button", { name: /^function cli/ }));
    // Its code shows beside the list, which stays (Beside.test.tsx shows the code itself).
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("at")).toBe("py:cli.py:cli"));
    expect(history.location.pathname).toBe("/errors");
  });

  it("says when no frame maps to a symbol or the path cannot be drawn", async () => {
    app("/errors?error=e1");
    expect(
      await screen.findByText("No line of this error is in the project's code, so there is no path to draw."),
    ).toBeTruthy();
    expect(screen.queryByRole("figure", { name: /^Error path/ })).toBeNull();
    cleanup();
    app("/errors?error=e1", { graph: 500 });
    expect(await screen.findByText("Could not draw the error path. store busy")).toBeTruthy();
  });

  it("draws a recursive path's symbols once, with the call back up, and calls the trace proves at full strength", async () => {
    const a = "py:app/r.py:a";
    const b = "py:app/r.py:b";
    const c = "py:app/r.py:c";
    const recursive: ErrorGraph = {
      error_id: "e1",
      path: [a, b, a, c],
      gaps: [],
      truncated: false,
      nodes: [
        gnode(a, "a", "path", 0, 1),
        gnode(b, "b", "path", 1, 5),
        gnode(c, "c", "path", 3, 9),
        gnode("py:x.py:x", "x", "caller", null, null),
      ],
      edges: [
        // Jedi could not confirm it and the index rates it low, but the trace shows it ran.
        gedge(a, b, { on_path: true, disputed: true, confidence: "low" }),
        gedge(b, a, { on_path: true }),
        gedge(a, c, { on_path: true }),
        gedge("py:x.py:x", a, { disputed: true, confidence: "low" }),
      ],
    };
    app("/errors?error=e1", { graph: recursive });
    await screen.findByRole("figure", { name: /^Error path/ });
    await userEvent
      .setup()
      .click(await screen.findByRole("button", { name: "Show what calls, uses and tests each step" }));
    const figure = await screen.findByRole("figure", { name: /^Error path/ });
    expect(
      within(figure)
        .getAllByRole("button")
        .map((x) => x.getAttribute("aria-label")),
    ).toEqual([
      "1 function a in app/r.py:1, step 1 of 3",
      "function x in x.py, calls it",
      "2 function b in app/r.py:5, step 2 of 3",
      "3 function c in app/r.py:9, step 3 of 3, raised the error",
    ]);
    expect(screen.getByText(/^3 steps from where the trace enters/)).toBeTruthy();
    const lines = [...figure.querySelectorAll("path[data-kind]")];
    expect(lines.map((l) => [l.querySelector("title")?.textContent, l.getAttribute("class")])).toEqual([
      ["a calls b · a guess · not confirmed", "cx-fedge cx-fedge-runs cx-fedge-sure"],
      ["b calls a · likely", "cx-fedge cx-fedge-runs cx-fedge-sure"],
      ["a calls c · likely", "cx-fedge cx-fedge-runs cx-fedge-sure"],
      ["x calls a · a guess · not confirmed", "cx-fedge cx-fedge-runs cx-fedge-guess cx-fedge-disputed"],
    ]);
    // Into b only a's call arrives, from the top; into a the call from the left is alone on its side, in the middle.
    const ys = (d: string | null | undefined) => [...(d ?? "").matchAll(/(?:M|, )\S+ ([\d.]+)/g)].map((m) => m[1]);
    const left = ys(lines[3]?.getAttribute("d"));
    expect(new Set(left).size).toBe(1);
    // b back up to a leaves b's right side in its middle and enters a's, clear of where a's line to c starts.
    const back = ys(lines[1]?.getAttribute("d"));
    expect(Number(back.at(-1)) - Number(ys(lines[2]?.getAttribute("d"))[0])).toBe(9);
    // a to b runs straight down to the next step; b back up to a and a past b to c loop out to the right.
    expect(lines.map((l) => (l.getAttribute("d") ?? "").includes(" C"))).toEqual([false, true, true, true]);
  });

  it("marks a suspect ranked past 20 on the path once the list shows more", async () => {
    const user = userEvent.setup();
    const area = SUSPECTS.items[0] as Suspects["items"][number];
    const many: Suspects = {
      ...SUSPECTS,
      items: Array.from({ length: 30 }, (_, i) => ({
        ...area,
        symbol_id: i === 25 ? area.symbol_id : `py:app/area.py:f${i}`,
        name: i === 25 ? "area" : `f${i}`,
      })),
    };
    app("/errors?error=e1", { graph: GRAPH, suspects: many });
    const figure = await screen.findByRole("figure", { name: /^Error path/ });
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await within(inspector).findByRole("button", { name: "Show more suspects" });
    expect(
      within(figure)
        .getByRole("button", { name: /^2 function area/ })
        .getAttribute("aria-label"),
    ).toBe("2 function area in app/area.py:3, step 2 of 2, raised the error");
    await user.click(within(inspector).getByRole("button", { name: "Show more suspects" }));
    await waitFor(() =>
      expect(
        within(figure)
          .getByRole("button", { name: /^2 function area/ })
          .getAttribute("aria-label"),
      ).toBe("2 function area suspect 26 in app/area.py:3, step 2 of 2, raised the error"),
    );
  });

  it("draws no path for an error deleted elsewhere", async () => {
    app("/errors?error=gone", { graph: GRAPH });
    expect(await screen.findByText("This error was deleted.")).toBeTruthy();
    // The section shows while the graph is read, and goes when the read answers that the error is gone.
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Error path" })).toBeNull());
    expect(screen.queryByText(/Could not draw the error path/)).toBeNull();
  });

  it("breaks the path where frames were left out, in the graph, its labels and the table", async () => {
    const user = userEvent.setup();
    const withGap: ErrorGraph = { ...GRAPH, gaps: [1], truncated: false, edges: GRAPH.edges.slice(1) };
    app("/errors?error=e1", { graph: withGap });
    const figure = await screen.findByRole("figure", { name: /^Error path/ });
    expect(
      within(figure)
        .getByRole("button", { name: /^2 function area/ })
        .getAttribute("aria-label"),
    ).toBe("2 function area in app/area.py:3, step 2 of 2, after frames left out, raised the error");
    const mark = figure.querySelector("text.cx-path-break");
    expect(mark?.querySelector("title")?.textContent).toBe("Frames left out between main and area");
    expect(screen.getByText(/^2 steps from where/).textContent).toContain(
      "A break marks frames left out between two steps: a library, or code not in the index.",
    );
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows[rows.length - 1]?.textContent).toBe("mainframes left outareaa library, or code not in the index");
  });

  it("lists a recursion's return through left-out frames in the table, with no break drawn", async () => {
    const user = userEvent.setup();
    const a = "py:app/r.py:a";
    const b = "py:app/r.py:b";
    const back: ErrorGraph = {
      error_id: "e1",
      path: [a, b, a],
      gaps: [2],
      truncated: false,
      nodes: [gnode(a, "a", "path", 0, 1), gnode(b, "b", "path", 1, 5)],
      edges: [gedge(a, b, { on_path: true })],
    };
    app("/errors?error=e1", { graph: back });
    const figure = await screen.findByRole("figure", { name: /^Error path/ });
    expect(figure.querySelector("text.cx-path-break")).toBeNull();
    expect(
      within(figure)
        .getByRole("button", { name: /^1 function a / })
        .getAttribute("aria-label"),
    ).toBe("1 function a in app/r.py:1, step 1 of 2, raised the error");
    const caption = screen.getByText(/^2 steps from where/).textContent;
    // No break is drawn, so the caption sends the reader to the table instead.
    expect(caption).not.toContain("A break marks");
    expect(caption).toContain(
      "The trace also went back to an earlier step through frames left out: the table lists where.",
    );
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows.slice(1).map((r) => r.textContent)).toEqual([
      "acalls (on the path)blikely",
      "bframes left outaa library, or code not in the index",
    ]);
  });

  it("lists two returns through left-out frames between the same steps as two rows", async () => {
    const user = userEvent.setup();
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const a = "py:app/r.py:a";
    const b = "py:app/r.py:b";
    const twice: ErrorGraph = {
      error_id: "e1",
      path: [a, b, a, b],
      gaps: [1, 3],
      truncated: false,
      nodes: [gnode(a, "a", "path", 0, 1), gnode(b, "b", "path", 1, 5)],
      edges: [gedge(b, a, { on_path: true })],
    };
    app("/errors?error=e1", { graph: twice });
    await screen.findByRole("figure", { name: /^Error path/ });
    // One break is drawn, above b where it first appears; the second return only has its row.
    // Mixed: one break drawn, one return listed only in the table, and the caption names both.
    const caption = screen.getByText(/^2 steps from where/).textContent;
    expect(caption).toContain("A break marks frames left out");
    expect(caption).toContain("The trace also went back to an earlier step through frames left out");
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows.slice(2).map((r) => r.textContent)).toEqual([
      "aframes left outba library, or code not in the index",
      "aframes left outba library, or code not in the index",
    ]);
    expect(errors.mock.calls.some((c) => String(c[0]).includes("same key"))).toBe(false);
    errors.mockRestore();
  });

  it("names the failing test and run an error was captured from, opening the test on the Tests screen (TRACE-01)", async () => {
    const user = userEvent.setup();
    const fromTest: TracedError = {
      ...ZERO,
      source: "test",
      test_id: "pytest:tests/test_area.py::test_zero",
      run_id: "r0123456789abcdef",
    };
    const { history } = app("/errors?error=e1", { held: [fromTest] });
    const list = await screen.findByRole("list", { name: "Errors list" });
    await waitFor(() => expect(within(list).getByRole("button").textContent).toMatch(/ · in test_zero$/));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const line = await within(inspector).findByText(/^Raised in the failing test/);
    expect(line.textContent).toBe(
      "Raised in the failing test pytest:tests/test_area.py::test_zero in run r0123456 (the latest)",
    );
    expect(within(line).getByText("in run r0123456", { exact: false }).getAttribute("title")).toBe("r0123456789abcdef");
    expect(screen.getByText(/ · from a test · in test_zero$/)).toBeTruthy();
    await user.click(within(line).getByRole("button", { name: "pytest:tests/test_area.py::test_zero" }));
    await waitFor(() => expect(history.location.pathname).toBe("/tests"));
    expect(new URLSearchParams(history.location.search).get("test")).toBe("pytest:tests/test_area.py::test_zero");
    cleanup();
    // Once its test passes the error says so, in the list and on itself.
    app("/errors?error=e1", { held: [{ ...fromTest, test_status: "passed" }] });
    expect(await screen.findByText(/^Raised in a test that passes now:/)).toBeTruthy();
    expect(screen.getAllByText("its test passes now")).toHaveLength(2);
    cleanup();
    // A pasted error names no test.
    app("/errors?error=e1");
    const pasted = await screen.findByRole("complementary", { name: "Inspector" });
    await screen.findByText(/· pasted$/);
    expect(within(pasted).queryByText(/^Raised in the failing test/)).toBeNull();
  });
});
