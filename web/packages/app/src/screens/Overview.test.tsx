import { createApiClient } from "@codeithax/api-client";
import { overviewDraws } from "@codeithax/ui-core/views/Overview.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished } from "vitest";
import { App } from "../App.tsx";
import { aloud } from "../aloud.ts";
import { withMotion } from "../frames.ts";

/** Gives an element a place on the page, which jsdom does not lay out. */
const placed = (el: Element | null | undefined, left: number, top: number, width: number, height: number) => {
  if (el) el.getBoundingClientRect = () => new DOMRect(left, top, width, height);
};

function setup(
  opts: {
    clustersFail?: boolean;
    marks?: boolean;
    busy?: boolean | number; // how many folders use hub: 45, or this many
    files?: Promise<void>; // the files of a folder wait for this
    history?: ReturnType<typeof createMemoryHistory>;
    at?: string;
    noDocs?: "readme" | "none";
    noCode?: boolean;
  } = {},
) {
  const requests: URL[] = [];
  const patches: unknown[] = [];
  const c1 = {
    id: "c1",
    name: "api routes",
    auto_name: "api routes",
    renamed: false,
    pinned: false,
    subproject: "",
    folder: "",
    files: 2,
    symbols: 9,
    members: ["app/api/routes.py", "lib/shapes.py"],
  };
  const workspaces = [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
  // A second workspace answers as the first, but its reading order waits until the test lets it go.
  let letGo = () => {};
  const held = new Promise<void>((r) => {
    letGo = r;
  });
  const fetch = (async (req: Request) => {
    if (req.url.includes("/ws/w2/start-here")) await held;
    const url = new URL(req.url.replace("/ws/w2/", "/ws/w1/"));
    requests.push(url);
    if (url.pathname.endsWith("/graph/modules") && url.searchParams.get("level") === "file") await opts.files;
    if (url.pathname === "/api/v1/ws/w1/clusters/c1" && req.method === "PATCH") {
      const p = (await req.json()) as { name?: string; pinned?: boolean };
      patches.push(p);
      if (p.name === "slow") await held;
      // Clusters computed again in the meantime: this one is gone.
      if (p.name === "late")
        return new Response(JSON.stringify({ title: "not found", status: 404, detail: "no cluster 'c1'" }), {
          status: 404,
          headers: { "content-type": "application/problem+json" },
        });
      // The server folds runs of spaces, as it keeps names.
      const name = p.name?.split(/\s+/).filter(Boolean).join(" ");
      if (name !== undefined) Object.assign(c1, { name: name || c1.auto_name, renamed: Boolean(name) });
      if (p.pinned !== undefined) c1.pinned = p.pinned;
    }
    const n = (id: string) => ({ id, files: 2, symbols: 9, external_in: 0, external_out: 0 });
    const body = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws") return workspaces;
      if (url.pathname === "/api/v1/ws/w1/outline") return { path: url.searchParams.get("path"), items: [] };
      if (url.pathname === "/api/v1/ws/w1/source")
        return { path: "", lang: "py", start_line: 1, end_line: 1, total_lines: 1, lines: ["x = 1"], stale: false };
      if (url.pathname === "/api/v1/ws/w1/clusters/c1") return c1;
      // The project's README links a file and a folder in its reading order; app/api's links one file;
      // app/core has none.
      if (url.pathname === "/api/v1/ws/w1/start-here") {
        const path = url.searchParams.get("path") ?? "";
        const why = (kind: string, name: string | null, count: number) => ({ kind, name, count });
        const file = (path: string, reason: object) => ({
          label: path.split("/").at(-1),
          path,
          kind: "file",
          symbol_id: `py:${path}:<module>`,
          why: reason,
        });
        if (opts.noDocs && !path)
          return {
            path,
            doc_path: "README.md",
            found: opts.noDocs === "readme",
            source: "code",
            steps: [
              file("app/run.py", why("main", "__main__", 1)),
              file("app/cli.py", why("cli", "build", 3)),
              file("app/api/routes.py", why("route", "GET /a", 1)),
              file("app/core/base.py", why("imported", null, 12)),
            ],
            truncated: false,
          };
        const api = [{ label: "Routes", path: "app/api/routes.py", kind: "file", symbol_id: null }];
        const steps = path
          ? path === "app/api"
            ? api
            : []
          : [
              { label: "Shapes", path: "app/api/routes.py", kind: "file", symbol_id: "py:app/api/routes.py:<module>" },
              { label: "The core", path: "app/core", kind: "folder", symbol_id: null },
            ];
        return {
          path,
          doc_path: path ? `${path}/README.md` : "README.md",
          found: steps.length > 0,
          source: "readme",
          steps: steps.map((s) => ({ ...s, why: null })),
          truncated: false,
        };
      }
      if (url.pathname === "/api/v1/ws/w1/graph/export") {
        const format = url.searchParams.get("format") ?? "json";
        if (format === "graphml") return "500";
        const ext = { mermaid: "mmd", dot: "dot", json: "json" }[format];
        return {
          format,
          media_type: "text/plain",
          filename: `app.${ext}`,
          nodes: 3,
          edges: 1,
          truncated: format === "dot",
          text: `${format} text`,
        };
      }
      // Open notes and bookmarks on symbols in app/api, for the boxes' markers.
      const note = (id: string, anchor_symbol: string, anchor_state: string) => ({
        id,
        body: "x",
        tags: [],
        status: "open",
        author: null,
        private: false,
        created_at: "",
        updated_at: "",
        anchor_symbol,
        anchor_state,
      });
      if (url.pathname === "/api/v1/ws/w1/notes" && opts.marks)
        return {
          items: [
            note("n1", "py:app/api/routes.py:get", "attached"),
            note("n2", "py:app/api/v2/views.py:show", "needs_review"),
            note("n3", "py:setup.py:main", "attached"),
          ],
          total: 3,
        };
      if (url.pathname === "/api/v1/ws/w1/bookmarks" && opts.marks) {
        const items = [
          {
            id: "b1",
            category: null,
            comment: null,
            created_at: "",
            updated_at: "",
            anchor_symbol: "py:app/api/routes.py:get",
            anchor_state: "attached",
          },
          // Two in app/api/v2, one needing review.
          ...["b2", "b3"].map((id) => ({
            id,
            category: null,
            comment: null,
            created_at: "",
            updated_at: "",
            anchor_symbol: "py:app/api/v2/views.py:show",
            anchor_state: id === "b2" ? "needs_review" : "attached",
          })),
        ];
        return { items, total: 3, categories: [] };
      }
      if (url.pathname === "/api/v1/ws/w1/clusters")
        return opts.clustersFail ? "500" : { path_prefix: "", clusters: [c1] };
      if (url.pathname === "/api/v1/ws/w1/graph/modules" && url.searchParams.get("cluster") === "gone") return "404";
      // A busy project: 46 folders, 45 dependencies, all into hub.
      const users = opts.busy === true ? 45 : opts.busy || 0;
      if (url.pathname === "/api/v1/ws/w1/graph/modules" && users && url.searchParams.get("level") === "folder")
        return {
          path_prefix: "",
          level: "folder",
          nodes: [n("hub"), ...Array.from({ length: users }, (_, i) => ({ ...n(`f${i}`), aside: i === 44 }))],
          edges: Array.from({ length: users }, (_, i) => ({ src: `f${i}`, dst: "hub", kind: "calls", count: 64 })),
          truncated: false,
        };
      if (url.pathname === "/api/v1/ws/w1/graph/modules" && url.searchParams.get("cluster"))
        return {
          path_prefix: url.searchParams.get("prefix") ?? "",
          level: "file",
          nodes: [n("app/api/routes.py"), n("lib/shapes.py")],
          edges: [{ src: "app/api/routes.py", dst: "lib/shapes.py", kind: "calls", count: 3 }],
          truncated: false,
        };
      if (
        url.pathname === "/api/v1/ws/w1/graph/modules" &&
        url.searchParams.get("level") === "cluster" &&
        url.searchParams.get("prefix") === "dup"
      )
        return {
          path_prefix: "dup",
          level: "cluster",
          nodes: [
            { ...n("cluster:a"), name: "shapes", folder: "dup/a" },
            { ...n("cluster:b"), name: "shapes", folder: "" },
            { ...n("cluster:c"), name: "io", folder: "dup/c" },
            { ...n("cluster:d"), name: "shapes", folder: "" },
          ],
          edges: [{ src: "cluster:a", dst: "cluster:b", kind: "calls", count: 1 }],
          truncated: false,
        };
      if (url.pathname === "/api/v1/ws/w1/graph/modules" && url.searchParams.get("level") === "cluster")
        return {
          path_prefix: url.searchParams.get("prefix") ?? "",
          level: "cluster",
          nodes: [
            { ...n("cluster:c1"), name: c1.name, folder: "app/api" },
            { ...n("cluster:gone"), name: "shapes", folder: "" },
          ],
          edges: [{ src: "cluster:c1", dst: "cluster:gone", kind: "calls", count: 4 }],
          truncated: true,
        };
      if (url.pathname === "/api/v1/ws/w1/graph/modules" && opts.noCode)
        return { path_prefix: "", level: "folder", nodes: [], edges: [], truncated: false };
      if (url.pathname === "/api/v1/ws/w1/graph/modules")
        return url.searchParams.get("level") === "file"
          ? {
              path_prefix: url.searchParams.get("prefix") ?? "",
              level: "file",
              // The server lists every file under the prefix, at any depth.
              nodes: [n("setup.py"), n("__init__.py"), n("app/api/routes.py"), n("app/api/v2/views.py")].filter((x) =>
                x.id.startsWith(url.searchParams.get("prefix") ?? ""),
              ),
              edges: [],
              truncated: ["app", "app/api"].includes(url.searchParams.get("prefix") ?? ""),
            }
          : {
              path_prefix: url.searchParams.get("prefix") ?? "",
              level: "folder",
              nodes: [n("."), n("app/api"), n("app/core"), ...(opts.marks ? [n("app/api/v2")] : [])],
              edges: [
                { src: "app/api", dst: "app/core", kind: "calls", count: 5 },
                { src: "app/api", dst: "app/core", kind: "imports", count: 2 },
              ],
              truncated: url.searchParams.get("prefix") === "app",
            };
      return {};
    })();
    if (body === "500")
      return new Response(JSON.stringify({ title: "error", status: 500, detail: "disk full" }), {
        status: 500,
        headers: { "content-type": "application/problem+json" },
      });
    if (body === "404")
      return new Response(JSON.stringify({ title: "not found", status: 404, detail: "no cluster gone" }), {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      });
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = opts.history ?? createMemoryHistory({ initialEntries: [opts.at ?? "/overview"] });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return Object.assign(requests, { patches, workspaces, client, letGo, history });
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("overview", () => {
  it("draws a busy graph faint, small-headed, and a box's own dependencies on top while it is pointed at", async () => {
    const user = userEvent.setup();
    setup({ busy: true });
    const hub = await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    expect(screen.getByText(/45 dependencies are drawn faint/)).toBeTruthy();
    expect(screen.getByText("Tests, generated files and fixtures")).toBeTruthy(); // f44's band
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    // The arrow head is sized in user units, so the widest edge (6) keeps an 8-unit head.
    expect(figure.querySelector("marker")?.getAttribute("markerUnits")).toBe("userSpaceOnUse");
    const edges = () => [...figure.querySelectorAll("path.cx-mod-edge")];
    expect(edges()).toHaveLength(45);
    expect(edges().every((e) => e.classList.contains("cx-mod-edge-faint"))).toBe(true);
    await user.hover(screen.getByRole("button", { name: "f3 2 files · 9 symbols" }));
    const hot = edges().filter((e) => e.classList.contains("cx-mod-edge-sel"));
    expect(hot).toHaveLength(1);
    expect(hot[0]?.classList.contains("cx-mod-edge-faint")).toBe(false);
    expect(edges().at(-1)).toBe(hot[0]); // drawn last, on top
    // The line above the drawing says what is lit instead of going away, so nothing under the pointer moves.
    expect(screen.queryByText(/dependencies are drawn faint/)).toBeNull();
    expect(screen.getByText("Showing what f3 uses and what uses it; the other dependencies are faint.")).toBeTruthy();
    // Pointing at the hub lights every edge.
    await user.hover(hub);
    expect(edges().filter((e) => e.classList.contains("cx-mod-edge-sel"))).toHaveLength(45);
    await user.unhover(hub);
    await waitFor(() => expect(edges().every((e) => e.classList.contains("cx-mod-edge-faint"))).toBe(true));
  });

  it("keeps the line above a busy drawing in place while boxes are pointed at, so the drawing never moves", async () => {
    const user = userEvent.setup();
    setup({ busy: true });
    await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    const above = () => figure.parentElement?.previousElementSibling?.previousElementSibling;
    const line = above();
    expect(line?.textContent).toMatch(/45 dependencies are drawn faint/);
    for (const name of ["f1", "f2", "hub"]) {
      await user.hover(screen.getByRole("button", { name: `${name} 2 files · 9 symbols` }));
      expect(above()).toBe(line); // the same paragraph, its text changed
      expect(line?.classList.contains("cx-one-line")).toBe(true);
    }
    await user.unhover(screen.getByRole("button", { name: "hub 2 files · 9 symbols" }));
    await waitFor(() => expect(line?.textContent).toMatch(/45 dependencies are drawn faint/));
    expect(above()).toBe(line);
  });

  it("zooms the drawing by buttons, by Ctrl and the wheel, and by keys; Fit and 100% set it", async () => {
    const user = userEvent.setup();
    setup({ busy: true });
    await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    const zoomBar = screen.getByRole("group", { name: "Zoom" });
    const svg = () => screen.getByRole("figure", { name: "Dependencies between folders" }).querySelector("svg");
    const width = Number(svg()?.getAttribute("width"));
    const viewBox = svg()?.getAttribute("viewBox");
    const level = () => within(zoomBar).getByLabelText("Zoom level").textContent;
    expect(level()).toBe("100%");
    await user.click(within(zoomBar).getByRole("button", { name: "Zoom out" }));
    expect(level()).toBe("80%");
    expect(Number(svg()?.getAttribute("width"))).toBeCloseTo(width * 0.8);
    expect(svg()?.getAttribute("viewBox")).toBe(viewBox); // the drawing is scaled, not laid out again
    await user.click(within(zoomBar).getByRole("button", { name: "Zoom in" }));
    await user.click(within(zoomBar).getByRole("button", { name: "Zoom in" }));
    expect(level()).toBe("125%");
    // Ctrl and the wheel over the drawing zoom it, and keep the browser's own zoom out of it.
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    const wheel = new WheelEvent("wheel", { deltaY: 100, ctrlKey: true, bubbles: true, cancelable: true });
    act(() => {
      figure.dispatchEvent(wheel);
    });
    expect(wheel.defaultPrevented).toBe(true);
    expect(level()).toBe("100%");
    // A plain wheel scrolls as before.
    const plain = new WheelEvent("wheel", { deltaY: 100, bubbles: true, cancelable: true });
    act(() => {
      figure.dispatchEvent(plain);
    });
    expect(plain.defaultPrevented).toBe(false);
    expect(level()).toBe("100%");
    // Keys on the focused drawing: - out, + in, 0 back to 100%.
    figure.focus();
    await user.keyboard("-");
    expect(level()).toBe("80%");
    await user.keyboard("+");
    await user.keyboard("+");
    expect(level()).toBe("125%");
    await user.keyboard("0");
    expect(level()).toBe("100%");
    // Fit shrinks a drawing larger than the pane to fit it (the pane here is 500 by 700 * 0.7).
    Object.defineProperty(figure, "clientWidth", { configurable: true, value: 500 });
    await user.click(within(zoomBar).getByRole("button", { name: "Fit" }));
    expect(Number.parseInt(level() ?? "", 10)).toBeLessThan(100);
    await user.click(within(zoomBar).getByRole("button", { name: /back to 100%$/ }));
    expect(level()).toBe("100%");
  });

  it("folds the edge filter and the marks away, and says how many are on (D7)", async () => {
    const user = userEvent.setup();
    setup();
    const toggle = await screen.findByRole("button", { name: "Filters ▸" });
    expect(screen.queryByRole("radiogroup", { name: "Minimum confidence" })).toBeNull();
    // At the project's top there is no path to show.
    expect(screen.queryByRole("navigation", { name: "Path" })).toBeNull();
    await user.click(toggle);
    await user.click(screen.getByRole("radio", { name: "High only" }));
    expect(screen.getByRole("button", { name: "Filters · 1 on ▾" })).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "Unused code" }));
    await user.click(screen.getByRole("button", { name: "Filters · 2 on ▾" }));
    expect(screen.getByRole("button", { name: "Filters · 2 on ▸" })).toBeTruthy();
    expect(screen.queryByRole("radiogroup", { name: "Mark on the boxes" })).toBeNull();
  });

  it("goes back from an opened folder to the graph it was opened from", async () => {
    const user = userEvent.setup();
    const requests = setup({ at: "/overview?path=app&level=folder" });
    const lastModules = () => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      return [last?.searchParams.get("prefix"), last?.searchParams.get("level")];
    };
    // From the folders under a path: Back returns to that path's folders, not the project's.
    await waitFor(() => expect(lastModules()).toEqual(["app", "folder"]));
    expect(screen.queryByRole("button", { name: /^← Back/ })).toBeNull();
    // Under app, the box is named by its path below it.
    const api = await screen.findByRole("button", { name: "api 2 files · 9 symbols" });
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByLabelText("Zoom level").textContent).toBe("80%");
    await user.dblClick(api);
    await waitFor(() => expect(lastModules()).toEqual(["app/api", "file"]));
    // The opened folder's drawing starts at 100%, not at the zoom that suited the folders.
    expect((await screen.findByLabelText("Zoom level")).textContent).toBe("100%");
    await user.click(screen.getByRole("button", { name: "← Back to folders" }));
    await waitFor(() => expect(lastModules()).toEqual(["app", "folder"]));
    expect(await screen.findByRole("button", { name: "api 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^← Back/ })).toBeNull();
  });

  it("grows an opened folder out of its box, and going back shrinks it into that box again (ADR-98)", async () => {
    const user = userEvent.setup();
    const { slides } = withMotion();
    // Every drawing is 1000 wide at (300, 200), and app/api's box a quarter of that at (500, 260).
    const rect = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function (this: Element) {
      if (this.matches("figure, figure > svg, .cx-passage")) return new DOMRect(300, 200, 1000, 600);
      if (this.matches('[data-box="app/api"]')) return new DOMRect(500, 260, 250, 50);
      return rect.call(this);
    };
    onTestFinished(() => {
      Element.prototype.getBoundingClientRect = rect;
    });
    const IN_BOX = "translate(200px, 60px) scale(0.25)";
    setup({ at: "/overview?path=app&level=folder" });
    await user.dblClick(await screen.findByRole("button", { name: "api 2 files · 9 symbols" }));
    await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" });
    const grown = slides.filter((s) => s.el.matches("figure > svg")).at(-1);
    expect([grown?.frames[0]?.transform, grown?.frames.at(-1)?.transform, grown?.ms]).toEqual([IN_BOX, "none", 350]);
    // The folders stay as a picture that takes no clicks and is not read out, and fade away.
    const ghost = document.querySelector<HTMLElement>(".cx-passage");
    expect([ghost?.inert, ghost?.getAttribute("aria-hidden")]).toEqual([true, "true"]);
    act(() => slides.find((s) => s.el === ghost)?.done());
    expect(document.querySelector(".cx-passage")).toBeNull();

    await user.click(screen.getByRole("button", { name: "← Back to folders" }));
    await screen.findByRole("button", { name: "api 2 files · 9 symbols" });
    const files = document.querySelector(".cx-passage");
    const shrunk = slides.find((s) => s.el === files);
    expect([shrunk?.frames.at(-1)?.transform, shrunk?.ms]).toEqual([IN_BOX, 350]);
    // Another screen leaves no picture behind, also in mid-move.
    await user.click(screen.getByRole("link", { name: "Flows" }));
    await waitFor(() => expect(document.querySelector(".cx-passage")).toBeNull());
  });

  it("opens a folder at once, with no picture of the last drawing, when motion is off", async () => {
    const user = userEvent.setup();
    setup({ at: "/overview?path=app&level=folder" });
    await user.dblClick(await screen.findByRole("button", { name: "api 2 files · 9 symbols" }));
    expect(document.querySelector(".cx-passage")).toBeNull();
  });

  it("drops the picture of the last drawing when the next takes too long, and never copies a very large one", async () => {
    const user = userEvent.setup();
    withMotion();
    setup({ at: "/overview?path=app&level=folder", files: new Promise(() => {}) });
    await user.dblClick(await screen.findByRole("button", { name: "api 2 files · 9 symbols" }));
    expect(document.querySelector(".cx-passage")).toBeTruthy();
    await waitFor(() => expect(document.querySelector(".cx-passage")).toBeNull(), { timeout: 2000 });
    cleanup();
    setup({ busy: 300, files: new Promise(() => {}) }); // with hub, one box more than is copied
    await user.dblClick(await screen.findByRole("button", { name: "f0 2 files · 9 symbols" }));
    expect(document.querySelector(".cx-passage")).toBeNull();
  });

  it("drops the picture of the last drawing when the opened folder has nothing to draw", async () => {
    const user = userEvent.setup();
    withMotion();
    let answer = () => {};
    setup({
      busy: true,
      files: new Promise((r) => {
        answer = r;
      }),
    });
    await user.dblClick(await screen.findByRole("button", { name: "f0 2 files · 9 symbols" })); // it holds no files
    expect(document.querySelector(".cx-passage")).toBeTruthy();
    answer();
    await waitFor(() => expect(document.querySelector(".cx-passage")).toBeNull(), { timeout: 500 });
  });

  it("glides a zoom, at once in a drawing of more than 300 boxes, and starts another view at 100%", async () => {
    const user = userEvent.setup();
    const { frame } = withMotion();
    const width = () => Number(document.querySelector("figure > svg")?.getAttribute("width"));
    const history = createMemoryHistory({ initialEntries: ["/overview"] });
    setup({ history });
    await user.dblClick(await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" }));
    await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" });
    const files = width();
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(width()).toBe(files);
    frame(150);
    expect(width()).toBeCloseTo(files * 1.25);
    // The browser's Back: the folders are drawn at 100% from their first frame.
    act(() => history.back());
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    const folders = width();
    frame(150);
    expect(width()).toBe(folders);
    cleanup();
    setup({ busy: 300 });
    await screen.findByRole("button", { name: "f0 2 files · 9 symbols" });
    const many = width();
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(width()).toBeCloseTo(many * 1.25);
  });

  it("brings the lines of a box shown again in with it", async () => {
    const user = userEvent.setup();
    const { frame } = withMotion();
    setup();
    await user.click(await screen.findByRole("button", { name: "Hide app/api" }));
    frame(350);
    await user.click(screen.getByRole("button", { name: "Show app/api again" }));
    const line = document.querySelector<SVGPathElement>("path.cx-mod-edge");
    expect(line?.style.getPropertyValue("--arrived")).toBe("0");
    frame(350);
    expect(line?.style.getPropertyValue("--arrived")).toBe("");
  });

  it("glides the boxes that are left to their new places when one is hidden (ADR-98)", async () => {
    const user = userEvent.setup();
    const { frame } = withMotion();
    setup();
    const core = await screen.findByRole("button", { name: "app/core 2 files · 9 symbols" });
    const spot = () => ["x", "y"].map((a) => Number(core.closest("foreignObject")?.getAttribute(a)));
    const before = spot();
    await user.click(screen.getByRole("button", { name: "Hide app/api" }));
    expect(spot()).toEqual(before);
    frame(175);
    const half = spot();
    frame(175);
    const after = spot();
    expect(after).not.toEqual(before);
    expect(half).toEqual(before.map((b, i) => (b + (after[i] ?? 0)) / 2));
  });

  it("keeps the point under the pointer in place while the drawing zooms, and the middle for the buttons", async () => {
    const user = userEvent.setup();
    setup({ busy: true });
    await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    placed(figure, 100, 50, 400, 300);
    Object.defineProperty(figure, "clientWidth", { configurable: true, value: 400 });
    Object.defineProperty(figure, "clientHeight", { configurable: true, value: 300 });
    [figure.scrollLeft, figure.scrollTop] = [100, 60];
    // Pointer at (60, 40) of the pane, so at (160, 100) of the drawing: 125% puts that at (200, 125).
    act(() => {
      figure.dispatchEvent(
        new WheelEvent("wheel", { deltaY: -100, ctrlKey: true, bubbles: true, clientX: 160, clientY: 90 }),
      );
    });
    expect([figure.scrollLeft, figure.scrollTop]).toEqual([140, 85]);
    // Back to 100% by its button: the middle, (340, 235) of the drawing, goes to (272, 188).
    await user.click(screen.getByRole("button", { name: /back to 100%$/ }));
    expect([figure.scrollLeft, figure.scrollTop].map(Math.round)).toEqual([72, 38]);
  });

  it("keeps that point through a gliding zoom that starts with the drawing smaller than the pane", async () => {
    const { frame } = withMotion();
    setup({ busy: true });
    await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    const width = () => Number(figure.querySelector("svg")?.getAttribute("width"));
    const pane = width() + 50;
    placed(figure, 0, 0, pane, 300);
    // As a browser does, no scrolling past the end of the drawing.
    let left = 0;
    Object.defineProperty(figure, "scrollLeft", {
      get: () => left,
      set: (to: number) => {
        left = Math.min(Math.max(0, to), Math.max(0, width() - pane));
      },
    });
    const x = pane / 2;
    act(() => {
      figure.dispatchEvent(new WheelEvent("wheel", { deltaY: -100, ctrlKey: true, bubbles: true, clientX: x }));
    });
    for (let i = 0; i < 10; i++) frame(15);
    expect(left).toBeCloseTo(x * 1.25 - x);
  });

  it("forgets the point of a zoom cut short by opening a folder", async () => {
    const user = userEvent.setup();
    const { frame } = withMotion();
    setup();
    const zoomAt = (figure: HTMLElement, clientX: number) =>
      act(() => {
        figure.dispatchEvent(new WheelEvent("wheel", { deltaY: -100, ctrlKey: true, bubbles: true, clientX }));
      });
    const folder = await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    const folders = screen.getByRole("figure", { name: "Dependencies between folders" });
    placed(folders, 0, 0, 400, 300);
    zoomAt(folders, 40);
    frame(75);
    await user.dblClick(folder);
    await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" });
    const files = screen.getByRole("figure", { name: /^Dependencies between files/ });
    placed(files, 0, 0, 400, 300);
    files.scrollLeft = 0;
    zoomAt(files, 200);
    for (let i = 0; i < 10; i++) frame(15);
    expect(files.scrollLeft).toBeCloseTo(200 * 1.25 - 200);
  });

  it("goes back from a folder a link opened to all the project's folders", async () => {
    const user = userEvent.setup();
    const requests = setup({ at: "/overview?path=app/api" });
    await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" });
    await user.click(screen.getByRole("button", { name: "← Back to all folders" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["", "folder"]);
    });
  });

  it("keeps the open folder and the choices in the address, and follows the browser's Back (NAV-04)", async () => {
    const user = userEvent.setup();
    const { history } = setup();
    await user.click(await screen.findByRole("button", { name: "Filters ▸" }));
    await user.click(screen.getByRole("radio", { name: "High only" }));
    await waitFor(() => expect(history.location.search).toBe("?confidence=high"));
    await user.dblClick(await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" }));
    const file = await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" });
    expect(history.location.search).toBe("?confidence=high&path=app%2Fapi");
    await user.click(file);
    expect(file.getAttribute("aria-pressed")).toBe("true");
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    // Back shows the folders again, at full size, with no step left to go back to and the choice kept.
    act(() => history.back());
    expect(await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^← Back/ })).toBeNull();
    expect(screen.getByLabelText("Zoom level").textContent).toBe("100%");
    expect(screen.getByRole("radio", { name: "High only" }).getAttribute("aria-checked")).toBe("true");
    act(() => history.forward());
    expect(await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "← Back to folders" })).toBeTruthy();
  });

  it("opens as the address says, and ignores choices it does not know", async () => {
    const requests = setup({ at: "/overview?path=app&level=folder&table=true&confidence=medium&mark=nonsense" });
    expect(await screen.findByRole("button", { name: "Show as graph" })).toBeTruthy();
    await waitFor(() => expect(requests.some((u) => u.pathname.endsWith("/modules"))).toBe(true));
    const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1)?.searchParams;
    expect(["prefix", "level", "min_confidence", "overlay"].map((k) => last?.get(k) ?? null)).toEqual([
      "app",
      "folder",
      "medium",
      null,
    ]);
  });

  it("hides a box and its lines, keeps it hidden here and below it, and shows it again", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    const figure = () => screen.getByRole("figure", { name: "Dependencies between folders" });
    expect(figure().querySelectorAll("path.cx-mod-edge")).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Hide app/api" }));
    expect(screen.queryByRole("button", { name: "app/api 2 files · 9 symbols" })).toBeNull();
    expect(figure().querySelectorAll("path.cx-mod-edge")).toHaveLength(0); // its line went with it
    expect(screen.getByText("2 folders · 0 dependencies")).toBeTruthy();
    const list = screen.getByRole("group", { name: "Hidden boxes" });
    expect(list.textContent).toMatch(/Hidden \(1 here\)/);
    // Kept in the browser for this workspace: it stays hidden after the screen is drawn again.
    expect(JSON.parse(localStorage.getItem("codeithax.overview.hidden.w1") ?? "[]")).toEqual(["app/api"]);
    // Files under a hidden folder are hidden too.
    await user.click(screen.getByRole("radio", { name: "Files" }));
    await screen.findByRole("button", { name: "setup.py 2 files · 9 symbols" });
    expect(screen.queryByRole("button", { name: /routes\.py/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /views\.py/ })).toBeNull();
    await user.click(
      within(screen.getByRole("group", { name: "Hidden boxes" })).getByRole("button", { name: "Show app/api again" }),
    );
    expect(await screen.findByRole("button", { name: "app/api/routes.py 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Hidden boxes" })).toBeNull();
    expect(localStorage.getItem("codeithax.overview.hidden.w1")).toBeNull();
  });

  it("hides the root folder's files with its box at the Files level, and keeps focus near what changed", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    // By keys: focus the root box's ×, press it; focus moves to Show all, not to the page.
    screen.getByRole("button", { name: "Hide project root" }).focus();
    await user.keyboard("{Enter}");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Show all" }));
    await user.click(screen.getByRole("button", { name: "Hide app/core" }));
    await user.click(screen.getByRole("radio", { name: "Files" }));
    await screen.findByRole("button", { name: "app/api/routes.py 2 files · 9 symbols" });
    expect(screen.queryByRole("button", { name: /^setup\.py / })).toBeNull();
    expect(screen.queryByRole("button", { name: /^__init__\.py / })).toBeNull();
    // Showing one again focuses the chip that takes its place; the last one, the drawing.
    await user.click(screen.getByRole("button", { name: "Show project root again" }));
    expect(await screen.findByRole("button", { name: "setup.py 2 files · 9 symbols" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Show app/core again" }));
    await user.click(screen.getByRole("button", { name: "Show app/core again" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("figure", { name: "Dependencies between files" })),
    );
  });

  it("with no drawing to focus (the table view), showing the last hidden box focuses the view toggle", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    await user.click(screen.getByRole("button", { name: "Hide app/core" }));
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    await user.click(screen.getByRole("button", { name: "Show app/core again" }));
    const toggle = screen.getByRole("button", { name: "Show as graph" });
    expect(document.activeElement).toBe(toggle);
    // Nothing is left waiting: going back to the graph does not pull focus onto the drawing.
    await user.click(toggle);
    await screen.findByRole("figure", { name: "Dependencies between folders" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Show as table" }));
  });

  it("zooms one step per mouse notch, and a trackpad pinch's small steps add up to one", async () => {
    setup({ busy: true });
    await screen.findByRole("button", { name: "hub 2 files · 9 symbols" });
    const figure = screen.getByRole("figure", { name: "Dependencies between folders" });
    const level = () => screen.getByLabelText("Zoom level").textContent;
    const pinch = (deltaY: number) =>
      act(() => {
        figure.dispatchEvent(new WheelEvent("wheel", { deltaY, ctrlKey: true, bubbles: true, cancelable: true }));
      });
    for (let i = 0; i < 4; i++) pinch(-10);
    expect(level()).toBe("100%"); // 40 is less than a step
    pinch(-10);
    expect(level()).toBe("125%");
    for (let i = 0; i < 20; i++) pinch(-3); // a light pinch: 60, one step, not to the end
    expect(level()).toBe("150%");
  });

  it("says that the project holds no code it can read; a folder in it, only that it has none", async () => {
    setup({ noCode: true });
    expect(await screen.findByRole("region", { name: "No code found" })).toBeTruthy();
    expect(screen.queryByText("No code files here.")).toBeNull();
    cleanup();
    setup({ noCode: true, at: "/overview?path=docs" });
    expect(await screen.findByText("No code files here.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "No code found" })).toBeNull();
  });

  it("says when every box here is hidden, and Show all brings them back", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    for (const name of ["project root", "app/api", "app/core"])
      await user.click(screen.getByRole("button", { name: `Hide ${name}` }));
    expect(screen.getByText("Every box here is hidden: choose Show all to bring them back.")).toBeTruthy();
    expect(screen.queryByText("No code files here.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show all" }));
    expect(await screen.findByRole("button", { name: "app/core 2 files · 9 symbols" })).toBeTruthy();
  });

  it("makes the inspector wider by keys or Widen, keeps the width, and goes back to the default", async () => {
    const user = userEvent.setup();
    setup();
    const edge = await screen.findByRole("separator", { name: "Inspector width" });
    const width = () => document.documentElement.style.getPropertyValue("--inspector-width");
    try {
      edge.focus();
      await user.keyboard("{ArrowLeft}{ArrowLeft}");
      expect(width()).toBe("440px");
      expect(edge.getAttribute("aria-valuenow")).toBe("440");
      expect(localStorage.getItem("codeithax.inspectorWidth")).toBe("440");
      await user.keyboard("{ArrowRight}{ArrowRight}{ArrowRight}"); // never narrower than the default
      expect(width()).toBe("");
      const widen = screen.getByRole("button", { name: "Widen" });
      await user.click(widen);
      expect(width()).toBe(`${Math.round(window.innerWidth * 0.6)}px`);
      await user.click(screen.getByRole("button", { name: "Narrow" }));
      expect(width()).toBe("");
      expect(localStorage.getItem("codeithax.inspectorWidth")).toBeNull();
    } finally {
      localStorage.removeItem("codeithax.inspectorWidth");
      document.documentElement.style.removeProperty("--inspector-width");
    }
  });

  it("slides the panes when the inspector folds, opens or widens (ADR-98)", async () => {
    const user = userEvent.setup();
    const root = document.documentElement;
    const slid: string[] = [];
    const rect = Element.prototype.getBoundingClientRect;
    root.style.setProperty("--duration-move", "240ms");
    Element.prototype.animate = function (this: Element, frames: Keyframe[]) {
      slid.push(`${this.classList[0]} ${frames[0]?.transform ?? frames[0]?.clipPath}`);
      return { cancel: () => {} } as Animation;
    } as unknown as typeof Element.prototype.animate;
    // The inspector ends at the window's right edge, and the main pane where the inspector starts.
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const set = Number.parseFloat(root.style.getPropertyValue("--inspector-width")) || 360;
      const inspector = document.querySelector(".cx-inspector")?.classList.contains("cx-pane-collapsed") ? 44 : set;
      const box = (left: number, right: number) => ({ left, right, width: right - left }) as DOMRect;
      if (this.classList.contains("cx-inspector")) return box(1440 - inspector, 1440);
      if (this.classList.contains("cx-main")) return box(240, 1440 - inspector);
      return rect.call(this);
    };
    try {
      setup();
      await user.click(await screen.findByRole("button", { name: "Hide inspector" }));
      expect(slid).toEqual(["cx-main inset(0 316px 0 0)", "cx-inspector translate(-316px, 0px)"]);
      slid.length = 0;
      await user.click(screen.getByRole("button", { name: "Show inspector" }));
      expect(slid).toEqual(["cx-inspector translate(316px, 0px)"]);
      slid.length = 0;
      await user.click(screen.getByRole("button", { name: "Widen" }));
      expect(slid).toEqual([`cx-inspector translate(${Math.round(window.innerWidth * 0.6) - 360}px, 0px)`]);
    } finally {
      Element.prototype.getBoundingClientRect = rect;
      Reflect.deleteProperty(Element.prototype, "animate");
      root.removeAttribute("style");
      localStorage.clear();
    }
  });

  it("marks the picked choice, and only that one, with the ground that slides", async () => {
    const user = userEvent.setup();
    setup();
    const level = await screen.findByRole("radiogroup", { name: "Level" });
    const marked = () => [...level.querySelectorAll(".cx-seg-thumb")].map((el) => el.parentElement?.textContent);
    expect(marked()).toEqual(["Folders"]);
    await user.click(within(level).getByRole("radio", { name: "Files" }));
    await waitFor(() => expect(marked()).toEqual(["Files"]));
  });

  it("folds the inspector to a strip and opens it again, kept in the browser", async () => {
    const user = userEvent.setup();
    try {
      setup();
      const inspector = await screen.findByRole("complementary", { name: "Inspector" });
      const hide = within(inspector).getByRole("button", { name: "Hide inspector" });
      expect(hide.getAttribute("aria-expanded")).toBe("true");
      await user.click(hide);
      const show = within(inspector).getByRole("button", { name: "Show inspector" });
      expect(show.getAttribute("aria-expanded")).toBe("false");
      expect(inspector.classList.contains("cx-pane-collapsed")).toBe(true);
      // Its content, the width handle and Widen are out of the way while folded.
      expect(document.getElementById(show.getAttribute("aria-controls") ?? "")?.hidden).toBe(true);
      expect(screen.queryByRole("separator", { name: "Inspector width" })).toBeNull();
      expect(within(inspector).queryByRole("button", { name: "Widen" })).toBeNull();
      expect(localStorage.getItem("codeithax.inspectorOpen")).toBe("0");
      // The next visit opens it folded, until it is shown again.
      cleanup();
      setup();
      const again = await screen.findByRole("button", { name: "Show inspector" });
      await user.click(again);
      expect(screen.getByRole("button", { name: "Hide inspector" })).toBeTruthy();
      expect(await screen.findByRole("separator", { name: "Inspector width" })).toBeTruthy();
      expect(localStorage.getItem("codeithax.inspectorOpen")).toBeNull();
    } finally {
      localStorage.removeItem("codeithax.inspectorOpen");
    }
  });

  it("draws a width kept on a wider window no wider than this one allows, also after a resize", async () => {
    localStorage.setItem("codeithax.inspectorWidth", "5000");
    const width = () => document.documentElement.style.getPropertyValue("--inspector-width");
    const before = window.innerWidth;
    try {
      setup();
      await screen.findByRole("separator", { name: "Inspector width" });
      await waitFor(() => expect(width()).toBe(`${Math.round(before * 0.75)}px`));
      act(() => {
        window.innerWidth = 800;
        window.dispatchEvent(new Event("resize"));
      });
      expect(width()).toBe("600px");
    } finally {
      window.innerWidth = before;
      localStorage.removeItem("codeithax.inspectorWidth");
      document.documentElement.style.removeProperty("--inspector-width");
    }
  });

  it("lists the README's reading order under Start here; a folder step opens it here, a file on the Explorer", async () => {
    const user = userEvent.setup();
    const requests = setup();
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const start = await within(inspector).findByRole("region", { name: "Start here" });
    expect(within(start).getByText("README.md")).toBeTruthy();
    expect(
      within(start)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Shapes app/api/routes.py", "The core app/core/"]);
    expect(within(start).getByRole("link", { name: "Shapes" }).getAttribute("href")).toBe(
      "/explorer?symbol=py%3Aapp%2Fapi%2Froutes.py%3A%3Cmodule%3E",
    );
    await user.click(within(start).getByRole("button", { name: "The core" }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/modules"))
          .at(-1)
          ?.searchParams.get("prefix"),
      ).toBe("app/core"),
    );
    // app/core has no README, so nothing is shown under Start here there. The inspector stays, saying what a
    // click does, so the first click on a box does not narrow the drawing under the pointer.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Start here" })).toBeNull());
    expect(inspector.textContent).toContain("Click a folder to see its files, what it uses and what uses it.");
    expect(requests.some((u) => u.pathname.endsWith("/start-here") && u.searchParams.get("path") === "app/core")).toBe(
      true,
    );
  });

  it("offers places to start found in the code when the README gives none, each with its reason (ADR-89)", async () => {
    setup({ noDocs: "readme" });
    const start = await screen.findByRole("region", { name: "Start here" });
    expect(start.textContent).toContain("Found in the code, as README.md links to no code:");
    expect(
      within(start)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([
      "run.py app/run.py: a program starts here",
      "cli.py app/cli.py: runs the command build and 2 more",
      "routes.py app/api/routes.py: answers GET /a",
      "base.py app/core/base.py: 12 files import it",
    ]);
    expect(within(start).getByRole("link", { name: "run.py" }).getAttribute("href")).toContain("app%2Frun.py");
    cleanup();
    setup({ noDocs: "none" });
    expect((await screen.findByRole("region", { name: "Start here" })).textContent).toContain(
      "Found in the code, as no README.md could be read here:",
    );
  });

  it("keeps the inspector up while the next folder's reading order loads", async () => {
    const user = userEvent.setup();
    setup();
    await within(await screen.findByRole("complementary", { name: "Inspector" })).findByRole("region", {
      name: "Start here",
    });
    let dropped = false;
    let busy = false;
    const watch = new MutationObserver(() => {
      if (!document.querySelector("aside.cx-inspector")) dropped = true;
      // The last folder's reading order, while it stands in for the next, says it is loading.
      if (document.querySelector('.cx-start-here[aria-busy="true"]')) busy = true;
    });
    watch.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["aria-busy"] });
    await user.dblClick(screen.getByRole("button", { name: "app/api 2 files · 9 symbols" }));
    await waitFor(() => expect(screen.getByText("app/api/README.md")).toBeTruthy());
    watch.disconnect();
    expect(dropped).toBe(false);
    expect(busy).toBe(true);
    expect(screen.getByRole("region", { name: "Start here" }).getAttribute("aria-busy")).toBeNull();
  });

  it("never shows another workspace's reading order while the next one's loads", async () => {
    const { workspaces, client, letGo } = setup();
    await within(await screen.findByRole("complementary", { name: "Inspector" })).findByRole("region", {
      name: "Start here",
    });
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Start here" })).toBeNull());
    letGo();
    // w2 answers as w1 does: its own reading order shows once it has loaded.
    expect(await screen.findByRole("region", { name: "Start here" })).toBeTruthy();
  });

  it("offers no way back to a folder of the workspace that was open before", async () => {
    const user = userEvent.setup();
    const { workspaces, client, letGo } = setup({ at: "/overview?path=app&level=folder" });
    await user.dblClick(await screen.findByRole("button", { name: "api 2 files · 9 symbols" }));
    expect(await screen.findByRole("button", { name: /^← Back to/ })).toBeTruthy();
    letGo();
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(screen.queryByRole("button", { name: /^← Back to/ })).toBeNull());
  });

  it("redraws only the lines a hover changes, not every box (NFR-04)", async () => {
    const user = userEvent.setup();
    setup({ busy: true });
    const box = await screen.findByRole("button", { name: "f0 2 files · 9 symbols" });
    const before = { ...overviewDraws };
    await user.hover(box);
    await waitFor(() => expect(document.querySelectorAll(".cx-mod-edge-sel")).toHaveLength(1));
    expect(overviewDraws.boxes - before.boxes).toBe(0);
    // f0 has one line: only it changes look (the other 44 stay faint, as past 40 they are already).
    expect(overviewDraws.lines - before.lines).toBe(1);
  });

  it("does not redraw boxes that carry notes or bookmarks on a hover either", async () => {
    const user = userEvent.setup();
    setup({ marks: true });
    const marked = await screen.findByRole("button", { name: "app/api 2 files · 9 symbols 1 open note 1 bookmark" });
    const before = overviewDraws.boxes;
    await user.hover(marked);
    await waitFor(() => expect(document.querySelectorAll(".cx-mod-edge-sel").length).toBeGreaterThan(0));
    expect(overviewDraws.boxes - before).toBe(0);
  });

  it("opens the files of the folder a link names (?path=, Explorer's Show in Overview)", async () => {
    const requests = setup({ at: "/overview?path=app/api" });
    expect(await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" })).toBeTruthy();
    const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
    expect([
      last?.searchParams.get("prefix"),
      last?.searchParams.get("level"),
      last?.searchParams.get("limit"),
    ]).toEqual(["app/api", "file", "2000"]);
    expect(within(screen.getByRole("navigation", { name: "Path" })).getByRole("button", { name: "api" })).toBeTruthy();
  });

  it("exports the graph the view asked for: copies it as Mermaid, downloads DOT, and says when it fails (ADR-67)", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    await user.click(await screen.findByRole("button", { name: "Filters ▸" }));
    await user.click(screen.getByRole("radio", { name: "Medium or high" }));
    await user.click(screen.getByRole("button", { name: "Export" }));
    const box = screen.getByRole("group", { name: "Export the graph" });
    await user.click(within(box).getByRole("button", { name: "Copy" }));
    expect(await within(box).findByText("Copied 3 nodes and 1 edge as Mermaid.")).toBeTruthy();
    expect(await navigator.clipboard.readText()).toBe("mermaid text");
    const asked = requests.filter((u) => u.pathname.endsWith("/graph/export")).at(-1);
    expect(Object.fromEntries(asked?.searchParams ?? [])).toEqual({
      view: "modules",
      format: "mermaid",
      prefix: "",
      level: "folder",
      min_confidence: "medium",
    });
    // Download saves the text under the server's file name.
    const saved: { name: string; text: Promise<string> }[] = [];
    const create = URL.createObjectURL;
    const revoke = URL.revokeObjectURL;
    const click = HTMLAnchorElement.prototype.click;
    let blob: Blob | undefined;
    URL.createObjectURL = (b: Blob) => {
      blob = b as Blob;
      return "blob:x";
    };
    // The URL is let go only after the click, once the download has started.
    let revoked = "";
    URL.revokeObjectURL = (url: string) => {
      revoked = url;
    };
    HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
      if (blob && this.isConnected && !revoked) saved.push({ name: this.download, text: blob.text() });
    };
    try {
      await user.click(within(box).getByRole("radio", { name: "DOT" }));
      await user.click(within(box).getByRole("button", { name: "Download" }));
      expect(
        await within(box).findByText(
          "Saved 3 nodes and 1 edge as app.dot. The graph was cut at its limit, as the view's is; the text says so.",
        ),
      ).toBeTruthy();
      expect(revoked).toBe("");
      await waitFor(() => expect(revoked).toBe("blob:x"), { timeout: 3000 });
    } finally {
      URL.createObjectURL = create;
      URL.revokeObjectURL = revoke;
      HTMLAnchorElement.prototype.click = click;
    }
    expect(saved.map((x) => x.name)).toEqual(["app.dot"]);
    expect(await saved[0]?.text).toBe("dot text");
    await user.click(within(box).getByRole("radio", { name: "GraphML" }));
    await user.click(within(box).getByRole("button", { name: "Download" }));
    expect(await within(box).findByText("Could not export the graph. disk full")).toBeTruthy();
    // An opened cluster exports that cluster's files.
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    await user.dblClick(await screen.findByRole("button", { name: /^api routes/ }));
    await screen.findByRole("button", { name: "lib/shapes.py 2 files · 9 symbols" });
    await user.click(within(box).getByRole("radio", { name: "JSON" }));
    await user.click(within(box).getByRole("button", { name: "Copy" }));
    await within(box).findByText("Copied 3 nodes and 1 edge as JSON.");
    const last = requests.filter((u) => u.pathname.endsWith("/graph/export")).at(-1);
    expect([
      last?.searchParams.get("cluster"),
      last?.searchParams.get("level"),
      last?.searchParams.get("limit"),
    ]).toEqual(["c1", "file", "2000"]);
  });

  it("says when the graph is wider than its pane, shades the side that goes on, and lets keys scroll it", async () => {
    // jsdom lays nothing out: give every box the sizes of a wide graph in a narrow pane.
    const sizes = { scrollWidth: 4096, clientWidth: 600 };
    const saved = Object.keys(sizes).map(
      (k) => [k, Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)] as const,
    );
    for (const [k, v] of Object.entries(sizes))
      Object.defineProperty(HTMLElement.prototype, k, { configurable: true, get: () => v });
    try {
      setup();
      await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
      const canvas = screen.getByRole("figure", { name: "Dependencies between folders" });
      await waitFor(() => expect(screen.getByText(/wider than this pane: scroll sideways/)).toBeTruthy());
      expect(canvas.classList.contains("cx-more-right")).toBe(true);
      expect(canvas.classList.contains("cx-more-left")).toBe(false);
      expect(canvas.tabIndex).toBe(0);
      canvas.scrollLeft = 3496; // the end
      act(() => {
        canvas.dispatchEvent(new Event("scroll"));
      });
      await waitFor(() => expect(screen.getByText(/scroll back to the left/)).toBeTruthy());
      expect(canvas.classList.contains("cx-more-right")).toBe(false);
    } finally {
      for (const [k, d] of saved) {
        if (d) Object.defineProperty(HTMLElement.prototype, k, d);
        else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[k];
      }
    }
  });

  it("draws folders, lists the same dependencies as a table, and drills into a folder", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    expect(screen.getByRole("figure", { name: "Dependencies between folders" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const row = screen.getByRole("row", { name: /app\/api app\/core calls, imports 7/ });
    expect(row).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as graph" }));
    await user.click(await screen.findByRole("button", { name: "Filters ▸" }));
    await user.click(screen.getByRole("radio", { name: "High only" }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/modules"))
          .at(-1)
          ?.searchParams.get("min_confidence"),
      ).toBe("high"),
    );
    await user.dblClick(await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["app/api", "file"]);
    });
    const path = screen.getByRole("navigation", { name: "Path" });
    expect(within(path).getByRole("button", { name: "api" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "routes.py 2 files · 9 symbols" })).toBeTruthy();
    // An opened folder box lists its own files, as the box counts them, not those of its subfolders.
    expect(screen.queryByRole("button", { name: /app\/api\/v2\/views.py/ })).toBeNull();
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/modules"))
        .at(-1)
        ?.searchParams.get("limit"),
    ).toBe("2000");
    expect(screen.getByText(/This folder has more than 2,000 files below it/).textContent).not.toMatch(/deeper path/);
    // A file graph with no edges says so in table view.
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByText("No dependencies between these files.")).toBeTruthy();
    // "Project" steps back to the folder overview of the whole project.
    await user.click(within(path).getByRole("button", { name: "Project" }));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["", "folder"]);
    });
    expect(screen.getByRole("radio", { name: "Folders" }).getAttribute("aria-checked")).toBe("true");
  });

  it("marks the open notes and bookmarks in each folder and file box, but not on cluster boxes (NOTE-05, ADPT-08)", async () => {
    const user = userEvent.setup();
    const { history } = setup({ marks: true });
    // A folder box counts only its own files' notes and bookmarks: app/api/v2 has a box of its own.
    const box = await screen.findByRole("button", { name: "app/api 2 files · 9 symbols 1 open note 1 bookmark" });
    expect(
      within(box)
        .getAllByRole("img")
        .map((m) => [m.textContent, m.className.includes("cx-note-mark-review")]),
    ).toEqual([
      ["✎1", false],
      ["★1", false],
    ]);
    const v2 = screen.getByRole("button", {
      name: "app/api/v2 2 files · 9 symbols 1 open note, 1 needing review 2 bookmarks, 1 needing review",
    });
    expect(
      within(v2)
        .getAllByRole("img")
        .map((m) => [m.textContent, m.className.includes("cx-note-mark-review")]),
    ).toEqual([
      ["✎1", true],
      ["★2", true],
    ]);
    // Files right in the project root are the "project root" box.
    expect(screen.getByRole("button", { name: "project root 2 files · 9 symbols 1 open note" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "app/core 2 files · 9 symbols" })).toBeTruthy();
    // A file box counts its own.
    act(() => history.push("/overview?path=app%2Fapi&level=folder"));
    await user.click(screen.getByRole("radio", { name: "Files" }));
    expect(await screen.findByRole("button", { name: /^routes\.py .* 1 open note 1 bookmark$/ })).toBeTruthy();
    // Cluster boxes have no markers.
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    const cluster = await screen.findByRole("button", { name: /^api routes/ });
    expect(within(cluster).queryByRole("img")).toBeNull();
  });

  it("opens the root folder as the files directly in the project root", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.dblClick(await screen.findByRole("button", { name: "project root 2 files · 9 symbols" }));
    expect(await screen.findByRole("button", { name: "setup.py 2 files · 9 symbols" })).toBeTruthy();
    // A name in the right-to-left box (its ellipsis is on the left) is isolated left to right, so the
    // underscores of __init__.py stay where they are.
    const init = screen.getByRole("button", { name: "__init__.py 2 files · 9 symbols" });
    expect(init.querySelector(".cx-mod-name > bdi")?.textContent).toBe("__init__.py");
    expect(screen.queryByRole("button", { name: /app\/api\/routes.py/ })).toBeNull();
    expect(within(screen.getByRole("navigation", { name: "Path" })).getByText("/ files in the root")).toBeTruthy();
    const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
    expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["", "file"]);
  });

  it("shows the folders under a path, and words the truncation note for the view", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: "app/api 2 files · 9 symbols" });
    act(() => requests.history.push("/overview?path=%2Fapp%2F&level=folder"));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/modules")).at(-1);
      expect([last?.searchParams.get("prefix"), last?.searchParams.get("level")]).toEqual(["app", "folder"]);
    });
    expect(within(screen.getByRole("navigation", { name: "Path" })).getByRole("button", { name: "app" })).toBeTruthy();
    expect(
      await screen.findByText(
        /Only the 3 folders with the most symbols are shown\. Pick a folder in Files, then Folders/,
      ),
    ).toBeTruthy();
    // At file level there are no folder boxes on screen, so the note says how to reach them.
    await user.click(screen.getByRole("radio", { name: "Files" }));
    expect(
      await screen.findByText(
        "Only the 2 files with the most symbols are shown. Switch to Folders and open a box, or pick a folder in Files, to see the files in it.",
      ),
    ).toBeTruthy();
  });

  it("shows module clusters by name, opens one to list all its files, and goes back (ADPT-01)", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: /^app\/api / });
    act(() => requests.history.push("/overview?path=app&level=folder"));
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    const box = await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" });
    expect(box.getAttribute("title")).toBe("api routes, in app/api");
    expect(screen.getByRole("button", { name: "shapes 2 files · 9 symbols" }).getAttribute("title")).toBe(
      "shapes, in the project root",
    );
    expect(screen.getByText(/Only the 2 largest clusters are shown/)).toBeTruthy();
    const asked = requests.filter((u) => u.searchParams.get("level") === "cluster").at(-1);
    expect(asked?.searchParams.get("prefix")).toBe("app");
    // The table names clusters, not their ids.
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByRole("row", { name: /api routes shapes calls 4/ })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as graph" }));
    await user.dblClick(screen.getByRole("button", { name: "api routes 2 files · 9 symbols" }));
    // An opened cluster lists all its files, wherever they are.
    expect(await screen.findByRole("button", { name: /^lib\/shapes.py / })).toBeTruthy();
    const files = requests.filter((u) => u.searchParams.get("cluster")).at(-1);
    expect(files?.searchParams.get("cluster")).toBe("c1");
    expect(files?.searchParams.get("level")).toBe("file");
    expect(files?.searchParams.get("prefix")).toBe("");
    const crumbs = screen.getByRole("navigation", { name: "Path" });
    expect(crumbs.textContent).toBe("Project / Clusters / api routes");
    // Back returns to the clusters under the path the cluster was opened from, as the Clusters crumb does.
    await user.click(screen.getByRole("button", { name: "← Back to clusters" }));
    expect(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" })).toBeTruthy();
    expect(
      requests
        .filter((u) => u.searchParams.get("level") === "cluster")
        .at(-1)
        ?.searchParams.get("prefix"),
    ).toBe("app");
    await user.dblClick(screen.getByRole("button", { name: "api routes 2 files · 9 symbols" }));
    await screen.findByRole("button", { name: /^lib\/shapes.py / });
    await user.click(within(crumbs).getByRole("button", { name: "Clusters" }));
    expect(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" })).toBeTruthy();
    expect(
      requests
        .filter((u) => u.searchParams.get("level") === "cluster")
        .at(-1)
        ?.searchParams.get("prefix"),
    ).toBe("app");
  });

  it("renames an opened cluster, gives back its computed name, and pins it (ADPT-01, ADR-47)", async () => {
    const user = userEvent.setup();
    const { patches } = setup();
    await screen.findByRole("button", { name: /^app\/api / });
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    await user.dblClick(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" }));
    const panel = await screen.findByRole("region", { name: "This cluster" });
    const field = within(panel).getByRole("textbox", { name: "Cluster name" });
    expect((field as HTMLInputElement).value).toBe("api routes");
    expect(within(panel).queryByRole("button", { name: /Use the computed name/ })).toBeNull();
    await user.clear(field);
    await user.type(field, "  web   api {Enter}");
    // The new name shows in the path, and the clusters read again carry it.
    const crumbs = screen.getByRole("navigation", { name: "Path" });
    await waitFor(() => expect(crumbs.textContent).toBe("Project / Clusters / web api"));
    expect(patches).toEqual([{ name: "web   api" }]);
    expect(aloud()).toBe("Cluster changed");
    expect(within(panel).getByText(/Computed name: api routes\./)).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Use the computed name (api routes)" }));
    await waitFor(() => expect(crumbs.textContent).toBe("Project / Clusters / api routes"));
    expect(patches.at(-1)).toEqual({ name: "" });
    const pin = within(panel).getByRole("checkbox", { name: /Pin: keep these files together/ });
    expect((pin as HTMLInputElement).checked).toBe(false);
    await user.click(pin);
    await waitFor(() => expect((pin as HTMLInputElement).checked).toBe(true));
    expect(patches.at(-1)).toEqual({ pinned: true });
    await user.clear(field);
    await user.type(field, "late{Enter}");
    expect((await within(panel).findByRole("alert")).textContent).toMatch(
      /Could not change this cluster\. .*no cluster 'c1'/,
    );
    expect(crumbs.textContent).toBe("Project / Clusters / api routes");
    await user.click(within(crumbs).getByRole("button", { name: "Clusters" }));
    expect(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" })).toBeTruthy();
  });

  it("stays where the person went when a cluster's new name is confirmed after they left it", async () => {
    const user = userEvent.setup();
    const { patches, history, letGo } = setup();
    await user.click(await screen.findByRole("radio", { name: "Clusters" }));
    await user.dblClick(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" }));
    const panel = await screen.findByRole("region", { name: "This cluster" });
    const field = within(panel).getByRole("textbox", { name: "Cluster name" });
    await user.clear(field);
    await user.type(field, "slow{Enter}");
    await waitFor(() => expect(patches).toEqual([{ name: "slow" }]));
    await user.click(
      within(screen.getByRole("navigation", { name: "Path" })).getByRole("button", { name: "Clusters" }),
    );
    letGo();
    // The clusters carry the new name; the address opens none of them again.
    expect(await screen.findByRole("button", { name: "slow 2 files · 9 symbols" })).toBeTruthy();
    expect(history.location.search).not.toContain("cluster=");
  });

  it("says when the cluster to rename could not be loaded", async () => {
    const user = userEvent.setup();
    setup({ clustersFail: true });
    await screen.findByRole("button", { name: /^app\/api / });
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    await user.dblClick(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText(/Could not load the clusters\. .*disk full/)).toBeTruthy();
    expect(within(inspector).queryByRole("textbox", { name: "Cluster name" })).toBeNull();
  });

  it("says when an opened cluster is gone and offers the clusters again", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("button", { name: /^app\/api / });
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    await user.dblClick(await screen.findByRole("button", { name: "shapes 2 files · 9 symbols" }));
    expect(
      await screen.findByText(/Could not load this cluster's files: the clusters may have changed\./),
    ).toBeTruthy();
    // The inspector says so too, with nothing to rename or pin.
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("This cluster is gone: the clusters were computed again.")).toBeTruthy();
    expect(within(inspector).queryByRole("textbox", { name: "Cluster name" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show the clusters again" }));
    expect(await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" })).toBeTruthy();
  });

  it("shows the clusters under a path, and tells apart clusters with one name", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await screen.findByRole("button", { name: /^app\/api / });
    await user.click(screen.getByRole("radio", { name: "Clusters" }));
    await screen.findByRole("button", { name: "api routes 2 files · 9 symbols" });
    act(() => requests.history.push("/overview?path=dup&level=cluster"));
    expect(await screen.findByRole("button", { name: "shapes (dup/a) 2 files · 9 symbols" })).toBeTruthy();
    // Two that share their folder too are numbered.
    expect(screen.getByRole("button", { name: "shapes (project root, 1 of 2) 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "shapes (project root, 2 of 2) 2 files · 9 symbols" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "io 2 files · 9 symbols" })).toBeTruthy();
    const last = requests.filter((u) => u.pathname.endsWith("/graph/modules")).at(-1);
    expect(last?.searchParams.get("level")).toBe("cluster");
    expect(last?.searchParams.get("prefix")).toBe("dup");
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    expect(screen.getByRole("row", { name: /shapes \(dup\/a\) shapes \(project root, 1 of 2\) calls 1/ })).toBeTruthy();
    // So does a breadcrumb.
    await user.click(within(screen.getByRole("navigation", { name: "Path" })).getByRole("button", { name: "Project" }));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/graph/modules"))
          .at(-1)
          ?.searchParams.get("prefix"),
      ).toBe(""),
    );
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/graph/modules"))
        .at(-1)
        ?.searchParams.get("level"),
    ).toBe("cluster");
  });
});
