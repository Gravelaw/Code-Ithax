import { createApiClient } from "@codeithax/api-client";
import { type BlockResult, parseInputs } from "@codeithax/ui-core/views/explorer/RunPanel.tsx";
import { fill, type Param, readValue, spread } from "@codeithax/ui-core/views/explorer/runFields.tsx";
import { runnable } from "@codeithax/ui-core/views/explorer/runnable.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App.tsx";
import { aloud } from "../../aloud.ts";
import { openTab } from "./inspectorTabs.ts";

// A C++ qualname ("Shape::area") names its symbol by the last part.
const symbol = (qualname: string, kind: string, lang = "py", path = "app/area.py") => ({
  id: `${lang}:${path}:${qualname}`,
  kind,
  name: qualname.split("::").at(-1) ?? qualname,
  qualname,
  path,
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
/** Holds the next "slow" start's POST until it is let go. */
let letGo: () => void = () => {};

/** What GET /blocks/params answers; refused when unset. */
let params: { params: Param[] | null; init: Param[] | null } | undefined;
type Case = { id: string; symbol_id: string; name: string; inputs: unknown; created_at: string };
/** The cases there are at the start. */
let saved: Case[] = [];
const param = (name: string, rest: Partial<Param> = {}): Param => ({
  name,
  kind: "positional",
  type: null,
  default: null,
  required: rest.default == null,
  ...rest,
});

type Answer = BlockResult | "untrusted" | "norunner" | "hold" | "slow" | "failed";

// The next write of a case, or stop of a run, is refused.
let refuse = false;

function app(id: string, kind: string, results: Answer[] = [], lang = "py", search = "") {
  const seen: Seen[] = [];
  let cases = saved;
  let runs = 0;
  const jobs: Record<string, BlockResult | "hold" | "cancelled" | "failed"> = {};
  const retried = new Set<string>();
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
    if (refuse && req.method !== "GET" && /\/blocks\/cases|\/cancel$/.test(p)) {
      refuse = false;
      return json(500, { status: 500, detail: "disk full" });
    }
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/symbol")
      return json(200, symbol(id.split(":").slice(2).join(":"), kind, lang, id.split(":")[1]));
    if (p === "/api/v1/ws/w1/blocks/params")
      return params ? json(200, params) : json(400, { status: 400, detail: "not a block" });
    if (p === "/api/v1/ws/w1/blocks/run") {
      const r = results[runs++];
      if (r === "slow") await new Promise<void>((go) => (letGo = go));
      if (r === "untrusted") return json(403, { status: 403, detail: "this workspace is not trusted to run its code" });
      if (r === "norunner")
        return json(400, {
          status: 400,
          code: "bad_request",
          detail: "a .tsx or .jsx file runs in the project's Vitest or Jest, and this project has neither",
        });
      const job = `job${runs}`;
      jobs[job] = r === "slow" ? RETURNED : (r as BlockResult | "hold" | "failed");
      return json(202, { job_id: job });
    }
    const jobPath = p.match(/^\/api\/v1\/ws\/w1\/jobs\/([^/]+)(\/cancel|\/retry)?$/);
    if (jobPath) {
      const job = jobPath[1] as string;
      if (jobPath[2] === "/retry") {
        // A job retried already, or (here) one with no answer left, is refused.
        if (retried.has(job) || runs >= results.length) return json(409, { status: 409, detail: "already retried" });
        retried.add(job);
        const next = `job${++runs}`;
        jobs[next] = results[runs - 1] as BlockResult | "failed";
        return json(200, { job_id: next, retry_of: job });
      }
      if (jobPath[2]) {
        jobs[job] = "cancelled";
        return json(200, { id: job, state: "cancelling" });
      }
      const r = jobs[job];
      if (r === "hold") return json(200, { id: job, state: "running" });
      if (r === "failed") return json(200, { id: job, state: "failed", result: { error: "node was not found" } });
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
    const exp = p.match(/^\/api\/v1\/ws\/w1\/blocks\/cases\/([^/]+)\/export$/);
    if (exp && !id.startsWith("py:")) {
      // A JavaScript block: the first case's runs in Node, which has no test to write.
      if (exp[1] === "c1")
        return json(400, {
          status: 400,
          code: "bad_request",
          detail:
            "a JavaScript or TypeScript case turns into a test for the project's Vitest or Jest; this block runs in Node, so there is none to write",
        });
      if (body.path === "app/taken.test.mjs" && body.write)
        return json(409, { status: 409, detail: "app/taken.test.mjs exists" });
      return json(200, {
        path: body.path ?? "app/area.Shape.area-five.test.mjs",
        text: `import { test } from 'vitest'; // checks ${body.job_id ?? "that it runs"}\n`,
        written: Boolean(body.write),
        runner: "vitest",
      });
    }
    if (exp) {
      if (body.path === "tests/test_taken.py" && body.write)
        return json(409, { status: 409, detail: "tests/test_taken.py exists" });
      return json(200, {
        path: body.path ?? "tests/test_area_area_small.py",
        text: `# checks ${body.job_id ?? "that it runs"}\ndef test_small(): ...\n`,
        written: Boolean(body.write),
      });
    }
    const del = p.match(/^\/api\/v1\/ws\/w1\/blocks\/cases\/([^/]+)$/);
    if (del && req.method === "DELETE") {
      cases = cases.filter((c) => c.id !== del[1]);
      return json(204, null);
    }
    return json(404, { status: 404, detail: "not here" });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [`/explorer?symbol=${encodeURIComponent(id)}${search}`] });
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
  await openTab(user, inspector, "Run");
  return { user, panel: await within(inspector).findByRole("region", { name: "Run" }) };
}

afterEach(() => {
  cleanup();
  params = undefined;
  saved = [];
});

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

  it("has a field for each parameter, and sends what is filled in (RUN-01)", async () => {
    params = {
      params: [param("by", { type: "int" }), param("label", { type: "str", default: "''" })],
      init: [param("w", { type: "float" })],
    };
    const { seen } = app("py:app/area.py:Shape.scale", "method", [RETURNED]);
    const { user, panel } = await runTab();
    const made = await within(panel).findByRole("group", { name: "To make the object" });
    const call = within(panel).getByRole("group", { name: "Arguments" });
    expect(within(panel).queryByRole("textbox", { name: "Constructor arguments" })).toBeNull();
    expect(within(panel).queryByRole("textbox", { name: "Keyword arguments" })).toBeNull();
    expect(within(call).getByRole("textbox", { name: "label str" }).getAttribute("placeholder")).toBe(
      "'' if left empty",
    );
    await user.type(within(call).getByRole("textbox", { name: "by int" }), "3");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect((await within(panel).findByRole("alert")).textContent).toBe("w needs a value.");
    await user.type(within(made).getByRole("textbox", { name: "w float" }), "2.5");
    await user.type(within(call).getByRole("textbox", { name: "label str" }), "wide one");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Returned int in 41 ms.")).toBeTruthy();
    expect(
      seen
        .filter((x) => x.url.pathname.endsWith("/blocks/run"))
        .map((x) => (x.body as Seen["body"] & { inputs: unknown }).inputs),
    ).toEqual([{ init_args: [2.5], args: [3, "wide one"] }]);
  });

  it("loads a case into the parameters' fields, and as JSON when it does not fit them (RUN-02)", async () => {
    params = {
      params: [param("by", { type: "int" }), param("label", { type: "str", default: "''" }), param("tag")],
      init: [param("w", { type: "float" })],
    };
    const id = "py:app/area.py:Shape.scale";
    const at = (name: string, inputs: unknown): Case => ({ id: name, symbol_id: id, name, inputs, created_at: "" });
    saved = [
      at("small", { init_args: [2.5], args: [3], kwargs: { tag: "5" } }),
      at("old", { init_args: [1], args: [1, "a", 2, 9] }),
    ];
    const { seen } = app(id, "method", [RETURNED, RETURNED]);
    const { user, panel } = await runTab();
    const label = await within(panel).findByRole("textbox", { name: "label str" });
    await user.type(label, "left over");
    await user.click(await within(panel).findByRole("button", { name: "Load small" }));
    const texts = () =>
      within(panel)
        .getAllByRole<HTMLInputElement>("textbox")
        .map((x) => x.value);
    expect(texts()).toEqual(["2.5", "3", "", '"5"', ""]); // the last is the case's name
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await within(panel).findByText("Returned int in 41 ms.");
    await user.click(within(panel).getByRole("button", { name: "Load old" }));
    expect(within(panel).getByText(/^old does not fit the parameters as they are now/)).toBeTruthy();
    expect(within(panel).getByRole<HTMLInputElement>("textbox", { name: "Arguments" }).value).toBe('[1,"a",2,9]');
    expect(within(panel).getByRole<HTMLInputElement>("textbox", { name: "w float" }).value).toBe("1");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    const sent = () => seen.filter((x) => x.url.pathname.endsWith("/blocks/run")).map((x) => x.body);
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()).toMatchObject([
      { inputs: { init_args: [2.5], args: [3], kwargs: { tag: "5" } } },
      { inputs: { init_args: [1], args: [1, "a", 2, 9] } },
    ]);
    await user.click(within(panel).getByRole("button", { name: "Use a field for each" }));
    expect(texts()).toEqual(["1", "", "", "", ""]);
  });

  it("shows the inputs as JSON when asked, starting from what was typed", async () => {
    params = { params: [param("a"), param("b", { default: "1" })], init: [] };
    const { seen } = app("py:app/area.py:area", "function", [RETURNED]);
    const { user, panel } = await runTab();
    await within(panel).findByRole("textbox", { name: "a" });
    await user.click(within(panel).getByRole("button", { name: "Write as JSON" }));
    expect(within(panel).getByRole("alert").textContent).toBe("a needs a value.");
    await user.type(within(panel).getByRole("textbox", { name: "a" }), "2");
    await user.click(within(panel).getByRole("button", { name: "Write as JSON" }));
    expect(within(panel).queryByRole("alert")).toBeNull();
    const list = within(panel).getByRole<HTMLInputElement>("textbox", { name: "Arguments" });
    expect(list.value).toBe("[2]");
    await user.type(list, "{Backspace}, 3, 4]");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await within(panel).findByText("Returned int in 41 ms.");
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toMatchObject({
      inputs: { args: [2, 3, 4] },
    });
    await user.click(within(panel).getByRole("button", { name: "Use a field for each" }));
    expect(within(panel).getByRole<HTMLInputElement>("textbox", { name: "a" }).value).toBe("2");
  });

  it("asks for the whole list where the parameters are not known", async () => {
    params = { params: [], init: null };
    const { seen } = app("py:app/area.py:Child.go", "method", [RETURNED]);
    const { user, panel } = await runTab();
    expect(await within(panel).findByText("It takes no arguments.")).toBeTruthy();
    expect(within(panel).queryByRole("textbox", { name: "Keyword arguments" })).toBeNull();
    await user.type(within(panel).getByRole("textbox", { name: "Constructor arguments" }), "[[1]");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await within(panel).findByText("Returned int in 41 ms.");
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toMatchObject({
      inputs: { init_args: [1] },
    });
  });

  it("reads a typed value by its parameter's type", () => {
    const read = (typed: string, type: string | null = null) => {
      const r = readValue(typed, type);
      return r ? r.value : "?";
    };
    expect([read("5"), read("[1, 2]"), read("true"), read("None"), read("False")]).toEqual([
      5,
      [1, 2],
      true,
      null,
      false,
    ]);
    expect([read("hello"), read('"5"'), read("[1, "), read("-x")]).toEqual(["hello", "5", "?", "?"]);
    // Text as typed, quotes or not; None only where the type allows it.
    expect([read("5", "str"), read('"a b"', "str"), read("True", "string"), read("None", "str")]).toEqual([
      "5",
      "a b",
      "True",
      "None",
    ]);
    expect([read("None", "str | None"), read("null", "string | null"), read("5", "const std::string&")]).toEqual([
      null,
      null,
      "5",
    ]);
    const texts = ["std::string const&", "std::string_view", "char const*", "None | str", "std::string&&"];
    expect(texts.map((t) => read("5", t))).toEqual(texts.map(() => "5"));
    expect(read("None", "None | str")).toBeNull();
    expect([read("five", "int"), read("a", "list[str]"), read("a", "string[]"), read("a", "Mode")]).toEqual([
      "?",
      "?",
      "?",
      "a",
    ]);
  });

  it("takes names JavaScript objects have already as text and as parameters", () => {
    expect(readValue("constructor", null)).toEqual({ value: "constructor" });
    expect(fill([param("constructor", { default: "1" }), param("toString")], { toString: "2" }, true)).toEqual({
      args: [],
      kwargs: { toString: 2 },
    });
  });

  it("spreads a saved call over the parameters, or says it does not fit", () => {
    const ps = [
      param("a", { type: "str" }),
      param("b", { default: "1" }),
      param("more", { kind: "rest", required: false }),
      param("d", { kind: "keyword", default: "3" }),
      param("rest", { kind: "keywords", required: false }),
    ];
    const call = { args: ["x y", null, 3, "z"], kwargs: { d: " s", e: 7 } };
    const typed = spread(ps, call.args, call.kwargs);
    expect(typed).toEqual({ a: "x y", b: "null", more: '[3,"z"]', d: '" s"', rest: '{"e":7}' });
    expect(fill(ps, typed ?? {}, true)).toEqual(call);
    expect(spread(ps)).toEqual({});
    expect(spread(ps, ["", "True"])).toEqual({ a: '""', b: '"True"' });
    expect(spread(ps, ["one\ntwo"])).toEqual({ a: '"one\\ntwo"' }); // a field has one line
    expect(spread(ps, [5])).toBeUndefined(); // a number, for text
    expect(spread(ps, ["x"], { a: "y" })).toBeUndefined(); // given twice
    expect(spread(ps.slice(0, 2), ["x", 1, 2])).toBeUndefined();
    expect(spread(ps.slice(0, 2), ["x"], { z: 1 })).toBeUndefined();
  });

  it("leaves an empty parameter out, and passes the ones after it by name in Python", () => {
    const ps = [
      param("a"),
      param("b", { default: "1" }),
      param("c", { default: "2" }),
      param("more", { kind: "rest", required: false }),
      param("d", { kind: "keyword", default: "3" }),
      param("rest", { kind: "keywords", required: false }),
    ];
    expect(fill(ps, {}, true)).toBe("a needs a value.");
    expect(fill(ps, { a: "0" }, true)).toEqual({ args: [0], kwargs: {} });
    expect(fill(ps, { a: "0", c: "9", d: "8", rest: '{"e": 7}' }, true)).toEqual({
      args: [0],
      kwargs: { c: 9, d: 8, e: 7 },
    });
    expect(fill(ps, { a: "0", b: "1", c: "2", more: "[3, 4]" }, true)).toEqual({ args: [0, 1, 2, 3, 4], kwargs: {} });
    expect(fill(ps, { a: "0", d: "8", rest: '{"d": 5}' }, true)).toBe(
      "d has a value in its own field: leave it out of rest.",
    );
    expect(fill(ps, { a: "0", c: "9" }, false)).toBe("Fill in b too: c comes after it.");
    expect(fill(ps, { a: "0", more: "[3]" }, true)).toBe("Fill in b too: more comes after it.");
    expect(fill([param("b", { default: "1", kind: "positional_only" }), param("c")], { c: "9" }, true)).toEqual({
      args: [],
      kwargs: { c: 9 },
    });
    expect(fill(ps, { a: "0", b: "1", c: "2", more: "3" }, true)).toBe("more takes a JSON array, like [1, 2].");
    expect(fill(ps, { a: "0", rest: "[1]" }, true)).toBe('rest takes a JSON object, like {"x": 1}.');
    expect(fill(ps, { a: "{" }, true)).toBe('a: write it as JSON, like 5, true, [1, 2] or {"a": 1}.');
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
    const { history, seen } = app("py:app/area.py:Shape.area", "method", [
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
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toMatchObject({
      symbol_id: "py:app/area.py:Shape.area",
      inputs: { init_args: [-1] },
    });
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
    expect(
      within(panel)
        .getAllByRole("alert")
        .map((e) => e.textContent),
    ).toEqual([
      "Arguments are not valid JSON.",
      "Could not start the block run. this workspace is not trusted to run its code",
    ]);
    expect(history.location.pathname).toBe("/explorer");
  });

  it("links a traced raise to Errors", async () => {
    const raised: BlockResult = {
      ...RETURNED,
      status: "raised",
      value: null,
      error: {
        phase: "call",
        type: "builtins.KeyError",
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
    expect(within(panel).getByText("Raised KeyError during the call: 'x'")).toBeTruthy();
    await user.click(within(panel).getByRole("link", { name: "open it on Errors" }));
    await waitFor(() => expect(history.location.pathname).toBe("/errors"));
    expect(new URLSearchParams(history.location.search).get("error")).toBe("e9");
  });

  it("stops a run that is under way", async () => {
    const { seen } = app("py:app/area.py:area", "function", ["hold"]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    const stop = await within(panel).findByRole("button", { name: "Stop" });
    refuse = true;
    await user.click(stop);
    expect((await within(panel).findByRole("alert")).textContent).toBe("Could not stop the run. disk full");
    await user.click(stop);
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
    expect(aloud()).toBe("Case saved");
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
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toEqual({
      symbol_id: "py:app/area.py:area",
      case_id: "c1",
      timeout_s: 10,
      max_rss_mb: 512,
    });
    // Export: the finished run of this case is what the test checks, unless left out.
    await user.click(within(list).getByRole("button", { name: "Export small as a test" }));
    const exp = within(list).getByRole("region", { name: "Export small" });
    expect((within(exp).getByRole("checkbox") as HTMLInputElement).checked).toBe(true);
    await user.click(within(exp).getByRole("button", { name: "Preview" }));
    expect(await within(exp).findByText("Would be written to tests/test_area_area_small.py.")).toBeTruthy();
    expect(within(exp).getByLabelText("Exported test").textContent).toContain("# checks job1");
    await user.click(within(exp).getByRole("checkbox"));
    await user.click(within(exp).getByRole("button", { name: "Preview" }));
    await waitFor(() => expect(within(exp).getByLabelText("Exported test").textContent).toContain("that it runs"));
    await user.type(within(exp).getByRole("textbox", { name: "Test file" }), "tests/test_taken.py");
    await user.click(within(exp).getByRole("button", { name: "Write the file" }));
    expect(await within(exp).findByText("A file is already there: choose another test file.")).toBeTruthy();
    await user.clear(within(exp).getByRole("textbox", { name: "Test file" }));
    await user.type(within(exp).getByRole("textbox", { name: "Test file" }), "tests/test_ok.py");
    await user.click(within(exp).getByRole("button", { name: "Write the file" }));
    expect(await within(exp).findByText("Written to tests/test_ok.py.")).toBeTruthy();
    expect(within(exp).getByRole("button", { name: "Write the file" }).hasAttribute("disabled")).toBe(true);
    const exports = seen.filter((x) => x.url.pathname.endsWith("/export")).map((x) => x.body);
    expect(exports.at(-1)).toEqual({ write: true, path: "tests/test_ok.py" });
    await user.click(within(exp).getByRole("button", { name: "Close" }));
    expect(within(list).queryByRole("region", { name: "Export small" })).toBeNull();
    await user.click(within(list).getByRole("button", { name: "Delete small" }));
    await user.click(within(list).getByRole("button", { name: "Keep it" }));
    await user.click(within(list).getByRole("button", { name: "Delete small" }));
    await user.click(within(list).getByRole("button", { name: "Delete this case" }));
    expect(await within(cases).findByText(/No cases yet/)).toBeTruthy();
    expect(seen.filter((x) => x.method === "DELETE").length).toBe(1);
    expect(aloud()).toBe("Case deleted");
  });

  it("says at once that a case could not be saved or deleted (NFR-11)", async () => {
    app("py:app/area.py:area", "function");
    const { user, panel } = await runTab();
    const cases = within(panel).getByRole("region", { name: "Cases" });
    await user.type(await within(cases).findByRole("textbox", { name: "Case name" }), "small");
    refuse = true;
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    expect((await within(cases).findByRole("alert")).textContent).toBe("Could not save the case. disk full");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    await user.click(await within(cases).findByRole("button", { name: "Delete small" }));
    refuse = true;
    await user.click(within(cases).getByRole("button", { name: "Delete this case" }));
    expect((await within(cases).findByRole("alert")).textContent).toBe("Could not delete the case. disk full");
  });

  it("offers Stop only once a new run has its job, and exports a case not yet run", async () => {
    const { seen } = app("py:app/area.py:area", "function", [RETURNED, "slow"]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await within(panel).findByText("Returned int in 41 ms.");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await waitFor(() => expect(within(panel).getByRole("button", { name: "Running" })).toBeTruthy());
    // The first run's job is over: Stop waits for the new one.
    expect(within(panel).queryByRole("button", { name: "Stop" })).toBeNull();
    letGo();
    await within(panel).findByText("Returned int in 41 ms.");
    expect(seen.some((x) => x.url.pathname.endsWith("/cancel"))).toBe(false);
    const cases = within(panel).getByRole("region", { name: "Cases" });
    await user.type(within(cases).getByRole("textbox", { name: "Case name" }), "plain");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    const list = within(cases).getByRole("list", { name: "Saved cases" });
    await user.click(await within(list).findByRole("button", { name: "Export plain as a test" }));
    const exp = within(list).getByRole("region", { name: "Export plain" });
    expect(within(exp).queryByRole("checkbox")).toBeNull();
    expect(within(exp).getByText(/Run this case first/)).toBeTruthy();
  });

  it("offers the check only for a checkable run of the same case that the server started", async () => {
    const TIMEOUT: BlockResult = { ...RETURNED, status: "timeout", value: null, stdout: "" };
    const SECRET: BlockResult = { ...RETURNED, value: { type: "str", repr: "'[redacted]'", redacted: true } };
    app("py:app/area.py:area", "function", [RETURNED, "untrusted", TIMEOUT, SECRET]);
    const { user, panel } = await runTab();
    const cases = within(panel).getByRole("region", { name: "Cases" });
    const list = within(cases).getByRole("list", { name: "Saved cases" });
    for (const name of ["a", "b"]) {
      await user.type(within(cases).getByRole("textbox", { name: "Case name" }), name);
      await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
      await within(list).findByText(name);
    }
    const exportOf = async (name: string) => {
      await user.click(within(list).getByRole("button", { name: `Export ${name} as a test` }));
      const exp = within(list).getByRole("region", { name: `Export ${name}` });
      const box = within(exp).queryByRole("checkbox");
      await user.click(within(exp).getByRole("button", { name: "Close" }));
      return box;
    };
    await user.click(within(list).getByRole("button", { name: "Run a" }));
    await within(panel).findByText("Returned int in 41 ms.");
    expect(await exportOf("a")).toBeTruthy();
    // A refused start of b keeps the run of a on screen, which is not b's to check.
    await user.click(within(list).getByRole("button", { name: "Run b" }));
    expect(await within(panel).findByText(/Could not start the block run/)).toBeTruthy();
    expect(await exportOf("b")).toBeNull();
    expect(await exportOf("a")).toBeTruthy();
    // A run stopped at its limit has nothing to check.
    await user.click(within(list).getByRole("button", { name: "Run a" }));
    await within(panel).findByText("Stopped at the time limit of 10 s.");
    expect(await exportOf("a")).toBeNull();
    // Nor has a value that held a secret: its JSON is gone.
    await user.click(within(list).getByRole("button", { name: "Run a" }));
    expect(await within(panel).findByText(/The value held a secret/)).toBeTruthy();
    expect(await exportOf("a")).toBeNull();
  });

  it("offers Run only for a function or method in a Python, JavaScript or TypeScript file", async () => {
    const noRun = async (id: string, kind: string, lang: string) => {
      app(id, kind, [], lang);
      const inspector = await screen.findByRole("complementary", { name: "Inspector" });
      await within(inspector).findByRole("tab", { name: /^Notes/ });
      expect(within(inspector).queryByRole("tab", { name: "Run" })).toBeNull();
      // Nor under More.
      await userEvent.setup().click(within(inspector).getByRole("button", { name: /^More/ }));
      expect(await screen.findByRole("menuitem", { name: "Flows" })).toBeTruthy();
      expect(screen.queryByRole("menuitem", { name: "Run" })).toBeNull();
      cleanup();
    };
    await noRun("py:app/area.py:Shape", "class", "py");
    app("ts:app/area.mts:area", "function", [], "ts");
    expect(await runTab()).toBeTruthy();
  });

  it("runs a TSX or JSX block in the project's test runner, says which ran it, and shows a refusal (ADR-64)", async () => {
    app(
      "ts:app/view.tsx:label",
      "function",
      [{ ...RETURNED, value: { type: "string", repr: "'Hi'", json: "Hi" }, runner: "vitest" }, "norunner"],
      "ts",
    );
    const { user, panel } = await runTab();
    expect(
      within(panel).getByText(/project's Vitest or Jest when it has one, otherwise in Node with these/),
    ).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Returned string in 41 ms.")).toBeTruthy();
    expect(within(panel).getByText("Ran in the project's Vitest.")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(
      await within(panel).findByText(
        "Could not start the block run. a .tsx or .jsx file runs in the project's Vitest or Jest, and this project has neither",
      ),
    ).toBeTruthy();
    cleanup();
    app("js:app/view.jsx:label", "function", [{ ...RETURNED, runner: "jest" }], "js");
    const jsx = await runTab();
    await jsx.user.click(within(jsx.panel).getByRole("button", { name: "Run" }));
    expect(await within(jsx.panel).findByText("Ran in the project's Jest.")).toBeTruthy();
  });

  it("runs a JavaScript method with arguments only, and exports its cases as the project's tests or says why not (ADR-59, ADR-64)", async () => {
    const { seen } = app(
      "js:app/area.mjs:Shape.area",
      "method",
      [
        { ...RETURNED, value: { type: "number", repr: "12", json: 12 }, runner: "node" },
        { ...RETURNED, value: { type: "number", repr: "12", json: 12 }, runner: "vitest" },
      ],
      "js",
    );
    const { user, panel } = await runTab();
    expect(within(panel).getByText(/otherwise in Node \(Jest runs no \.mjs, \.cjs, \.mts or \.cts file/)).toBeTruthy();
    const boxes = within(panel)
      .getAllByRole("textbox")
      .map((b) => b.getAttribute("aria-label") ?? b.closest("label")?.textContent?.split("[")[0]?.split("{")[0]);
    expect(boxes.filter((b) => b !== "Case name")).toEqual(["Constructor arguments", "Arguments"]);
    await user.type(within(panel).getByRole("textbox", { name: "Constructor arguments" }), "[[3]");
    await user.type(within(panel).getByRole("textbox", { name: "Arguments" }), "[[4]");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("Returned number in 41 ms.")).toBeTruthy();
    expect(within(panel).getByText("Ran in Node.")).toBeTruthy();
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toEqual({
      symbol_id: "js:app/area.mjs:Shape.area",
      inputs: { init_args: [3], args: [4] },
      timeout_s: 10,
      max_rss_mb: 512,
    });
    const cases = within(panel).getByRole("region", { name: "Cases" });
    await user.type(within(cases).getByRole("textbox", { name: "Case name" }), "four");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    const list = within(cases).getByRole("list", { name: "Saved cases" });
    await within(list).findByRole("button", { name: "Run four" });
    // A case exports as a Vitest or Jest test beside the block, or the server says why there is none.
    await user.click(within(list).getByRole("button", { name: "Export four as a test" }));
    const four = within(list).getByRole("region", { name: "Export four" });
    expect(within(four).getByRole("textbox", { name: "Test file" }).getAttribute("placeholder")).toBe(
      "<file>.<name>-<case>.test.<ext>, beside the block",
    );
    await user.click(within(four).getByRole("button", { name: "Preview" }));
    expect(await within(four).findByText(/Could not export the case\. .*this block runs in Node/)).toBeTruthy();
    await user.click(within(four).getByRole("button", { name: "Close" }));
    await user.type(within(cases).getByRole("textbox", { name: "Case name" }), "five");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    // Run first, so the test checks what that run returned.
    await user.click(await within(list).findByRole("button", { name: "Run five" }));
    expect(await within(panel).findByText("Ran in the project's Vitest.")).toBeTruthy();
    await user.click(within(list).getByRole("button", { name: "Export five as a test" }));
    const five = within(list).getByRole("region", { name: "Export five" });
    expect(
      (
        within(five).getByRole("checkbox", {
          name: /Check what the last run of this case returned/,
        }) as HTMLInputElement
      ).checked,
    ).toBe(true);
    await user.click(within(five).getByRole("button", { name: "Preview" }));
    expect(
      await within(five).findByText(
        "Would be written to app/area.Shape.area-five.test.mjs, a test for the project's Vitest.",
      ),
    ).toBeTruthy();
    expect(within(five).getByLabelText("Exported test").textContent).toContain("// checks job2");
    // A file already there is never written over; another path is.
    const file = within(five).getByRole("textbox", { name: "Test file" });
    await user.type(file, "app/taken.test.mjs");
    await user.click(within(five).getByRole("button", { name: "Write the file" }));
    expect(await within(five).findByText("A file is already there: choose another test file.")).toBeTruthy();
    await user.clear(file);
    await user.click(within(five).getByRole("button", { name: "Write the file" }));
    expect(
      await within(five).findByText("Written to app/area.Shape.area-five.test.mjs, a test for the project's Vitest."),
    ).toBeTruthy();
    const sent = seen.filter((x) => x.url.pathname.endsWith("/c2/export")).map((x) => x.body);
    expect(sent.at(-1)).toEqual({ write: true, job_id: "job2" });
  });

  it("retries a failed run once, following the new job (POST /jobs/{id}/retry)", async () => {
    const { seen } = app("py:app/area.py:area", "function", ["failed", "failed"]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText(/The block run failed: node was not found/)).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Retry the block run" }));
    await waitFor(() => expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/jobs/job1/retry")).toBe(true));
    // The retry failed too: its own job is offered for a retry, the first is not asked again.
    await waitFor(() => expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/jobs/job2")).toBe(true));
    await user.click(await within(panel).findByRole("button", { name: "Retry the block run" }));
    await waitFor(() => expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/jobs/job2/retry")).toBe(true));
    expect(await within(panel).findByText("This block run was retried already or has not ended.")).toBeTruthy();
    expect(within(panel).queryByRole("button", { name: "Retry the block run" })).toBeNull();
    expect(seen.filter((x) => x.url.pathname.endsWith("/retry")).map((x) => x.url.pathname)).toEqual([
      "/api/v1/ws/w1/jobs/job1/retry",
      "/api/v1/ws/w1/jobs/job2/retry",
    ]);
  });
  it("runs C++ the server can build and call, and says when it did not build (ADR-63)", async () => {
    const at = (qualname: string, kind = "method", lang = "cpp", path = "src/geo.cpp") => ({
      lang,
      kind,
      path,
      qualname,
      name: qualname.split("::").at(-1) ?? qualname,
    });
    expect(runnable(at("geo::Shape::area"))).toBe(true);
    expect(runnable(at("area", "function"))).toBe(true);
    expect(runnable(at("area", "function", "cpp", "src/geo.h"))).toBe(false);
    expect(runnable(at("main", "function"))).toBe(false);
    expect(runnable(at("geo::main", "function"))).toBe(true);
    expect(runnable(at("Shape::Shape"))).toBe(false);
    expect(runnable(at("Shape::~Shape"))).toBe(false);
    expect(runnable({ ...at("Shape.#secret", "method", "js", "a.js"), name: "#secret" })).toBe(false);
    const FAILED: BlockResult = {
      status: "build_failed",
      build: "geo.cpp:3: error: no match for call",
      stdout: "",
      stderr: "",
      duration_ms: 0,
      exit_code: null,
    };
    const CRASHED: BlockResult = { ...RETURNED, status: "crashed", value: null, stdout: "", exit_code: -11 };
    const REPORT = "==1==ERROR: AddressSanitizer: SEGV on unknown address\n    #0 in Shape::area() geo.cpp:7\n";
    const SANITIZED: BlockResult = {
      ...CRASHED,
      // The server sends the report as the run's error output too.
      stderr: REPORT,
      sanitized: true,
      error: {
        phase: "call",
        type: "AddressSanitizer: SEGV",
        message: "SEGV on unknown address 0x000000000000",
        traceback: REPORT,
        error_id: "e4",
        repeated: false,
      },
    };
    const { seen } = app(
      "cpp:src/geo.cpp:Shape::area",
      "method",
      [
        FAILED,
        { ...RETURNED, linked: 3 },
        RETURNED,
        SANITIZED,
        { ...CRASHED, sanitized: false },
        { ...CRASHED, sanitized: false, sanitize_note: "the sanitized run went over the time limit" },
      ],
      "cpp",
    );
    const { user, panel } = await runTab();
    expect(within(panel).getByText(/project's C\+\+ compiler/)).toBeTruthy();
    expect(within(panel).queryByRole("textbox", { name: "Keyword arguments" })).toBeNull();
    expect(within(panel).queryByRole("textbox", { name: "Constructor keyword arguments" })).toBeNull();
    await user.type(within(panel).getByRole("textbox", { name: "Arguments" }), "[[2]");
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("It did not build, so nothing ran. The compiler said:")).toBeTruthy();
    expect(within(panel).getByLabelText("Build output").textContent).toBe("geo.cpp:3: error: no match for call");
    expect(seen.find((x) => x.url.pathname.endsWith("/blocks/run"))?.body).toMatchObject({ inputs: { args: [2] } });
    const cases = within(panel).getByRole("region", { name: "Cases" });
    await user.type(within(cases).getByRole("textbox", { name: "Case name" }), "two");
    await user.click(within(cases).getByRole("button", { name: "Save these inputs" }));
    const list = within(cases).getByRole("list", { name: "Saved cases" });
    await within(list).findByRole("button", { name: "Run two" });
    expect(within(list).queryByRole("button", { name: "Export two as a test" })).toBeNull();
    // A call that needed other files' code was linked against the project's build (ADR-66).
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(
      await within(panel).findByText(
        "Its call needed other files' code, so it was built again against the project's build: 3 object files from the project's build linked.",
      ),
    ).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await waitFor(() => expect(within(panel).queryByText(/built again against the project's build/)).toBeNull());
    // A crash run again with the sanitizers shows their report, traced like a raise (ADR-68).
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(
      await within(panel).findByText("Crashed: AddressSanitizer: SEGV: SEGV on unknown address 0x000000000000"),
    ).toBeTruthy();
    expect(within(panel).getByLabelText("Sanitizer report").textContent).toContain("geo.cpp:7");
    expect(within(panel).queryByLabelText("Traceback")).toBeNull();
    // Its error output is that report: shown once.
    expect(within(panel).queryByLabelText("Error output")).toBeNull();
    expect(within(panel).getByRole("link", { name: "open it on Errors" }).getAttribute("href")).toContain("error=e4");
    // One the sanitizers found nothing in says so, with its exit code.
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(await within(panel).findByText("The run's process ended without an answer (exit code -11).")).toBeTruthy();
    expect(within(panel).getByText("It was run again with the sanitizers, which gave no report.")).toBeTruthy();
    expect(within(panel).queryByLabelText("Sanitizer report")).toBeNull();
    // With the server's reason, when it gives one (ADR-68).
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    expect(
      await within(panel).findByText(
        "It was run again with the sanitizers, which gave no report: the sanitized run went over the time limit.",
      ),
    ).toBeTruthy();
  });

  it("retries a run that was stopped", async () => {
    const { seen } = app("py:app/area.py:area", "function", ["hold", RETURNED]);
    const { user, panel } = await runTab();
    await user.click(within(panel).getByRole("button", { name: "Run" }));
    await user.click(await within(panel).findByRole("button", { name: "Stop" }));
    expect(await within(panel).findByText("Stopped before it finished.")).toBeTruthy();
    await user.click(await within(panel).findByRole("button", { name: "Retry the block run" }));
    expect(await within(panel).findByText("Returned int in 41 ms.")).toBeTruthy();
    expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w1/jobs/job1/retry")).toBe(true);
    expect(within(panel).queryByRole("button", { name: "Retry the block run" })).toBeNull();
  });

  it("opens the tab a link asks for (?tab=history), and Relations, beside the code, for one the symbol has not", async () => {
    app("py:app/area.py:area", "function", [], "py", "&tab=history");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const history = await within(inspector).findByRole("tab", { name: "History" });
    expect(history.getAttribute("aria-selected")).toBe("true");
    cleanup();
    // A new link to the symbol already shown opens its tab too; picking a tab by hand still works.
    const { history: nav } = app("py:app/area.py:area", "function");
    const shown = await screen.findByRole("complementary", { name: "Inspector" });
    expect((await within(shown).findByRole("tab", { name: /^Relations/ })).getAttribute("aria-selected")).toBe("true");
    act(() => nav.push(`/explorer?symbol=${encodeURIComponent("py:app/area.py:area")}&tab=run`));
    await waitFor(() =>
      expect(within(shown).getByRole("tab", { name: "Run" }).getAttribute("aria-selected")).toBe("true"),
    );
    cleanup();
    app("py:app/area.py:Shape", "class", [], "py", "&tab=run");
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    expect((await within(again).findByRole("tab", { name: /^Relations/ })).getAttribute("aria-selected")).toBe("true");
  });
});
