import { createApiClient } from "@codeithax/api-client";
import { FALLBACKS, onDemand } from "@codeithax/ui-core/routes.tsx";
import { applyTheme, useLayout, useTheme } from "@codeithax/ui-core/theme.ts";
import { recentOf, TRAIL_KEPT, tailOf, useTrail } from "@codeithax/ui-core/trail.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Link,
  Outlet,
  type RouterHistory,
  RouterProvider,
} from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App.tsx";
import { pageTitle } from "./shell/Shell.tsx";

type Routes = Record<string, [number, unknown]>;

/** Every URL the app asked for in the current test. */
const asked: URL[] = [];

/** `held`: paths whose answer waits for its promise. */
function renderApp(routes: Routes, at: string | RouterHistory = "/", held: Record<string, Promise<void>> = {}) {
  asked.length = 0;
  const fetch = (async (req: Request) => {
    asked.push(new URL(req.url));
    await held[new URL(req.url).pathname];
    const [status, body] = routes[new URL(req.url).pathname] ?? [404, { status: 404 }];
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = typeof at === "string" ? createMemoryHistory({ initialEntries: [at] }) : at;
  const { unmount } = render(
    <QueryClientProvider client={client}>
      <App api={api} history={history} />
    </QueryClientProvider>,
  );
  return { client, history, unmount };
}

const SERVER: Routes = {
  "/api/v1/hello": [200, { version: "0.1.0", api_version: "1.0" }],
  "/api/v1/ws": [200, [{ id: "w1", name: "billing", root: "/src/billing", counts: {} }]],
};

afterEach(() => {
  cleanup();
  useTheme.getState().setChoice("system");
  useLayout.getState().setNav("side");
  useTrail.setState({ trails: {}, shown: {} });
  localStorage.clear();
  sessionStorage.clear();
});

describe("shell", () => {
  it("opens on the Explorer with the three panes", async () => {
    renderApp(SERVER);
    expect(await screen.findByRole("heading", { name: "Explorer" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Screens" })).toBeTruthy();
    // No inspector until a symbol is open: the search gets the width.
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
    expect(screen.getByRole("link", { name: "Explorer" }).getAttribute("aria-current")).toBe("page");
    expect(await screen.findByText("billing")).toBeTruthy();
    expect(await screen.findByText("Server 0.1.0")).toBeTruthy();
  });

  it("groups the screens, with the project's upkeep folded until opened or shown", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    for (const [group, links] of [
      ["Explore", ["Explorer", "Find code", "Overview", "Flows"]],
      ["Check", ["Tests", "Changes", "Errors"]],
    ] as const) {
      const section = within(nav).getByRole("group", { name: group });
      expect(
        within(section)
          .getAllByRole("link")
          .map((a) => a.textContent),
      ).toEqual(links);
    }
    // What the person kept is folded too, on its own; its screens are a press away.
    const keep = within(nav).getByRole("button", { name: /^Keep/ });
    expect(within(nav).queryByRole("link", { name: "Notes" })).toBeNull();
    await user.click(keep);
    expect(
      within(within(nav).getByRole("group", { name: /^Keep/ }))
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Notes", "Bookmarks"]);
    const fold = within(nav).getByRole("button", { name: /^Project/ });
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(within(nav).queryByRole("link", { name: "Settings" })).toBeNull();
    await user.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    await user.click(within(nav).getByRole("link", { name: "Settings" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Settings" })).toBeTruthy();
    // Kept in the browser: the next window opens it too.
    expect(localStorage.getItem("codeithax.projectGroupOpen")).toBe("1");
    await user.click(fold); // its screen is shown: it stays open
    expect(within(nav).getByRole("link", { name: "Settings" })).toBeTruthy();
  });

  it("hides the screens list from the top bar and shows it again, kept in the browser", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    const hide = screen.getByRole("button", { name: "Hide screens" });
    expect(hide.getAttribute("aria-controls")).toBe(nav.id);
    expect(hide.getAttribute("aria-expanded")).toBe("true");
    await user.click(hide);
    expect(nav.hidden).toBe(true);
    expect(screen.queryByRole("navigation", { name: "Screens" })).toBeNull();
    expect(nav.closest(".cx-shell")?.classList.contains("cx-nav-hidden")).toBe(true);
    expect(localStorage.getItem("codeithax.navOpen")).toBe("0");
    cleanup();
    renderApp(SERVER);
    const show = await screen.findByRole("button", { name: "Show screens" });
    expect(show.getAttribute("aria-expanded")).toBe("false");
    await user.click(show);
    expect(screen.getByRole("navigation", { name: "Screens" })).toBeTruthy();
    expect(localStorage.getItem("codeithax.navOpen")).toBeNull();
  });

  it("sets the rail's width by its edge, kept in the browser, and has no edge without a rail", async () => {
    const user = userEvent.setup();
    const width = () => document.documentElement.style.getPropertyValue("--nav-width");
    try {
      renderApp(SERVER);
      const edge = await screen.findByRole("separator", { name: "Screens width" });
      expect(document.getElementById(edge.getAttribute("aria-controls") ?? "")).toBe(
        screen.getByRole("navigation", { name: "Screens" }),
      );
      edge.focus();
      await user.keyboard("{ArrowRight}");
      expect(width()).toBe("280px");
      cleanup();
      renderApp(SERVER);
      const again = await screen.findByRole("separator", { name: "Screens width" });
      expect(again.getAttribute("aria-valuenow")).toBe("280");
      expect(width()).toBe("280px");
      await user.click(screen.getByRole("button", { name: "Hide screens" }));
      expect(screen.queryByRole("separator", { name: "Screens width" })).toBeNull();
      await user.click(screen.getByRole("button", { name: "Show screens" }));
      expect(screen.getByRole("separator", { name: "Screens width" }).getAttribute("aria-valuenow")).toBe("280");
      act(() => useLayout.getState().setNav("top"));
      expect(screen.queryByRole("separator", { name: "Screens width" })).toBeNull();
    } finally {
      act(() => useLayout.getState().setNav("side"));
      localStorage.clear();
      document.documentElement.style.removeProperty("--nav-width");
    }
  });

  it("turns motion off from Settings, kept in the browser (NFR-16)", async () => {
    const user = userEvent.setup();
    renderApp(SERVER, "/settings");
    const box = await screen.findByRole("checkbox", { name: "Reduce motion" });
    await user.click(box);
    expect(document.documentElement.dataset.motion).toBe("off");
    expect(JSON.parse(localStorage.getItem("codeithax.motion") ?? "{}").state.reduced).toBe(true);
    await user.click(box);
    expect(document.documentElement.dataset.motion).toBeUndefined();
  });

  it("lists the screens in a menu bar at the top when Settings says so, and back in the rail", async () => {
    const user = userEvent.setup();
    renderApp({ ...SERVER, "/api/v1/ws/w1/notes": [200, { items: [], total: 18 }] }, "/settings");
    await user.click(await screen.findByRole("radio", { name: "In a menu bar at the top" }));
    const bar = screen.getByRole("navigation", { name: "Screens" });
    expect(bar.classList.contains("cx-menubar")).toBe(true);
    expect(bar.closest(".cx-shell")?.classList.contains("cx-nav-top")).toBe(true);
    // No rail to fold, so no fold button in the top bar.
    expect(screen.queryByRole("button", { name: /screens$/ })).toBeNull();
    expect(
      within(within(bar).getByRole("group", { name: "Check" }))
        .getAllByRole("link")
        .map((a) => a.textContent),
    ).toEqual(["Tests", "Changes", "Errors"]);
    // What the person kept stands open here, with its count: the bar has the room the rail has not.
    expect(within(within(bar).getByRole("group", { name: "Keep" })).getAllByRole("link")).toHaveLength(2);
    const count = await within(bar).findByTitle("18 open notes");
    expect(count.closest("a")).toBe(within(bar).getByRole("link", { name: /^Notes/ }));
    // The upkeep screens are a menu that names the one shown.
    const project = within(bar).getByRole("button", { name: /^Project: Settings/ });
    expect(project.getAttribute("aria-current")).toBe("page");
    await user.click(project);
    await user.click(await screen.findByRole("menuitem", { name: "Jobs" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Jobs" })).toBeTruthy();
    await user.click(within(bar).getByRole("link", { name: "Explorer" }));
    expect(await screen.findByRole("heading", { name: "Explorer" })).toBeTruthy();
    expect(JSON.parse(localStorage.getItem("codeithax.layout") ?? "{}").state.nav).toBe("top");
    // The palette puts it back in the rail.
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("rail on the left");
    await user.click(within(dialog).getByRole("menuitem", { name: "List the screens in a rail on the left" }));
    await waitFor(() =>
      expect(screen.getByRole("navigation", { name: "Screens" }).classList.contains("cx-nav")).toBe(true),
    );
  });

  it("opens the folded group while one of its screens is shown", async () => {
    renderApp(SERVER, "/jobs");
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    expect(within(nav).getByRole("link", { name: "Jobs" }).getAttribute("aria-current")).toBe("page");
    expect(
      within(nav)
        .getByRole("button", { name: /^Project/ })
        .getAttribute("aria-expanded"),
    ).toBe("true");
  });

  it("serves deep links", async () => {
    renderApp(SERVER, "/index-status");
    expect(await screen.findByRole("heading", { name: "Index status" })).toBeTruthy();
  });

  it("says how to open a workspace when none is open", async () => {
    renderApp({ ...SERVER, "/api/v1/ws": [200, []] });
    expect(await screen.findByText(/No workspace open\. Run/)).toBeTruthy();
  });

  it("explains how to sign in on 401", async () => {
    renderApp({ "/api/v1/hello": [401, { title: "Unauthorized", status: 401 }] });
    expect(await screen.findByText(/Not signed in/)).toBeTruthy();
  });

  it("runs commands from the palette with the keyboard", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("ink");
    expect(
      within(dialog)
        .getAllByRole("menuitem")
        .map((m) => m.textContent),
    ).toEqual(["Use the Ink theme (dark)"]);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(document.documentElement.dataset.theme).toBe("ink");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("navigates from the palette", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.click(screen.getByRole("button", { name: /Go to a function, file or command/ }));
    await user.keyboard("index status");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(await screen.findByRole("heading", { name: "Index status" })).toBeTruthy();
  });

  const hit = (id: string, kind: string, qualname: string, path: string) => ({
    id,
    kind,
    name: qualname,
    qualname,
    path,
    lang: "python",
    start_line: 1,
    end_line: 9,
    signature: null,
    docstring: null,
    parent_id: null,
    is_test: false,
  });
  const SEARCH: Routes = {
    ...SERVER,
    "/api/v1/ws/w1/symbols": [
      200,
      {
        items: [
          hit("py:billing/invoice.py::compute_total", "function", "compute_total", "billing/invoice.py"),
          hit("py:billing/compute.py", "module", "billing.compute", "billing/compute.py"),
        ],
        limit: 16,
        offset: 0,
        kind: [],
        lang: [],
      },
    ],
    "/api/v1/ws/w1/files/search": [
      200,
      {
        items: [
          { path: "compute/run.py", lang: "py", symbol_id: "py:compute/run.py" },
          { path: "billing/compute.py", lang: "py", symbol_id: "py:billing/compute.py" },
        ],
      },
    ],
    "/api/v1/ws/w1/symbol": [
      200,
      {
        ...hit("py:billing/invoice.py::compute_total", "function", "compute_total", "billing/invoice.py"),
        children: [],
        callers: [],
        callees: [],
      },
    ],
  };
  const groups = (dialog: HTMLElement) =>
    within(dialog)
      .queryAllByRole("group")
      .map((g) => [
        g.getAttribute("aria-label") ?? g.querySelector("header")?.textContent,
        within(g)
          .getAllByRole("menuitem")
          .map((m) => m.querySelector(".cx-palette-label")?.textContent),
      ]);

  it("finds symbols, commands and files in groups", async () => {
    const user = userEvent.setup();
    renderApp(SEARCH);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("comp");
    await within(dialog).findByText("compute_total");
    expect(groups(dialog)).toEqual([
      ["Functions and classes", ["compute_total"]],
      // By path, as the server ranks them; the module both searches find is there once.
      ["Files", ["compute/run.py", "billing/compute.py"]],
    ]);
    expect(within(dialog).getByText("billing/invoice.py · function")).toBeTruthy();
    await user.click(within(dialog).getByText("compute_total"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(await screen.findByRole("heading", { name: "compute_total" })).toBeTruthy();
  });

  it("opens a file found by its path, and keeps a module that only its name finds", async () => {
    const user = userEvent.setup();
    renderApp({
      ...SEARCH,
      "/api/v1/ws/w1/files/search": [200, { items: [{ path: "a/run.py", lang: "py", symbol_id: "py:a/run.py" }] }],
    });
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("a/run.py");
    const file = await within(dialog).findByText("a/run.py");
    expect(file.closest('[role="menuitem"]')?.textContent).toContain("Python");
    expect(groups(dialog).at(-1)).toEqual(["Files", ["a/run.py", "billing/compute.py"]]);
    expect(
      asked
        .filter((u) => u.pathname.endsWith("/files/search"))
        .at(-1)
        ?.searchParams.get("q"),
    ).toBe("a/run.py");
    await user.click(within(dialog).getByText("a/run.py"));
    // As a click on it in Files does.
    await waitFor(() => expect(document.title).toBe("run.py · Explorer · Code-Ithax"));
  });

  it("drops a result once the query no longer asks for it, and says when searching fails", async () => {
    const user = userEvent.setup();
    renderApp(SEARCH);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("comp");
    await within(dialog).findByText("compute_total");
    await user.keyboard("x");
    // The hits for "comp" go at once; the new search answers with the same stub.
    expect(within(dialog).queryByText("compute_total")).toBeNull();
    expect(within(dialog).getByText("Searching.")).toBeTruthy();
    await within(dialog).findByText("compute_total");
  });

  it("says a failed search leaves the commands", async () => {
    const user = userEvent.setup();
    renderApp({ ...SERVER, "/api/v1/ws/w1/symbols": [500, { title: "boom", status: 500 }] });
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("zzz");
    expect(await within(dialog).findByText("Could not search the project. Commands still work.")).toBeTruthy();
  });

  const FAILED: [number, unknown] = [500, { title: "boom", status: 500 }];

  it("says when only the file search failed", async () => {
    const user = userEvent.setup();
    renderApp({
      ...SERVER,
      "/api/v1/ws/w1/symbols": [200, { items: [], total: 0 }],
      "/api/v1/ws/w1/files/search": FAILED,
    });
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("zzz");
    expect(await within(dialog).findByText("Could not search the project. Commands still work.")).toBeTruthy();
  });

  it("says that files are missing beside the symbols it found when the file search failed", async () => {
    const user = userEvent.setup();
    renderApp({ ...SEARCH, "/api/v1/ws/w1/files/search": FAILED });
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("compute");
    expect((await within(dialog).findByRole("status")).textContent).toBe(
      "Could not search the project’s files, so they are missing here.",
    );
  });

  it("finds only commands with no workspace open", async () => {
    const user = userEvent.setup();
    renderApp({ ...SERVER, "/api/v1/ws": [200, []] });
    await screen.findByText(/No workspace open/);
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("zzz");
    expect(await within(dialog).findByText("No workspace is open, so only commands are found.")).toBeTruthy();
  });

  it("keeps to symbols after # and to commands after >", async () => {
    const user = userEvent.setup();
    renderApp(SEARCH);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard(">go to i");
    expect(groups(dialog)).toEqual([["Commands", ["Go to Impact", "Go to Index status"]]]);
    await user.clear(within(dialog).getByRole("searchbox"));
    await user.keyboard("#go");
    await within(dialog).findByText("compute_total");
    expect(groups(dialog).map(([g]) => g)).toEqual(["Functions and classes", "Files"]);
  });
});

describe("shell chrome", () => {
  const CHROME: Routes = {
    ...SERVER,
    "/api/v1/ws/w1/errors": [200, { items: [], total: 3 }],
    "/api/v1/ws/w1/tests": [200, { items: [], total: 412, offset: 0 }],
    "/api/v1/ws/w1/notes": [200, { items: [], total: 18 }],
    "/api/v1/ws/w1/bookmarks": [
      200,
      {
        items: [
          {
            id: "b1",
            category: null,
            comment: null,
            created_at: "",
            updated_at: "",
            anchor_symbol: "py:billing/tax.py:TAX_RATES",
            anchor_state: "attached",
          },
        ],
        total: 1,
        categories: [],
      },
    ],
    "/api/v1/ws/w1/symbol": [
      200,
      {
        id: "py:billing/invoice.py:compute_total",
        kind: "function",
        name: "compute_total",
        qualname: "compute_total",
        path: "billing/invoice.py",
        lang: "python",
        start_line: 1,
        end_line: 9,
        signature: null,
        docstring: null,
        parent_id: null,
        is_test: false,
        children: [],
        callers: [],
        callees: [],
      },
    ],
  };

  it("counts errors and tests in the rail, leaving out a zero", async () => {
    renderApp(CHROME);
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    expect((await within(nav).findByTitle("3 traced errors")).textContent).toBe("3");
    expect((await within(nav).findByTitle("412 tests found")).textContent).toBe("412");
    expect((await within(nav).findByTitle("18 open notes")).textContent).toBe("18");
    const notes = asked.filter((u) => u.pathname === "/api/v1/ws/w1/notes");
    // Only the total: limit=0 sends no notes.
    expect(notes.map((u) => `${u.searchParams.get("status")} ${u.searchParams.get("limit")}`)).toContain("open 0");
    expect(within(nav).getByRole("link", { name: "Overview" }).textContent).toBe("Overview");
    const marks = within(nav).getByRole("region", { name: "Bookmarks" });
    expect(within(marks).getByRole("link", { name: "TAX_RATES" })).toBeTruthy();
  });

  it("names no symbol in the location when the inspector finds it gone", async () => {
    useTrail.setState({
      trails: { w1: [{ id: "py:billing/old.py:gone", name: "gone", path: "billing/old.py" }] },
    });
    renderApp(
      { ...CHROME, "/api/v1/ws/w1/symbol": [404, { title: "Not found", status: 404 }] },
      "/explorer?symbol=py%3Abilling%2Fold.py%3Agone",
    );
    expect(await screen.findByText("This is not in the project any more. Search again.")).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Location" }).textContent).toBe("billing/Explorer");
  });

  it("names the page in the tab: the open symbol, then the screen", async () => {
    const user = userEvent.setup();
    renderApp(CHROME, "/explorer?symbol=py%3Abilling%2Finvoice.py%3Acompute_total");
    await waitFor(() => expect(document.title).toBe("compute_total · Explorer · Code-Ithax"));
    await user.click(await screen.findByRole("link", { name: /^Tests/ }));
    await waitFor(() => expect(document.title).toBe("Tests · Code-Ithax"));
    expect(pageTitle("/read", "py:a.py:K.run")).toBe("K.run · Reading · Code-Ithax");
    expect(pageTitle("/", undefined)).toBe("Code-Ithax");
  });

  it("goes past the screens and files to the content with the first Tab stop", async () => {
    const user = userEvent.setup();
    renderApp(CHROME, "/tests");
    await screen.findByRole("heading", { level: 1, name: "Tests" });
    await user.tab();
    const skip = screen.getByRole("button", { name: "Skip to content" });
    expect(document.activeElement).toBe(skip);
    await user.keyboard("{Enter}");
    expect(document.activeElement).toBe(screen.getByRole("main"));
  });

  it("names the F and R keys only while a symbol is open", async () => {
    renderApp(CHROME, "/explorer");
    await screen.findByText("Server 0.1.0");
    const status = screen.getByRole("contentinfo");
    expect(within(status).queryByText("Filters")).toBeNull();
    expect(within(status).queryByText("Reading mode")).toBeNull();
  });

  it("lists Summaries under Project and names it in the location", async () => {
    renderApp(CHROME, "/summaries");
    const project = await screen.findByRole("group", { name: /^Project/ });
    expect(within(project).getByRole("link", { name: "Summaries" }).getAttribute("aria-current")).toBe("page");
    await waitFor(() =>
      expect(screen.getByRole("navigation", { name: "Location" }).textContent).toBe("billing/Summaries"),
    );
  });

  it.each([
    ["/tests", "Tests"],
    ["/changes", "Changes"],
    ["/notes", "Notes"],
    ["/bookmarks", "Bookmarks"],
    ["/errors", "Errors"],
    ["/jobs", "Jobs"],
    ["/summaries", "Summaries"],
    ["/workspaces", "Workspaces"],
  ])("gives the inspector's room to the list on %s while nothing is selected", async (path, title) => {
    renderApp(CHROME, path);
    await screen.findByRole("heading", { level: 1, name: title });
    expect((await screen.findAllByText("billing")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull();
  });

  it("asks for no workspace's notes before the workspaces are known", async () => {
    let answer = () => {};
    renderApp(CHROME, "/overview", {
      "/api/v1/ws": new Promise((resolve) => {
        answer = resolve;
      }),
    });
    await screen.findByRole("heading", { level: 1, name: "Overview" });
    expect(asked.filter((u) => u.pathname.endsWith("/notes"))).toEqual([]);
    answer();
    await waitFor(() => expect(asked.some((u) => u.pathname === "/api/v1/ws/w1/notes")).toBe(true));
    expect(asked.filter((u) => u.pathname === "/api/v1/ws//notes")).toEqual([]);
  });

  it("leaves a zero count out", async () => {
    renderApp({ ...CHROME, "/api/v1/ws/w1/notes": [200, { items: [], total: 0 }] });
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    await within(nav).findByTitle("3 traced errors");
    await waitFor(() => expect(asked.some((u) => u.pathname === "/api/v1/ws/w1/notes")).toBe(true));
    await userEvent.click(within(nav).getByRole("button", { name: /^Keep/ }));
    expect(within(nav).getByRole("link", { name: "Notes" }).textContent).toBe("Notes");
  });

  it("shows where the open symbol is, its trail and recent symbols, and goes back and forward", async () => {
    const user = userEvent.setup();
    useTrail.setState({
      trails: { w1: [{ id: "py:billing/api.py:checkout_view", name: "checkout_view", path: "billing/api.py" }] },
    });
    renderApp(CHROME, "/explorer?symbol=py%3Abilling%2Finvoice.py%3Acompute_total");
    const location = await screen.findByRole("navigation", { name: "Location" });
    await waitFor(() => expect(location.textContent).toBe("billing/billing/invoice.py/compute_total"));
    const trail = screen.getByRole("navigation", { name: "Trail" });
    expect(trail.textContent).toBe("Trail: checkout_view › compute_total");
    const recent = screen.getByRole("region", { name: "Recent" });
    expect(
      within(recent)
        .getAllByRole("link")
        .map((l) => l.textContent),
    ).toEqual(["compute_total", "checkout_view"]);
    // A deep link has nothing of the app's to go back to.
    const forward = screen.getByRole("button", { name: "Forward" }) as HTMLButtonElement;
    expect((screen.getByRole("button", { name: "Back" }) as HTMLButtonElement).disabled).toBe(true);
    expect(forward.disabled).toBe(true);
    const status = screen.getByRole("contentinfo");
    expect(within(status).getByText("Filters")).toBeTruthy();
    await user.click(screen.getByRole("link", { name: /^Tests/ }));
    await waitFor(() => expect(location.textContent).toBe("billing/Tests"));
    // F moves to the filter bar on the Explorer only, so the hint goes elsewhere.
    expect(within(status).queryByText("Filters")).toBeNull();
    expect((screen.getByRole("button", { name: "Back" }) as HTMLButtonElement).disabled).toBe(false);
    expect(forward.disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => expect(location.textContent).toBe("billing/billing/invoice.py/compute_total"));
    expect(forward.disabled).toBe(false);
    await user.click(forward);
    await waitFor(() => expect(location.textContent).toBe("billing/Tests"));
    expect(forward.disabled).toBe(true);
    // A new page from the middle drops the steps after it.
    await user.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => expect(forward.disabled).toBe(false));
    await user.click(screen.getByRole("link", { name: "Changes" }));
    await waitFor(() => expect(location.textContent).toBe("billing/Changes"));
    expect(forward.disabled).toBe(true);
  });

  it("keeps Forward over a reload, and starts afresh at an address typed in the same tab", async () => {
    const user = userEvent.setup();
    const forward = async () => (await screen.findByRole("button", { name: "Forward" })) as HTMLButtonElement;
    const { history, unmount } = renderApp(CHROME, "/tests");
    await user.click(await screen.findByRole("link", { name: "Changes" }));
    await user.click(screen.getByRole("button", { name: "Back" }));
    const now = await forward();
    await waitFor(() => expect(now.disabled).toBe(false));
    unmount();
    const reloaded = renderApp(CHROME, history);
    expect((await forward()).disabled).toBe(false);
    reloaded.unmount();
    renderApp(CHROME, "/tests");
    expect((await forward()).disabled).toBe(true);
  });

  it("says an address has no screen, with the way back in", async () => {
    const user = userEvent.setup();
    renderApp(CHROME, "/nowhere");
    expect(await screen.findByRole("heading", { level: 1, name: "Page not found" })).toBeTruthy();
    expect(screen.getByRole("main").textContent).toContain("There is no screen at /nowhere.");
    expect(document.title).toBe("Page not found · Code-Ithax");
    await user.click(screen.getByRole("link", { name: "Go to the Explorer" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Explorer" })).toBeTruthy();
  });

  it("keeps the app around a screen that failed, says why, and draws it on another try", async () => {
    const user = userEvent.setup();
    vi.spyOn(console, "error").mockImplementation(() => {}); // React reports what the error page caught
    // A workspace with no counts: the Workspaces screen reads them and fails, as on a broken answer.
    const routes: Routes = { ...CHROME, "/api/v1/ws": [200, [{ id: "w1", name: "billing", root: "/src/billing" }]] };
    const { client } = renderApp(routes, "/workspaces");
    expect(await screen.findByRole("heading", { level: 1, name: "This screen could not be shown" })).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toMatch(/^Something went wrong/);
    expect(screen.getByRole("navigation", { name: "Screens" })).toBeTruthy();
    routes["/api/v1/ws"] = [200, []];
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Workspaces" })).toBeTruthy();
    vi.restoreAllMocks();
  });

  // Chromium's words, and WebKit's for the index page sent in place of a file.
  it.each([
    "Failed to fetch dynamically imported module: http://127.0.0.1:1/assets/Notes-x.js",
    "'text/html' is not a valid JavaScript MIME type.",
  ])("keeps the app and asks for a reload, not another try, when a screen's code is not there: %s", async (said) => {
    const root = createRootRoute({
      component: () => (
        <>
          <Link to="/notes">Notes</Link>
          <Outlet />
        </>
      ),
    });
    const notes = createRoute({
      getParentRoute: () => root,
      path: "/notes",
      component: onDemand(() => Promise.reject<{ Notes: () => null }>(new TypeError(said)), "Notes"),
    });
    const router = createRouter({
      routeTree: root.addChildren([notes]),
      history: createMemoryHistory({ initialEntries: ["/"] }),
      ...FALLBACKS,
    });
    render(<RouterProvider router={router as never} />);
    await userEvent.setup().click(await screen.findByRole("link", { name: "Notes" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/^Its code could not be loaded/);
    expect(screen.getByRole("link", { name: "Notes" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByRole("button", { name: "Reload the page" })).toBeTruthy();
    // The router notes here that it reloaded the page by itself.
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith("tanstack_router_reload"))).toEqual([]);
  });
});

describe("theme", () => {
  it("restores the saved choice on load", async () => {
    localStorage.setItem("codeithax.theme", JSON.stringify({ state: { choice: "paper" }, version: 0 }));
    await useTheme.persist.rehydrate();
    expect(useTheme.getState().choice).toBe("paper");
    expect(document.documentElement.dataset.theme).toBe("paper");
  });

  it("sets or clears data-theme", () => {
    const el = document.createElement("html");
    applyTheme("paper", el);
    expect(el.dataset.theme).toBe("paper");
    applyTheme("system", el);
    expect(el.dataset.theme).toBeUndefined();
  });
});

describe("trail", () => {
  const v = (id: string) => ({ id, name: id, path: "a.py" });
  it("keeps repeats in order but not the same symbol twice in a row, and lists recent ones once", () => {
    const { visit } = useTrail.getState();
    for (const id of ["a", "b", "b", "a", "c"]) visit("w1", v(id));
    const trail = useTrail.getState().trails.w1 ?? [];
    expect(trail.map((x) => x.id)).toEqual(["a", "b", "a", "c"]);
    expect(recentOf(trail, 5).map((x) => x.id)).toEqual(["c", "a", "b"]);
    expect(recentOf(trail, 2).map((x) => x.id)).toEqual(["c", "a"]);
    expect(tailOf(trail, 3).map((x) => x.id)).toEqual(["b", "a", "c"]);
  });

  it("keeps the last TRAIL_KEPT steps per workspace", () => {
    const { visit } = useTrail.getState();
    for (let i = 0; i < TRAIL_KEPT + 5; i++) visit("w1", v(`s${i}`));
    visit("w2", v("other"));
    const { trails } = useTrail.getState();
    expect(trails.w1?.length).toBe(TRAIL_KEPT);
    expect(trails.w1?.[0]?.id).toBe("s5");
    expect(trails.w2?.map((x) => x.id)).toEqual(["other"]);
  });
});
