import type { components } from "@codeithax/api-client";
import { createApiClient } from "@codeithax/api-client";
import { diffLines, qualName, type SymbolDiff, type Uncommitted } from "@codeithax/ui-core/views/Changes.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { inFolder } from "./inFolder.ts";

type GraphChanges = components["schemas"]["GraphChangesOut"];

/** area was edited, Shape.scale added, perimeter deleted, and helpers moved from util.py to geo.py. */
const CHANGES: Uncommitted = {
  head: "c0ffee0123456789abcdef",
  files: 2,
  total: 4,
  truncated: false,
  elsewhere: [] as string[],
  elsewhere_total: 0,
  unread: [] as string[],
  unread_total: 0,
  items: [
    {
      symbol_id: "py:app/area.py:area",
      path: "app/area.py",
      change: "modified",
      old_symbol_id: null,
      lines_added: 1,
      lines_removed: 1,
    },
    {
      symbol_id: "py:app/area.py:Shape.scale",
      path: "app/area.py",
      change: "added",
      old_symbol_id: null,
      lines_added: 3,
      lines_removed: 0,
    },
    {
      symbol_id: "py:app/area.py:perimeter",
      path: "app/area.py",
      change: "deleted",
      old_symbol_id: null,
      lines_added: 0,
      lines_removed: 2,
    },
    {
      symbol_id: "py:app/geo.py:helpers",
      path: "app/geo.py",
      change: "moved",
      old_symbol_id: "py:app/util.py:helpers",
      lines_added: 0,
      lines_removed: 0,
    },
  ],
};

const AREA_DIFF: SymbolDiff = {
  symbol_id: "py:app/area.py:area",
  old: {
    rev: "c0ffee01",
    symbol_id: "py:app/area.py:area",
    path: "app/area.py",
    start_line: 1,
    text: "def area(w, h):\n    return w * h\n",
  },
  new: {
    rev: null,
    symbol_id: "py:app/area.py:area",
    path: "app/area.py",
    start_line: 2,
    text: "def area(w, h):\n    return abs(w * h)\n",
  },
  diff: "--- a/app/area.py\n+++ b/app/area.py\n@@ -1,2 +1,2 @@\n def area(w, h):\n-    return w * h\n+    return abs(w * h)\n",
  lines_added: 1,
  lines_removed: 1,
};

type Seen = { url: URL };

function app(
  path: string,
  opts: {
    changes?: Uncommitted | 500 | "no git";
    diffs?: Record<string, SymbolDiff | 400>;
    graph?: (url: URL) => GraphChanges | 400;
    // Holds the symbol check of py:app/area.py:area until it settles.
    symbolGate?: Promise<void>;
  } = {},
) {
  const seen: Seen[] = [];
  const workspaces = [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    seen.push({ url });
    const json = (status: number, b: unknown) =>
      new Response(JSON.stringify(b), {
        status,
        headers: { "content-type": status >= 400 ? "application/problem+json" : "application/json" },
      });
    const p = url.pathname;
    if (p === "/api/v1/hello") return json(200, { version: "0.1.0" });
    if (p === "/api/v1/ws") return json(200, workspaces);
    if (/^\/api\/v1\/ws\/w[12]\/history\/uncommitted$/.test(p)) {
      if (opts.changes === 500) return json(500, { status: 500, detail: "git busy" });
      if (opts.changes === "no git")
        return json(400, { status: 400, code: "not_git", detail: "/s is not inside a git repository" });
      const all = opts.changes ?? CHANGES;
      const prefix = url.searchParams.get("prefix") ?? "";
      const items = all.items.filter((x) => x.path.startsWith(prefix));
      return json(200, { ...all, items, total: all.truncated ? all.total : items.length });
    }
    if (p === "/api/v1/ws/w1/history/diff") {
      const from = url.searchParams.get("from_rev") ?? "HEAD";
      const to = url.searchParams.get("to_rev");
      const d = opts.diffs?.[`${url.searchParams.get("id")}@${from}${to ? `..${to}` : ""}`];
      if (d === 400) return json(400, { status: 400, detail: `bad revision ${from}` });
      return d ? json(200, d) : json(404, { status: 404, detail: "no symbol" });
    }
    // Only symbols of the working folder are in the index.
    if (p === "/api/v1/ws/w1/symbol" && url.searchParams.get("id") === "py:app/area.py:area") {
      await opts.symbolGate;
      return json(200, { id: "py:app/area.py:area" });
    }
    if (p === "/api/v1/ws/w1/symbol" && url.searchParams.get("id") === "py:app/area.py:<module>")
      return json(503, { status: 503, detail: "index busy" });
    if (p === "/api/v1/ws/w1/history/graph" && opts.graph) {
      const g = opts.graph(url);
      return g === 400 ? json(400, { status: 400, detail: "bad revision nope" }) : json(200, g);
    }
    return json(404, { status: 404 });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { seen, history, client, workspaces };
}

afterEach(cleanup);

/** The compare form, unfolded: most people want their own changes, so it starts folded. */
async function compareForm(): Promise<HTMLElement> {
  const summary = await screen.findByText("Compare what calls what between two versions");
  const block = summary.closest("details") as HTMLDetailsElement;
  expect(block.open).toBe(false);
  await userEvent.click(summary);
  expect(block.open).toBe(true);
  return block;
}

describe("changes", () => {
  it("names symbols by their qualified name and splits a diff into marked lines", () => {
    expect(qualName("py:app/area.py:Shape.scale")).toBe("Shape.scale");
    // An escaped path and qualified name (core/ids.py), and a C++ overload tag with a block path.
    expect(qualName("py:a%3Ab%23c.py:K.x%2Fy")).toBe("K.x/y");
    expect(qualName("cpp:src/a.cpp:ns::f#int,char/if[0]")).toBe("ns::f");
    expect(diffLines(AREA_DIFF.diff)).toEqual([
      { at: 0, sign: "@", text: "@@ -1,2 +1,2 @@" },
      { at: 1, sign: " ", text: "def area(w, h):" },
      { at: 2, sign: "-", text: "    return w * h" },
      { at: 3, sign: "+", text: "    return abs(w * h)" },
    ]);
    // A removed "-- comment" line inside a hunk is kept, though it reads like a file header.
    expect(diffLines("--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,1 @@\n--- old note\n+++ new note\n select 1\n")).toEqual([
      { at: 0, sign: "@", text: "@@ -1,2 +1,1 @@" },
      { at: 1, sign: "-", text: "-- old note" },
      { at: 2, sign: "+", text: "++ new note" },
      { at: 3, sign: " ", text: "select 1" },
    ]);
  });

  it("lists the symbols changed since HEAD and shows the selected one's diff (HIST-02, -03)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/changes", { diffs: { "py:app/area.py:area@HEAD": AREA_DIFF } });
    const list = await screen.findByRole("list", { name: "Changed code" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(4));
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.getAttribute("aria-label")),
    ).toEqual([
      "modified area app/area.py · +1 −1",
      "added Shape.scale app/area.py · +3 −0",
      "deleted perimeter app/area.py · +0 −2",
      "moved helpers app/geo.py · +0 −0 · was py:app/util.py:helpers",
    ]);
    // Grouped by file, a table each: Symbol, Change, What changed.
    const files = within(list).getAllByRole("table");
    expect(files.map((t) => t.querySelector("caption")?.textContent)).toEqual(["app/area.py 3", "app/geo.py 1"]);
    expect(
      within(files[0] as HTMLElement)
        .getAllByRole("row")
        .map((r) => r.textContent),
    ).toEqual(["NameChangeWhat changed", "areamodified+1 −1", "Shape.scaleadded+3 −0", "perimeterdeleted+0 −2"]);
    expect(screen.getByText("Changed since your last commit (c0ffee01).")).toBeTruthy();
    expect(screen.getByText("4 changes in 2 files")).toBeTruthy();
    expect(seen.find((x) => x.url.pathname.endsWith("/uncommitted"))?.url.searchParams.get("limit")).toBe("1000");
    await user.click(within(list).getByRole("button", { name: /^modified area/ }));
    await waitFor(() => expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/area.py:area"));
    expect(
      within(list)
        .getByRole("button", { name: /^modified area/ })
        .getAttribute("aria-current"),
    ).toBe("true");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const block = await within(inspector).findByLabelText("Diff");
    expect([...(block.querySelector("pre")?.children ?? [])].map((l) => [l.textContent, l.className])).toEqual([
      ["@@ -1,2 +1,2 @@", "cx-diff-hunk"],
      ["  def area(w, h):", ""],
      ["−     return w * h", "cx-diff-del"],
      ["+     return abs(w * h)", "cx-diff-add"],
    ]);
    expect(
      within(inspector).getByText("In the last commit at app/area.py:1 · now at app/area.py:2 · +1 −1"),
    ).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Impact" }));
    await waitFor(() => expect(history.location.pathname).toBe("/impact"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/area.py:area");
  });

  it("compares with another revision, says when a side is missing, and refuses a bad revision", async () => {
    const user = userEvent.setup();
    const added: SymbolDiff = {
      ...AREA_DIFF,
      symbol_id: "py:app/area.py:Shape.scale",
      old: { rev: null, symbol_id: null, path: null, start_line: null, text: null },
      new: { ...AREA_DIFF.new, symbol_id: "py:app/area.py:Shape.scale", start_line: 9 },
      diff: "@@ -0,0 +1,1 @@\n+def scale(self): ...\n",
      lines_added: 1,
      lines_removed: 0,
    };
    const same: SymbolDiff = { ...added, old: added.new, diff: "", lines_added: 0 };
    app("/changes?symbol=py%3Aapp%2Farea.py%3AShape.scale", {
      diffs: {
        "py:app/area.py:Shape.scale@HEAD": added,
        "py:app/area.py:Shape.scale@HEAD~2": same,
        "py:app/area.py:Shape.scale@main": 400,
        "py:app/area.py:Shape.scale@HEAD~2..HEAD~1": same,
      },
    });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText(/^Not in the last commit: it is new\./)).toBeTruthy();
    const field = within(inspector).getByRole("textbox", { name: "Compare with" });
    await user.clear(field);
    await user.type(field, "HEAD~2");
    await user.click(within(inspector).getByRole("button", { name: "Compare" }));
    expect(await within(inspector).findByText("No change since HEAD~2.")).toBeTruthy();
    await user.clear(field);
    await user.type(field, "main");
    await user.click(within(inspector).getByRole("button", { name: "Compare" }));
    expect(await within(inspector).findByText("Could not compare. bad revision main")).toBeTruthy();
    // Two past revisions against each other.
    await user.clear(field);
    await user.type(field, "HEAD~2");
    await user.type(within(inspector).getByRole("textbox", { name: "To" }), "HEAD~1");
    await user.click(within(inspector).getByRole("button", { name: "Compare" }));
    expect(await within(inspector).findByText("No change from HEAD~2 to HEAD~1.")).toBeTruthy();
    expect(within(inspector).getByText(/ · in HEAD~1 at app\/area\.py:9 · /)).toBeTruthy();
  });

  it("lists the folder the address says, and picking a symbol keeps it (NAV-04)", async () => {
    const user = userEvent.setup();
    const { seen, history } = app("/changes?in=app%2Fgeo.py");
    const list = await screen.findByRole("list", { name: "Changed code" });
    await user.click(await within(list).findByRole("button"));
    expect(seen.find((s) => s.url.pathname.endsWith("/uncommitted"))?.url.searchParams.get("prefix")).toBe(
      "app/geo.py",
    );
    expect(new URLSearchParams(history.location.search).get("in")).toBe("app/geo.py");
    expect(new URLSearchParams(history.location.search).has("symbol")).toBe(true);
  });

  it("narrows to a folder, says when nothing changed or there is no commit, and reports a failure", async () => {
    const { history, seen } = app("/changes");
    const list = await screen.findByRole("list", { name: "Changed code" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(4));
    inFolder(history, "app/geo.py");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(1));
    expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app/geo.py");
    // A deleted symbol has no place in the index to open.
    cleanup();
    app("/changes?symbol=py%3Aapp%2Farea.py%3Aperimeter");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(await screen.findByRole("list", { name: "Changed code" })).findAllByRole("button");
    expect(within(inspector).queryByRole("button", { name: "Open on Explorer" })).toBeNull();
    cleanup();
    app("/changes", { changes: { ...CHANGES, items: [], total: 0, files: 0 } });
    expect(await screen.findByText("No uncommitted changes since your last commit (c0ffee01).")).toBeTruthy();
    cleanup();
    // A file that could not be parsed did change.
    app("/changes", {
      changes: { ...CHANGES, items: [], total: 0, files: 0, unread: ["app/odd.py"], unread_total: 3 },
    });
    expect(await screen.findByText("app/odd.py")).toBeTruthy();
    expect(screen.getByText(/ and 2 more/)).toBeTruthy();
    expect(
      screen.getByText(/^No function or class changed in the files that could be compared since your last commit/),
    ).toBeTruthy();
    expect(screen.queryByText(/No uncommitted changes/)).toBeNull();
    cleanup();
    // A changed constant is no changed function: the file is named, never "no changes".
    app("/changes", {
      changes: { ...CHANGES, items: [], total: 0, files: 0, elsewhere: ["app/limits.py"], elsewhere_total: 7 },
    });
    expect(await screen.findByText("No function or class changed since your last commit (c0ffee01).")).toBeTruthy();
    const outside = screen.getByRole("region", { name: "Changed outside functions and classes" });
    expect(within(outside).getByText("app/limits.py")).toBeTruthy();
    expect(screen.queryByText(/could not be read to compare/)).toBeNull();
    expect(within(outside).getByText(/^Only the first 1 of 7 are listed/)).toBeTruthy();
    expect(screen.queryByText(/No uncommitted changes/)).toBeNull();
    cleanup();
    app("/changes", { changes: { ...CHANGES, head: null, items: [], total: 0, files: 0 } });
    expect(await screen.findByText(/No commit to compare with/)).toBeTruthy();
    cleanup();
    app("/changes", { changes: { ...CHANGES, truncated: true, total: 1500 } });
    expect(
      await screen.findByText(
        "Changed since your last commit (c0ffee01). Only the first 4 of 1,500 are listed: choose a folder to see the rest.",
      ),
    ).toBeTruthy();
    cleanup();
    app("/changes", { changes: 500 });
    expect(await screen.findByText("Could not read the changes. git busy")).toBeTruthy();
  });

  it("diffs a symbol across a rename or move not yet committed, by its old ID", async () => {
    const user = userEvent.setup();
    const across: SymbolDiff = {
      ...AREA_DIFF,
      symbol_id: "py:app/geo.py:helpers",
      old: { ...AREA_DIFF.old, symbol_id: "py:app/util.py:helpers", path: "app/util.py", start_line: 3 },
      new: { ...AREA_DIFF.new, symbol_id: "py:app/geo.py:helpers", path: "app/geo.py" },
    };
    const { seen } = app("/changes", { diffs: { "py:app/geo.py:helpers@HEAD": across } });
    const list = await screen.findByRole("list", { name: "Changed code" });
    await user.click(await within(list).findByRole("button", { name: /^moved helpers/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(
      await within(inspector).findByText("In the last commit at app/util.py:3 · now at app/geo.py:2 · +1 −1"),
    ).toBeTruthy();
    expect(within(inspector).getByLabelText("Diff")).toBeTruthy();
    const asked = seen.filter((x) => x.url.pathname.endsWith("/history/diff"));
    // Asked once, after the list said where the symbol came from.
    expect(asked.map((x) => x.url.searchParams.getAll("old_id"))).toEqual([["py:app/util.py:helpers"]]);
    // A rename names what the symbol was called; one found under neither ID says so.
    cleanup();
    const renamed: Uncommitted = {
      ...CHANGES,
      items: [
        {
          ...CHANGES.items[0],
          symbol_id: "py:app/area.py:area_of",
          change: "renamed",
          old_symbol_id: "py:app/area.py:area",
        } as Uncommitted["items"][number],
      ],
    };
    const none: SymbolDiff = {
      ...AREA_DIFF,
      old: { rev: null, symbol_id: null, path: null, start_line: null, text: null },
    };
    app("/changes?symbol=py%3Aapp%2Farea.py%3Aarea_of", {
      changes: renamed,
      diffs: {
        "py:app/area.py:area_of@HEAD": {
          ...AREA_DIFF,
          symbol_id: "py:app/area.py:area_of",
          new: { ...AREA_DIFF.new, symbol_id: "py:app/area.py:area_of" },
        },
        "py:app/area.py:area_of@HEAD~9": none,
      },
    });
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(again).findByText(/^In the last commit at app\/area\.py:1 as area · now at/)).toBeTruthy();
    const field = within(again).getByRole("textbox", { name: "Compare with" });
    await user.clear(field);
    await user.type(field, "HEAD~9");
    await user.click(within(again).getByRole("button", { name: "Compare" }));
    expect(await within(again).findByText(/^Not in HEAD~9, under this ID or as area\./)).toBeTruthy();
    expect(within(again).queryByText(/the symbol is new/)).toBeNull();
  });

  it("keeps a moved symbol's old ID when the folder shown no longer holds its row", async () => {
    const user = userEvent.setup();
    const across: SymbolDiff = {
      ...AREA_DIFF,
      symbol_id: "py:app/geo.py:helpers",
      old: { ...AREA_DIFF.old, symbol_id: "py:app/util.py:helpers", path: "app/util.py", start_line: 3 },
      new: { ...AREA_DIFF.new, symbol_id: "py:app/geo.py:helpers", path: "app/geo.py" },
    };
    const { history, seen } = app("/changes", { diffs: { "py:app/geo.py:helpers@HEAD": across } });
    const list = await screen.findByRole("list", { name: "Changed code" });
    await user.click(await within(list).findByRole("button", { name: /^moved helpers/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await within(inspector).findByText(/^In the last commit at app\/util\.py:3/);
    inFolder(history, "app/area.py");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(3));
    // Every diff request carried the old ID, and the inspector still shows where the symbol was.
    const asked = seen.filter((x) => x.url.pathname.endsWith("/history/diff"));
    expect(asked.map((x) => x.url.searchParams.getAll("old_id"))).toEqual(asked.map(() => ["py:app/util.py:helpers"]));
    expect(within(inspector).getByText(/^In the last commit at app\/util\.py:3/)).toBeTruthy();
  });

  it("counts the uses of names outside the project, and lists them when asked (HIST-06)", async () => {
    const user = userEvent.setup();
    const own = { source: "py:app/area.py:area", kind: "calls", target: null, name: "go", line: 3, resolved: null };
    const answer = (added: GraphChanges["added"]): GraphChanges => ({
      from_rev: "HEAD",
      to_rev: null,
      files: 1,
      total: added.length,
      outside: 1,
      truncated: false,
      added,
      removed: [],
    });
    app("/changes", {
      graph: (url) =>
        answer(url.searchParams.get("include_outside") === "true" ? [own, { ...own, name: "len", line: 4 }] : [own]),
    });
    const block = await compareForm();
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    expect(await within(block).findByText(/^1 more uses a name from outside the project/)).toBeTruthy();
    expect(within(block).queryByRole("button", { name: /calls len/ })).toBeNull();
    await user.click(within(block).getByRole("button", { name: "Show them" }));
    expect(await within(block).findByRole("button", { name: /calls len/ })).toBeTruthy();
    expect(within(block).getByText(/^1 of them uses a name from outside the project/)).toBeTruthy();
    await user.click(within(block).getByRole("button", { name: "Leave them out" }));
    await waitFor(() => expect(within(block).queryByRole("button", { name: /calls len/ })).toBeNull());
  });

  it("lists the edges added and removed between two versions, on request (HIST-06)", async () => {
    const user = userEvent.setup();
    const edges: GraphChanges = {
      from_rev: "HEAD",
      to_rev: null,
      files: 2,
      total: 4,
      outside: 0,
      truncated: false,
      added: [
        {
          source: "py:app/area.py:area",
          kind: "calls",
          target: "py:app/area.py:Shape.scale",
          name: "scale",
          line: 3,
          resolved: "file",
        },
        {
          source: "py:app/area.py:area",
          kind: "calls",
          target: "py:app/geo.py:helpers",
          name: "helpers",
          line: 4,
          resolved: "name",
        },
        {
          source: "py:app/area.py:<module>",
          kind: "imports",
          target: "py:app/geo.py:<module>",
          name: "app.geo",
          line: 1,
          resolved: "import",
        },
      ],
      removed: [
        { source: "py:app/geo.py:helpers", kind: "imports", target: null, name: "math.hypot", line: 1, resolved: null },
      ],
    };
    const { seen, history } = app("/changes", {
      graph: (url) => {
        const from = url.searchParams.get("from_rev");
        if (from === "nope") return 400;
        if (from === "HEAD~3")
          return {
            ...edges,
            from_rev: "HEAD~3",
            to_rev: "HEAD",
            files: 1,
            total: 0,
            outside: 0,
            truncated: true,
            added: [],
            removed: [],
          };
        return edges;
      },
    });
    const block = await compareForm();
    expect(seen.some((x) => x.url.pathname.endsWith("/history/graph"))).toBe(false);
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    expect(
      await within(block).findByText(
        "3 added and 1 removed between the last commit and your files now, in 2 files compared.",
      ),
    ).toBeTruthy();
    const req = seen.find((x) => x.url.pathname.endsWith("/history/graph"))?.url.searchParams;
    expect([req?.get("from_rev"), req?.get("to_rev"), req?.get("prefix")]).toEqual(["HEAD", "working", ""]);
    // The target's note: none when resolved in the file or through an import.
    expect(
      within(within(block).getByRole("list", { name: "Connections added" }))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([
      "+ area calls Shape.scale line 3",
      "+ area calls helpers line 4 · a guess by name",
      "+ app/area.py imports app/geo.py line 1",
    ]);
    expect(within(block).getByRole("list", { name: "Connections removed" }).textContent).toBe(
      "− helpers imports math.hypot line 1 · not found in the project",
    );
    // A source the index no longer holds says so rather than open a missing symbol.
    await user.click(within(block).getByRole("button", { name: /helpers imports math\.hypot/ }));
    expect((await within(block).findByRole("status")).textContent).toBe(
      "helpers is not in the project now, so it cannot open.",
    );
    expect(history.location.pathname).toBe("/changes");
    // Another failure is not taken for a missing symbol.
    await user.click(within(block).getByRole("button", { name: /app\/area\.py imports app\/geo\.py/ }));
    expect(await within(block).findByText("Could not open app/area.py. index busy")).toBeTruthy();
    expect(within(block).queryByRole("status")).toBeNull();
    await user.clear(within(block).getByRole("textbox", { name: "From" }));
    await user.type(within(block).getByRole("textbox", { name: "From" }), "HEAD~3");
    await user.type(within(block).getByRole("textbox", { name: "To" }), "HEAD");
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    expect(
      await within(block).findByText(
        "No connection added or removed between HEAD~3 and HEAD (1 file compared). Not all are shown: choose a folder to see the rest.",
      ),
    ).toBeTruthy();
    expect(seen.at(-1)?.url.searchParams.get("to_rev")).toBe("HEAD");
    // A message about an edge of the last comparison is gone with it.
    expect(within(block).queryByText(/Could not open/)).toBeNull();
    await user.clear(within(block).getByRole("textbox", { name: "From" }));
    await user.type(within(block).getByRole("textbox", { name: "From" }), "nope");
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    expect(await within(block).findByText("Could not compare the connections. bad revision nope")).toBeTruthy();
    // The folder shown narrows the edges too, and an edge opens its source on the graph.
    await user.clear(within(block).getByRole("textbox", { name: "From" }));
    await user.type(within(block).getByRole("textbox", { name: "From" }), "HEAD");
    await user.clear(within(block).getByRole("textbox", { name: "To" }));
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    inFolder(history, "app");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app"));
    await user.click(await within(block).findByRole("button", { name: /area calls Shape\.scale line 3/ }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/area.py:area");
  });

  it("opens or explains only the edge clicked last", async () => {
    const user = userEvent.setup();
    let release = () => {};
    const symbolGate = new Promise<void>((r) => {
      release = r;
    });
    const edge = (source: string, name: string) => ({
      source,
      kind: "calls",
      target: null,
      name,
      line: 2,
      resolved: null,
    });
    const { history } = app("/changes", {
      symbolGate,
      graph: () => ({
        from_rev: "HEAD",
        to_rev: null,
        files: 1,
        total: 2,
        outside: 0,
        truncated: false,
        added: [edge("py:app/area.py:area", "scale")],
        removed: [edge("py:app/geo.py:helpers", "hypot")],
      }),
    });
    const block = await compareForm();
    await user.click(within(block).getByRole("button", { name: "Compare connections" }));
    // area's check is held; helpers' answers at once that it is gone.
    await user.click(await within(block).findByRole("button", { name: /area calls scale/ }));
    await user.click(within(block).getByRole("button", { name: /helpers calls hypot/ }));
    expect((await within(block).findByRole("status")).textContent).toContain("helpers is not in the project now");
    release();
    await new Promise((r) => setTimeout(r, 50));
    expect(history.location.pathname).toBe("/changes");
    expect(within(block).getByRole("status").textContent).toContain("helpers");
  });

  it("starts another workspace with no folder, and asks it for all of its changes", async () => {
    const { history, seen, client, workspaces } = app("/changes");
    await screen.findByRole("list", { name: "Changed code" });
    inFolder(history, "app/geo.py");
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("prefix")).toBe("app/geo.py"));
    workspaces.splice(0, 1, { id: "w2", name: "other", root: "/o", watch: "off" });
    await client.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(seen.some((x) => x.url.pathname === "/api/v1/ws/w2/history/uncommitted")).toBe(true));
    const asked = seen.filter((x) => x.url.pathname === "/api/v1/ws/w2/history/uncommitted");
    expect(asked.map((x) => x.url.searchParams.get("prefix"))).toEqual([""]);
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("");
  });

  it("says what a folder without git needs, as no failure, and offers no folder filter there", async () => {
    app("/changes?in=app", { changes: "no git" });
    const said = await screen.findByText(/^This folder is not in a git repository/);
    expect(said.textContent).toContain("run git init in the folder and make a first commit");
    expect(screen.queryByText(/Could not read the changes/)).toBeNull();
    expect(screen.queryByText("app")).toBeNull();
    expect(screen.queryByRole("button", { name: "Compare connections" })).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy(); // reads again after git init
  });

  it("is one entry in the menu with Impact: what changed, and what it affects, a press apart", async () => {
    const user = userEvent.setup();
    const { history } = app("/changes?in=app");
    const parts = async () => within(await screen.findByRole("navigation", { name: "Your changes" }));
    expect((await parts()).getByRole("link", { name: "What changed" }).getAttribute("aria-current")).toBe("page");
    await user.click((await parts()).getByRole("link", { name: "What it affects" }));
    await waitFor(() => expect(history.location.pathname).toBe("/impact"));
    // All the changes, not those of the folder shown.
    expect(history.location.search).toBe("");
    await screen.findByRole("heading", { level: 1, name: "Impact" });
    expect((await parts()).getByRole("link", { name: "What it affects" }).getAttribute("aria-current")).toBe("page");
    const menu = within(screen.getByRole("navigation", { name: "Screens" }));
    expect(menu.getByRole("link", { name: "Changes" }).getAttribute("aria-current")).toBe("page");
    expect(menu.queryByRole("link", { name: "Impact" })).toBeNull();
    await user.click((await parts()).getByRole("link", { name: "What changed" }));
    await waitFor(() => expect(history.location.pathname).toBe("/changes"));
  });

  it("reads the list and the open diff again on Refresh, as both come from the files on disk", async () => {
    const user = userEvent.setup();
    const changes: Uncommitted = structuredClone(CHANGES);
    const diffs: Record<string, SymbolDiff | 400> = { "py:app/area.py:area@HEAD": AREA_DIFF };
    app("/changes?symbol=py%3Aapp%2Farea.py%3Aarea", { changes, diffs });
    const list = await screen.findByRole("list", { name: "Changed code" });
    await within(list).findByRole("button", { name: /^modified area app\/area.py · \+1 −1/ });
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await within(inspector).findByText(/· \+1 −1$/);
    // An edit not yet indexed: one more line added.
    (changes.items[0] as (typeof changes.items)[number]).lines_added = 2;
    diffs["py:app/area.py:area@HEAD"] = {
      ...AREA_DIFF,
      diff: `${AREA_DIFF.diff}+    # checked\n`,
      lines_added: 2,
    };
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await within(list).findByRole("button", { name: /^modified area app\/area.py · \+2 −1/ });
    expect(await within(inspector).findByText(/· \+2 −1$/)).toBeTruthy();
    // The line is split into coloured runs; its whole text is the added line, comment and all.
    const added = within(inspector).getByLabelText("Diff").querySelector(".cx-diff-add:last-of-type");
    expect(added?.textContent).toBe("+     # checked");
    expect(added?.querySelector(".cx-syn-com")?.textContent).toBe("# checked");
  });

  it("does not call a symbol new or open a deleted one when the list does not hold it", async () => {
    const asNew: SymbolDiff = {
      ...AREA_DIFF,
      symbol_id: "py:app/geo.py:helpers",
      old: { rev: null, symbol_id: null, path: null, start_line: null, text: null },
      diff: "@@ -0,0 +1,1 @@\n+def helpers(): pass\n",
    };
    const gone: SymbolDiff = {
      ...AREA_DIFF,
      symbol_id: "py:app/area.py:perimeter",
      new: { rev: null, symbol_id: null, path: null, start_line: null, text: null },
      diff: "@@ -1,1 +0,0 @@\n-def perimeter(): pass\n",
    };
    const diffs = { "py:app/geo.py:helpers@HEAD": asNew, "py:app/area.py:perimeter@HEAD": gone };
    // A symbol no list has shown: nothing says where it came from.
    const { history } = app("/changes?symbol=py%3Aapp%2Fgeo.py%3Ahelpers", {
      diffs,
      changes: { ...CHANGES, items: CHANGES.items.slice(0, 3) },
    });
    const list = await screen.findByRole("list", { name: "Changed code" });
    inFolder(history, "app/area.py");
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(3));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(
      await within(inspector).findByText(
        /^Not in the last commit under this ID: new, or renamed or moved since then\./,
      ),
    ).toBeTruthy();
    cleanup();
    app("/changes?symbol=py%3Aapp%2Farea.py%3Aperimeter", { diffs, changes: { ...CHANGES, items: [] } });
    const again = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(again).findByText(/Not in your files now: it was deleted\./)).toBeTruthy();
    expect(within(again).queryByRole("button", { name: "Open on Explorer" })).toBeNull();
    expect(within(again).queryByRole("button", { name: "Impact" })).toBeNull();
  });
});
