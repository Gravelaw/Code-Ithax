import { createApiClient } from "@codeithax/api-client";
import { overlaySummary } from "@codeithax/ui-core/views/overview/Overlay.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

type Marks = Record<string, [marked: number, total: number]>;
const FOLDERS: Record<string, Marks> = {
  cycles: { ".": [0, 2], app: [2, 3], lib: [1, 6] },
  unused: { app: [1, 9], lib: [5, 6] },
  untested: { ".": [1, 2], app: [0, 9], lib: [3, 6] },
};
const FILES: Record<string, Marks> = {
  cycles: { "app/a.py": [1, 1], "app/b.py": [0, 1] },
  unused: { "app/a.py": [2, 3] },
  untested: { "app/a.py": [1, 3] },
};
const pair = (long: string[], short: string[]) => [
  { files: ["app/a.py", "app/c.py", "lib/x.py"], nodes: long },
  { files: ["lib/y.py", "lib/z.py"], nodes: short },
];
const CYCLES = {
  folder: pair(["app", "lib"], ["lib"]),
  file: pair(["app/a.py", "app/c.py"], ["app/sub/y.py"]),
  cluster: pair(["cluster:1", "cluster:2"], ["cluster:2"]),
};

function setup(tests = 4) {
  const asked: URL[] = [];
  const node = (id: string) => ({ id, files: 2, symbols: 9, external_in: 0, external_out: 0 });
  const symbol = (name: string) => ({ id: `py:app/a.py:${name}`, qualname: name, path: "app/a.py", start_line: 7 });
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    asked.push(url);
    const at = url.pathname.replace("/api/v1/ws/w1", "");
    const q = url.searchParams;
    const body = (() => {
      if (at === "/api/v1/hello") return { version: "0.1.0" };
      if (at === "/api/v1/ws") return [{ id: "w1", name: "p", root: "/p", watch: "off" }];
      if (at === "/start-here") return { path: "", doc_path: null, found: false, steps: [], truncated: false };
      if (at === "/tests") return { items: [], total: tests };
      if (at === "/stats/health") return { unused: { count: 2, items: [symbol("old"), symbol("older")] } };
      if (at === "/tests/gaps") return { total: 1, items: [symbol("fresh")] };
      // What the picked box's details read.
      if (at === "/files") return { counts: {}, items: [], limit: 500, offset: 0 };
      if (at === "/clusters") return { path_prefix: "", clusters: [] };
      if (at === "/outline") return { path: q.get("path"), items: [] };
      if (at === "/source")
        return {
          path: q.get("path"),
          lang: "py",
          start_line: 1,
          end_line: 1,
          total_lines: 1,
          lines: ["x"],
          stale: false,
        };
      if (at !== "/graph/modules") return {};
      const level = (q.get("level") ?? "folder") as keyof typeof CYCLES;
      const files = level === "file";
      if (level === "cluster")
        return {
          path_prefix: "",
          level,
          nodes: ["1", "2", "3"].map((i) => ({ ...node(`cluster:${i}`), name: `part ${i}`, folder: "" })),
          edges: [],
          truncated: false,
          overlay: {
            kind: "cycles",
            marks: [1, 2, 0].map((marked, i) => ({ id: `cluster:${i + 1}`, marked, total: 3 })),
            links: [],
            cycles: CYCLES.cluster,
          },
        };
      const kind = q.get("overlay");
      const marks = kind && (files ? FILES : FOLDERS)[kind];
      return {
        path_prefix: q.get("prefix") ?? "",
        level: files ? "file" : "folder",
        nodes: (files ? ["app/a.py", "app/b.py"] : [".", "app", "lib"]).map(node),
        edges: files
          ? []
          : [
              { src: "app", dst: "lib", kind: "imports", count: 2, disputed: 0 },
              { src: ".", dst: "app", kind: "calls", count: 1, disputed: 0 },
            ],
        truncated: false,
        overlay: marks
          ? {
              kind,
              marks: Object.entries(marks).map(([id, [marked, total]]) => ({ id, marked, total })),
              links: kind === "cycles" && !files ? [{ src: "app", dst: "lib" }] : [],
              cycles: kind === "cycles" ? CYCLES[level] : [],
            }
          : null,
      };
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: ["/overview"] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { asked, history };
}

const box = (name: RegExp) => screen.findByRole("button", { name });
const pick = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
  const filters = await screen.findByRole("button", { name: /^Filters/ });
  if (filters.getAttribute("aria-pressed") === "false") await user.click(filters);
  const marks = screen.getByRole("radiogroup", { name: "Mark on the boxes" });
  await user.click(within(marks).getByRole("radio", { name }));
};

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("Overlays on the Overview (VIEW-07)", () => {
  it("marks import cycles on the boxes and the lines between them, and lists each cycle's files", async () => {
    const user = userEvent.setup();
    setup();
    expect((await box(/^app 2 files · 9 symbols/)).className).toBe("cx-mod");
    expect(document.querySelectorAll(".cx-mod-edge-cycle")).toHaveLength(0);
    await pick(user, "Import cycles");
    // The count in words, and a stripe that widens with the share: 2 of 3, 1 of 6, none.
    expect((await box(/^app 2 of 3 in a cycle/)).className).toContain("cx-mod-mark-2");
    expect((await box(/^lib 1 of 6 in a cycle/)).className).toContain("cx-mod-mark-1");
    expect((await box(/^project root 0 of 2 in a cycle/)).className).toBe("cx-mod");
    expect(screen.getByText(/^3 of 11 files here are in an import cycle/)).toBeTruthy();
    const lines = document.querySelectorAll(".cx-mod-edge-cycle title");
    expect([...lines].map((t) => t.textContent)).toEqual(["app uses lib: 2 (imports), part of an import cycle"]);
    const panel = screen.getByRole("region", { name: "Import cycles" });
    expect(within(panel).getAllByRole("region")).toHaveLength(2);
    // A picked box keeps the cycles that pass through it; a file opens its folder with the file picked.
    await user.click(await box(/^app 2 of 3/));
    expect(within(panel).getAllByRole("region")).toHaveLength(1);
    await user.click(within(panel).getByRole("button", { name: "app/a.py" }));
    const file = await box(/^a\.py in an import cycle/);
    expect(file.getAttribute("aria-pressed")).toBe("true");
    expect(await box(/^b\.py in no cycle/)).toBeTruthy();
    // Back to no mark: the sizes again.
    await pick(user, "Nothing");
    expect(await box(/^a\.py 2 files · 9 symbols/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Import cycles" })).toBeNull();
  });

  it("keeps a cycle's lines clear while another box is picked, and lists only cycles of the boxes shown", async () => {
    const user = userEvent.setup();
    setup();
    await pick(user, "Import cycles");
    const line = (title: RegExp) =>
      [...document.querySelectorAll(".cx-mod-edge")].find((l) =>
        title.test(l.querySelector("title")?.textContent ?? ""),
      );
    await user.click(await box(/^project root 0 of 2/));
    expect(
      within(screen.getByRole("region", { name: "Import cycles" })).getByText("None through project root."),
    ).toBeTruthy();
    expect(line(/^app uses lib/)?.classList.contains("cx-mod-edge-faint")).toBe(false);
    expect(line(/^app uses lib/)?.classList.contains("cx-mod-edge-sel")).toBe(false);
    // Each head is in its line's colour, from a marker that is there.
    const head = (title: RegExp) => {
      const id = /^url\(#(.*)\)$/.exec(line(title)?.getAttribute("marker-end") ?? "")?.[1];
      return id && document.getElementById(id)?.querySelector("path")?.getAttribute("class");
    };
    expect(head(/^app uses lib/)).toBe("cx-mk cx-mk-cycle");
    expect(head(/^project root uses app/)).toBe("cx-mk cx-mk-hot");
    await user.click(await box(/^lib 1 of 6/));
    // The picked box's own cycle lines take both classes, so they get the accent colour and stay dashed.
    expect(line(/^app uses lib/)?.classList.contains("cx-mod-edge-cycle")).toBe(true);
    expect(line(/^app uses lib/)?.classList.contains("cx-mod-edge-sel")).toBe(true);
    expect(line(/^project root uses app/)?.classList.contains("cx-mod-edge-faint")).toBe(true);
    expect(head(/^app uses lib/)).toBe("cx-mk cx-mk-hot");
    expect(head(/^project root uses app/)).toBe("cx-mk");
    // The server's answer for app still holds the cycle inside lib, which no box here is part of.
    await user.dblClick(await box(/^app 2 of 3/));
    await box(/^a\.py in an import cycle/);
    const panel = screen.getByRole("region", { name: "Import cycles" });
    await waitFor(() => expect(within(panel).getAllByRole("region")).toHaveLength(1));
    await user.click(screen.getByRole("button", { name: "Hide a.py" }));
    expect(within(panel).queryAllByRole("region")).toHaveLength(0);
    expect(screen.getByText("No file here is in an import cycle.")).toBeTruthy();
  });

  it("lists the cycles through the cluster picked, by its name", async () => {
    const user = userEvent.setup();
    setup();
    await user.click(await screen.findByRole("radio", { name: "Clusters" }));
    await pick(user, "Import cycles");
    const panel = await screen.findByRole("region", { name: "Import cycles" });
    await waitFor(() => expect(within(panel).getAllByRole("region")).toHaveLength(2));
    await user.click(await box(/^part 1 1 of 3 in a cycle/));
    expect(within(panel).getAllByRole("region")).toHaveLength(1);
    await user.click(await box(/^part 3 0 of 3 in a cycle/));
    expect(within(panel).getByText("None through part 3.")).toBeTruthy();
  });

  it("claims no more than it knows when nothing is marked", () => {
    const data = (kind: "unused" | "untested" | "cycles", total: number) =>
      overlaySummary({ kind, marks: total ? [{ id: "a", marked: 0, total }] : [], links: [], cycles: [] }, 3);
    expect(data("unused", 4)).toBe("No function here looks unused.");
    expect(data("untested", 4)).toBe("Every function here has a linked test.");
    expect([data("unused", 0), data("untested", 0)]).toEqual(["No functions here.", "No functions here."]);
    expect(data("cycles", 0)).toBe("No files here.");
  });

  it("marks unused functions, and lists those of the file picked", async () => {
    const user = userEvent.setup();
    const { asked, history } = setup();
    await pick(user, "Unused code");
    expect((await box(/^lib 5 of 6 unused/)).className).toContain("cx-mod-mark-3");
    expect(await box(/^project root no functions/)).toBeTruthy();
    const panel = screen.getByRole("region", { name: "Unused code" });
    expect(within(panel).getByText(/^Double-click a folder/)).toBeTruthy();
    await user.dblClick(await box(/^app 1 of 9 unused/));
    await user.click(await box(/^a\.py 2 of 3 unused/));
    await user.click(await within(panel).findByRole("link", { name: "older line 7" }));
    expect(asked.find((u) => u.pathname.endsWith("/stats/health"))?.searchParams.get("prefix")).toBe("app/a.py");
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    // The Explorer's code loads after the address changed: left loading, it draws once this file's page is gone.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Unused code" })).toBeNull());
  });

  it("marks functions with no test, as a table too, and says when no test was looked for yet", async () => {
    const user = userEvent.setup();
    setup();
    await pick(user, "No test");
    expect(await screen.findByText("4 of 17 functions here have no linked test.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Show as table" }));
    const table = screen.getByRole("table", { name: "Marked folders, most marked first" });
    expect(
      within(table)
        .getAllByRole("row")
        .slice(1)
        .map((r) => r.textContent),
    ).toEqual(["lib3 of 6 with no test", "project root1 of 2 with no test"]);
    cleanup();
    setup(0);
    await pick(user, "No test");
    expect(await screen.findByText(/^No tests found in this project yet/)).toBeTruthy();
  });
});
