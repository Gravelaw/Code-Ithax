import { createApiClient } from "@codeithax/api-client";
import { useTheme } from "@codeithax/ui-core/theme.ts";
import { buildWords, skipLines } from "@codeithax/ui-core/views/Settings.tsx";
import { ago, bytes, modeWords, pollsAgain, REINDEX_POLLS } from "@codeithax/ui-core/views/Workspaces.tsx";
import { useChosenWorkspace } from "@codeithax/ui-core/workspace.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloud } from "../aloud.ts";

const W1 = {
  id: "w1",
  name: "payments",
  root: "/code/payments",
  trusted: true,
  watch: "watching",
  counts: { files: 2418, symbols: 31206 },
};
const W2 = {
  id: "w2",
  name: "geo",
  root: "/code/geo",
  trusted: false,
  watch: "off",
  counts: { files: 611, symbols: 9880 },
};
const DETAIL = {
  ...W1,
  indexed_at: new Date(Date.now() - 120_000).toISOString(),
  index_bytes: 74 * 1024 * 1024,
  languages: [
    { lang: "py", files: 2000 },
    { lang: "ts", files: 418 },
  ],
  subprojects: [
    { root: "services", kind: "python", langs: ["py"] },
    { root: "web", kind: "typescript", langs: ["ts"] },
  ],
  precise: { jedi: true, scip_at: null, pyright_at: null },
  git_branch: "main",
};

type Seen = { method: string; url: URL; body?: unknown };

/** The app with two workspaces; `remove` is how DELETE /ws/w1 answers, `put` how PUT /settings does. */
function setup(
  path: string,
  opts: {
    remove?: 204 | 409 | "left";
    put?: 200 | 400;
    indexFails?: boolean;
    empty?: boolean;
    single?: boolean;
    listFails?: boolean;
    listHangs?: boolean;
  } = {},
) {
  const seen: Seen[] = [];
  let list = opts.single ? [W1] : [W1, W2];
  let reindexed = false;
  let settings = {
    skip: ["build/"],
    test_run_timeout_s: 3600,
    build_command: null,
    build_command_cli: "codeithax build set -- CMD",
  };
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    // A list that never answers: the screen waits.
    if (opts.listHangs && url.pathname === "/api/v1/ws") return new Promise<Response>(() => {});
    const text = await req.clone().text();
    const body = text ? JSON.parse(text) : undefined;
    seen.push({ method: req.method, url, body });
    const [status, out] = ((): [number, unknown] => {
      const p = url.pathname;
      if (p === "/api/v1/hello") return [200, { version: "0.1.0" }];
      if (p === "/api/v1/ws" && req.method === "POST")
        return [200, { ...W2, id: "w3", name: "new", root: String((body as { root: string }).root) }];
      if (p === "/api/v1/ws")
        return opts.listFails ? [500, { status: 500, title: "boom" }] : [200, opts.empty ? [] : list];
      if (p === "/api/v1/ws/w1" && req.method === "DELETE") {
        if (opts.remove === 409) return [409, { status: 409, detail: "a job did not stop" }];
        list = list.filter((w) => w.id !== "w1");
        if (opts.remove === "left") return [409, { status: 409, left: ["state.db"] }];
        return [204, null];
      }
      if (p === "/api/v1/ws/w1")
        return [
          200,
          reindexed
            ? { ...DETAIL, indexed_at: "2026-12-12T00:00:00Z", counts: { files: 2500, symbols: 32000 } }
            : DETAIL,
        ];
      if (p === "/api/v1/ws/w2")
        return [
          200,
          {
            ...DETAIL,
            ...W2,
            git_branch: null,
            subprojects: [],
            precise: { jedi: false, scip_at: null, pyright_at: null },
          },
        ];
      if (p === "/api/v1/ws/w1/settings" && req.method === "PUT") {
        if (opts.put === 400) return [400, { status: 400, detail: "'!' is not a pattern" }];
        settings = { ...settings, ...(body as object) };
        return [200, settings];
      }
      if (p === "/api/v1/ws/w1/settings") return [200, settings];
      if (p === "/api/v1/settings/editor") return [200, { command: ["code", "--goto", "{path}:{line}"] }];
      if (p.endsWith("/index") && !opts.indexFails) reindexed = true;
      if (p.endsWith("/index"))
        return opts.indexFails ? [409, { status: 409, detail: "a pass is running" }] : [200, { job_id: "j1" }];
      return [200, { items: [], total: 0, counts: {} }];
    })();
    return status === 204
      ? new Response(null, { status })
      : new Response(JSON.stringify(out), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history };
}

afterEach(() => {
  cleanup();
  useChosenWorkspace.setState({ chosen: undefined });
  useTheme.getState().setChoice("system");
  localStorage.clear();
});

describe("Workspaces screen", () => {
  it("lists the workspaces with the open one, and shows the selected one's index and sub-projects", async () => {
    setup("/workspaces?ws=w1");
    const table = await screen.findByRole("table", { name: "Workspaces" });
    const rows = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((r) => [...r.querySelectorAll("td")].map((c) => c.textContent));
    expect(rows).toEqual([
      ["payments/code/payments", "2,418", "31,206", "Watching", "Yes", "Open now"],
      ["geo/code/geo", "611", "9,880", "Off", "No", ""],
    ]);
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("/code/payments · git main")).toBeTruthy();
    const facts = [...inspector.querySelectorAll("dt")].map(
      (d) => `${d.textContent}: ${d.nextElementSibling?.textContent}`,
    );
    expect(facts).toEqual([
      "Files: 2,418",
      "Functions and classes: 31,206",
      "Mode: precise · Jedi",
      "Index on disk: 74 MB",
      "Indexed: 2 min ago",
      "Languages: Python (2,000), TypeScript (418)",
    ]);
    const subs = within(inspector).getByRole("list", { name: "Sub-projects" });
    expect(
      within(subs)
        .getAllByRole("listitem")
        .map((l) => l.textContent),
    ).toEqual(["servicespython · Python", "webtypescript · TypeScript"]);
    expect(within(inspector).getByRole("button", { name: "Open now" }).hasAttribute("disabled")).toBe(true);
  });

  it("shows the first workspace when the chosen one is closed, and says when ?ws= names a closed one", async () => {
    useChosenWorkspace.setState({ chosen: "gone" });
    setup("/workspaces?ws=gone");
    const table = await screen.findByRole("table", { name: "Workspaces" });
    expect(within(table).getAllByRole("row")[1]?.textContent).toMatch(/Open now$/);
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByText("This workspace is not open on the server any more.")).toBeTruthy();
  });

  it("forgets the choice when the workspace this window shows is removed", async () => {
    const user = userEvent.setup();
    useChosenWorkspace.setState({ chosen: "w1" });
    setup("/workspaces?ws=w1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Remove" }));
    await user.click(within(inspector).getAllByRole("button", { name: "Remove" }).at(-1) as HTMLElement);
    await screen.findByText("Removed payments.");
    expect(useChosenWorkspace.getState().chosen).toBeUndefined();
  });

  it("switches workspace from the name in the location, or goes to all workspaces", async () => {
    const user = userEvent.setup();
    useChosenWorkspace.setState({ chosen: "w1" });
    setup("/workspaces?ws=w1");
    const where = await screen.findByRole("navigation", { name: "Location" });
    await user.click(await within(where).findByRole("button", { name: "Workspace: payments. Switch workspace" }));
    const menu = await screen.findByRole("menu");
    const items = within(menu).getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["payments (open)", "geo", "All workspaces…"]);
    expect(items[0]?.getAttribute("aria-disabled")).toBe("true");
    await user.click(within(menu).getByRole("menuitem", { name: "geo" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Explorer" })).toBeTruthy();
    expect(useChosenWorkspace.getState().chosen).toBe("w2");
    expect(screen.getByRole("navigation", { name: "Location" }).textContent).toMatch(/^geo/);
    await user.click(screen.getByRole("button", { name: "Workspace: geo. Switch workspace" }));
    await user.click(await screen.findByRole("menuitem", { name: "All workspaces…" }));
    expect(await screen.findByRole("table", { name: "Workspaces" })).toBeTruthy();
  });

  it("switches workspace on the screen the person is on, leaving what it had open (beta run)", async () => {
    const user = userEvent.setup();
    useChosenWorkspace.setState({ chosen: "w1" });
    const { history } = setup("/tests?test=pytest%3Atests%2Ftest_pay.py%3A%3Atest_refund");
    await user.click(await screen.findByRole("button", { name: "Workspace: payments. Switch workspace" }));
    await user.click(await screen.findByRole("menuitem", { name: "geo" }));
    await waitFor(() => expect(useChosenWorkspace.getState().chosen).toBe("w2"));
    expect(history.location.pathname).toBe("/tests");
    expect(history.location.search).toBe("");
    expect(await screen.findByRole("heading", { level: 1, name: "Tests" })).toBeTruthy();
  });

  it("keeps the workspace name a link to Workspaces when only one is open", async () => {
    setup("/workspaces", { single: true });
    const where = await screen.findByRole("navigation", { name: "Location" });
    const link = await within(where).findByRole("link", { name: "payments" });
    expect(link.getAttribute("href")).toBe("/workspaces");
    expect(within(where).queryByRole("button")).toBeNull();
  });

  it("opens another workspace in this window", async () => {
    const user = userEvent.setup();
    setup("/workspaces?ws=w2");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByText("/code/geo · no git");
    await user.click(within(inspector).getByRole("button", { name: "Open" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Explorer" })).toBeTruthy();
    expect(useChosenWorkspace.getState().chosen).toBe("w2");
    expect(screen.getByRole("navigation", { name: "Location" }).textContent).toMatch(/^geo/);
  });

  it("says at once that re-indexing could not start (NFR-11)", async () => {
    const user = userEvent.setup();
    setup("/workspaces?ws=w1", { indexFails: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Re-index" }));
    expect((await within(inspector).findByRole("alert")).textContent).toBe(
      "Could not start re-indexing. a pass is running",
    );
  });

  it("re-indexes and adds a folder", async () => {
    const user = userEvent.setup();
    const { seen, history } = setup("/workspaces?ws=w1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Re-index" }));
    expect(await within(inspector).findByText("Re-indexing. Jobs shows its progress.")).toBeTruthy();
    expect(seen.some((s) => s.method === "POST" && s.url.pathname === "/api/v1/ws/w1/index")).toBe(true);
    await user.type(screen.getByRole("textbox", { name: "Add folder" }), "~/code/new");
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("ws")).toBe("w3"));
    expect(seen.find((s) => s.method === "POST" && s.url.pathname === "/api/v1/ws")?.body).toEqual({
      root: "~/code/new",
    });
    expect(aloud()).toBe("Folder opened");
    // The new folder is indexed at once, as the screen says.
    expect(seen.some((s) => s.method === "POST" && s.url.pathname === "/api/v1/ws/w3/index")).toBe(true);
  });

  it("reads the facts again after Re-index until the index time moves on", async () => {
    const user = userEvent.setup();
    setup("/workspaces?ws=w1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByText("2,418");
    await user.click(within(inspector).getByRole("button", { name: "Re-index" }));
    expect(await within(inspector).findByText("2,500", {}, { timeout: 4000 })).toBeTruthy();
  });

  it("counts each Re-index's reads from that Re-index, and stops after REINDEX_POLLS of them", () => {
    const at = "2026-12-12T00:00:00Z";
    expect(pollsAgain(at, 5, undefined)).toBe(false); // no re-index waited for
    expect(pollsAgain(at, 5, { from: at, reads: 5 })).toBe(true);
    expect(pollsAgain("2026-12-12T00:01:00Z", 6, { from: at, reads: 5 })).toBe(false); // moved on
    expect(pollsAgain(at, 5 + REINDEX_POLLS - 1, { from: at, reads: 5 })).toBe(true);
    expect(pollsAgain(at, 5 + REINDEX_POLLS, { from: at, reads: 5 })).toBe(false); // the cap
    // A later Re-index, after many reads (live refreshes, an earlier wait), gets its own full count.
    expect(pollsAgain(at, 400, { from: at, reads: 400 })).toBe(true);
    expect(pollsAgain(null, 1, { from: null, reads: 1 })).toBe(true); // never indexed before
  });

  it("adds a folder even when its index pass does not start, and says so", async () => {
    const user = userEvent.setup();
    const { history } = setup("/workspaces", { indexFails: true });
    await user.type(await screen.findByRole("textbox", { name: "Add folder" }), "~/code/new");
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Added, but indexing did not start: a pass is running. Re-index starts it.",
    );
    expect(new URLSearchParams(history.location.search).get("ws")).toBe("w3");
  });

  it("removes a workspace after asking, purging only when asked", async () => {
    const user = userEvent.setup();
    const { seen } = setup("/workspaces?ws=w1");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Remove" }));
    const ask = within(inspector).getByRole("region", { name: "Remove this workspace" });
    await user.click(within(ask).getByRole("checkbox", { name: /Also delete its notes/ }));
    await user.click(within(ask).getByRole("button", { name: "Remove and delete everything" }));
    expect(await screen.findByText("Removed payments.")).toBeTruthy();
    const del = seen.find((s) => s.method === "DELETE");
    expect([del?.url.pathname, del?.url.searchParams.get("purge")]).toEqual(["/api/v1/ws/w1", "true"]);
    const table = screen.getByRole("table", { name: "Workspaces" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
  });

  it("names files a purge left behind, and says when a running job kept the workspace open", async () => {
    const user = userEvent.setup();
    setup("/workspaces?ws=w1", { remove: "left" });
    let inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Remove" }));
    await user.click(within(inspector).getAllByRole("button", { name: "Remove" }).at(-1) as HTMLElement);
    expect(await screen.findByText(/These files could not be deleted: state\.db\./)).toBeTruthy();
    cleanup();
    setup("/workspaces?ws=w1", { remove: 409 });
    inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Remove" }));
    await user.click(within(inspector).getAllByRole("button", { name: "Remove" }).at(-1) as HTMLElement);
    expect((await within(inspector).findByRole("alert")).textContent).toBe("Could not remove it. a job did not stop");
  });
});

describe("Settings screen", () => {
  it("saves the folders to skip and the test time limit, and shows the build and editor commands", async () => {
    const user = userEvent.setup();
    const { seen } = setup("/settings");
    const skip = await screen.findByRole("textbox", { name: "Skip, one per line" });
    expect((skip as HTMLTextAreaElement).value).toBe("build/");
    await user.type(skip, "\n\nvendor/");
    // One filled Save on the view (design/system Button: primary at most once per view).
    expect(screen.getAllByRole("button", { name: "Save" }).map((b) => b.className.includes("cx-primary"))).toEqual([
      true,
      false,
    ]);
    await user.click(screen.getAllByRole("button", { name: "Save" })[0] as HTMLElement);
    expect(await screen.findByText("Saved. The workspace is being indexed again.")).toBeTruthy();
    expect(seen.find((s) => s.method === "PUT")?.body).toEqual({ skip: ["build/", "vendor/"] });
    const limit = screen.getByRole("spinbutton", { name: /Time limit for a test run/ });
    await user.clear(limit);
    await user.type(limit, "10");
    expect(screen.getByRole("alert").textContent).toMatch(/from 30 to 86,400/);
    expect(screen.getAllByRole("button", { name: "Save" })[1]?.hasAttribute("disabled")).toBe(true);
    await user.type(limit, "0");
    await user.click(screen.getAllByRole("button", { name: "Save" })[1] as HTMLElement);
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(seen.filter((s) => s.method === "PUT").at(-1)?.body).toEqual({ test_run_timeout_s: 100 });
    expect(screen.getByText(/^The default: C\+\+ code is built with CMake/).className).toBe(""); // words, not code
    expect(screen.getByText("codeithax build set -- CMD")).toBeTruthy();
    expect(screen.getByText("code --goto {path}:{line}")).toBeTruthy();
  });

  it("says no workspace is open only once the list has loaded empty", async () => {
    setup("/settings", { empty: true });
    expect(await screen.findByText("No workspace is open, so there are no workspace settings to set.")).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Skip, one per line" })).toBeNull();
  });

  it("says it is loading while the workspace list has not answered", async () => {
    setup("/settings", { listHangs: true });
    expect(await screen.findByText("Loading the workspace.")).toBeTruthy();
  });

  it("says when the workspace list could not load, not that none is open", async () => {
    setup("/settings", { listFails: true });
    expect(await screen.findByText("Could not load the workspaces, so their settings are not shown.")).toBeTruthy();
    expect(screen.queryByText(/No workspace is open/)).toBeNull();
  });

  it("says why a value was refused, and discards changes", async () => {
    const user = userEvent.setup();
    setup("/settings", { put: 400 });
    const skip = await screen.findByRole("textbox", { name: "Skip, one per line" });
    await user.type(skip, "\n!");
    await user.click(screen.getAllByRole("button", { name: "Save" })[0] as HTMLElement);
    expect((await screen.findByRole("alert")).textContent).toBe("Not saved: '!' is not a pattern");
    await user.click(screen.getAllByRole("button", { name: "Discard changes" })[0] as HTMLElement);
    expect((skip as HTMLTextAreaElement).value).toBe("build/");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("sets the theme", async () => {
    const user = userEvent.setup();
    setup("/settings");
    await user.click(await screen.findByRole("radio", { name: "Ink (dark)" }));
    expect(useTheme.getState().choice).toBe("ink");
    expect(document.documentElement.dataset.theme).toBe("ink");
  });
});

describe("workspace words", () => {
  it("says sizes, ages, modes, skip lines and build commands", () => {
    expect([bytes(900), bytes(2048), bytes(74 * 1024 * 1024), bytes(3 * 1024 ** 3)]).toEqual([
      "900 B",
      "2 KB",
      "74 MB",
      "3.0 GB",
    ]);
    const now = Date.parse("2026-12-12T12:00:00Z");
    expect(["2026-12-12T11:59:58Z", "2026-12-12T11:00:00Z", "2026-12-09T12:00:00Z"].map((t) => ago(t, now))).toEqual([
      "2 s ago",
      "1 h ago",
      "3 days ago",
    ]);
    expect(modeWords({ jedi: false, scip_at: null, pyright_at: null })).toBe("structural");
    expect(modeWords({ jedi: true, scip_at: "2026-12-12", pyright_at: null })).toBe("precise · Jedi, SCIP");
    expect(modeWords({ jedi: false, scip_at: null, pyright_at: "2026-12-12" })).toBe("precise · Pyright");
    expect(skipLines(" a/ \n\n b ")).toEqual(["a/", "b"]);
    expect(buildWords([])).toMatch(/^No build/);
    expect(buildWords(["make", "-j", "4"])).toBe("make -j 4");
  });
});
