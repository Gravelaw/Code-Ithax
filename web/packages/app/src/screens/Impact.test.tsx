import { createApiClient } from "@codeithax/api-client";
import type { ImpactResult } from "@codeithax/ui-core/views/Impact.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

const DIFF = `diff --git a/app/area.py b/app/area.py
--- a/app/area.py
+++ b/app/area.py
@@ -3,1 +3,1 @@
-    return w * h
+    return abs(w * h)
`;

const entry = (name: string, path: string, kind: string, detail: string, line: number) => ({
  id: `py:${path}:${name}`,
  name,
  path,
  symbol_kind: "function",
  line: line + 1,
  kind,
  framework: kind === "route" ? "flask" : "click",
  detail,
  declared_at: { path, line },
});

/** area changed; total_area calls it, and main and the view list_shapes (two routes) call total_area. */
const RESULT: ImpactResult = {
  changed: [{ id: "py:app/area.py:area", name: "area", path: "app/area.py", kind: "function", lines: [3] }],
  unindexed: ["notes.txt"],
  unread: ["vendor/lib.py"],
  removed: ["py:app/area.py:perimeter"],
  affected: [
    {
      id: "py:app/area.py:total_area",
      name: "total_area",
      path: "app/area.py",
      kind: "function",
      depth: 1,
      via: "py:app/area.py:area",
    },
    { id: "py:main.py:main", name: "main", path: "main.py", kind: "function", depth: 2, via: "py:app/area.py:area" },
  ],
  flows: [
    { entry: entry("main", "main.py", "cli", "shapes", 9), depth: 2, via: "py:app/area.py:area" },
    { entry: entry("list_shapes", "app/web.py", "route", "GET /shapes", 4), depth: 2, via: "py:app/area.py:area" },
    { entry: entry("list_shapes", "app/web.py", "route", "GET /all", 5), depth: 2, via: "py:app/area.py:area" },
  ],
  tests: [
    {
      id: "pytest:tests/test_area.py::test_area",
      framework: "pytest",
      file: "tests/test_area.py",
      line: 3,
      symbol_id: "py:tests/test_area.py:test_area",
      last_status: "passed",
      reason: "coverage",
      stale: true,
      via: "py:app/area.py:area",
    },
    {
      id: "pytest:tests/test_main.py::test_main",
      framework: "pytest",
      file: "tests/test_main.py",
      line: 1,
      symbol_id: "py:tests/test_main.py:test_main",
      last_status: null,
      reason: "reachable",
      stale: false,
      via: "py:main.py:main",
    },
  ],
  truncated: true,
  unfollowed: 0,
  hidden: { disputed: 0, low_confidence: 0 },
};

const HIT = {
  ...{ id: "py:app/area.py:area", name: "area", qualname: "area", path: "app/area.py", kind: "function", lang: "py" },
  ...{ start_line: 3, end_line: 4, signature: null, docstring: null, parent_id: null, is_test: false },
};

type Seen = { url: URL; method: string; body: unknown };

function app(
  path: string,
  opts: { result?: ImpactResult; status?: number; code?: string; testsFound?: number; runFails?: boolean } = {},
) {
  const seen: Seen[] = [];
  const workspaces = [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const body = req.method === "POST" ? await req.json() : undefined;
    seen.push({ url, method: req.method, body });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, workspaces);
    if (p === "/api/v1/ws/w1/impact" || p === "/api/v1/ws/w2/impact") {
      if (opts.status) return json(opts.status, { status: opts.status, code: opts.code, detail: "no symbol" });
      return json(200, opts.result ?? RESULT);
    }
    if (p === "/api/v1/ws/w1/symbols") return json(200, { items: [HIT] });
    if (p === "/api/v1/ws/w1/tests/run") return json(202, { job_id: "j1" });
    if (p === "/api/v1/ws/w1/tests" && opts.testsFound !== undefined)
      return json(200, { total: opts.testsFound, offset: 0, items: [] });
    if (p === "/api/v1/ws/w1/jobs/j1")
      return json(200, {
        id: "j1",
        type: "tests.run",
        state: opts.runFails ? "failed" : "done",
        progress: 1,
        result: opts.runFails ? { error: "pytest crashed" } : {},
      });
    return json(404, { status: 404 });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  const impacts = () => seen.filter((s) => s.url.pathname === "/api/v1/ws/w1/impact");
  return { seen, history, impacts, client, workspaces };
}

const rows = (name: string) =>
  within(screen.getByRole("region", { name }))
    .getAllByRole("button")
    .map((b) => b.textContent);

afterEach(cleanup);

describe("impact", () => {
  it("says at once that the run of the tests failed (NFR-11)", async () => {
    const user = userEvent.setup();
    app("/impact?paste=true", { runFails: true });
    await user.click(await screen.findByRole("textbox", { name: "Diff" }));
    await user.paste(DIFF);
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await user.click(await screen.findByRole("button", { name: "Run these 2" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The test run failed: pytest crashed. See Jobs for its result.",
    );
  });

  it("weighs a pasted diff: changed code, callers, entry points and the tests to run, which it runs (ADPT-03, UC-09)", async () => {
    const user = userEvent.setup();
    const { seen, history, impacts } = app("/impact?paste=true");
    expect(await screen.findByText(/What a change reaches/)).toBeTruthy();
    expect(impacts()).toHaveLength(0);
    await user.click(screen.getByRole("textbox", { name: "Diff" }));
    await user.paste(DIFF);
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await screen.findByRole("region", { name: "Tests to run" });
    expect(impacts().at(-1)?.body).toEqual({
      symbol_id: "",
      diff: DIFF,
      depth: 3,
      limit: 500,
      min_confidence: "medium",
      include_disputed: false,
    });
    expect(rows("Changed")).toEqual(["function area app/area.py:3"]);
    // A removed symbol is listed, not a link: it is gone from the index.
    expect(
      within(screen.getByRole("region", { name: "Changed" }))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["function area app/area.py:3", "perimeter py:app/area.py:perimeter removed"]);
    expect(screen.getByText("Merge diffs not read, so not followed: vendor/lib.py.")).toBeTruthy();
    expect(rows("Callers")).toEqual([
      "function total_area app/area.py · calls area directly",
      "function main main.py · 2 calls away from area",
    ]);
    // Two routes on one view are two rows, told apart by their route.
    expect(rows("Where it starts")).toEqual([
      "main shapes · 2 calls away from area",
      "list_shapes GET /shapes · 2 calls away from area",
      "list_shapes GET /all · 2 calls away from area",
    ]);
    expect(rows("Tests to run")).toEqual([
      "Run these 2",
      "test_area tests/test_area.py Ran the changed code · areacoverage out of date",
      "test_main tests/test_main.py Tests a caller · main",
    ]);
    expect(screen.getByText("Not read as code, so not followed: notes.txt.")).toBeTruthy();
    expect(screen.getByText("Not everything is shown: a limit cut the changed code, callers or tests.")).toBeTruthy();
    expect(screen.getByText("1 changed · 2 tests to run")).toBeTruthy();
    // Fewer calls up asks again.
    await user.selectOptions(screen.getByRole("combobox", { name: "Callers up to" }), "1");
    await waitFor(() => expect((impacts().at(-1)?.body as { depth?: number } | undefined)?.depth).toBe(1));
    // The tests to run run in one job.
    await user.click(screen.getByRole("button", { name: "Run these 2" }));
    await waitFor(() => expect(seen.some((s) => s.url.pathname.endsWith("/tests/run"))).toBe(true));
    expect(seen.find((s) => s.url.pathname.endsWith("/tests/run"))?.body).toEqual({
      test_ids: ["pytest:tests/test_area.py::test_area", "pytest:tests/test_main.py::test_main"],
    });
    await user.click(within(screen.getByRole("region", { name: "Callers" })).getByRole("button", { name: /main/ }));
    // Its code shows beside the list, which stays (Beside.test.tsx shows the code itself).
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("at")).toBe("py:main.py:main"));
    expect(history.location.pathname).toBe("/impact");
  });

  it("opens on the impact of the uncommitted changes, with a function or a pasted diff one press away", async () => {
    const user = userEvent.setup();
    const { history, impacts } = app("/impact");
    expect(await screen.findByText("Impact of your uncommitted changes")).toBeTruthy();
    await screen.findByRole("region", { name: "Tests to run" });
    expect(impacts().at(-1)?.body).toMatchObject({ uncommitted: true, symbol_id: "", diff: "" });
    expect(
      screen.getByText("Changed but could not be read, so not followed: vendor/lib.py.", { exact: false }),
    ).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Diff" })).toBeNull();
    // A pasted diff has an address, and stays in its box when Back returns to it.
    await user.click(screen.getByRole("button", { name: "a pasted diff" }));
    expect(history.location.search).toBe("?paste=true");
    await user.click(await screen.findByRole("textbox", { name: "Diff" }));
    await user.paste(DIFF);
    await user.click(screen.getByRole("button", { name: "my uncommitted changes" }));
    expect(await screen.findByText("Impact of your uncommitted changes")).toBeTruthy();
    history.back();
    expect(((await screen.findByRole("textbox", { name: "Diff" })) as HTMLTextAreaElement).value).toBe(DIFF);
    // An older link to the uncommitted changes still shows them.
    cleanup();
    app("/impact?changes=true");
    expect(await screen.findByText("Impact of your uncommitted changes")).toBeTruthy();
  });

  it("offers to choose a function when nothing is uncommitted or the folder has no git, and weighs the one chosen", async () => {
    const user = userEvent.setup();
    const { history } = app("/impact", { result: { ...RESULT, changed: [], removed: [], tests: [] } });
    expect(await screen.findByText(/^You have no uncommitted changes to a function/)).toBeTruthy();
    // The search is open by itself: no button that would only seem to close it.
    expect(screen.queryByRole("button", { name: "a function" })).toBeNull();
    // Nothing is weighed, so no list says that nothing was found.
    expect(screen.queryByRole("region", { name: "Tests to run" })).toBeNull();
    await user.type(screen.getByLabelText("Find a function or class"), "area");
    await user.click(await screen.findByRole("option", { name: /area/ }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/area.py:area"));
    expect(await screen.findByText("Impact of", { exact: false })).toBeTruthy();
    expect(screen.queryByLabelText("Find a function or class")).toBeNull();
    // Another one is a press away.
    await user.click(screen.getByRole("button", { name: "another function" }));
    expect(screen.getByLabelText("Find a function or class")).toBeTruthy();
    cleanup();
    app("/impact", { status: 400, code: "not_git" });
    expect(await screen.findByText(/^This folder is not in a git repository/)).toBeTruthy();
    expect(screen.getByLabelText("Find a function or class")).toBeTruthy();
    expect(screen.queryByText(/Could not work out/)).toBeNull();
  });

  it("shows a pasted diff's impact again on Back from what it opened, and says a test reaches the change itself", async () => {
    const user = userEvent.setup();
    const own = { ...(RESULT.tests[1] as ImpactResult["tests"][number]), via: "py:tests/test_main.py:test_main" };
    const { history } = app("/impact?paste=true", { result: { ...RESULT, tests: [own] } });
    await user.click(await screen.findByRole("textbox", { name: "Diff" }));
    await user.paste(DIFF);
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await screen.findByRole("region", { name: "Tests to run" });
    // Not "Tests a caller · test_main", which names the test as its own caller.
    expect(rows("Tests to run")[1]).toBe("test_main tests/test_main.py Reaches the changed code");
    await user.click(within(screen.getByRole("region", { name: "Callers" })).getByRole("button", { name: /main/ }));
    await user.click(await screen.findByRole("button", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    history.back();
    await screen.findByRole("region", { name: "Tests to run" });
    expect((screen.getByRole("textbox", { name: "Diff" }) as HTMLTextAreaElement).value).toBe(DIFF);
  });

  it("weighs the symbol a link names, and says when nothing follows from it", async () => {
    const user = userEvent.setup();
    const none: ImpactResult = {
      changed: [],
      unindexed: [],
      unread: [],
      removed: [],
      affected: [],
      flows: [],
      tests: [],
      truncated: false,
      unfollowed: 0,
      hidden: { disputed: 0, low_confidence: 0 },
    };
    const { history, impacts } = app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: none });
    expect(await screen.findByText("No test is linked to this change or its callers.")).toBeTruthy();
    expect(impacts().at(-1)?.body).toMatchObject({ symbol_id: "py:app/area.py:area", diff: "" });
    expect(screen.queryByRole("textbox", { name: "Diff" })).toBeNull();
    expect(screen.getByText("The change touches no function, class or other code.")).toBeTruthy();
    expect(screen.getByText("Nothing calls or reads the changed code.")).toBeTruthy();
    expect(screen.queryByText(/could not be followed/)).toBeNull();
    expect(screen.getByText("Nothing the program starts with reaches the changed code.")).toBeTruthy();
    // Callers up to sits beside the symbol too, and asks again for that symbol.
    await user.selectOptions(screen.getByRole("combobox", { name: "Callers up to" }), "1");
    await waitFor(() => expect(impacts().at(-1)?.body).toMatchObject({ symbol_id: "py:app/area.py:area", depth: 1 }));
    await user.click(screen.getByRole("button", { name: "a pasted diff" }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("paste")).toBe("true"));
    expect(new URLSearchParams(history.location.search).get("depth")).toBe("1");
    expect(await screen.findByRole("textbox", { name: "Diff" })).toBeTruthy();
    // The depth is still the one chosen, and goes back to the usual one by leaving the address.
    const depth = screen.getByRole("combobox", { name: "Callers up to" }) as HTMLSelectElement;
    expect(depth.value).toBe("1");
    await user.selectOptions(depth, "3");
    await waitFor(() => expect(history.location.search).toBe("?paste=true"));
  });

  it("says no test has been found yet, rather than that none is linked, while the folder has none", async () => {
    const none: ImpactResult = {
      changed: [{ id: "py:app/area.py:area", name: "area", path: "app/area.py", kind: "function", lines: [] }],
      unindexed: [],
      unread: [],
      removed: [],
      affected: [],
      flows: [],
      tests: [],
      truncated: false,
      unfollowed: 0,
      hidden: { disputed: 0, low_confidence: 0 },
    };
    app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: none, testsFound: 0 });
    expect(
      await screen.findByText("No tests found in this folder yet. Find tests on the Tests screen to link them."),
    ).toBeTruthy();
    expect(screen.queryByText("No test is linked to this change or its callers.")).toBeNull();
  });

  it("says callers may be missing when calls named like the change could not be followed", async () => {
    const unsure: ImpactResult = {
      changed: [{ id: "py:app/area.py:area", name: "area", path: "app/area.py", kind: "function", lines: [] }],
      unindexed: [],
      unread: [],
      removed: [],
      affected: [],
      flows: [],
      tests: [],
      truncated: false,
      unfollowed: 106,
      hidden: { disputed: 0, low_confidence: 0 },
    };
    const row = { id: "py:app/area.py:Row", name: "Row", path: "app/area.py", kind: "class", lines: [] };
    app("/impact?symbol=py%3Aapp%2Farea.py%3ARow", { result: { ...unsure, unfollowed: 0, changed: [row] } });
    expect(await screen.findByText(/^No caller found. Code that only names a changed class/)).toBeTruthy();
    cleanup();
    app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: unsure });
    expect(await screen.findByText("No caller found.")).toBeTruthy();
    expect(screen.queryByText("Nothing calls or reads the changed code.")).toBeNull();
    expect(
      screen.getByText(/^106 calls named like the changed code or its callers could not be followed/),
    ).toBeTruthy();
  });

  it("says callers were left out because the index is not sure of them, and includes them when asked", async () => {
    const user = userEvent.setup();
    const left: ImpactResult = {
      ...RESULT,
      affected: [],
      tests: [],
      flows: [],
      unfollowed: 0,
      hidden: { disputed: 8, low_confidence: 1 },
    };
    const { impacts } = app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: left });
    expect(await screen.findByText("No confirmed caller.")).toBeTruthy();
    expect(screen.queryByText(/^Nothing calls/)).toBeNull();
    expect(screen.getByText("No test is linked to this change or its confirmed callers.")).toBeTruthy();
    expect(screen.getByText("No confirmed path from where the program starts reaches the changed code.")).toBeTruthy();
    expect(screen.getByText(/^9 possible callers are left out/)).toBeTruthy();
    expect(impacts().at(-1)?.body).toMatchObject({ min_confidence: "medium", include_disputed: false });
    await user.click(screen.getByRole("button", { name: "Include them" }));
    await waitFor(() =>
      expect(impacts().at(-1)?.body).toMatchObject({ min_confidence: "low", include_disputed: true }),
    );
    await user.click(await screen.findByRole("button", { name: "Leave them out" }));
    expect(await screen.findByText(/^9 possible callers are left out/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Leave them out" })).toBeNull();
  });

  it("says when the symbol is gone, or the impact could not be worked out", async () => {
    app("/impact?symbol=py%3Aapp%2Farea.py%3Agone", { status: 404 });
    expect(await screen.findByText("This function or class is no longer in the project.")).toBeTruthy();
    cleanup();
    app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { status: 500 });
    expect(await screen.findByText(/Could not work out the impact/)).toBeTruthy();
  });

  it("runs at most the first 1000 tests to run", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 1005 }, (_, i) => ({
      ...(RESULT.tests[0] as ImpactResult["tests"][number]),
      id: `pytest:tests/test_area.py::test_${i}`,
      stale: false,
    }));
    const { seen } = app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: { ...RESULT, tests: many } });
    await user.click(await screen.findByRole("button", { name: "Run the first 1,000" }));
    await waitFor(() => expect(seen.some((x) => x.url.pathname.endsWith("/tests/run"))).toBe(true));
    const ids =
      (seen.find((x) => x.url.pathname.endsWith("/tests/run"))?.body as { test_ids?: string[] } | undefined)
        ?.test_ids ?? [];
    expect([ids.length, ids[0], ids.at(-1)]).toEqual([
      1000,
      "pytest:tests/test_area.py::test_0",
      "pytest:tests/test_area.py::test_999",
    ]);
  });

  it("leaves a pasted diff behind in another workspace", async () => {
    const user = userEvent.setup();
    const { seen, client, workspaces } = app("/impact?paste=true");
    await user.click(await screen.findByRole("textbox", { name: "Diff" }));
    await user.paste(DIFF);
    await user.click(screen.getByRole("button", { name: "Show impact" }));
    await screen.findByRole("region", { name: "Tests to run" });
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    expect(await screen.findByRole("textbox", { name: "Diff" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Tests to run" })).toBeNull();
    expect((screen.getByRole("textbox", { name: "Diff" }) as HTMLTextAreaElement).value).toBe("");
    // w1's diff was never sent to w2.
    expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w2/impact")).toBe(false);
  });

  it("lists a change that only removes symbols, without saying it touches none", async () => {
    const removedOnly: ImpactResult = { ...RESULT, changed: [], removed: ["py:app/area.py:perimeter"] };
    app("/impact?symbol=py%3Aapp%2Farea.py%3Aarea", { result: removedOnly });
    const changed = await screen.findByRole("region", { name: "Changed" });
    expect(
      within(changed)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["perimeter py:app/area.py:perimeter removed"]);
    expect(screen.queryByText("The change touches no function, class or other code.")).toBeNull();
  });
});
