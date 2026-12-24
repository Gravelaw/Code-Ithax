import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { App } from "../App.tsx";

const AREA = "py:app/area.py:area";
const SCALE = "py:app/area.py:scale";
const FILE = "py:app/area.py:<module>";
const when = "2026-12-24T09:00:00+00:00";
const CODE: Record<string, [number, string[]]> = {
  [AREA]: [3, ["def area(w, h):", "    k = scale(w)", "    return k / h"]],
  [SCALE]: [9, ["def scale(w):", "    return w * 2"]],
  [FILE]: [20, ["LIMIT = ratio"]],
};
const anchored = { anchor_symbol: AREA, anchor_state: "attached", created_at: when, updated_at: when };
const NOTE = {
  ...{ ...anchored, id: "n1", body: "Guard the division", tags: [], status: "open", visibility: "shared" },
  ...{ author: "Ann", author_kind: "human", block_path: "if[0]", block_lines: [4, 5] },
};
const TEST = {
  ...{ id: "pytest:tests/test_area.py::test_area", framework: "pytest", file: "tests/test_area.py", line: 3 },
  ...{ name: "test_area", symbol_id: AREA, params: {}, state: "ok", last_status: "passed", last_run_at: null },
  covers: { count: 1, first: [{ id: SCALE, name: "scale" }] },
};
const FRAME = {
  ...{ idx: 0, file: "/s/app/area.py", path: "app/area.py", line: 5, name: "area", state: "mapped" },
  ...{ symbol_id: AREA, is_library: false, edge_from_caller: null },
};
const ERROR = {
  ...{ id: "e1", error_type: "ZeroDivisionError", message: "division by zero", causes: [], count: 1, lang: "python" },
  ...{ first_seen: when, last_seen: when, source: "paste", raw_trace: "", test_id: null, run_id: null },
  frames: [FRAME],
};
const entry = { id: SCALE, name: "scale", path: "app/area.py", line: 9, kind: "route", detail: "GET /scale" };
const IMPACT = {
  changed: [{ id: AREA, name: "area", path: "app/area.py", kind: "function", lines: [4] }],
  affected: [{ id: SCALE, name: "scale", path: "app/area.py", kind: "function", depth: 1, via: AREA }],
  flows: [{ entry, depth: 1, via: AREA }],
  tests: ["", "[2]"].map((n) => ({
    ...{ ...TEST, id: `${TEST.id}${n}`, name: `test_area${n}` },
    ...{ reason: "naming", stale: false, via: AREA },
  })),
  ...{ removed: [], unindexed: [], unread: [], unfollowed: 0, truncated: false },
  hidden: { disputed: 0, low_confidence: 0 },
};

/** One project: area, which calls scale; a bookmark, a note, a test and an error on area. */
function app(at: string, line = 5) {
  const history = createMemoryHistory({ initialEntries: [at] });
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const p = url.pathname.replace("/api/v1/ws/w1", "");
    const id = url.searchParams.get("id") ?? "";
    const body = (() => {
      if (p === "/api/v1/hello") return { version: "0.1.0" };
      if (p === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
      if (p === "/symbol") {
        const [start, lines] = CODE[id] ?? [1, []];
        const name = id.split(":")[2] ?? "";
        const around = { callers: [], callees: [], children: [], docstring: null, signature: null };
        const lies = { path: "app/area.py", start_line: start, end_line: start + lines.length - 1 };
        return { id, name, qualname: name, kind: "function", ...lies, ...around };
      }
      if (p === "/source") {
        const start = Number(url.searchParams.get("start"));
        const lines = Object.values(CODE).find(([n]) => n === start)?.[1] ?? [];
        const place = { path: "app/area.py", lang: "py", start_line: start, end_line: start + lines.length - 1 };
        return { ...place, total_lines: 10, lines, stale: false };
      }
      if (p === "/definition" && url.searchParams.get("line") === "20")
        return { name: "ratio", match: "enclosing", symbol: { id: FILE } };
      if (p === "/tests/gaps") {
        const items = [
          { id: SCALE, name: "scale", qualname: "scale", kind: "function", path: "app/area.py", start_line: 9 },
        ];
        return { path_prefix: "", functions: 2, tested: 1, total: 1, offset: 0, items };
      }
      if (p === "/definition") return { name: "scale", match: "reference", how: "index", symbol: { id: SCALE } };
      if (p === "/bookmarks") return { items: [{ ...anchored, id: "b1" }], total: 1, categories: [] };
      if (p === "/notes/sharing") return { enabled: false };
      if (p === "/notes") return { items: [NOTE], total: 1 };
      if (p === "/notes/n1") return NOTE;
      if (p === "/tests") return { items: url.searchParams.get("last") ? [] : [TEST], total: 1, offset: 0 };
      if (p === "/errors") return { items: [ERROR], total: 1 };
      if (p === "/errors/e1") return { ...ERROR, frames: [{ ...FRAME, line }] };
      if (p === "/errors/e1/graph") return { error_id: "e1", path: [], gaps: [], nodes: [], edges: [] };
      if (p === "/impact") return IMPACT;
      return { items: [], total: 0, categories: [], styles: [], steps: [], runs: [], counts: {} };
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return history;
}

const pane = () => screen.findByRole("complementary", { name: "Inspector" });
const code = async (lines: string) => within(await pane()).findByRole("list", { name: `app/area.py, lines ${lines}` });
const at = (history: ReturnType<typeof app>) => new URLSearchParams(history.location.search).get("at");

afterEach(cleanup);

describe("code beside the list (owner, 2026-12-24)", () => {
  it.each([
    ["/bookmarks", /^area/, "the bookmark"],
    ["/notes", /^Guard the division/, "the note"],
    ["/tests", "test_area", "the test"],
  ])("on %s, a click on a row shows its code, and a name in it the next, without leaving", async (path, row, item) => {
    const user = userEvent.setup();
    const history = app(path);
    await user.click(await within(await screen.findByRole("main")).findByRole("button", { name: row }));
    expect((await code("3 to 5")).textContent).toContain("k = scale(w)");
    await user.click(within(await code("3 to 5")).getByRole("button", { name: "scale" }));
    expect((await code("9 to 10")).textContent).toContain("return w * 2");
    expect([history.location.pathname, at(history)]).toEqual([path, SCALE]);
    // What was pressed is gone: focus is in the pane still.
    expect((await pane()).contains(document.activeElement)).toBe(true);
    await user.click(within(await pane()).getByRole("button", { name: `← Back to ${item}` }));
    expect(await code("3 to 5")).toBeTruthy();
    expect(at(history)).toBeNull();
    await user.click(within(await pane()).getByRole("button", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe(AREA);
  });

  it("points out the lines of the block a note is on", async () => {
    app("/notes?note=n1");
    const lines = within(await code("3 to 5")).getAllByRole("listitem");
    expect(lines.map((li) => li.getAttribute("aria-current"))).toEqual([null, "true", "true"]);
  });

  it("shows an error's step with the line the trace names, and goes back to the error", async () => {
    const user = userEvent.setup();
    const history = app("/errors?error=e1");
    const frames = await screen.findByRole("list", { name: "Frames" });
    await user.click(within(frames).getByRole("button", { name: /^area/ }));
    const lines = within(await code("3 to 5")).getAllByRole("listitem");
    expect(lines.map((li) => li.getAttribute("aria-current"))).toEqual([null, null, "true"]);
    expect(screen.getByRole("heading", { level: 2, name: "division by zero" })).toBeTruthy();
    await user.click(within(await pane()).getByRole("button", { name: "← Back to the error" }));
    expect(await screen.findByRole("list", { name: "Frames" })).toBeTruthy();
    expect(history.location.search).toBe("?error=e1");
  });

  it("says when the line a trace names is not in the code now", async () => {
    app(`/errors?error=e1&at=${encodeURIComponent(AREA)}`, 40);
    expect(await within(await pane()).findByText(/^Line 40 is not in this code now/)).toBeTruthy();
    expect(screen.queryByText(/measured coverage/)).toBeNull();
  });

  it("shows the code a test covers from the list, with the test selected, and picks another test afresh", async () => {
    const user = userEvent.setup();
    const history = app("/tests");
    await user.click(await screen.findByRole("button", { name: "scale" }));
    expect(await code("9 to 10")).toBeTruthy();
    expect(new URLSearchParams(history.location.search).get("test")).toBe(TEST.id);
    await user.click(within(screen.getByRole("main")).getByRole("button", { name: "test_area" }));
    expect(await code("3 to 5")).toBeTruthy();
    expect(at(history)).toBeNull();
  });

  it("shows what Impact lists beside it, with the way on to Tests or Flows, until closed", async () => {
    const user = userEvent.setup();
    const history = app("/impact");
    const rows = async (name: string) => within(await screen.findByRole("region", { name }));
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
    const changed = (await rows("Changed")).getByRole("button", { name: /area/ });
    await user.click(changed);
    expect(await code("3 to 5")).toBeTruthy();
    expect(changed.getAttribute("aria-current")).toBe("true");
    expect(within(await pane()).getByRole("button", { name: "Open in Tests" })).toBeTruthy(); // the test's own code too
    await user.click((await rows("Where it starts")).getByRole("button", { name: /scale/ }));
    expect(await code("9 to 10")).toBeTruthy();
    expect(within(await pane()).queryByRole("button", { name: "Open in Tests" })).toBeNull();
    await user.click(within(await pane()).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull());
    expect(history.location.search).toBe("");
    await user.click((await rows("Where it starts")).getByRole("button", { name: /scale/ }));
    await user.click(within(await pane()).getByRole("button", { name: "Open in Flows" }));
    await waitFor(() => expect(history.location.pathname).toBe("/flows"));
  });

  it("keeps what was typed on a bookmark while a name's code is read", async () => {
    const user = userEvent.setup();
    app("/bookmarks");
    await user.click(await within(await screen.findByRole("main")).findByRole("button", { name: /^area/ }));
    await user.type(await within(await pane()).findByRole("textbox", { name: "Comment" }), "Check this");
    await user.click(within(await code("3 to 5")).getByRole("button", { name: "scale" }));
    await user.click(await within(await pane()).findByRole("button", { name: "← Back to the bookmark" }));
    const comment = within(await pane()).getByRole("textbox", { name: "Comment" }) as HTMLTextAreaElement;
    expect(comment.value).toBe("Check this");
  });

  it("goes on from Impact to the case of a test that was picked, and back to its row on Close", async () => {
    const user = userEvent.setup();
    const history = app("/impact");
    const tests = within(await screen.findByRole("region", { name: "Tests to run" }));
    const second = tests.getByRole("button", { name: /test_area\[2\]/ });
    await user.click(second);
    await code("3 to 5");
    expect(tests.getAllByRole("button").filter((b) => b.getAttribute("aria-current"))).toEqual([second]);
    await user.click(within(await pane()).getByRole("button", { name: "Close" }));
    expect(document.activeElement).toBe(second);
    await user.click(second);
    await user.click(within(await pane()).getByRole("button", { name: "Open in Tests" }));
    await waitFor(() => expect(history.location.pathname).toBe("/tests"));
    expect(new URLSearchParams(history.location.search).get("test")).toBe(`${TEST.id}[2]`);
  });

  it("goes back on Close to the row that was pressed, not another one for the same code", async () => {
    const user = userEvent.setup();
    app("/impact");
    const entries = within(await screen.findByRole("region", { name: "Where it starts" }));
    const pressed = entries.getByRole("button", { name: /scale/ });
    await user.click(pressed);
    await code("9 to 10");
    await user.click(within(await pane()).getByRole("button", { name: "Close" }));
    expect(document.activeElement).toBe(pressed);
    cleanup();
    app("/tests?view=gaps");
    const gap = await screen.findByRole("button", { name: /^scale/ });
    await user.click(gap);
    await code("9 to 10");
    await user.click(within(await pane()).getByRole("button", { name: "Close" }));
    expect(document.activeElement).toBe(gap);
  });

  it("shows no code of the change before beside a new diff", async () => {
    const user = userEvent.setup();
    const history = app("/impact?paste=true");
    await user.type(await screen.findByRole("textbox", { name: "Diff" }), "one");
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await user.click(within(await screen.findByRole("region", { name: "Changed" })).getByRole("button"));
    await code("3 to 5");
    await user.type(screen.getByRole("textbox", { name: "Diff" }), " two");
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await waitFor(() => expect(at(history)).toBeNull());
  });

  it("brings the code of a function without a test into view where the panes are stacked", async () => {
    const wide = window.matchMedia;
    window.matchMedia = ((q: string) => ({ matches: q === "(max-width: 900px)" })) as typeof window.matchMedia;
    const seen = vi.fn();
    Element.prototype.scrollIntoView = seen;
    onTestFinished(() => {
      window.matchMedia = wide;
      Reflect.deleteProperty(Element.prototype, "scrollIntoView");
    });
    const user = userEvent.setup();
    app("/tests?view=gaps");
    await user.click(await screen.findByRole("button", { name: /^scale/ }));
    await code("9 to 10");
    await waitFor(() => expect(seen).toHaveBeenCalled());
  });

  it("says a name at a file's own level has no definition, and opens the file as one", async () => {
    const user = userEvent.setup();
    const history = app(`/impact?at=${encodeURIComponent(FILE)}`);
    await user.click(within(await code("20 to 20")).getByRole("button", { name: "ratio" }));
    expect(await within(await pane()).findByText("No definition found for ratio.")).toBeTruthy();
    await user.click(within(await pane()).getByRole("button", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.search).toBe("?in=app%2Farea.py"));
  });
});
