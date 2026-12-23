import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { HealthStats } from "@codeithax/ui-core/views/HealthStats.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

type Rule = Record<string, unknown> & { id: string; folder: string; kind: string; to: string[]; count: number };

const CORE: Rule = {
  id: "r1",
  folder: "app/core",
  kind: "may_not_use",
  to: ["app/api", "app/gone"],
  why: "The core stands alone",
  missing: ["app/gone"],
  count: 22,
  breaks: [
    {
      path: "app/core/late.py",
      to: "app/api/routes.py",
      kinds: ["calls", "imports"],
      uses: 2,
      line: 5,
      symbol_id: "py:l",
    },
    { path: "app/core/x.py", to: "app/api/routes.py", kinds: ["imports"], uses: 1, line: null, symbol_id: null },
  ],
};
const API: Rule = {
  ...CORE,
  id: "r2",
  folder: "app/api",
  kind: "may_only_use",
  to: ["app/core"],
  why: "",
  missing: [],
  count: 0,
  breaks: [],
};

/** The health counts of a project with these rules, kept in memory as its server would. */
function setup(rules: Rule[], more: { skipped?: number; error?: string } = {}) {
  const sent: { method: string; path: string; body?: unknown }[] = [];
  const fetch = (async (req: Request) => {
    const path = new URL(req.url).pathname.replace("/api/v1/ws/w1/", "");
    const json = (status: number, body?: unknown) =>
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    if (req.method === "POST") {
      const body = (await req.json()) as Rule;
      sent.push({ method: "POST", path, body });
      if (body.folder === "nowhere") return json(400, { status: 400, detail: "no indexed file is in nowhere" });
      const rule = { ...API, ...body, id: `r${rules.length + 1}` };
      rules.push(rule);
      return json(201, rule);
    }
    if (req.method === "DELETE") {
      sent.push({ method: "DELETE", path });
      if (path.endsWith("/r9")) return json(404, { status: 404, detail: "no rule r9" });
      rules.splice(
        rules.findIndex((r) => path.endsWith(r.id)),
        1,
      );
      return json(204);
    }
    return json(200, {
      path_prefix: "",
      cycles: { count: 0, files: 0, items: [] },
      unused: { count: 0, items: [], disputed: 0, disputed_items: [] },
      unreadable: { count: 0, failed: 0, items: [] },
      notes_needing_review: 0,
      rules: { count: rules.reduce((n, r) => n + r.count, 0), items: [...rules], skipped: 0, error: null, ...more },
    });
  }) as unknown as typeof globalThis.fetch;
  const root = createRootRoute();
  const at = (path: string, component: () => React.ReactNode) =>
    createRoute({ getParentRoute: () => root, path, component });
  const history = createMemoryHistory({ initialEntries: ["/stats"] });
  const router = createRouter({
    history,
    routeTree: root.addChildren([at("/stats", () => <HealthStats ws="w1" />), at("/explorer", () => <p>Explorer</p>)]),
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ApiContext.Provider value={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}>
        <RouterProvider router={router as never} />
      </ApiContext.Provider>
    </QueryClientProvider>,
  );
  return { sent, history };
}

afterEach(cleanup);

describe("folder rules (STATS-10)", () => {
  it("lists each rule with what breaks it, and opens a break in the Explorer", async () => {
    const user = userEvent.setup();
    const { history } = setup([CORE, API], { skipped: 1 });
    const block = await screen.findByRole("region", { name: "Folder rules" });
    expect(within(block).getByText(/22 breaks in the project\./)).toBeTruthy();
    expect(screen.getByText("Broken folder rules").parentElement?.textContent).toBe(
      "Broken folder rules1of 2 rules, in the project",
    );
    const rules = within(block).getByRole("list", { name: "Folder rules" });
    expect(rules.textContent).toContain("app/core may not use app/api, app/gone: 22 breaks");
    expect(rules.textContent).toContain("The core stands alone");
    expect(rules.textContent).toContain("No indexed file is in app/gone: was it renamed?");
    expect(rules.textContent).toContain("app/api may use only app/core: kept");
    expect(within(block).getByText("and 20 more")).toBeTruthy();
    expect(within(block).getByText(/^1 entry of .codeithax\/rules.json is not checked/)).toBeTruthy();
    const breaks = within(block).getByRole("list", { name: "Breaks: app/core may not use app/api, app/gone" });
    expect(
      within(breaks)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["app/core/late.py:5 uses app/api/routes.py 2 times", "app/core/x.py uses app/api/routes.py"]);
    await user.click(within(breaks).getByRole("button", { name: /late\.py/ }));
    await waitFor(() => expect(history.location.search).toContain("py%3Al"));
  });

  it("adds a rule, and says why one was refused", async () => {
    const user = userEvent.setup();
    const { sent } = setup([]);
    const block = await screen.findByRole("region", { name: "Folder rules" });
    expect(screen.queryByText("Broken folder rules")).toBeNull();
    await user.click(within(block).getByRole("button", { name: /Add a folder rule/ }));
    const save = within(block).getByRole("button", { name: "Save the rule" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await user.type(within(block).getByLabelText("Folder"), "nowhere");
    await user.type(within(block).getByLabelText(/^Other folders/), "app/core, app/store,");
    await user.click(save);
    expect(await within(block).findByText("Could not save the rule. no indexed file is in nowhere")).toBeTruthy();
    await user.clear(within(block).getByLabelText("Folder"));
    await user.type(within(block).getByLabelText("Folder"), "app/api");
    await user.selectOptions(within(block).getByLabelText("Rule"), "may use only");
    await user.type(within(block).getByLabelText("Why (optional)"), "thin");
    await user.click(save);
    expect(await within(block).findByText("Saved: app/api may use only app/core, app/store.")).toBeTruthy();
    expect(sent.at(-1)).toEqual({
      method: "POST",
      path: "rules",
      body: { folder: "app/api", kind: "may_only_use", to: ["app/core", "app/store"], why: "thin" },
    });
    expect(await within(block).findByText(/Nothing in the project breaks one\./)).toBeTruthy();
  });

  it("deletes a rule on the second press, and keeps the focus in the block", async () => {
    const user = userEvent.setup();
    const { sent } = setup([{ ...API }]);
    const block = await screen.findByRole("region", { name: "Folder rules" });
    await user.click(within(block).getByRole("button", { name: "Delete: app/api may use only app/core" }));
    expect(sent).toEqual([]);
    await user.click(
      within(block).getByRole("button", { name: "Delete for everyone who pulls: app/api may use only app/core" }),
    );
    expect(await within(block).findByText("Deleted: app/api may use only app/core.")).toBeTruthy();
    expect(sent).toEqual([{ method: "DELETE", path: "rules/r2" }]);
    await waitFor(() => expect(document.activeElement).toBe(block));
  });

  it("says when a rule could not be deleted, and when the file cannot be used", async () => {
    const user = userEvent.setup();
    setup([{ ...API, id: "r9" }]);
    const block = await screen.findByRole("region", { name: "Folder rules" });
    await user.click(within(block).getByRole("button", { name: /^Delete:/ }));
    await user.click(within(block).getByRole("button", { name: /^Delete for everyone/ }));
    expect(await within(block).findByText("Could not delete the rule. no rule r9")).toBeTruthy();
    cleanup();
    setup([], { error: ".codeithax/rules.json is not valid JSON" });
    const broken = await screen.findByRole("region", { name: "Folder rules" });
    expect(within(broken).getByRole("alert").textContent).toBe(
      "The rules are not checked: .codeithax/rules.json is not valid JSON.",
    );
    expect((within(broken).getByRole("button", { name: /Add a folder rule/ }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });
});
