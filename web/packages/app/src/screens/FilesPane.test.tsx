import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

const sym = (id: string, name: string, kind: string) => ({
  id,
  name,
  qualname: name,
  kind,
  lang: "py",
  path: id.split(":")[1] ?? "",
  start_line: 1,
  end_line: 9,
  signature: `def ${name}()`,
  docstring: null,
  parent_id: null,
  is_test: false,
});

/** One project: app/api/routes.py, app/core/model.py (class Shape, method area) and setup.py. */
function setup(at: string, opts: { lateWorkspaces?: boolean } = {}) {
  const requests: URL[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    const p = url.pathname;
    const q = url.searchParams;
    const n = (id: string) => ({ id, files: 1, symbols: 3, external_in: 0, external_out: 0 });
    // The workspace list can answer after the screen is drawn, as on a fresh page load.
    if (p === "/api/v1/ws" && opts.lateWorkspaces) await new Promise((r) => setTimeout(r, 200));
    const body = (() => {
      if (p === "/api/v1/hello") return { version: "0.1.0" };
      if (p === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
      if (p === "/api/v1/ws/w1/files")
        return {
          items: ["app/api/routes.py", "app/core/model.py", "setup.py"].map((path) => ({
            path,
            lang: "py",
            status: "fresh",
          })),
          counts: { py: 3 },
        };
      if (p === "/api/v1/ws/w1/outline") {
        const path = q.get("path") ?? "";
        if (path !== "app/core/model.py") return { path, items: [] };
        const area = sym("py:app/core/model.py:Shape.area", "area", "method");
        return { path, items: [{ ...sym("py:app/core/model.py:Shape", "Shape", "class"), children: [area] }] };
      }
      if (p === "/api/v1/ws/w1/graph/modules")
        return q.get("level") === "folder"
          ? {
              path_prefix: "",
              level: "folder",
              nodes: [n("."), n("app/api"), n("app/core")],
              edges: [{ src: "app/api", dst: "app/core", kind: "calls", count: 2 }],
              truncated: false,
            }
          : {
              path_prefix: q.get("prefix") ?? "",
              level: "file",
              nodes: [n("app/api/routes.py"), n("app/core/model.py"), n("setup.py")].filter((x) =>
                x.id.startsWith(q.get("prefix") ?? ""),
              ),
              edges: [],
              truncated: false,
            };
      if (p === "/api/v1/ws/w1/flows")
        return {
          entries: [
            {
              id: "py:app/api/routes.py:get",
              name: "get",
              path: "app/api/routes.py",
              symbol_kind: "function",
              line: 3,
              kind: "route",
              framework: "fastapi",
              detail: "GET /shapes",
              declared_at: null,
            },
          ],
          total: 1,
          by_kind: { route: 1 },
        };
      if (p === "/api/v1/ws/w1/flows/trace")
        return {
          flows: [
            {
              entry: { id: "py:app/api/routes.py:get", name: "get", kind: "route", framework: "fastapi", detail: null },
              steps: [
                {
                  id: "py:app/api/routes.py:get",
                  name: "get",
                  kind: "function",
                  path: "app/api/routes.py",
                  depth: 0,
                  covered: false,
                },
                {
                  id: "py:app/core/model.py:Shape.area",
                  name: "area",
                  kind: "method",
                  path: "app/core/model.py",
                  depth: 1,
                  covered: false,
                },
              ],
              confirmed: false,
              confirmed_steps: 0,
            },
          ],
          truncated: false,
        };
      if (p === "/api/v1/ws/w1/impact")
        return {
          changed: [],
          removed: [],
          affected: [],
          tests: [],
          flows: [],
          unindexed: [],
          unread: [],
          unfollowed: 0,
          truncated: false,
        };
      if (p === "/api/v1/ws/w1/history/uncommitted")
        return { head: null, items: [], files: 0, total: 0, truncated: false };
      // Notes, bookmarks, styles and the reading order: none.
      return { items: [], total: 0, categories: [], styles: [], steps: [], found: false, path: "" };
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [at] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { requests, history };
}

const row = (tree: HTMLElement, text: string) => within(tree).getByText(text).closest('[role="row"]') as HTMLElement;
const chevron = (r: HTMLElement) => r.querySelector(".cx-tree-caret") as HTMLElement;
const selectedRow = (tree: HTMLElement) =>
  tree.querySelector('[role="row"][aria-selected="true"]')?.textContent?.trim() ?? null;

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("the Files pane on other screens", () => {
  it("on Overview, a click pins a box's lines and Files opens to it; Escape lets go; Enter opens it", async () => {
    const user = userEvent.setup();
    setup("/overview");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const box = await screen.findByRole("button", { name: "app/core 1 file · 3 symbols" });
    await user.click(box);
    expect(box.getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(selectedRow(tree)).toBe("▸core/"));
    expect(row(tree, "app/").getAttribute("aria-expanded")).toBe("true");
    await user.keyboard("{Escape}");
    expect(box.getAttribute("aria-pressed")).toBe("false");
    box.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("button", { name: "model.py 1 file · 3 symbols" })).toBeTruthy();
  });

  it("on Overview, a folder picked in Files opens here, and a file opens its folder with it picked", async () => {
    const user = userEvent.setup();
    const { requests } = setup("/overview");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await user.click(within(tree).getByText("app/"));
    await user.click(await within(tree).findByText("api/"));
    await waitFor(() =>
      expect(
        requests.some(
          (u) =>
            u.pathname.endsWith("/graph/modules") &&
            u.searchParams.get("prefix") === "app/api" &&
            u.searchParams.get("level") === "file",
        ),
      ).toBe(true),
    );
    expect(await screen.findByRole("button", { name: "routes.py 1 file · 3 symbols" })).toBeTruthy();
    await user.click(await within(tree).findByText("core/"));
    await user.click(await within(tree).findByText("model.py"));
    const file = await screen.findByRole("button", { name: "model.py 1 file · 3 symbols" });
    await waitFor(() => expect(file.getAttribute("aria-pressed")).toBe("true"));
    // Back returns to the folder picked before.
    await user.click(screen.getByRole("button", { name: /← Back/ }));
    expect(await screen.findByRole("button", { name: "routes.py 1 file · 3 symbols" })).toBeTruthy();
  });

  it("follows the screen only while Sync is on, kept in the browser", async () => {
    const user = userEvent.setup();
    setup("/overview");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const sync = screen.getByRole("button", { name: "Sync files with this screen" });
    expect(sync.getAttribute("aria-pressed")).toBe("true");
    await user.click(sync);
    expect(localStorage.getItem("codeithax.filesSync")).toBe("0");
    await user.click(await screen.findByRole("button", { name: "app/api 1 file · 3 symbols" }));
    expect(selectedRow(tree)).toBeNull();
    // Turned on again, it opens to what is picked now.
    await user.click(sync);
    await waitFor(() => expect(selectedRow(tree)).toBe("▸api/"));
  });

  it("on Flows, Files opens to the entry point and to a step picked; a folder picked there filters the list", async () => {
    const user = userEvent.setup();
    const { requests } = setup("/flows?entry=py%3Aapp%2Fapi%2Froutes.py%3Aget");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "routes.py").getAttribute("aria-expanded")).toBe("true"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: /area app\/core\/model\.py/ }));
    // The method's file and class open, and its row is picked.
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("true");
    await user.click(within(tree).getByText("app/"));
    await waitFor(() =>
      expect(requests.some((u) => u.pathname.endsWith("/w1/flows") && u.searchParams.get("prefix") === "app")).toBe(
        true,
      ),
    );
    expect(screen.getByRole("textbox", { name: "Folder or file" })).toHaveProperty("value", "app");
  });

  it("picks on a screen only what that screen has picked, and lets a revealed method's class fold", async () => {
    const user = userEvent.setup();
    const { history } = setup("/flows?entry=py%3Aapp%2Fapi%2Froutes.py%3Aget");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: /area app\/core\/model\.py/ }));
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    // The class opened once: a click on its chevron folds it, and it stays folded.
    await user.click(chevron(row(tree, "Shape")));
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("false"));
    await new Promise((r) => setTimeout(r, 50));
    expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("false");
    // Revealed again while its class is open already, the class still folds.
    await user.click(within(inspector).getByRole("button", { name: /get app\/api\/routes\.py/ }));
    await user.click(chevron(row(tree, "Shape")));
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("true"));
    await user.click(within(inspector).getByRole("button", { name: /area app\/core\/model\.py/ }));
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    await user.click(chevron(row(tree, "Shape")));
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("false"));
    await new Promise((r) => setTimeout(r, 50));
    expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("false");
    // The Explorer with no symbol open picks no symbol row; the class opened again opens its method.
    history.push("/explorer");
    await screen.findByRole("heading", { name: "Explorer" });
    const there = screen.getByRole("treegrid", { name: "Files" });
    await user.click(chevron(row(there, "Shape")));
    const area = (await within(there).findByText("area")).closest('[role="row"]') as HTMLElement;
    expect(area.getAttribute("aria-selected")).not.toBe("true");
    await user.click(within(area).getByText("area"));
    await waitFor(() => expect(history.location.search).toContain("Shape.area"));
  });

  it("on Impact, Files opens to the symbol weighed, and a symbol picked there is weighed", async () => {
    const user = userEvent.setup();
    const { history } = setup("/impact?symbol=py%3Aapp%2Fcore%2Fmodel.py%3AShape");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-selected")).toBe("true"));
    await user.click(chevron(row(tree, "Shape")));
    await user.click(await within(tree).findByText("area"));
    await waitFor(() => expect(history.location.pathname).toBe("/impact"));
    expect(decodeURIComponent(history.location.search)).toContain("py:app/core/model.py:Shape.area");
  });

  it("on Changes and Tests, Files opens to the symbol or test picked", async () => {
    setup("/changes?symbol=py%3Aapp%2Fapi%2Froutes.py%3Aget");
    let tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "routes.py").getAttribute("aria-expanded")).toBe("true"));
    cleanup();
    setup("/tests?test=py%3Aapp%2Fcore%2Fmodel.py%3AShape");
    tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-selected")).toBe("true"));
  });

  it("opens Files to a linked symbol when the workspace list answers after the screen is drawn", async () => {
    setup("/impact?symbol=py%3Aapp%2Fcore%2Fmodel.py%3AShape", { lateWorkspaces: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-selected")).toBe("true"));
    expect(row(tree, "app/").getAttribute("aria-expanded")).toBe("true");
  });
});
