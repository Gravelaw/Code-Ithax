import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { HEALTH_LIMIT, HealthStats } from "@codeithax/ui-core/views/HealthStats.tsx";
import { HOTSPOT_LIMIT } from "@codeithax/ui-core/views/HotspotStats.tsx";
import { shareSeries } from "@codeithax/ui-core/views/Stats.tsx";
import { sparkPath, TREND_LIMIT } from "@codeithax/ui-core/views/StatsTrend.tsx";
import { TestStats } from "@codeithax/ui-core/views/TestStats.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloudAtEnd } from "../aloud.ts";
import { inFolder } from "./inFolder.ts";

const lang = (l: string, code: number, share: number) => ({
  lang: l,
  files: 1,
  code,
  file_share: share,
  code_share: share,
});

// Reading the git history fails, after it read a part.
let walkFails = false;
afterEach(() => {
  walkFails = false;
});

// What is asked for the folder "slow" waits until the test lets it go.
let waiting: (() => void)[] = [];
const release = () => {
  for (const go of waiting) go();
  waiting = [];
};

const tally = (discovered: number, failed: number) => ({
  passed: discovered - failed,
  failed,
  skipped: 0,
  error: 0,
  none: 0,
  broken: 0,
  flaky: 0,
  runnable: discovered,
  discovered,
});
const snap = (rev: string, code: number, tests: number, failed: number, line: number | null) => ({
  rev,
  taken_at: "2026-12-11T09:00:00+00:00",
  app: { files: 10, code, comment: 0, blank: 0 },
  tests: { files: 2, code: 50, comment: 0, blank: 0 },
  symbols: code / 10,
  test_counts: tally(tests, failed),
  functions: 20,
  tested: 10,
  function_share: 0.5,
  line_share: line,
});
const TREND = {
  items: [snap("a".repeat(40), 1000, 8, 2, null), snap("b".repeat(40), 1200, 10, 0, 0.8)],
};

function setup(trend: unknown = TREND, trusted?: boolean, at = "/stats") {
  const requests: URL[] = [];
  const history = createMemoryHistory({ initialEntries: [at] });
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    if (url.searchParams.get("prefix") === "slow") await new Promise<void>((go) => waiting.push(go));
    const walked = () => requests.some((u) => u.pathname === "/api/v1/ws/w1/jobs/walk1");
    const body = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/s", watch: "off", trusted }];
      if (url.pathname === "/api/v1/ws/w1/stats")
        return {
          path_prefix: url.searchParams.get("prefix") ?? "",
          group_by: url.searchParams.get("group_by"),
          include_tests: url.searchParams.get("include_tests") === "true",
          include_generated: url.searchParams.get("include_generated") === "true",
          app: { files: 12, code: 1200, comment: 80, blank: 100 },
          tests: { files: 4, code: 300, comment: 5, blank: 20 },
          generated_files: 2,
          languages: [lang("py", 900, 0.75), lang("ts", 300, 0.25)],
          groups:
            url.searchParams.get("group_by") === "language"
              ? [{ key: "cpp", files: 2, code: 50, comment: 1, blank: 3, symbols: 4, languages: { cpp: 2 } }]
              : [
                  { key: "app/api", files: 3, code: 400, comment: 10, blank: 20, symbols: 41, languages: { py: 3 } },
                  { key: "", files: 1, code: 20, comment: 0, blank: 2, symbols: 1, languages: { py: 1 } },
                ],
          truncated: false,
          symbol_kinds: { function: 30, class: 6 },
          largest_files: [{ path: "app/api/routes.py", lang: "py", code: 210 }],
          largest_functions: [
            {
              id: "py:app/api/routes.py:create",
              name: "create",
              qualname: "Routes.create",
              kind: "method",
              path: "app/api/routes.py",
              start_line: 10,
              end_line: 90,
              lines: 81,
            },
          ],
        };
      if (url.pathname === "/api/v1/ws/w1/stats/trend") return trend;
      if (url.pathname === "/api/v1/ws/w1/history/walk") return { job_id: "walk1" };
      if (url.pathname === "/api/v1/ws/w1/jobs/walk1")
        return walkFails
          ? { id: "walk1", type: "history.walk", state: "failed", result: { error: "git ended early" } }
          : { id: "walk1", type: "history.walk", state: "done" };
      if (url.pathname === "/api/v1/ws/w1/history/hotspots") {
        const prefix = url.searchParams.get("prefix") ?? "";
        const commits = Number(url.searchParams.get("commits"));
        if (prefix === "unread") return { walked: walkFails && walked() ? 40 : 0, commits, total: 0, items: [] };
        if (prefix === "broken") return "500";
        if (prefix === "docs") return { walked: 80, commits, total: 0, items: [] };
        const hot = (name: string, changes: number, lines: number) => ({
          symbol_id: `py:app/a.py:${name}`,
          kind: "function",
          path: "app/a.py",
          start_line: 4,
          lines,
          changes,
          churn: changes * 3,
          last_changed: "2026-12-10T12:00:00+00:00",
          score: changes * lines,
        });
        return { walked: 80, commits, total: 25, items: [hot("parse", 6, 40), hot("Shape.area", 2, 10)] };
      }
      if (url.pathname === "/api/v1/ws/w1/stats/health") {
        const prefix = url.searchParams.get("prefix") ?? "";
        if (prefix === "broken") return "500";
        if (prefix === "clean")
          return {
            path_prefix: prefix,
            cycles: { count: 0, files: 0, items: [] },
            unused: { count: 0, items: [], disputed: 0, disputed_items: [] },
            unreadable: { count: 0, failed: 0, items: [] },
            notes_needing_review: 0,
            rules: { count: 0, items: [], skipped: 0, error: null },
          };
        return {
          path_prefix: prefix,
          cycles: { count: 21, files: 44, items: [{ files: ["app/a.py", "app/b.py"] }] },
          unused: {
            count: 1,
            disputed: 62,
            items: [
              {
                id: "py:app/a.py:old",
                kind: "function",
                name: "old",
                qualname: "app.a.old",
                path: "app/a.py",
                lang: "python",
                start_line: 9,
                end_line: 12,
                signature: null,
                docstring: null,
                parent_id: null,
                is_test: false,
              },
            ],
            disputed_items: [
              {
                id: "py:app/a.py:maybe",
                kind: "function",
                name: "maybe",
                qualname: "app.a.maybe",
                path: "app/a.py",
                lang: "python",
                start_line: 20,
                end_line: 12,
                signature: null,
                docstring: null,
                parent_id: null,
                is_test: false,
              },
            ],
          },
          unreadable: {
            count: 2,
            failed: 1,
            items: [
              { path: "app/bad.py", state: "failed", parse_errors: 0 },
              { path: "app/odd.py", state: "indexed", parse_errors: 1 },
            ],
          },
          notes_needing_review: 3,
          rules: { count: 0, items: [], skipped: 0, error: null },
        };
      }
      if (url.pathname === "/api/v1/ws/w1/tests/summary") {
        const prefix = url.searchParams.get("prefix") ?? "";
        const counts = {
          passed: 0,
          failed: 0,
          skipped: 0,
          error: 0,
          none: 0,
          broken: 0,
          flaky: 0,
          runnable: 0,
          discovered: 0,
        };
        if (prefix === "broken") return "500";
        if (prefix === "docs" || prefix === "slow")
          return {
            path_prefix: prefix,
            tests: counts,
            functions: 0,
            tested: 0,
            function_share: null,
            measured_files: 0,
            executable: 0,
            reached: 0,
            line_share: null,
          };
        return {
          path_prefix: prefix,
          tests: { ...counts, passed: 7, failed: 2, none: 1, broken: 1, flaky: 2, runnable: 9, discovered: 10 },
          groups: {
            framework: [
              {
                key: "pytest",
                tests: { ...counts, passed: 6, failed: 1, broken: 1, flaky: 2, runnable: 6, discovered: 7 },
              },
              { key: "vitest", tests: { ...counts, passed: 1, failed: 1, none: 1, runnable: 3, discovered: 3 } },
            ],
            language: [
              {
                key: "python",
                tests: { ...counts, passed: 6, failed: 1, broken: 1, flaky: 2, runnable: 6, discovered: 7 },
              },
              { key: "typescript", tests: { ...counts, passed: 1, failed: 1, none: 1, runnable: 3, discovered: 3 } },
            ],
            folder: [
              { key: "", tests: { ...counts, passed: 1, runnable: 1, discovered: 1 } },
              {
                key: "tests",
                tests: { ...counts, passed: 6, failed: 2, none: 1, broken: 1, flaky: 2, runnable: 8, discovered: 9 },
              },
            ],
            // Under a folder, the files right under it carry the folder itself as their key.
            ...(prefix === "tests"
              ? {
                  folder: [
                    { key: "tests", tests: { ...counts, passed: 1, runnable: 1, discovered: 1 } },
                    { key: "tests/unit", tests: { ...counts, passed: 2, runnable: 2, discovered: 2 } },
                  ],
                }
              : {}),
            // A file as the filter: its tests carry the file's folder.
            // A file at the project root has no folder: its key is "".
            ...(prefix === "test_x.py"
              ? { folder: [{ key: "", tests: { ...counts, passed: 1, runnable: 1, discovered: 1 } }] }
              : {}),
            ...(prefix === "tests/test_a.py"
              ? { folder: [{ key: "tests", tests: { ...counts, passed: 1, runnable: 1, discovered: 1 } }] }
              : {}),
          }[url.searchParams.get("group_by") ?? ""],
          functions: 40,
          tested: 30,
          function_share: 0.75,
          measured_files: 3,
          executable: 200,
          reached: 150,
          line_share: 0.75,
        };
      }
      return {};
    })();
    if (body === "500") return new Response(JSON.stringify({ status: 500, detail: "disk full" }), { status: 500 });
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { requests, history };
}

afterEach(cleanup);

describe("project stats", () => {
  it("narrows every block to one folder kept in the address, and says the trend is the whole project's (D8)", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup(TREND, undefined, "/stats?in=docs&by=language&testsby=folder&commits=2000");
    await screen.findByText("Of the whole project: snapshots are not kept per folder.");
    const last = (end: string) => requests.filter((u) => u.pathname.endsWith(end)).at(-1)?.searchParams;
    await waitFor(() => expect(last("/history/hotspots")).toBeTruthy());
    for (const end of ["/ws/w1/stats", "/stats/health", "/tests/summary", "/history/hotspots"])
      expect([end, last(end)?.get("prefix")]).toEqual([end, "docs"]);
    expect(last("/ws/w1/stats")?.get("group_by")).toBe("language");
    expect(last("/tests/summary")?.get("group_by")).toBe("folder");
    expect(last("/history/hotspots")?.get("commits")).toBe("2000");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await waitFor(() => expect(last("/history/hotspots")?.get("prefix")).toBe(""));
    expect(screen.queryByText(/^Of the whole project/)).toBeNull();
    expect(history.location.search).toBe("?by=language&testsby=folder&commits=2000");
  });

  it("jumps to a block by its name", async () => {
    const user = userEvent.setup();
    const seen: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.id);
    };
    setup();
    const list = await screen.findByRole("navigation", { name: "On this page" });
    for (const b of within(list).getAllByRole("button")) {
      await user.click(b);
      expect(document.activeElement?.textContent).toBe(document.getElementById(seen.at(-1) ?? "")?.textContent);
    }
    expect(seen).toHaveLength(9); // every name leads to a heading that is there
    await user.click(within(list).getByRole("button", { name: "Hotspots" }));
    expect(document.activeElement?.textContent).toBe("Hotspots");
  });

  it("says tests need trust where none were found in an untrusted workspace (beta run)", async () => {
    const { history } = setup(TREND, false);
    const block = await screen.findByRole("region", { name: "Tests" });
    // Some were found: the numbers stand.
    expect(await within(block).findByText("30 of 40 in the project")).toBeTruthy();
    expect(within(block).queryByRole("note", { name: "Trust this workspace" })).toBeNull();
    inFolder(history, "docs");
    const note = await within(block).findByRole("note", { name: "Trust this workspace" });
    expect(
      within(note).getByText(/No tests have been found yet\. Finding tests runs the project's own code/),
    ).toBeTruthy();
    expect(within(note).getByText("codeithax trust /s")).toBeTruthy();
    expect(within(block).queryByText(/No tests found under docs/)).toBeNull();
  });

  it("shows test stats under a folder: functions with a test, lines reached and tests by last result", async () => {
    const { requests, history } = setup();
    const block = await screen.findByRole("region", { name: "Tests" });
    expect(await within(block).findByText("30 of 40 in the project")).toBeTruthy();
    expect(within(block).getByText("150 of 200 in 3 measured files")).toBeTruthy();
    expect(within(block).getAllByText("75%")).toHaveLength(2);
    const results = block.querySelector('dl[aria-label="Tests by last result"]');
    expect(results?.textContent).toBe("Passed7Failed2Not run1");
    const states = block.querySelector('dl[aria-label="Tests by state"]');
    expect(states?.textContent).toBe("Found10Runnable9Broken1");
    expect(within(block).getByText(/1 of these is broken/)).toBeTruthy();
    expect(within(block).getByText(/2 of these are flaky \(passed and failed on the\s+same code\)/)).toBeTruthy();
    // A folder narrows the stats.
    inFolder(history, "docs");
    expect(await within(block).findByText("no functions under docs")).toBeTruthy();
    expect(within(block).getByText("not measured")).toBeTruthy();
    expect(within(block).getByText("Measure coverage from a test on the Tests screen")).toBeTruthy();
    expect(within(block).getByText("No tests found under docs. Find tests on the Tests screen.")).toBeTruthy();
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/tests/summary"))
        .at(-1)
        ?.searchParams.get("prefix"),
    ).toBe("docs");
    // While another folder loads, the numbers on screen keep the folder they are for.
    inFolder(history, "slow");
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/tests/summary"))
          .at(-1)
          ?.searchParams.get("prefix"),
      ).toBe("slow"),
    );
    expect(within(block).getByText("no functions under docs")).toBeTruthy();
    expect(within(block).queryByText(/under slow/)).toBeNull();
    const counting = "Counting slow. Until then the numbers are for docs.";
    expect(screen.getByText(counting).getAttribute("role")).toBe("status");
    expect(screen.queryByText("16 files counted")).toBeNull();
    release();
    expect(await screen.findByText("16 files counted")).toBeTruthy();
    expect(screen.queryByText(counting)).toBeNull();
    expect(await within(block).findByText("no functions under slow")).toBeTruthy();
    inFolder(history, "broken");
    expect(await within(block).findByText(/Could not load the test stats\./)).toBeTruthy();
  });

  it("counts tests per framework, language or folder (STATS-04)", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    const block = await screen.findByRole("region", { name: "Tests" });
    const rows = async (name: string) =>
      within(await within(block).findByRole("table", { name }))
        .getAllByRole("row")
        .map((r) => [...r.querySelectorAll("th,td")].map((c) => c.textContent).join("|"));
    expect(await rows("Tests by framework")).toEqual([
      "Framework|Found|Runnable|Broken|Passed|Failed|Error|Skipped|Not run|Flaky",
      "pytest|7|6|1|6|1|0|0|0|2",
      "vitest|3|3|0|1|1|0|0|1|0",
    ]);
    const group = within(block).getByRole("combobox", { name: "Group tests by" });
    await user.selectOptions(group, "language");
    expect((await rows("Tests by language")).slice(1).map((r) => r.split("|")[0])).toEqual(["Python", "TypeScript"]);
    await user.selectOptions(group, "folder");
    expect((await rows("Tests by folder")).slice(1).map((r) => r.split("|")[0])).toEqual(["(top level)", "tests"]);
    inFolder(history, "tests");
    await waitFor(async () =>
      expect((await rows("Tests by folder")).slice(1).map((r) => r.split("|")[0])).toEqual([
        "(right here)",
        "tests/unit",
      ]),
    );
    inFolder(history, "tests/test_a.py");
    await waitFor(async () =>
      expect((await rows("Tests by folder")).slice(1).map((r) => r.split("|")[0])).toEqual(["(this file)"]),
    );
    inFolder(history, "test_x.py");
    await waitFor(async () =>
      expect((await rows("Tests by folder")).slice(1).map((r) => r.split("|")[0])).toEqual(["(this file)"]),
    );
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/tests/summary"))
        .at(-1)
        ?.searchParams.get("prefix"),
    ).toBe("test_x.py");
    expect(
      requests
        .filter((u) => u.pathname.endsWith("/tests/summary"))
        .map((u) => u.searchParams.get("group_by"))
        .filter((g, i, all) => all.indexOf(g) === i),
    ).toEqual(["framework", "language", "folder"]);
  });

  it("draws a trend line per measure over the snapshots, oldest first, with every snapshot in a table", async () => {
    const user = userEvent.setup();
    const { requests } = setup();
    const block = await screen.findByRole("region", { name: "Trend" });
    expect(await within(block).findByText("2 snapshots, from commit aaaaaaa to bbbbbbb.")).toBeTruthy();
    const lines = within(within(block).getByRole("list", { name: "Trend lines" })).getAllByRole("listitem");
    expect(lines.map((l) => l.textContent)).toEqual([
      "Code lines1,000 to 1,200",
      "Functions and classes100 to 120",
      "Tests found8 to 10",
      "Failing tests2 to 0",
      "Functions with a test50%",
      "Lines reached80%",
    ]);
    // A share with nothing measured leaves a gap, not a zero: the line starts at the second snapshot.
    expect(lines[5]?.querySelector("path")?.getAttribute("d")).toBe("M160.0 18.0 h0.01");
    expect(lines[0]?.querySelector("path")?.getAttribute("d")).toBe("M0.0 34.0 L160.0 2.0");
    await user.click(within(block).getByText("Every snapshot"));
    const rows = within(within(block).getByRole("table", { name: "Snapshots" })).getAllByRole("row");
    expect(rows[1]?.textContent).toContain("aaaaaaa");
    expect(rows[1]?.textContent).toContain("none");
    expect(rows[2]?.textContent).toContain("80%");
    expect(requests.find((u) => u.pathname.endsWith("/stats/trend"))?.searchParams.get("limit")).toBe(
      String(TREND_LIMIT),
    );
  });

  it("draws commits counted from the git history without a word on their tests", async () => {
    const user = userEvent.setup();
    const none = { test_counts: null, functions: null, tested: null, function_share: null, line_share: null };
    const old = { ...TREND.items[0], ...none, rev: "0".repeat(40), app: { files: 1, code: 400, comment: 0, blank: 0 } };
    setup({ items: [old, ...TREND.items], uncounted: false });
    const block = await screen.findByRole("region", { name: "Trend" });
    expect(
      await within(block).findByText(
        "1 commit from before the first index was counted from the git history, which says nothing of tests.",
      ),
    ).toBeTruthy();
    const lines = within(within(block).getByRole("list", { name: "Trend lines" })).getAllByRole("listitem");
    expect(lines[0]?.textContent).toBe("Code lines400 to 1,200");
    expect(lines[2]?.textContent).toBe("Tests found8 to 10"); // unknown, not zero
    expect(lines[2]?.querySelector("path")?.getAttribute("d")).toBe("M80.0 34.0 L160.0 2.0");
    await user.click(within(block).getByText("Every snapshot"));
    const rows = within(within(block).getByRole("table", { name: "Snapshots" })).getAllByRole("row");
    expect(rows[1]?.textContent).toContain("400100not knownnot knownnot knownnot known");
  });

  it("offers to add the commits from before the first index while none is counted", async () => {
    const user = userEvent.setup();
    setup({ ...TREND, uncounted: false });
    const counted = await screen.findByRole("region", { name: "Trend" });
    await within(counted).findByRole("list", { name: "Trend lines" });
    expect(within(counted).queryByRole("button", { name: "Add earlier commits" })).toBeNull();
    cleanup();
    const { requests } = setup({ ...TREND, uncounted: true });
    const block = await screen.findByRole("region", { name: "Trend" });
    expect(await within(block).findByText(/Any commits from before the first index are not here yet/)).toBeTruthy();
    const asked = () => requests.filter((u) => u.pathname.endsWith("/stats/trend")).length;
    const before = asked();
    await user.click(within(block).getByRole("button", { name: "Add earlier commits" }));
    await waitFor(() => expect(requests.some((u) => u.pathname === "/api/v1/ws/w1/history/walk")).toBe(true));
    await waitFor(() => expect(asked()).toBeGreaterThan(before)); // drawn again once the read ends
    // Still none: a clone without its history says so, instead of offering the same again.
    expect(await within(block).findByText(/this clone holds no earlier commit that could be counted/)).toBeTruthy();
    expect(aloudAtEnd("walk1", "history.walk", "done", { commits: 3 })).toBe("");
    expect(aloudAtEnd("walk1", "history.walk", "done", { trend: 4 })).toBe("Reading the git history: finished");
    expect(within(block).queryByRole("button", { name: "Add earlier commits" })).toBeNull();
  });

  it("says when there are no snapshots yet, one only, or the trend fails to load", async () => {
    setup({ items: [] });
    const block = await screen.findByRole("region", { name: "Trend" });
    expect(await within(block).findByText(/No snapshots yet/)).toBeTruthy();
    cleanup();
    setup({ items: [TREND.items[1]] });
    const one = await screen.findByRole("region", { name: "Trend" });
    expect(await within(one).findByText(/One snapshot, at commit bbbbbbb\./)).toBeTruthy();
    expect(within(one).getByRole("list", { name: "Trend lines" }).textContent).toContain(
      "Code lines1,200Functions and classes120",
    );
    cleanup();
    setup("500");
    const broken = await screen.findByRole("region", { name: "Trend" });
    expect(await within(broken).findByText(/Could not load the trend\./)).toBeTruthy();
  });

  it("shows health counts under a folder: cycles, unused functions, unreadable files and notes (STATS-07)", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    const block = await screen.findByRole("region", { name: "Health" });
    expect(await within(block).findByText("44 files in the project")).toBeTruthy();
    expect(within(block).getByText("1 not read at all, 1 read with parse errors")).toBeTruthy();
    expect(within(block).getByText("62 more have only callers a closer check could not confirm")).toBeTruthy();
    // Listed apart, so that one that is really unused can still be found.
    const doubted = within(block).getByRole("list", {
      name: "Functions with only callers a closer check could not confirm",
    });
    expect(within(doubted).getByRole("button", { name: /app\.a\.maybe/ })).toBeTruthy();
    expect(within(block).getByText("and 61 more")).toBeTruthy();
    expect(within(block).getByText("on code in the project")).toBeTruthy();
    const cycles = within(block).getByRole("list", { name: "Import cycles, largest first" });
    expect(
      within(cycles)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["app/a.py, app/b.py"]);
    expect(within(block).getByText("and 20 more")).toBeTruthy();
    const unreadable = within(block).getByRole("list", { name: "Files with problems" });
    expect(
      within(unreadable)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["app/bad.py could not be read at all", "app/odd.py read with 1 parse error"]);
    expect(requests.find((u) => u.pathname.endsWith("/stats/health"))?.searchParams.get("limit")).toBe(
      String(HEALTH_LIMIT),
    );
    await user.click(within(block).getByRole("button", { name: /app\.a\.old/ }));
    await waitFor(() => expect(history.location.search).toContain("py%3Aapp%2Fa.py%3Aold"));
  });

  it("says when a folder is healthy and when the health counts fail to load", async () => {
    const { history } = setup();
    const block = await screen.findByRole("region", { name: "Health" });
    inFolder(history, "clean");
    expect(await within(block).findAllByText("none under clean")).toHaveLength(2);
    expect(within(block).queryByRole("list")).toBeNull();
    inFolder(history, "broken");
    expect(await within(block).findByText(/Could not load the health counts\./)).toBeTruthy();
  });

  it("lists hotspots: changes in the window times lines now, highest first (HIST-05)", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    const block = await screen.findByRole("region", { name: "Hotspots" });
    const table = await within(block).findByRole("table");
    expect(
      within(table)
        .getAllByRole("row")
        .map((r) => [...r.querySelectorAll("th, td")].map((c) => c.textContent)),
    ).toEqual([
      ["Name and file", "Changes", "Lines", "Churn", "Last changed", "Score"],
      ["parseapp/a.py:4", "6", "40", "18", "2026-12-10", "240"],
      ["Shape.areaapp/a.py:4", "2", "10", "6", "2026-12-10", "20"],
    ]);
    // The window is cut to the commits read so far.
    expect(within(block).getByText(/^Score: changes in the latest 80 commits read times lines now/)).toBeTruthy();
    expect(within(block).getByText("and 23 more")).toBeTruthy();
    const asked = () => requests.filter((u) => u.pathname.endsWith("/history/hotspots"));
    expect(asked()[0]?.searchParams.get("limit")).toBe(String(HOTSPOT_LIMIT));
    expect(asked()[0]?.searchParams.get("commits")).toBe("500");
    await user.selectOptions(within(block).getByRole("combobox", { name: /Over the latest/ }), "2000");
    await waitFor(() => expect(asked().at(-1)?.searchParams.get("commits")).toBe("2000"));
    await user.click(within(block).getByRole("button", { name: "parse" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe("py:app/a.py:parse");
  });

  it("says at once that a read of the git history failed, also after it read a part (NFR-11)", async () => {
    const user = userEvent.setup();
    walkFails = true;
    const failed = "The history read failed: git ended early. See Jobs for its result.";
    const { history } = setup();
    const block = await screen.findByRole("region", { name: "Hotspots" });
    inFolder(history, "unread");
    await user.click(await within(block).findByRole("button", { name: "Read the git history" }));
    expect((await within(block).findByRole("alert")).textContent).toBe(failed);
    // The part it read is scored, and the failure and its Retry stay.
    expect(await within(block).findByText(/commits read times lines now|changed in the latest/)).toBeTruthy();
    expect(within(block).getByRole("alert").textContent).toBe(failed);
    expect(within(block).getByRole("button", { name: "Retry the history read" })).toBeTruthy();
    cleanup();
    setup({ ...TREND, uncounted: true });
    const trend = await screen.findByRole("region", { name: "Trend" });
    await user.click(await within(trend).findByRole("button", { name: "Add earlier commits" }));
    expect((await within(trend).findByRole("alert")).textContent).toBe(failed);
  });

  it("offers to read the git history before any hotspot, and says when a folder has none", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    const block = await screen.findByRole("region", { name: "Hotspots" });
    inFolder(history, "docs");
    expect(
      await within(block).findByText("No function or class under docs changed in the latest 80 commits read."),
    ).toBeTruthy();
    inFolder(history, "unread");
    expect(await within(block).findByText(/The git history has not been read yet/)).toBeTruthy();
    // Once the read ends, the hotspots are asked for again.
    const before = requests.filter((u) => u.searchParams.get("prefix") === "unread").length;
    await user.click(within(block).getByRole("button", { name: "Read the git history" }));
    await waitFor(() => expect(requests.some((u) => u.pathname === "/api/v1/ws/w1/history/walk")).toBe(true));
    await waitFor(() =>
      expect(requests.filter((u) => u.searchParams.get("prefix") === "unread").length).toBeGreaterThan(before),
    );
    inFolder(history, "broken");
    expect(await within(block).findByText(/Could not load the hotspots\./)).toBeTruthy();
  });

  it("breaks a trend line where a value is missing", () => {
    expect(sparkPath([])).toBe("");
    expect(sparkPath([null, null])).toBe("");
    // A value alone between gaps is a dot: a tiny step for the round cap to show.
    expect(sparkPath([1, null, 1])).toBe("M0.0 18.0 h0.01 M160.0 18.0 h0.01");
    expect(sparkPath([null, 3])).toBe("M160.0 18.0 h0.01");
    expect(sparkPath([0, 5, 10])).toBe("M0.0 34.0 L80.0 18.0 L160.0 2.0");
  });

  it("shows totals, language share with words, groups and the largest functions", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    expect(await screen.findByText("1,200")).toBeTruthy(); // code lines
    // App and test code lines are two tiles that add up to the languages table, so neither is "all code".
    expect(screen.getByText("App code lines")).toBeTruthy();
    expect(screen.getByText("Test code lines")).toBeTruthy();
    expect(screen.getByText("36")).toBeTruthy(); // symbols
    const legend = screen.getByRole("region", { name: "Languages" });
    expect(within(legend).getAllByText("75%").length).toBeGreaterThan(0);
    expect(within(legend).getByRole("table")).toBeTruthy();
    // Languages by name, not by code.
    expect(within(legend).getAllByText(/^Python/).length).toBeGreaterThan(0);
    expect(within(legend).getByRole("cell", { name: "TypeScript" })).toBeTruthy();
    expect(within(legend).queryByRole("cell", { name: "py" })).toBeNull();
    expect(screen.getByText("Python · 210 code lines")).toBeTruthy();
    // The blocks with wide tables stand outside the two columns.
    const dash = document.querySelector(".cx-stats-dash");
    const inDash = (id: string) => Boolean(dash?.querySelector(`#${id}`));
    expect([inDash("cx-lang-title"), inDash("cx-health-title")]).toEqual([true, true]);
    expect([inDash("cx-tests-title"), inDash("cx-hotspots-title")]).toEqual([false, false]);
    expect(screen.getByRole("cell", { name: "app/api" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "(project root)" })).toBeTruthy(); // the server's empty key
    expect(screen.getByText("in app and tests")).toBeTruthy();
    expect(screen.queryByRole("complementary", { name: "Inspector" })).toBeNull(); // Screens.md: none

    // Generated code: left out by default, then included on request.
    const generated = () => screen.getByText("Generated files").closest(".cx-kpi");
    expect(within(generated() as HTMLElement).getByText("left out")).toBeTruthy();
    await user.click(screen.getByLabelText("Include generated code"));
    await waitFor(() =>
      expect(
        requests
          .filter((u) => u.pathname.endsWith("/stats"))
          .at(-1)
          ?.searchParams.get("include_generated"),
      ).toBe("true"),
    );
    await waitFor(() => expect(within(generated() as HTMLElement).getByText("included")).toBeTruthy());

    await user.selectOptions(screen.getByLabelText(/Group by/), "language");
    await user.click(screen.getByLabelText("Include tests"));
    await waitFor(() => {
      const last = requests.filter((u) => u.pathname.endsWith("/stats")).at(-1);
      expect([last?.searchParams.get("group_by"), last?.searchParams.get("include_tests")]).toEqual([
        "language",
        "false",
      ]);
    });
    // Grouped by language, each group is named in words.
    expect(await screen.findByRole("cell", { name: "C++" })).toBeTruthy();

    await user.click(screen.getByRole("link", { name: "Routes.create" }));
    await waitFor(() => expect(history.location.search).toContain("symbol=py"));
  });
});

describe("shareSeries", () => {
  it("keeps four languages in chart order and folds the rest into Other", () => {
    const langs = [
      lang("a", 1, 0.4),
      lang("b", 1, 0.2),
      lang("g", 1, 0.15),
      lang("d", 1, 0.15),
      lang("e", 1, 0.06),
      lang("f", 1, 0.04),
    ];
    const series = shareSeries(langs, "code");
    expect(series.map((s) => s.label)).toEqual(["a", "b", "g", "d", "Other"]);
    expect(series[0]?.color).toBe("var(--chart-1)");
    expect(series[4]?.share).toBeCloseTo(0.1);
  });

  it("names each language in words in the legend", () => {
    const series = shareSeries([lang("py", 1, 0.6), lang("ts", 1, 0.3), lang("cpp", 1, 0.1)], "files");
    expect(series.map((s) => s.label)).toEqual(["Python", "TypeScript", "C++"]);
  });

  it("starts another workspace's test stats afresh: none of the last one's numbers", async () => {
    let releaseW2: () => void = () => {};
    const fetch = (async (req: Request) => {
      const url = new URL(req.url);
      if (url.pathname.startsWith("/api/v1/ws/w2/")) await new Promise<void>((go) => (releaseW2 = go));
      if (url.pathname === "/api/v1/ws") return new Response("[]", { headers: { "content-type": "application/json" } });
      const prefix = url.searchParams.get("prefix") ?? "";
      const w1 = url.pathname.startsWith("/api/v1/ws/w1/");
      const body = {
        path_prefix: prefix,
        tests: { passed: w1 ? 7 : 1, failed: 0, skipped: 0, error: 0, none: 0, broken: 0 },
        functions: w1 ? 40 : 4,
        tested: w1 ? 30 : 1,
        function_share: w1 ? 0.75 : 0.25,
        measured_files: 0,
        executable: 0,
        reached: 0,
        line_share: null,
      };
      return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    }) as unknown as typeof globalThis.fetch;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch });
    const view = (ws: string, prefix = "") => (
      <QueryClientProvider client={client}>
        <ApiContext.Provider value={api}>
          <TestStats ws={ws} prefix={prefix} />
        </ApiContext.Provider>
      </QueryClientProvider>
    );
    const { rerender } = render(view("w1", "app"));
    expect(await screen.findByText("30 of 40 under app")).toBeTruthy();
    rerender(view("w2"));
    // While w2 loads, w1's numbers are gone.
    expect(screen.queryByText("30 of 40 under app")).toBeNull();
    releaseW2();
    expect(await screen.findByText("1 of 4 in the project")).toBeTruthy();
  });

  it("starts another workspace's health afresh: none of the last one's counts", async () => {
    let releaseW2: () => void = () => {};
    const fetch = (async (req: Request) => {
      const url = new URL(req.url);
      if (url.pathname.startsWith("/api/v1/ws/w2/")) await new Promise<void>((go) => (releaseW2 = go));
      const w1 = url.pathname.startsWith("/api/v1/ws/w1/");
      const body = {
        path_prefix: url.searchParams.get("prefix") ?? "",
        cycles: { count: w1 ? 5 : 0, files: w1 ? 12 : 0, items: [] },
        unused: { count: 0, items: [], disputed: 0, disputed_items: [] },
        unreadable: { count: 0, failed: 0, items: [] },
        notes_needing_review: 0,
        rules: { count: 0, items: [], skipped: 0, error: null },
      };
      return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    }) as unknown as typeof globalThis.fetch;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch });
    const view = (ws: string, prefix = "") => (
      <QueryClientProvider client={client}>
        <ApiContext.Provider value={api}>
          <HealthStats ws={ws} prefix={prefix} />
        </ApiContext.Provider>
      </QueryClientProvider>
    );
    const { rerender } = render(view("w1", "app"));
    expect(await screen.findByText("12 files under app")).toBeTruthy();
    rerender(view("w2"));
    // While w2 loads, w1's counts are gone.
    expect(screen.queryByText("12 files under app")).toBeNull();
    releaseW2();
    expect((await screen.findAllByText("none in the project")).length).toBeGreaterThan(0);
  });
});
