import { createApiClient } from "@codeithax/api-client";
import type { Entry, Flow } from "@codeithax/ui-core/views/Flows.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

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

afterEach(cleanup);

describe("flows", () => {
  it("marks a step whose function was handed on by name, not one that is called too (ADR-87)", async () => {
    const [list, area, scale] = ["py:app/web.py:list_shapes", "py:app/shapes.py:area", "py:app/shapes.py:scale"];
    app([entry(list)], `/flows?entry=${encodeURIComponent(list)}`, {
      edges: [
        { src: list, dst: area, passed: true },
        { src: area, dst: list, passed: true }, // back to the entry point: the flow starts there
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
    const list = await screen.findByRole("list", { name: "Entry points" });
    await within(list).findByRole("button", { name: /list_shapes/ });
    // The count says what kinds the list holds (GET /flows by_kind).
    expect(screen.getByText("2 entry points: 1 command, 1 route")).toBeTruthy();
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["route list_shapes GET /shapes · app/web.py:10", "command main shapes · tools/cli.py:10"]);
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Commands" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("kind")).toBe("cli");
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "All" }));
    await user.type(screen.getByRole("textbox", { name: "Folder or file" }), "app{Enter}");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    // Nothing selected yet: no empty inspector beside the list.
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
    await user.click(within(list).getByRole("button", { name: /list_shapes/ }));
    // The filter stays in the address beside the pick, so Back and a reload keep it (NAV-04).
    expect(history.location.search).toBe("?in=app&entry=py%3Aapp%2Fweb.py%3Alist_shapes");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const steps = await within(inspector).findByRole("list", { name: "Steps" });
    expect(
      within(steps)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual([
      "function list_shapes app/web.py Run by a test",
      "function area app/shapes.py Run by a test",
      "function scale app/shapes.py not run",
    ]);
    expect(within(inspector).getByText("2 of 3 steps run by a test.")).toBeTruthy();
    // One call deep: every step left was run by a test.
    await user.selectOptions(within(inspector).getByRole("combobox", { name: "Calls deep" }), "1");
    expect(await within(inspector).findByText("Every step was run by a test (2 of 2).")).toBeTruthy();
    // A click picks a step; a double click opens it on the graph.
    const step = within(inspector).getByRole("button", { name: /area app\/shapes\.py/ });
    await user.click(step);
    expect(step.getAttribute("aria-pressed")).toBe("true");
    expect(history.location.pathname).toBe("/flows");
    await user.dblClick(step);
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/shapes.py:area");
  });

  it("says where each registration of a handler registered many times is", async () => {
    // A test server per test registers one handler again and again (ky's test/headers.ts, beta run).
    const handler = { path: "test/headers.ts", line: 11, detail: "GET /", framework: "express" };
    app([
      entry("ts:test/headers.ts:echoHeaders", { ...handler, declared_at: { path: "test/headers.ts", line: 18 } }),
      entry("ts:test/headers.ts:echoHeaders", { ...handler, declared_at: { path: "test/headers.ts", line: 37 } }),
      entry("py:app/web.py:list_shapes"),
    ]);
    const list = await screen.findByRole("list", { name: "Entry points" });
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
    const list = await screen.findByRole("list", { name: "Entry points" });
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
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("This entry point is no longer in the index.")).toBeTruthy();
    await user.click(within(screen.getByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Mains" }));
    expect(await screen.findByText(/No entry points match/)).toBeTruthy();
  });

  it("shows entry points past the server's 1000 a page", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 1050 }, (_, i) => entry(`py:app/web.py:r${i}`));
    app(many);
    const list = await screen.findByRole("list", { name: "Entry points" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(100));
    for (let shown = 100; shown < 1050; shown += 100) {
      await user.click(screen.getByRole("button", { name: `Show more (${shown} of 1050)` }));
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
    const { seen, client, workspaces } = app([entry("py:app/web.py:list_shapes")]);
    await user.click(
      within(await screen.findByRole("radiogroup", { name: "Kind" })).getByRole("radio", { name: "Commands" }),
    );
    await user.type(screen.getByRole("textbox", { name: "Folder or file" }), "app{Enter}");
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
    expect((screen.getByRole("textbox", { name: "Folder or file" }) as HTMLInputElement).value).toBe("");
  });

  it("does not ask another workspace for the folder an earlier step was in, when Back returns to it", async () => {
    const { seen, client, workspaces, history } = app([entry("py:app/web.py:list_shapes")]);
    await screen.findByRole("radiogroup", { name: "Kind" });
    inFolder(history, "app");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app"));
    // As the location's workspace menu does: the same screen, a step on, with nothing picked.
    act(() => history.push("/flows"));
    await waitFor(() => expect(screen.queryByRole("button", { name: "All folders" })).toBeNull());
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    const w2 = () => seen.filter((x) => x.url.pathname === "/api/v1/ws/w2/flows");
    await waitFor(() => expect(w2()).toHaveLength(1));
    act(() => history.back());
    await waitFor(() => expect(history.location.search).toBe(""));
    expect(w2().map((x) => x.url.searchParams.get("prefix"))).toEqual(w2().map(() => ""));
    expect(screen.queryByRole("button", { name: "All folders" })).toBeNull();
  });
});
