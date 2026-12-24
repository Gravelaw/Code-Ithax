import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { options } from "./explorer/filterBar.ts";

const AREA = "py:app/a.py:Shape.area";
type Saved = { id: string; name: string; screen: string; state: Record<string, unknown> };

/** A server that keeps saved views in memory; the rest of the project is one folder, its file and one method. */
function setup(at: string, views: Saved[] = [], skipped = 0) {
  const asked: URL[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    asked.push(url);
    const json = (status: number, body?: unknown) =>
      new Response(body === undefined ? null : JSON.stringify(body), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname.replace("/api/v1/ws/w1/", "");
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]);
    if (p === "views" && req.method === "GET") return json(200, { items: views, skipped });
    if (p === "views") {
      const body = (await req.json()) as Omit<Saved, "id"> & { replace: boolean };
      const id = body.name.toLowerCase().replaceAll(" ", "-");
      const i = views.findIndex((v) => v.id === id);
      if (body.name === "Refused") return json(400, { status: 400, detail: ".codeithax/views is a link" });
      if (i >= 0 && !body.replace) return json(409, { status: 409, detail: "there is a view already" });
      const view = { id, name: body.name, screen: body.screen, state: body.state };
      views.splice(i >= 0 ? i : views.length, i >= 0 ? 1 : 0, view);
      return json(201, view);
    }
    if (p === "views/stuck") return json(400, { status: 400, detail: "the file is locked" });
    if (p.startsWith("views/")) {
      views.splice(
        views.findIndex((v) => `views/${v.id}` === p),
        1,
      );
      return json(204);
    }
    if (p === "graph/modules" && url.searchParams.get("level") === "cluster") {
      const c = { id: "cluster:c1", name: "shapes", folder: "", files: 2, symbols: 4, external_in: 0, external_out: 0 };
      return json(200, { path_prefix: "", level: "cluster", nodes: [c], edges: [], truncated: false });
    }
    if (p === "graph/modules") {
      const file = url.searchParams.get("level") === "file";
      const n = (id: string) => ({ id, files: 1, symbols: 2, external_in: 0, external_out: 0 });
      const nodes = file ? [n("app/a.py"), n("app/b.py")] : [n("app"), n("tests")];
      return json(200, { path_prefix: "", level: file ? "file" : "folder", nodes, edges: [], truncated: false });
    }
    if (p === "files") return json(200, [{ path: "app/a.py", lang: "py", is_test_file: false }]);
    return json(404, { status: 404 });
  }) as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [at] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { asked, history, views };
}

const EXPLORER = {
  symbol: AREA,
  zoom: "project",
  mode: "split",
  kinds: ["calls", "from-a-later-version"],
  min_confidence: "high",
  symbols: ["function", "method"],
  hide_langs: ["js"],
  disputed: true,
  tests: ["passing", "failing", "not_run", "untested"],
};
const OVERVIEW = {
  prefix: "app",
  level: "file",
  direct: true,
  min_confidence: "medium",
  table: false,
  hidden: ["app/b.py"],
  overlay: "unused",
};

const openPanel = async (user: ReturnType<typeof userEvent.setup>) => {
  // Straight on a screen without a toolbar, behind Options on the Explorer's.
  await screen.findAllByRole("button", { name: /^(Saved views|Options)/ });
  if (!screen.queryByRole("button", { name: /^Saved views/ })) await options(user);
  await user.click(await screen.findByRole("button", { name: /^Saved views/ }));
  return screen.findByRole("region", { name: "Saved views" });
};

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("Saved views (VIEW-09)", () => {
  it("saves what the Overview shows under a name, and replaces it when the name is taken", async () => {
    const user = userEvent.setup();
    const { views } = setup("/overview");
    await user.click(await screen.findByRole("button", { name: "Hide tests" }));
    const panel = await openPanel(user);
    await within(panel).findByText("No view is saved in this project yet.");
    const save = within(panel).getByRole("button", { name: "Save this view" });
    expect(save.hasAttribute("disabled")).toBe(true);
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), " No  tests ");
    await user.click(save);
    expect(await within(panel).findByText("Saved “No tests”.")).toBeTruthy();
    const state = {
      prefix: "",
      level: "folder",
      direct: false,
      min_confidence: "low",
      table: false,
      hidden: ["tests"],
      overlay: "none",
    };
    expect(views).toEqual([{ id: "no-tests", name: "No tests", screen: "overview", state }]);
    // The same name again, in other letters: the button says that it replaces.
    await user.click(screen.getByRole("button", { name: "Hide app" }));
    await within(panel).findByRole("button", { name: /^No tests/ });
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "no tests");
    await user.click(within(panel).getByRole("button", { name: "Replace saved view" }));
    await waitFor(() => expect(views.map((v) => v.state.hidden)).toEqual([["tests", "app"]]));
  });

  it("opens an Overview view from the Explorer: its folder, confidence and hidden boxes", async () => {
    const user = userEvent.setup();
    const { asked, history } = setup("/explorer", [{ id: "o", name: "App", screen: "overview", state: OVERVIEW }]);
    const panel = await openPanel(user);
    expect(within(panel).getByText("Open a function or class to save what the Explorer shows.")).toBeTruthy();
    await user.click(await within(panel).findByRole("button", { name: "App Overview" }));
    await waitFor(() => expect(history.location.pathname).toBe("/overview"));
    expect(await screen.findByRole("button", { name: "Hide a.py" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Hide b.py" })).toBeNull();
    const q = asked.filter((u) => u.pathname.endsWith("/graph/modules")).at(-1)?.searchParams;
    expect([q?.get("prefix"), q?.get("level"), q?.get("min_confidence")]).toEqual(["app", "file", "medium"]);
    expect(q?.get("overlay")).toBe("unused");
  });

  it("opens an Explorer view with its symbol, zoom, layout and filters, again after they were changed", async () => {
    const user = userEvent.setup();
    const { history, views } = setup("/overview", [{ id: "e", name: "Area", screen: "explorer", state: EXPLORER }]);
    await user.click(await within(await openPanel(user)).findByRole("button", { name: "Area Explorer" }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("symbol")).toBe(AREA));
    const pressed = (name: string) => screen.getByRole("radio", { name }).getAttribute("aria-checked");
    await waitFor(() => expect([pressed("Split"), pressed("Project")]).toEqual(["true", "true"]));
    expect(screen.getByRole("button", { name: /^Filters · 4 on/ })).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "File" }));
    expect(pressed("Project")).toBe("false");
    const panel = await openPanel(user);
    await user.click(await within(panel).findByRole("button", { name: "Area Explorer" }));
    await waitFor(() => expect(pressed("Project")).toBe("true"));
    // Saved again as it is shown: what this version does not know is left out.
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "Copy");
    await user.click(within(panel).getByRole("button", { name: "Save this view" }));
    await waitFor(() => expect(views[1]?.state).toEqual({ ...EXPLORER, kinds: ["calls"] }));
  });

  it("opens a view whose filters this version does not offer with that filter off, as its bar says", async () => {
    const user = userEvent.setup();
    const state = {
      ...EXPLORER,
      min_confidence: "low",
      kinds: ["contains"],
      symbols: ["galaxy"],
      tests: [],
      hide_langs: [],
    };
    setup("/overview", [{ id: "e", name: "Area", screen: "explorer", state }]);
    await user.click(await within(await openPanel(user)).findByRole("button", { name: "Area Explorer" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: "Split" }).getAttribute("aria-checked")).toBe("true"));
    expect(screen.getByRole("button", { name: /^Filters/ }).textContent).not.toMatch(/ on/);
  });

  it("deletes a view on a second press, counts files it cannot read, and shows a refused save", async () => {
    const user = userEvent.setup();
    const { views } = setup("/overview", [{ id: "o", name: "App", screen: "overview", state: OVERVIEW }], 2);
    const panel = await openPanel(user);
    expect(await within(panel).findByText(/^2 files are not shown/)).toBeTruthy();
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "Refused");
    await user.click(within(panel).getByRole("button", { name: "Save this view" }));
    expect(await within(panel).findByText(/Could not save the view\..*is a link/)).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Delete App" }));
    expect(views).toHaveLength(1);
    await user.click(within(panel).getByRole("button", { name: /^Delete App for everyone/ }));
    await waitFor(() => expect(within(panel).queryByRole("button", { name: "App Overview" })).toBeNull());
    expect(views).toEqual([]);
  });

  it("tells of the last change only, so a save after a failed delete says Saved, and a delete clears it", async () => {
    const user = userEvent.setup();
    setup("/overview", [{ id: "stuck", name: "App", screen: "overview", state: OVERVIEW }]);
    const panel = await openPanel(user);
    await user.click(await within(panel).findByRole("button", { name: "Delete App" }));
    await user.click(within(panel).getByRole("button", { name: /^Delete App for everyone/ }));
    expect(await within(panel).findByText(/Could not delete the view/)).toBeTruthy();
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "New");
    await user.click(within(panel).getByRole("button", { name: "Save this view" }));
    expect(await within(panel).findByText("Saved “New”.")).toBeTruthy();
    expect(within(panel).queryByText(/Could not delete/)).toBeNull();
    await user.click(await within(panel).findByRole("button", { name: "Delete New" }));
    await user.click(within(panel).getByRole("button", { name: /^Delete New for everyone/ }));
    await waitFor(() => expect(within(panel).queryByRole("button", { name: "New Overview" })).toBeNull());
    expect(within(panel).queryByText(/Saved “New”/)).toBeNull();
  });

  it("moves focus to the next view after a delete, says it, and asks again once the panel was closed", async () => {
    const user = userEvent.setup();
    const view = (id: string) => ({ id, name: id.toUpperCase(), screen: "overview", state: OVERVIEW });
    setup("/overview", [view("a"), view("b"), view("c")]);
    const panel = await openPanel(user);
    const press = async (name: RegExp | string) => user.click(await screen.findByRole("button", { name }));
    const focused = () => document.activeElement?.getAttribute("aria-label");
    await press("Delete B");
    await press(/^Saved views/);
    await press(/^Saved views/);
    await press("Delete B"); // the first press again: the armed one is forgotten
    await press(/^Delete B for everyone/);
    await waitFor(() => expect(focused()).toBe("Delete C"));
    expect(screen.getByText("Deleted “B”.")).toBeTruthy();
    await press("Delete C");
    await press(/^Delete C for everyone/);
    await waitFor(() => expect(focused()).toBe("Delete A"));
    await press("Delete A");
    await press(/^Delete A for everyone/);
    await waitFor(() => expect(focused()).toBe("Saved views"));
    expect(panel.isConnected).toBe(false);
  });

  it("leaves clusters hidden here as they are: none is saved, and opening a view brings none back", async () => {
    const user = userEvent.setup();
    const { views } = setup("/overview");
    await user.click(await screen.findByRole("radio", { name: "Clusters" }));
    await user.click(await screen.findByRole("button", { name: "Hide shapes" }));
    const panel = await openPanel(user);
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "All");
    await waitFor(() =>
      expect(within(panel).getByRole("button", { name: "Save this view" }).hasAttribute("disabled")).toBe(false),
    );
    await user.click(within(panel).getByRole("button", { name: "Save this view" }));
    await waitFor(() => expect(views[0]?.state.hidden).toEqual([]));
    await user.click(await within(panel).findByRole("button", { name: "All Overview" }));
    expect(await screen.findByText(/^Every box here is hidden/)).toBeTruthy();
  });

  it("saves an opened cluster as the clusters of the folder it was opened from", async () => {
    const user = userEvent.setup();
    const state = { ...OVERVIEW, level: "cluster", direct: false, hidden: [] };
    const { views } = setup("/overview", [{ id: "o", name: "App", screen: "overview", state }]);
    const panel = await openPanel(user);
    await user.click(await within(panel).findByRole("button", { name: "App Overview" }));
    await user.dblClick(await screen.findByRole("button", { name: /^shapes/ }));
    await user.type(within(panel).getByRole("textbox", { name: "Name" }), "Copy");
    await user.click(within(panel).getByRole("button", { name: "Save this view" }));
    await waitFor(() => expect(views[1]?.state).toMatchObject({ prefix: "app", level: "cluster" }));
  });
});
