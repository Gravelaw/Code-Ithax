import { createApiClient } from "@codeithax/api-client";
import type { Entry } from "@codeithax/ui-core/views/entry.ts";
import type { Flow } from "@codeithax/ui-core/views/flows/story.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { inFolder } from "./inFolder.ts";

const entry = (id: string, over: Partial<Entry> = {}): Entry => ({
  id,
  name: id.split(":").at(-1) ?? id,
  path: "app/web.py",
  symbol_kind: "function",
  line: 10,
  kind: "route",
  framework: "fastapi",
  detail: "GET /shapes",
  declared_at: { path: "app/web.py", line: 9 },
  ...over,
});

type Seen = { url: URL };

function app(
  entries: Entry[],
  path = "/flows",
  opts: { truncated?: boolean; edges?: Partial<Flow["edges"][number]>[] } = {},
) {
  const seen: Seen[] = [];
  const workspaces = [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    seen.push({ url });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, workspaces);
    if (p === "/api/v1/ws/w1/flows" || p === "/api/v1/ws/w2/flows") {
      const q = url.searchParams;
      // As the server: at most 1000 a page, from offset.
      const limit = Math.min(Number(q.get("limit") ?? 100), 1000);
      const offset = Number(q.get("offset") ?? 0);
      const all = entries.filter(
        (e) => (!q.get("kind") || e.kind === q.get("kind")) && e.path.startsWith(q.get("prefix") ?? ""),
      );
      const by_kind: Record<string, number> = {};
      for (const e of all) by_kind[e.kind] = (by_kind[e.kind] ?? 0) + 1;
      return json(200, { entries: all.slice(offset, offset + limit), total: all.length, by_kind, limit, offset });
    }
    if (p === "/api/v1/ws/w1/symbol") {
      const id = url.searchParams.get("id") ?? "";
      const name = id.split(":").at(-1);
      // scale is longer than the first lines shown.
      const end_line = name === "scale" ? 109 : 13;
      return json(200, {
        id,
        name,
        qualname: name,
        kind: "function",
        path: id.split(":")[1],
        start_line: 10,
        end_line,
        docstring: `What ${name} is for.\n\nMore.`,
        // list_shapes calls area again on line 13: the flow has the first line of a call only.
        callees:
          name === "list_shapes"
            ? [{ kind: "calls", other_id: "py:app/shapes.py:area", other_name: "area", line: 13 }]
            : [],
      });
    }
    if (p === "/api/v1/ws/w1/source") {
      const q = url.searchParams;
      const start_line = Number(q.get("start"));
      const lines = Array.from(
        { length: Number(q.get("end")) - start_line + 1 },
        (_, i) => `    line_${start_line + i}()`,
      );
      return json(200, { path: q.get("path"), start_line, lines, stale: false });
    }
    if (p === "/api/v1/ws/w1/flows/trace") {
      const id = url.searchParams.get("entry") ?? "";
      const e = entries.find((x) => x.id === id);
      if (!e) return json(404, { status: 404, detail: `no entry point ${id}` });
      const depth = Number(url.searchParams.get("depth") ?? 3);
      const steps = [
        { id: e.id, name: e.name, path: e.path, kind: "function", depth: 0, covered: true },
        { id: "py:app/shapes.py:area", name: "area", path: "app/shapes.py", kind: "function", depth: 1, covered: true },
        {
          id: "py:app/shapes.py:scale",
          name: "scale",
          path: "app/shapes.py",
          kind: "function",
          depth: 2,
          covered: false,
        },
      ].filter((s) => s.depth <= depth);
      const covered = steps.filter((s) => s.covered).length;
      return json(200, {
        root: e.id,
        depth,
        flows: [
          { entry: e, steps, edges: opts.edges ?? [], confirmed_steps: covered, confirmed: covered === steps.length },
        ],
        truncated: opts.truncated ?? false,
      });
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
  return { seen, history, client, workspaces };
}

// jsdom has none, and another step of a story scrolls to its top.
const scrolled: string[] = [];
beforeAll(() => {
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this.getAttribute("aria-label") ?? "");
  };
});
afterAll(() => {
  delete (Element.prototype as Partial<Element>).scrollIntoView;
});
beforeEach(() => {
  scrolled.length = 0;
});
afterEach(cleanup);

describe("flows", () => {
  it("marks a step whose function was handed on by name, not one that is called too (ADR-87)", async () => {
    const [list, area, scale] = ["py:app/web.py:list_shapes", "py:app/shapes.py:area", "py:app/shapes.py:scale"];
    app([entry(list)], `/flows?entry=${encodeURIComponent(list)}`, {
      edges: [
        { src: list, dst: area, passed: true },
        { src: area, dst: list, passed: true }, // back to the starting point: the flow starts there
        { src: list, dst: scale, passed: true },
        { src: area, dst: scale, passed: false },
      ],
    });
    const steps = await screen.findByRole("list", { name: "Steps" });
    expect(within(steps).getByRole("button", { name: /area .*Handed on by name/ })).toBeTruthy();
    expect(within(steps).getAllByText("Handed on by name")).toHaveLength(1);
    expect(screen.getByText(/given to another one, which calls it later/)).toBeTruthy();
  });

  it("lists entry points by kind and folder, and traces the selected one a chosen number of calls deep (ADPT-02)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([
      entry("py:app/web.py:list_shapes"),
      entry("py:tools/cli.py:main", { path: "tools/cli.py", kind: "cli", framework: "click", detail: "shapes" }),
    ]);
    const list = await screen.findByRole("list", { name: "Starting points" });
    await within(list).findByRole("button", { name: /list_shapes/ });
    // The count says what kinds the list holds (GET /flows by_kind).
    expect(screen.getByText("2 starting points: 1 command, 1 route")).toBeTruthy();
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["route list_shapes GET /shapes · app/web.py:10", "command main shapes · tools/cli.py:10"]);
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Commands" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("kind")).toBe("cli");
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "All" }));
    inFolder(history, "app");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    // Nothing selected yet: no empty inspector beside the list.
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
    await user.click(within(list).getByRole("button", { name: /list_shapes/ }));
    // The filter stays in the address beside the pick, so Back and a reload keep it (NAV-04).
    expect(history.location.search).toBe("?in=app&entry=py%3Aapp%2Fweb.py%3Alist_shapes");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const steps = await within(inspector).findByRole("list", { name: "Steps" });
    // The story took the list's place: it is brought into view and takes the focus the row had.
    expect(scrolled).toEqual(["Story"]);
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "Story" }));
    expect(
      within(steps)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual([
      "1 list_shapes app/web.py Run by a test",
      "2 area app/shapes.py Run by a test",
      "3 scale app/shapes.py not run",
    ]);
    expect(within(inspector).getByText("2 of 3 steps run by a test.")).toBeTruthy();
    // One call deep: every step left was run by a test.
    await user.selectOptions(within(inspector).getByRole("combobox", { name: "Calls deep" }), "1");
    expect(await within(inspector).findByText("Every step was run by a test (2 of 2).")).toBeTruthy();
    expect(history.location.search).toContain("depth=1");
    expect(scrolled).toEqual(["Story"]); // the story loads again, but the page stays where it is
    // A click reads a step; a double click opens it on the graph.
    const step = within(inspector).getByRole("button", { name: /area app\/shapes\.py/ });
    await user.click(step);
    expect(step.getAttribute("aria-current")).toBe("step");
    expect(history.location.pathname).toBe("/flows");
    await user.dblClick(step);
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/shapes.py:area");
  });

  const [LIST, AREA, SCALE] = ["py:app/web.py:list_shapes", "py:app/shapes.py:area", "py:app/shapes.py:scale"];
  // list_shapes calls scale on line 12, after area on line 11, which hands scale on by name.
  const calls = [
    { src: LIST, dst: SCALE, line: 12, passed: false },
    { src: AREA, dst: SCALE, line: 13, passed: true },
    { src: LIST, dst: AREA, line: 11, passed: false },
  ];
  const lineOf = (n: number) => screen.getAllByRole("listitem").find((li) => (li as HTMLLIElement).value === n);

  it("reads a flow as a story: each function's code, how it was reached, Next and Back (ADPT-02)", async () => {
    const user = userEvent.setup();
    const { history } = app([entry(LIST)], `/flows?entry=${encodeURIComponent(LIST)}`, { edges: calls });
    const story = await screen.findByRole("region", { name: "Story" });
    const button = (name: string) => within(story).getByRole("button", { name });
    const at = () => new URLSearchParams(history.location.search).get("step");
    expect(within(story).getByRole("status").textContent).toBe("Step 1 of 3: list_shapes");
    expect(within(story).getByText(/A web request to GET \/shapes starts here/)).toBeTruthy();
    await within(story).findByRole("list", { name: "Code of list_shapes" });
    expect(within(story).getByText("What list_shapes is for.")).toBeTruthy();
    // Each line that calls names the step it leads to.
    expect(lineOf(11)?.textContent).toContain("→ 2 area");
    expect(lineOf(12)?.textContent).toContain("→ 3 scale");
    expect(lineOf(13)?.textContent).toContain("→ 2 area");
    expect(lineOf(10)?.textContent).not.toContain("→");
    // At the start Back does nothing, and keeps the focus.
    expect(button("Back").getAttribute("aria-disabled")).toBe("true");
    await user.click(button("Back"));
    expect(at()).toBeNull();
    expect(scrolled).toEqual([]);

    await user.click(button("Next"));
    expect(at()).toBe(AREA);
    expect(within(story).getByRole("status").textContent).toBe("Step 2 of 3: area");
    expect(story.textContent).toContain("list_shapes calls area on line 11.");
    expect(document.activeElement).toBe(button("Next"));
    expect(scrolled).toEqual(["Story"]);
    await user.click(button("Next"));
    expect(at()).toBe(SCALE);
    expect(story.textContent).toContain("area hands scale on by name on line 13. What it is given to calls it later.");
    expect(button("Next").getAttribute("aria-disabled")).toBe("true");
    // The way here goes back to a caller.
    const way = within(story).getByRole("navigation", { name: "How the program came here" });
    expect(way.textContent).toBe("list_shapes › area › scale");
    // Only the first lines of long code, until the rest is asked for.
    const code = await within(story).findByRole("list", { name: "Code of scale" });
    expect(within(code).getAllByRole("listitem")).toHaveLength(60);
    await user.click(button("Show all 100 lines"));
    await waitFor(() =>
      expect(within(within(story).getByRole("list", { name: "Code of scale" })).getAllByRole("listitem")).toHaveLength(
        100,
      ),
    );
    // The browser's Back is the step before.
    act(() => history.back());
    await waitFor(() => expect(within(story).getByRole("status").textContent).toBe("Step 2 of 3: area"));
    await user.click(within(story).getByRole("link", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe(AREA);
  });

  it("opens at the step in the address, says when the program is back in a caller, and goes to a step from its line", async () => {
    const user = userEvent.setup();
    const fork = [calls[0], calls[2]].map((e) => ({ ...e }));
    const { history } = app(
      [entry(LIST)],
      `/flows?entry=${encodeURIComponent(LIST)}&step=${encodeURIComponent(SCALE)}`,
      { edges: fork },
    );
    const story = await screen.findByRole("region", { name: "Story" });
    expect(within(story).getByRole("status").textContent).toBe("Step 3 of 3: scale");
    expect(story.textContent).toContain("Back in list_shapes, which calls scale on line 12.");
    await user.click(within(story).getByRole("button", { name: "list_shapes" }));
    await user.click(await within(story).findByRole("button", { name: "→ 3 scale" }));
    expect(document.activeElement).toBe(story);
    expect(new URLSearchParams(history.location.search).get("step")).toBe(SCALE);
    // One call deep there is no such step: the story starts at its first.
    await user.selectOptions(screen.getByRole("combobox", { name: "Calls deep" }), "1");
    expect((await screen.findByText("Step 1 of 2")).textContent).toContain("list_shapes");
    await user.click(screen.getByRole("button", { name: "← All starting points" }));
    expect(history.location.search).toBe("");
    expect(document.activeElement).toBe(screen.getByRole("main"));
    expect(await screen.findByRole("list", { name: "Starting points" })).toBeTruthy();
  });

  it("follows calls that are not confirmed when the address asks, until they are left out", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([entry(LIST)], `/flows?entry=${encodeURIComponent(LIST)}&disputed=true`, {
      edges: calls,
    });
    const traced = () => seen.filter((x) => x.url.pathname.endsWith("/flows/trace")).at(-1)?.url.searchParams;
    await screen.findByRole("region", { name: "Story" });
    expect([traced()?.get("include_disputed"), traced()?.get("min_confidence")]).toEqual(["true", "low"]);
    await user.click(screen.getByRole("button", { name: "Leave them out" }));
    await waitFor(() => expect(traced()?.get("include_disputed")).toBeNull());
    expect(history.location.search).not.toContain("disputed");
  });

  it("names every line of a disputed call", async () => {
    const { seen } = app([entry(LIST)], `/flows?entry=${encodeURIComponent(LIST)}&disputed=true`, {
      edges: calls,
    });
    const story = await screen.findByRole("region", { name: "Story" });
    await within(story).findByRole("list", { name: "Code of list_shapes" });
    const symbol = seen.find((x) => x.url.pathname.endsWith("/symbol") && x.url.searchParams.get("id") === LIST);
    expect(symbol?.url.searchParams.get("include_disputed")).toBe("true");
  });

  it("says where each registration of a handler registered many times is", async () => {
    // A test server per test registers one handler again and again (ky's test/headers.ts, beta run).
    const handler = { path: "test/headers.ts", line: 11, detail: "GET /", framework: "express" };
    app([
      entry("ts:test/headers.ts:echoHeaders", { ...handler, declared_at: { path: "test/headers.ts", line: 18 } }),
      entry("ts:test/headers.ts:echoHeaders", { ...handler, declared_at: { path: "test/headers.ts", line: 37 } }),
      entry("py:app/web.py:list_shapes"),
    ]);
    const list = await screen.findByRole("list", { name: "Starting points" });
    await within(list).findByRole("button", { name: /list_shapes/ });
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual([
      "route echoHeaders GET / · registered at test/headers.ts:18",
      "route echoHeaders GET / · registered at test/headers.ts:37",
      "route list_shapes GET /shapes · app/web.py:10",
    ]);
  });

  it("pages through many entry points, says when none match, and when one is gone", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 150 }, (_, i) => entry(`py:app/web.py:r${i}`));
    const { seen } = app(many, "/flows?entry=py%3Aapp%2Fweb.py%3Agone");
    expect(await screen.findByText("This starting point is no longer in the project.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "← All starting points" }));
    const list = await screen.findByRole("list", { name: "Starting points" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(100));
    await user.click(screen.getByRole("button", { name: "Show more (100 of 150)" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(150));
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
    // The next page is asked for by offset, not by a longer list.
    const lists = seen.filter((s) => s.url.pathname === "/api/v1/ws/w1/flows").map((s) => s.url.searchParams);
    expect(lists.map((q) => [q.get("limit"), q.get("offset")])).toEqual([
      ["100", "0"],
      ["100", "100"],
    ]);
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Mains" }));
    expect(await screen.findByText(/No starting points match/)).toBeTruthy();
  });

  it("shows entry points past the server's 1000 a page", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 1050 }, (_, i) => entry(`py:app/web.py:r${i}`));
    app(many);
    const list = await screen.findByRole("list", { name: "Starting points" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(100));
    expect(screen.getByText(/^1,050 starting points/)).toBeTruthy();
    for (let shown = 100; shown < 1050; shown += 100) {
      await user.click(screen.getByRole("button", { name: `Show more (${shown.toLocaleString("en")} of 1,050)` }));
      await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(Math.min(shown + 100, 1050)));
    }
    expect(within(list).getAllByRole("button").at(-1)?.textContent).toContain("r1049");
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
  }, 30_000);

  it("says when the trace was cut at the step limit", async () => {
    app([entry("py:app/web.py:list_shapes")], "/flows?entry=py%3Aapp%2Fweb.py%3Alist_shapes", { truncated: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(
      await within(inspector).findByText(
        "2 of 3 steps run by a test. Cut at 2,000 steps: lower the depth to see a whole flow.",
      ),
    ).toBeTruthy();
  });

  it("starts the filters again in another workspace", async () => {
    const user = userEvent.setup();
    const { seen, client, workspaces, history } = app([entry("py:app/web.py:list_shapes")]);
    await user.click(
      within(await screen.findByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Commands" }),
    );
    inFolder(history, "app");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app"));
    expect(seen.at(-1)?.url.searchParams.get("kind")).toBe("cli");
    // The open workspace becomes another one (the first the server lists).
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    const flowsOf = (ws: string) => seen.filter((x) => x.url.pathname === `/api/v1/ws/${ws}/flows`);
    await waitFor(() => expect(flowsOf("w2")).toHaveLength(1));
    // Asked with no filters, and w1's filters were never asked of w2.
    const q = flowsOf("w2")[0]?.url.searchParams;
    expect([q?.get("kind"), q?.get("prefix")]).toEqual(["", ""]);
    expect(
      within(screen.getByRole("radiogroup", { name: "Kind" }))
        .getByRole("radio", { name: "All" })
        .getAttribute("aria-checked"),
    ).toBe("true");
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("");
  });

  it("does not ask another workspace for the folder an earlier step was in, when Back returns to it", async () => {
    const { seen, client, workspaces, history } = app([entry("py:app/web.py:list_shapes")]);
    await screen.findByRole("radiogroup", { name: "Kind" });
    act(() => history.push("/flows?in=app"));
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app"));
    // As the location's workspace menu does: the same screen, a step on, with nothing picked.
    act(() => history.push("/flows"));
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe(""));
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    const w2 = () => seen.filter((x) => x.url.pathname === "/api/v1/ws/w2/flows");
    await waitFor(() => expect(w2()).toHaveLength(1));
    act(() => history.back());
    await waitFor(() => expect(history.location.search).toBe(""));
    expect(w2().map((x) => x.url.searchParams.get("prefix"))).toEqual(w2().map(() => ""));
  });
});
