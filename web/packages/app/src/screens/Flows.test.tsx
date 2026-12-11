import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import type { Entry } from "./Flows.tsx";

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

function app(entries: Entry[], path = "/flows", total?: number) {
  const seen: Seen[] = [];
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
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "/api/v1/ws/w1/flows") {
      const q = url.searchParams;
      const limit = Number(q.get("limit") ?? 100);
      const all = entries.filter(
        (e) => (!q.get("kind") || e.kind === q.get("kind")) && e.path.startsWith(q.get("prefix") ?? ""),
      );
      return json(200, { entries: all.slice(0, limit), total: total ?? all.length, limit, offset: 0 });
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
        flows: [{ entry: e, steps, edges: [], confirmed_steps: covered, confirmed: covered === steps.length }],
        truncated: false,
      });
    }
    return json(404, { status: 404 });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history };
}

afterEach(cleanup);

describe("flows", () => {
  it("lists entry points by kind and folder, and traces the selected one a chosen number of calls deep (ADPT-02)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app([
      entry("py:app/web.py:list_shapes"),
      entry("py:tools/cli.py:main", { path: "tools/cli.py", kind: "cli", framework: "click", detail: "shapes" }),
    ]);
    const list = await screen.findByRole("list", { name: "Entry points" });
    await within(list).findByRole("button", { name: /list_shapes/ });
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["route list_shapes GET /shapes · app/web.py:10", "command main shapes · tools/cli.py:10"]);
    await user.selectOptions(screen.getByRole("combobox", { name: "Kind" }), "cli");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("kind")).toBe("cli");
    await user.selectOptions(screen.getByRole("combobox", { name: "Kind" }), "");
    await user.type(screen.getByRole("textbox", { name: "Folder or file" }), "app{Enter}");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    await user.click(within(list).getByRole("button", { name: /list_shapes/ }));
    expect(history.location.search).toBe("?entry=py%3Aapp%2Fweb.py%3Alist_shapes");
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
    // A step opens on the graph.
    await user.click(within(inspector).getByRole("button", { name: /area app\/shapes\.py/ }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/shapes.py:area");
  });

  it("pages through many entry points, says when none match, and when one is gone", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 150 }, (_, i) => entry(`py:app/web.py:r${i}`));
    app(many, "/flows?entry=py%3Aapp%2Fweb.py%3Agone");
    const list = await screen.findByRole("list", { name: "Entry points" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(100));
    await user.click(screen.getByRole("button", { name: "Show more (100 of 150)" }));
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(150));
    expect(screen.queryByRole("button", { name: /Show more/ })).toBeNull();
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("This entry point is no longer in the index.")).toBeTruthy();
    await user.selectOptions(screen.getByRole("combobox", { name: "Kind" }), "main");
    expect(await screen.findByText(/No entry points match/)).toBeTruthy();
  });
});
