import { createApiClient } from "@codeithax/api-client";
import { LINES } from "@codeithax/ui-core/views/explorer/FileCode.tsx";
import { panelDraws } from "@codeithax/ui-core/views/overview/BoxPanel.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

const PATHS = [
  "setup.py",
  "app/a.py",
  "app/b.py",
  "app/sub/c.py",
  ...Array.from({ length: 10 }, (_, i) => `lib/l${i}.py`),
];
const folderOf = (p: string) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : ".");
/** Which file uses which, how often. */
const USES: [string, string, number][] = [
  ["app/a.py", "app/b.py", 9],
  ["app/a.py", "lib/l0.py", 2],
  ["app/b.py", "lib/l1.py", 3],
  ["app/b.py", "app/sub/c.py", 1],
  ["setup.py", "app/a.py", 4],
];
const RUN = "py:app/a.py:run";

function setup(at = "/overview", opts: { fail?: string; capped?: boolean; lines?: number; twins?: boolean } = {}) {
  const asked: URL[] = [];
  const sym = (id: string, name: string, kind: string) => ({
    id,
    name,
    qualname: name,
    kind,
    path: "app/a.py",
    lang: "py",
    start_line: 1,
    end_line: 2,
    signature: null,
    docstring: null,
    is_test: false,
  });
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    asked.push(url);
    const p = url.pathname.replace("/api/v1/ws/w1", "");
    const q = url.searchParams;
    if (opts.fail === p)
      return new Response(JSON.stringify({ title: "error", status: 500, detail: "disk full" }), {
        status: 500,
        headers: { "content-type": "application/problem+json" },
      });
    const body = (() => {
      if (p === "/api/v1/hello") return { version: "0.1.0" };
      if (p === "/api/v1/ws") return [{ id: "w1", name: "p", root: "/p", watch: "off" }];
      if (p === "/start-here") return { path: "", doc_path: "README.md", found: false, steps: [], truncated: false };
      if (p === "/files") {
        const items = q.get("offset") === "0" ? PATHS.map((path) => ({ path, lang: "py", status: "fresh" })) : [];
        return { counts: { fresh: PATHS.length }, items, limit: 500, offset: 0 };
      }
      if (p === "/clusters")
        return { path_prefix: "", clusters: [{ id: "c1", name: "core", members: ["app/a.py", "lib/l0.py"] }] };
      if (p === "/outline") {
        const run = { ...sym(RUN, "run", "function"), children: [] };
        const path = q.get("path") ?? "";
        const module = { ...sym(`py:${path}:<module>`, "a", "module"), children: path === "app/a.py" ? [run] : [] };
        return { path, items: [module] };
      }
      if (p === "/source") {
        const total = q.get("path") === "app/a.py" ? (opts.lines ?? LINES + 5) : 2;
        const start = Number(q.get("start"));
        const end = Math.min(Number(q.get("end")), total);
        const lines = Array.from({ length: end - start + 1 }, (_, i) => (start + i === 1 ? "def run():" : "    x = 1"));
        if (lines.length > 5000) throw new Error("the server gives 5,000 lines at most");
        return {
          path: q.get("path"),
          lang: "py",
          start_line: start,
          end_line: end,
          total_lines: total,
          lines,
          stale: false,
        };
      }
      if (p === "/definition") return { match: "definition", name: "run", symbol: sym(RUN, "run", "function") };
      if (p === "/symbol") return { ...sym(q.get("id") ?? "", "run", "function"), callers: [], callees: [] };
      if (p === "/tests/for" || p === "/notes" || p === "/tests" || p === "/bookmarks" || p === "/node-styles")
        return { items: [], total: 0, categories: [] };
      if (p !== "/graph/modules") return {};
      const level = q.get("level") ?? "folder";
      if (level === "cluster") {
        // Under a folder the server leaves out clusters with nothing in it, and counts only what is in it.
        const under = Boolean(q.get("prefix"));
        const twin = opts.twins ? [{ name: "other", folder: "web" }] : [];
        const all = [{ name: "core", folder: "" }, { name: "other", folder: "lib" }, ...twin];
        const nodes = all.map((n, i) => ({ id: `cluster:c${i + 1}`, ...n, files: under ? 1 : 2, symbols: 3 }));
        const link = (dst: string, count: number) => ({ src: "cluster:c1", dst, kind: "calls", count });
        return {
          path_prefix: q.get("prefix") ?? "",
          level,
          nodes: under
            ? nodes.filter((n) => (q.get("prefix") === "lib" ? n.folder === "lib" : n.name === "core"))
            : nodes,
          edges: under ? [] : [link("cluster:c2", 5), ...(opts.twins ? [link("cluster:c3", 2)] : [])],
          truncated: false,
        };
      }
      // As the server does: only boxes under the prefix, and only the lines between them.
      const prefix = q.get("prefix") ?? "";
      const shown = PATHS.filter((f) => !prefix || f.startsWith(`${prefix}/`));
      const of = (f: string) => (level === "file" ? f : folderOf(f));
      return {
        path_prefix: prefix,
        level,
        // Past its cap the server leaves out the smallest.
        nodes: [...new Set(shown.map(of))]
          .filter((id) => prefix || !opts.capped || id !== "app/a.py")
          .map((id) => ({
            id,
            files: shown.filter((f) => of(f) === id).length,
            symbols: 3,
            external_in: 0,
            external_out: 0,
          })),
        // None of them is a high-confidence one.
        edges: USES.filter(
          ([a, b]) => q.get("min_confidence") !== "high" && shown.includes(a) && shown.includes(b) && of(a) !== of(b),
        ).map(([a, b, count]) => ({
          src: of(a),
          dst: of(b),
          kind: "calls",
          count,
        })),
        truncated: Boolean(opts.capped) && !prefix,
      };
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [at] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { asked, history };
}

const box = (name: RegExp) => screen.findByRole("button", { name });
const details = (name: string) => screen.findByRole("region", { name: `Details of ${name}` });
const rows = async (panel: HTMLElement, name: string) => {
  const list = await within(panel).findByRole("region", { name });
  return within(list)
    .queryAllByRole("listitem")
    .map((li) => li.textContent);
};

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("a picked box's details on the Overview (VIEW-01; owner, 2026-12-24)", () => {
  it("shows a folder's own files, what it uses and what uses it, and each of those goes on", async () => {
    const user = userEvent.setup();
    setup();
    await user.click(await box(/^app 2 files/));
    const panel = await details("app");
    expect(within(panel).getByText("2 files · 3 symbols")).toBeTruthy();
    // Its own files, not its subfolder's; most uses first.
    await waitFor(async () => expect(await rows(panel, "Files")).toEqual(["a.py", "b.py"]));
    expect(await rows(panel, "Uses")).toEqual(["lib5 uses", "app/sub1 use"]);
    expect(await rows(panel, "Used by")).toEqual(["project root4 uses"]);
    // A folder it uses is picked on the map, and its details take over.
    await user.click(within(panel).getByRole("button", { name: /^lib/ }));
    expect((await box(/^lib 10 files/)).getAttribute("aria-pressed")).toBe("true");
    const lib = await details("lib");
    expect(document.activeElement).toBe(lib); // the pressed row is gone
    expect(await rows(lib, "Uses")).toEqual([]);
    expect(within(lib).getByText("Nothing else in this project.")).toBeTruthy();
    // A long list starts short.
    expect(await rows(lib, "Files")).toHaveLength(8);
    await user.click(within(lib).getByRole("button", { name: "Show all 10" }));
    expect(await rows(lib, "Files")).toHaveLength(10);
  });

  it("opens a file of the folder at its code, a name in it at its definition, and goes back step by step", async () => {
    const user = userEvent.setup();
    const { asked, history } = setup();
    await user.click(await box(/^app 2 files/));
    const panel = await details("app");
    await user.click(await within(panel).findByRole("button", { name: "a.py" }));
    const code = await within(panel).findByRole("list", { name: "Code of app/a.py" });
    expect(document.activeElement).toBe(panel); // the pressed row is gone: reading goes on from the top
    // A long file loads in parts.
    expect(within(code).getAllByRole("listitem")).toHaveLength(LINES);
    await user.click(within(panel).getByRole("button", { name: `Show more (${LINES} of ${LINES + 5} lines)` }));
    await waitFor(() => expect(within(code).getAllByRole("listitem")).toHaveLength(LINES + 5));
    expect(within(panel).queryByRole("button", { name: /^Show more/ })).toBeNull();
    await user.click(within(code).getByRole("button", { name: "run", hidden: true }));
    const asks = asked.find((u) => u.pathname.endsWith("/definition"))?.searchParams;
    expect([asks?.get("path"), asks?.get("line"), asks?.get("column")]).toEqual(["app/a.py", "1", "5"]);
    // The function as everywhere else: its code, relations and tests.
    expect(await within(panel).findByRole("tablist", { name: "Symbol views" })).toBeTruthy();
    expect(history.location.pathname).toBe("/overview");
    await user.click(within(panel).getByRole("button", { name: "← Back to app/a.py" }));
    expect(await within(panel).findByRole("list", { name: "Code of app/a.py" })).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "← Back to app" }));
    expect(await rows(panel, "Files")).toEqual(["a.py", "b.py"]);
  });

  it("shows a file box's code first, its symbols, and what it uses outside the folder shown too", async () => {
    const user = userEvent.setup();
    const { history } = setup("/overview?path=app");
    await user.click(await box(/^a\.py 1 file/));
    const panel = await details("app/a.py");
    expect(await within(panel).findByRole("list", { name: "Code of app/a.py" })).toBeTruthy();
    await user.click(within(panel).getByRole("tab", { name: "Relations" }));
    // lib/l0.py and setup.py are not on this drawing.
    expect(await rows(panel, "Uses")).toEqual(["app/b.py9 uses", "lib/l0.py2 uses"]);
    expect(await rows(panel, "Used by")).toEqual(["setup.py4 uses"]);
    await user.click(within(panel).getByRole("tab", { name: "Symbols" }));
    // Not the file itself, which is a symbol too.
    expect((await within(panel).findAllByRole("listitem")).map((li) => li.textContent)).toEqual(["fn run"]);
    // One off the drawing opens its folder, with it picked.
    await user.click(within(panel).getByRole("tab", { name: "Relations" }));
    await user.click(await within(panel).findByRole("button", { name: /^lib\/l0\.py/ }));
    expect((await box(/^l0\.py 1 file/)).getAttribute("aria-pressed")).toBe("true");
    const l0 = await details("lib/l0.py");
    await waitFor(() => expect(document.activeElement).toBe(l0));
    await user.click(within(l0).getByRole("button", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(history.location.search).toContain("l0.py");
  });

  it("closes with Close, Escape or a second click, and a folder's files open on the map from it", async () => {
    const user = userEvent.setup();
    setup();
    const gone = () => waitFor(() => expect(screen.queryByRole("region", { name: "Details of app" })).toBeNull());
    await user.click(await box(/^app 2 files/));
    await user.click(within(await details("app")).getByRole("button", { name: "Close" }));
    await gone();
    expect(screen.getByText(/^Click a folder to see its files/)).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("figure", { name: "Dependencies between folders" }));
    await user.click(await box(/^app 2 files/));
    await user.keyboard("{Escape}");
    await gone();
    // From inside the pane too.
    await user.click(await box(/^app 2 files/));
    await user.click(await within(await details("app")).findByRole("button", { name: "a.py" }));
    await within(await details("app")).findByRole("list", { name: "Code of app/a.py" });
    await user.keyboard("{Escape}");
    await gone();
    await user.click(await box(/^app 2 files/));
    await user.click(await box(/^app 2 files/));
    await gone();
    await user.click(await box(/^app 2 files/));
    await user.click(within(await details("app")).getByRole("button", { name: "Show its files on the map" }));
    expect(await box(/^a\.py 1 file/)).toBeTruthy();
    expect(screen.getByText(/^Click a file to see its code/)).toBeTruthy();
    const files = screen.getByRole("figure", { name: "Dependencies between files" });
    await waitFor(() => expect(document.activeElement).toBe(files));
  });

  it("opens a folded inspector for a click, but not before a double click could have come", async () => {
    const user = userEvent.setup();
    localStorage.setItem("codeithax.inspectorOpen", "0");
    setup();
    const app = await box(/^app 2 files/);
    const pane = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(app);
    expect(pane.classList.contains("cx-pane-collapsed")).toBe(true);
    await waitFor(() => expect(pane.classList.contains("cx-pane-collapsed")).toBe(false));
    await user.click(within(pane).getByRole("button", { name: "Hide inspector" }));
    await user.dblClick(await box(/^lib 10 files/));
    await box(/^l0\.py 1 file/);
    await new Promise((r) => setTimeout(r, 600));
    expect(pane.classList.contains("cx-pane-collapsed")).toBe(true);
  });

  it("shows a cluster's files wherever they are, by the clusters' names", async () => {
    const user = userEvent.setup();
    setup("/overview?level=cluster");
    await user.click(await box(/^core 2 files/));
    const panel = await details("core");
    await waitFor(async () => expect(await rows(panel, "Files")).toEqual(["app/a.py", "lib/l0.py"]));
    expect(await rows(panel, "Uses")).toEqual(["other5 uses"]);
    // A file of it has the relations of a file.
    await user.click(within(panel).getByRole("button", { name: "app/a.py" }));
    await user.click(await within(panel).findByRole("tab", { name: "Relations" }));
    expect(await rows(panel, "Uses")).toEqual(["app/b.py9 uses", "lib/l0.py2 uses"]);
  });

  it("does not draw the details again when another box is pointed at (NFR-04)", async () => {
    const user = userEvent.setup();
    setup();
    await user.click(await box(/^lib 10 files/));
    expect(await rows(await details("lib"), "Used by")).toEqual(["app5 uses"]);
    const lit = () => [...document.querySelectorAll(".cx-mod-edge-sel title")].map((t) => t.textContent);
    await user.unhover(await box(/^lib 10 files/));
    expect(lit()).toEqual(["app uses lib: 5 (calls)"]);
    const before = panelDraws.count;
    await user.hover(await box(/^project root 1 file/));
    await waitFor(() => expect(lit()).toEqual(["project root uses app: 4 (calls)"]));
    expect(panelDraws.count).toBe(before);
  });

  it("opens the same details from the table's names", async () => {
    const user = userEvent.setup();
    setup("/overview?table=true");
    const row = await screen.findByRole("row", { name: /^app lib/ });
    await user.click(within(row).getByRole("button", { name: "lib" }));
    expect(await details("lib")).toBeTruthy();
  });

  it("counts a cluster's uses in the whole project, also of one that is hidden, whose details still open", async () => {
    const user = userEvent.setup();
    localStorage.setItem("codeithax.overview.hidden.w1", JSON.stringify(["cluster:c2"]));
    setup("/overview?level=cluster");
    await user.click(await box(/^core 2 files/));
    const panel = await details("core");
    expect(await rows(panel, "Uses")).toEqual(["other5 uses"]);
    await user.click(within(panel).getByRole("button", { name: /^other/ }));
    expect(await rows(await details("other"), "Used by")).toEqual(["core5 uses"]);
  });

  it("says a filter left the uses out, never that there are none", async () => {
    const user = userEvent.setup();
    setup("/overview?confidence=high");
    await user.click(await box(/^app 2 files/));
    const panel = await details("app");
    expect(await within(panel).findAllByText(/^None this certain\. Choose All edges under Filters/)).toHaveLength(2);
    expect(within(panel).queryByText(/^Nothing/)).toBeNull();
  });

  it("counts and names clusters in the whole project when the map shows one folder", async () => {
    const user = userEvent.setup();
    setup("/overview?level=cluster&path=app", { twins: true });
    await user.click(await box(/^core 1 file/));
    const panel = await details("core");
    expect(await within(panel).findByText("2 files · 3 symbols")).toBeTruthy();
    expect(await rows(panel, "Files")).toEqual(["app/a.py", "lib/l0.py"]);
    // Two clusters with one name, neither on the map.
    expect(await rows(panel, "Uses")).toEqual(["other (lib)5 uses", "other (web)2 uses"]);
  });

  it("names a cluster in its heading as in the lists when its twin is not on the map", async () => {
    const user = userEvent.setup();
    setup("/overview?level=cluster&path=lib", { twins: true });
    await user.click(await box(/^other 1 file/));
    const panel = await details("other (lib)");
    expect(within(panel).getByRole("heading", { name: "other (lib)" })).toBeTruthy();
    expect(await rows(panel, "Used by")).toEqual(["core5 uses"]);
  });

  it("shows a hidden folder again when its files are asked for on the map", async () => {
    const user = userEvent.setup();
    localStorage.setItem("codeithax.overview.hidden.w1", JSON.stringify(["lib", "app/sub"]));
    setup();
    await user.click(await box(/^app 2 files/));
    await user.click(await within(await details("app")).findByRole("button", { name: /^lib/ }));
    await user.click(within(await details("lib")).getByRole("button", { name: "Show its files on the map" }));
    expect(await box(/^l0\.py 1 file/)).toBeTruthy();
    // Only that one comes back.
    expect(screen.queryByRole("button", { name: "Show lib again" })).toBeNull();
    expect(screen.getByRole("button", { name: "Show app/sub again" })).toBeTruthy();
  });

  it("loads a file longer than the server gives at once part by part", async () => {
    const user = userEvent.setup();
    const { asked } = setup("/overview?path=app", { lines: 6000 });
    await user.click(await box(/^a\.py 1 file/));
    const panel = await details("app/a.py");
    await user.click(await within(panel).findByRole("button", { name: /^Show more/ }));
    await within(panel).findByRole("button", { name: "Show more (800 of 6,000 lines)" });
    const parts = asked.filter((u) => u.pathname.endsWith("/source")).map((u) => u.searchParams);
    expect(parts.map((q) => [q.get("start"), q.get("end")])).toEqual([
      ["1", "400"],
      ["401", "800"],
    ]);
  });

  it("keeps the code in view when more of it cannot be loaded", async () => {
    const user = userEvent.setup();
    const opts: { fail?: string } = {};
    setup("/overview?path=app", opts);
    await user.click(await box(/^a\.py 1 file/));
    const panel = await details("app/a.py");
    const more = await within(panel).findByRole("button", { name: /^Show more/ });
    opts.fail = "/source";
    await user.click(more);
    expect(await within(panel).findByText("Could not load more of the code. disk full")).toBeTruthy();
    expect(within(panel).getByRole("list", { name: "Code of app/a.py" })).toBeTruthy();
  });

  it("says a file past the server's cap was not counted, never that it uses nothing", async () => {
    const user = userEvent.setup();
    setup("/overview?path=app", { capped: true });
    await user.click(await box(/^a\.py 1 file/));
    const panel = await details("app/a.py");
    await user.click(within(panel).getByRole("tab", { name: "Relations" }));
    expect(await within(panel).findByText(/^Not counted for this file: only the 2,000 files/)).toBeTruthy();
    expect(within(panel).queryByText(/^Nothing/)).toBeNull();
  });

  it("says when the code or the files cannot be loaded", async () => {
    const user = userEvent.setup();
    setup("/overview?path=app", { fail: "/source" });
    await user.click(await box(/^a\.py 1 file/));
    expect(await within(await details("app/a.py")).findByText("Could not load the code. disk full")).toBeTruthy();
    cleanup();
    setup("/overview", { fail: "/files" });
    await user.click(await box(/^app 2 files/));
    expect(await within(await details("app")).findByText("Could not load its files. disk full")).toBeTruthy();
  });
});
