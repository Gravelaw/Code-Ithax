import { createApiClient } from "@codeithax/api-client";
import { treeDraws } from "@codeithax/ui-core/views/explorer/FileTree.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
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

const AREA = "py:app/core/model.py:Shape.area";
const GET = "py:app/api/routes.py:get";
/** The file itself, as the index names it. */
const MODEL = "py:app/core/model.py:<module>";
const when = "2026-12-11T09:00:00+00:00";
/** A bookmark and a note on area, and one on get. */
const MARKS = [
  { id: "b1", anchor_symbol: AREA, category: "Math", comment: null, anchor_state: "attached" },
  { id: "b2", anchor_symbol: GET, category: "Web", comment: null, anchor_state: "attached" },
  { id: "b3", anchor_symbol: "py:setup.py:<module>", category: "Web", comment: null, anchor_state: "attached" },
].map((b) => ({ ...b, created_at: when, updated_at: when }));
const NOTES = [
  { id: "n1", anchor_symbol: AREA, body: "Area is wrong for squares" },
  { id: "n2", anchor_symbol: GET, body: "Route needs auth" },
].map((n) => ({
  ...n,
  tags: [],
  status: "open",
  visibility: "shared",
  author: "Ann",
  author_kind: "human",
  created_at: when,
  updated_at: when,
  anchor_state: "attached",
}));
/** An error raised in area, called from get, through a library frame. */
const frame = (idx: number, path: string | null, name: string, symbol_id: string | null) => ({
  idx,
  file: `/s/${path ?? "lib.py"}`,
  path,
  line: 3,
  name,
  state: symbol_id ? "mapped" : "library",
  symbol_id,
  is_library: !symbol_id,
  edge_from_caller: null,
});
const ERROR = {
  id: "e1",
  error_type: "ZeroDivisionError",
  message: "division by zero",
  causes: [],
  count: 1,
  first_seen: when,
  last_seen: when,
  lang: "python",
  source: "paste",
  path_fingerprint: "f1",
  raw_trace: "ZeroDivisionError: division by zero",
  test_id: null,
  run_id: null,
  frames: [
    frame(0, "app/api/routes.py", "get", GET),
    frame(1, "app/core/model.py", "area", AREA),
    frame(2, null, "div", null),
  ],
};
const under = (id: string, prefix: string | null) => {
  const path = id.split(":")[1] ?? "";
  return !prefix || path === prefix || path.startsWith(`${prefix}/`);
};

/** One project: app/api/routes.py, app/core/model.py (class Shape, method area) and setup.py. */
function setup(at: string, opts: { lateWorkspaces?: boolean; marks?: boolean } = {}) {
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
        const area = { ...sym("py:app/core/model.py:Shape.area", "area", "method"), children: [] };
        const shape = { ...sym("py:app/core/model.py:Shape", "Shape", "class"), children: [area] };
        // As the server answers for Python: all of it stands in the file's module.
        return { path, items: [{ ...sym(MODEL, "model", "module"), children: [shape] }] };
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
              edges: [],
              confirmed_steps: 0,
            },
          ],
          truncated: false,
        };
      // Only what is asked matters here; Stats.test.tsx covers the numbers.
      if (p === "/api/v1/ws/w1/stats") return undefined;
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
          hidden: { disputed: 0, low_confidence: 0 },
          truncated: false,
        };
      if (p === "/api/v1/ws/w1/bookmarks" && opts.marks) {
        const items = MARKS.filter((b) => under(b.anchor_symbol, q.get("prefix")));
        return { items, total: items.length, categories: ["Math", "Web"] };
      }
      if (p === "/api/v1/ws/w1/notes/sharing") return { enabled: false };
      if (p === "/api/v1/ws/w1/notes" && opts.marks) {
        const items = NOTES.filter((n) => under(n.anchor_symbol, q.get("prefix")));
        return { items: q.get("limit") === "0" ? [] : items, total: items.length };
      }
      if (p.startsWith("/api/v1/ws/w1/notes/")) return NOTES.find((n) => p.endsWith(`/${n.id}`));
      if (p === "/api/v1/ws/w1/symbols")
        return { items: [sym(MODEL, "model", "module")].map((s) => ({ ...s, qualname: "<module>" })) };
      if (p === "/api/v1/ws/w1/symbol") {
        const id = q.get("id") ?? "";
        const [, path, name] = id.split(":");
        const at = { path, start_line: 3, end_line: 3 };
        return {
          ...at,
          id,
          name,
          qualname: name,
          kind: "function",
          docstring: null,
          // The file area is in reads it at its top level.
          callers:
            id === AREA
              ? [
                  {
                    other_id: MODEL,
                    other_name: "model",
                    other_path: path,
                    other_kind: "module",
                    other_parent: null,
                    kind: "calls",
                    confidence: "high",
                    resolver: "imports",
                    line: 1,
                    args: null,
                    disputed: false,
                  },
                ]
              : [],
          callees: [],
          children: [],
        };
      }
      // A name the index has no definition for: the server answers with the code around it.
      if (p === "/api/v1/ws/w1/definition")
        return { match: "enclosing", name: "ratio", symbol: sym(MODEL, "model", "module") };
      if (p === "/api/v1/ws/w1/errors") {
        const { frames: _f, raw_trace: _r, ...summary } = ERROR;
        return { items: [summary], total: 1 };
      }
      if (p === "/api/v1/ws/w1/errors/e1") return ERROR;
      if (p === "/api/v1/ws/w1/source")
        return {
          path: "app/core/model.py",
          lang: "py",
          start_line: 3,
          end_line: 3,
          total_lines: 9,
          lines: ["return ratio / 0"],
          stale: false,
        };
      if (p === "/api/v1/ws/w1/errors/e1/graph")
        return { error_id: "e1", path: [], gaps: [], nodes: [], edges: [], truncated: false };
      if (p === "/api/v1/ws/w1/errors/e1/suspects") return { error_id: "e1", failing_tests: 0, items: [] };
      if (p === "/api/v1/ws/w1/errors/e1/hypotheses") return { error_id: "e1", items: [] };
      if (p === "/api/v1/llm") return { route: null, cli: "codeithax llm setup" };
      if (p === "/api/v1/ws/w1/history/uncommitted")
        return {
          head: null,
          items: [],
          files: 0,
          total: 0,
          truncated: false,
          elsewhere: [],
          elsewhere_total: 0,
          unread: [],
          unread_total: 0,
        };
      // Notes, bookmarks, styles and the reading order: none.
      return { items: [], total: 0, categories: [], styles: [], steps: [], found: false, path: "" };
    })();
    if (body === undefined) return new Response("{}", { status: 500, headers: { "content-type": "application/json" } });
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
    expect(screen.getByText("3 folders · 1 dependency")).toBeTruthy();
    expect(screen.getByText("3 folders and 1 dependency; the table view lists them")).toBeTruthy();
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

  it("on Overview, pointing at a box does not draw the files again (NFR-04)", async () => {
    const user = userEvent.setup();
    setup("/overview");
    const box = await screen.findByRole("button", { name: /^app\/api / });
    await screen.findByRole("treegrid", { name: "Files" });
    const before = treeDraws.count;
    await user.hover(box);
    await waitFor(() => expect(document.querySelectorAll(".cx-mod-edge-sel")).toHaveLength(1));
    expect(treeDraws.count).toBe(before);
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

  it("on Flows, Files opens to the entry point and to a step picked; a folder opens in the tree alone", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup("/flows?entry=py%3Aapp%2Fapi%2Froutes.py%3Aget&depth=5&disputed=true");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "routes.py").getAttribute("aria-expanded")).toBe("true"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: /area app\/core\/model\.py/ }));
    // The method's file and class open, and its row is picked.
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("true");
    // A folder opens in the tree alone: the story stays.
    const before = history.location.href;
    await user.click(within(tree).getByText("api/"));
    expect(row(tree, "api/").getAttribute("aria-expanded")).toBe("false");
    expect(history.location.href).toBe(before);
    expect(requests.some((u) => u.pathname.endsWith("/w1/flows") && u.searchParams.get("prefix"))).toBe(false);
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

  it("on Impact, Files opens to the symbol weighed, and a symbol picked there opens in the Explorer, as everywhere", async () => {
    const user = userEvent.setup();
    const { history } = setup("/impact?symbol=py%3Aapp%2Fcore%2Fmodel.py%3AShape");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-selected")).toBe("true"));
    await user.click(chevron(row(tree, "Shape")));
    await user.click(await within(tree).findByText("area"));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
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

  it.each([
    ["Project stats", "/stats", "/w1/stats"],
    ["Changes", "/changes", "/w1/history/uncommitted"],
  ])("on %s, the Folder choice narrows the screen, and All folders widens it again", async (_, at, asked) => {
    const user = userEvent.setup();
    const { requests, history } = setup(at);
    const folder = await screen.findByRole("combobox", { name: "Folder" });
    const prefix = () =>
      requests
        .filter((u) => u.pathname.endsWith(asked))
        .at(-1)
        ?.searchParams.get("prefix") ?? "";
    await waitFor(() => expect(within(folder).getAllByRole("option")).toHaveLength(4));
    expect(
      within(folder)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["All folders", "app", "app/api", "app/core"]);
    expect(prefix()).toBe("");
    await user.selectOptions(folder, "app");
    expect(new URLSearchParams(history.location.search).get("in")).toBe("app");
    await waitFor(() => expect(prefix()).toBe("app"));
    await user.selectOptions(folder, "All folders");
    expect(history.location.search).not.toContain("in=");
  });

  it.each(["/flows", "/tests", "/impact", "/changes", "/errors", "/notes", "/bookmarks", "/stats"])(
    "on %s, a folder in Files opens and folds, and a file opens its code",
    async (at) => {
      const user = userEvent.setup();
      if (at === "/errors") localStorage.setItem("codeithax.filesSync", "0"); // else its newest error opens app/
      onTestFinished(() => localStorage.removeItem("codeithax.filesSync"));
      const { history } = setup(at, { marks: true });
      const tree = await screen.findByRole("treegrid", { name: "Files" });
      await user.click(await within(tree).findByText("app/"));
      expect(row(tree, "app/").getAttribute("aria-expanded")).toBe("true");
      await user.click(within(tree).getByText("app/"));
      expect(row(tree, "app/").getAttribute("aria-expanded")).toBe("false");
      expect(history.location.href).toBe(at);
      await user.click(within(tree).getByText("app/"));
      await user.click(within(tree).getByText("core/"));
      await user.click(within(tree).getByText("model.py"));
      await waitFor(() => expect(history.location.href).toBe("/explorer?in=app%2Fcore%2Fmodel.py"));
      expect(await screen.findByRole("list", { name: "Code of app/core/model.py" })).toBeTruthy();
    },
  );

  it.each(["/explorer", "/overview"])("on %s, an open folder folds on a click, also after another one", async (at) => {
    const user = userEvent.setup();
    setup(at);
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    const open = (name: string) => row(tree, name).getAttribute("aria-expanded");
    await user.click(await within(tree).findByText("app/"));
    expect(open("app/")).toBe("true");
    await user.click(within(tree).getByText("core/"));
    expect(open("core/")).toBe("true");
    await user.click(within(tree).getByText("app/"));
    // Past the screen's own reveal of the folder it shows now.
    await waitFor(() => expect(row(tree, "app/").getAttribute("aria-selected")).toBe("true"));
    expect(open("app/")).toBe("false");
    await user.click(within(tree).getByText("app/"));
    expect(open("app/")).toBe("true");
    // Escape is no click: the folder stays as it is.
    await user.keyboard("{Escape}");
    expect(open("app/")).toBe("true");
  });

  it("opens the code of the file a screen is already on", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/impact?symbol=${encodeURIComponent(MODEL)}`);
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "model.py").getAttribute("aria-selected")).toBe("true"));
    await user.click(within(tree).getByText("model.py"));
    await waitFor(() => expect(history.location.href).toBe("/explorer?in=app%2Fcore%2Fmodel.py"));
  });

  it("opens a folder reached on another screen, also one folded by hand before", async () => {
    const user = userEvent.setup();
    const { history } = setup("/explorer");
    const files = () => screen.findByRole("treegrid", { name: "Files" });
    await user.click(await within(await files()).findByText("app/"));
    await user.click(within(await files()).getByText("app/"));
    expect(row(await files(), "app/").getAttribute("aria-expanded")).toBe("false");
    act(() => history.push("/flows"));
    await screen.findByRole("heading", { level: 1, name: "Flows" });
    await user.click(within(await files()).getByText("app/"));
    await user.click(within(await files()).getByText("app/"));
    expect(row(await files(), "app/").getAttribute("aria-expanded")).toBe("false");
    act(() => history.push("/overview?path=app"));
    await waitFor(async () => expect(row(await files(), "app/").getAttribute("aria-expanded")).toBe("true"));
  });

  it("says so when a name in a file has no definition, and stays in the file", async () => {
    const user = userEvent.setup();
    const { history } = setup("/explorer?in=app%2Fcore%2Fmodel.py");
    const code = await screen.findByRole("list", { name: "Code of app/core/model.py" });
    await user.click(within(code).getByRole("button", { name: "ratio" }));
    expect(await screen.findByText("No definition found for ratio.")).toBeTruthy();
    expect(history.location.search).toBe("?in=app%2Fcore%2Fmodel.py");
  });

  it("opens a file named in a function's relations as a file", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(AREA)}`);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const callers = await within(inspector).findByRole("region", { name: "Called by" });
    await user.click(within(callers).getByRole("button", { name: /model/ }));
    await waitFor(() => expect(history.location.search).toBe("?in=app%2Fcore%2Fmodel.py"));
  });

  it("folds no folder on a click on the open function's row", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(AREA)}`);
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    await user.click(within(tree).getByText("api/"));
    await user.click(within(tree).getByText("area"));
    expect(row(tree, "api/").getAttribute("aria-expanded")).toBe("true");
    expect(history.location.search).toContain("Shape.area");
  });

  it("shows a file's own bookmark on its row, before the file is opened", async () => {
    setup("/flows", { marks: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "setup.py").textContent).toContain("★"));
  });

  it("finds a file in the Explorer's search by its name, and opens it as a file", async () => {
    const user = userEvent.setup();
    const { history } = setup("/explorer");
    await user.type(await screen.findByRole("searchbox"), "model");
    const hit = await screen.findByRole("option", { name: /model\.py/ });
    expect(hit.textContent).not.toContain("<module>");
    await user.click(hit);
    await waitFor(() => expect(history.location.search).toBe("?in=app%2Fcore%2Fmodel.py"));
  });

  it("on the Explorer, a file opens its code in place of an open function, named by its file", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(AREA)}`);
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    // Its method shows in Files, under its class.
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    expect(within(tree).queryByText("model")).toBeNull(); // no row for the module, which is the file
    // Folders open on the way and leave the function open.
    await user.click(within(tree).getByText("api/"));
    expect(row(tree, "api/").getAttribute("aria-expanded")).toBe("true");
    expect(history.location.search).toContain("symbol=");
    await user.click(within(tree).getByText("model.py"));
    expect(await screen.findByRole("list", { name: "Code of app/core/model.py" })).toBeTruthy();
    expect(history.location.search).toBe("?in=app%2Fcore%2Fmodel.py");
    // What uses the file stands beside its code, under the file's name.
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("heading", { name: "model.py" })).toBeTruthy();
    const places = screen.getByRole("navigation", { name: "Location" });
    expect(places.textContent).toBe("shapes/app/core/model.py");
    const visits = screen.getByRole("region", { name: "Recent symbols" });
    const recent = await within(visits).findByRole("link", { name: "model.py" });
    expect(recent.getAttribute("href")).toBe("/explorer?in=app%2Fcore%2Fmodel.py");
    // Each folder in the path leads up to it.
    await user.click(within(places).getByRole("link", { name: "core" }));
    expect(await screen.findByRole("region", { name: "Folder app/core" })).toBeTruthy();
  });

  it("a file opened as a symbol, by an older link, goes by its file's name", async () => {
    setup(`/explorer?symbol=${encodeURIComponent(MODEL)}`);
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "model.py").getAttribute("aria-selected")).toBe("true"));
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("heading", { name: "model.py" })).toBeTruthy();
    expect(screen.queryByText("<module>")).toBeNull();
  });

  it("opens Files to a linked symbol when the workspace list answers after the screen is drawn", async () => {
    setup("/impact?symbol=py%3Aapp%2Fcore%2Fmodel.py%3AShape", { lateWorkspaces: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "Shape").getAttribute("aria-selected")).toBe("true"));
    expect(row(tree, "app/").getAttribute("aria-expanded")).toBe("true");
  });

  it("on Bookmarks, Files opens to the bookmark's symbol, and Folder lists the bookmarks in one", async () => {
    const user = userEvent.setup();
    setup("/bookmarks?mark=b1", { marks: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    const list = screen.getByRole("list", { name: "Bookmarks" });
    await within(list).findByText("get");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "app/api");
    await waitFor(() => expect(within(list).queryByText("Shape.area")).toBeNull());
    expect(within(list).getByText("get")).toBeTruthy();
    expect(await screen.findByText("1 bookmark")).toBeTruthy();
  });

  it("on Notes, Files opens to the note's symbol, and Folder lists the notes in one", async () => {
    const user = userEvent.setup();
    const { requests } = setup("/notes?note=n1", { marks: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    const list = screen.getByRole("list", { name: "Notes" });
    await within(list).findByText("Route needs auth");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "app/core");
    await waitFor(() => expect(within(list).queryByText("Route needs auth")).toBeNull());
    expect(within(list).getByText("Area is wrong for squares")).toBeTruthy();
    expect(await screen.findByText("1 note")).toBeTruthy();
    // The tab counts are of that folder too.
    expect(
      requests.some(
        (u) =>
          u.pathname.endsWith("/notes") &&
          u.searchParams.get("limit") === "0" &&
          u.searchParams.get("prefix") === "app/core",
      ),
    ).toBe(true);
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    expect(await within(list).findByText("Route needs auth")).toBeTruthy();
  });

  it("keeps a folder or file row picked on its own screen only", async () => {
    const user = userEvent.setup();
    const { history } = setup("/overview");
    const files = () => screen.findByRole("treegrid", { name: "Files" });
    await user.click(await screen.findByRole("button", { name: "app/core 1 file · 3 symbols" }));
    await waitFor(async () => expect(selectedRow(await files())).toBe("▸core/"));
    const go = async (to: string, title: string) => {
      history.push(to);
      await screen.findByRole("heading", { name: title, level: 1 });
      return files();
    };
    // The Explorer shows no summary of the Overview's pick; its own comes back with it.
    const tree = await go("/explorer", "Explorer");
    expect(selectedRow(tree)).toBeNull();
    expect(screen.queryByRole("region", { name: /^Folder / })).toBeNull();
    await user.click(within(tree).getByText("core/"));
    expect(await screen.findByRole("region", { name: "Folder app/core" })).toBeTruthy();
    expect(selectedRow(await go("/tests", "Tests"))).toBeNull();
    await go("/explorer", "Explorer");
    expect(await screen.findByRole("region", { name: "Folder app/core" })).toBeTruthy();
  });

  it("on Errors, Files opens to the symbol the error was raised in", async () => {
    setup("/errors?error=e1");
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    expect(row(tree, "Shape").getAttribute("aria-expanded")).toBe("true");
    // Only the raising frame: the caller's folder stays closed.
    expect(row(tree, "api/").getAttribute("aria-expanded")).toBe("false");
  });

  it("scrolls the revealed row into view once, also when the files and the outline load after the reveal", async () => {
    const scrolled: string[] = [];
    // jsdom has no scrollIntoView: the pane calls it only where it is.
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this.getAttribute("data-key") ?? "");
    };
    onTestFinished(() => {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    });
    setup("/impact?symbol=py%3Aapp%2Fcore%2Fmodel.py%3AShape.area", { lateWorkspaces: true });
    const tree = await screen.findByRole("treegrid", { name: "Files" });
    await waitFor(() => expect(row(tree, "area").getAttribute("aria-selected")).toBe("true"));
    await waitFor(() => expect(scrolled).toEqual([AREA]));
    await new Promise((r) => setTimeout(r, 50));
    expect(scrolled).toEqual([AREA]);
  });

  it("sets the Files width by dragging its edge or by keys, within limits, kept in the browser", async () => {
    const user = userEvent.setup();
    const width = () => document.documentElement.style.getPropertyValue("--side-width");
    const kept = () => localStorage.getItem("codeithax.sideWidth");
    const drag = (el: HTMLElement, from: number, ...to: number[]) => {
      fireEvent.pointerDown(el, { clientX: from, button: 0 });
      for (const x of to) fireEvent.pointerMove(window, { clientX: x });
      fireEvent.pointerUp(window);
    };
    onTestFinished(() => {
      localStorage.clear();
      document.documentElement.style.removeProperty("--side-width");
    });
    setup("/overview");
    const edge = await screen.findByRole("separator", { name: "Files width" });
    const files = screen.getByRole("complementary", { name: "Files" });
    expect(document.getElementById(edge.getAttribute("aria-controls") ?? "")).toBe(files);
    drag(edge, 480, 500, 540); // to the right is wider
    expect(width()).toBe("300px");
    expect(kept()).toBe("300");
    fireEvent.pointerMove(window, { clientX: 900 }); // let go: the pointer moves nothing any more
    expect(width()).toBe("300px");
    drag(edge, 540, 0);
    expect(width()).toBe("160px");
    drag(edge, 400, 5000);
    expect(width()).toBe(`${Math.round(window.innerWidth * 0.4)}px`);
    // Drawn narrower than it was set, for the main pane's room: a drag goes on from what is seen.
    files.getBoundingClientRect = () => ({ width: 200 }) as DOMRect;
    drag(edge, 440, 450);
    expect(width()).toBe("210px");
    fireEvent.doubleClick(edge);
    expect(width()).toBe("");
    expect(kept()).toBeNull();
    Reflect.deleteProperty(files, "getBoundingClientRect");
    edge.focus();
    await user.keyboard("{ArrowLeft}");
    expect(width()).toBe("200px");
    expect(edge.getAttribute("aria-valuenow")).toBe("200");
    await user.keyboard("{Home}");
    expect(width()).toBe("");
    // Folded, Files has no edge to drag.
    await user.click(screen.getByRole("button", { name: "Hide files" }));
    expect(screen.queryByRole("separator", { name: "Files width" })).toBeNull();
  });

  it("with the panes stacked, scrolls the Files list alone, and a picked row's inspector into view", async () => {
    const user = userEvent.setup();
    const scrolled: (string | null)[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this.getAttribute("aria-label") ?? this.getAttribute("data-key"));
    };
    const wide = window.matchMedia;
    window.matchMedia = ((q: string) => ({ matches: q === "(max-width: 900px)" })) as typeof window.matchMedia;
    const box = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.classList.contains("cx-side-body")) return { top: 40, bottom: 140 } as DOMRect;
      const top = this.getAttribute("data-key") === AREA ? 340 : 60;
      return { top, bottom: top + 30 } as DOMRect;
    });
    const toTop = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    onTestFinished(() => {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
      window.matchMedia = wide;
      box.mockRestore();
      toTop.mockRestore();
    });
    const { history } = setup("/bookmarks", { marks: true });
    const list = await screen.findByRole("list", { name: "Bookmarks" });
    await user.click(await within(list).findByText("Shape.area"));
    await waitFor(() => expect(scrolled).toEqual(["Inspector"]));
    await waitFor(() => expect(document.querySelector(".cx-side-body")?.scrollTop).toBe(230));
    expect(scrolled).toEqual(["Inspector"]);
    // The router does not take the page back to its top after the pick.
    await waitFor(() => expect(history.location.search).toContain("mark=b1"));
    toTop.mockClear();
    await user.click(within(list).getByText("get"));
    await waitFor(() => expect(scrolled).toEqual(["Inspector", "Inspector"]));
    await new Promise((r) => setTimeout(r, 50));
    expect(toTop).not.toHaveBeenCalled();
    // get's file row is in view already: the list stays where it is.
    expect(document.querySelector(".cx-side-body")?.scrollTop).toBe(230);
    // The same row again: nothing changes, and its inspector still comes into view.
    await waitFor(() => expect(within(list).getByText("get").closest('[aria-current="true"]')).toBeTruthy());
    await user.click(within(list).getByText("get"));
    expect(scrolled).toEqual(["Inspector", "Inspector", "Inspector"]);
  });

  it("on Flows, Enter on a step reads it, and its link opens it on the Explorer", async () => {
    const user = userEvent.setup();
    const { history } = setup("/flows?entry=py%3Aapp%2Fapi%2Froutes.py%3Aget");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const step = await within(inspector).findByRole("button", { name: /area app\/core\/model\.py/ });
    step.focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(step.getAttribute("aria-current")).toBe("step"));
    expect(history.location.pathname).toBe("/flows");
    await user.click(screen.getByRole("link", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(decodeURIComponent(history.location.search)).toContain(AREA);
  });
});
