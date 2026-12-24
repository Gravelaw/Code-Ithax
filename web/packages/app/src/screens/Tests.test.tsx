import { createApiClient } from "@codeithax/api-client";
import { applyEvent, useLive } from "@codeithax/ui-core/live.ts";
import type { TestRow } from "@codeithax/ui-core/model.ts";
import { brokenCause, emptyText, groupTests, openAtFirst, useFolds } from "@codeithax/ui-core/views/Tests.tsx";
import { lineRuns } from "@codeithax/ui-core/views/TestUnreached.tsx";
import { trustCommandFor } from "@codeithax/ui-core/views/TrustNotice.tsx";
import { testName, testStatus } from "@codeithax/ui-core/views/testRow.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { inFolder } from "./inFolder.ts";

// Ids as the server stores them: `pytest:<node id>`, and `pytest:<file>` for a file that failed to collect.
const row = (id: string, more: Partial<TestRow> = {}): TestRow => ({
  id: `pytest:${id}`,
  symbol_id: null,
  framework: "pytest",
  file: id.split("::")[0] ?? null,
  line: 1,
  params: {},
  state: "runnable",
  collect_error: null,
  last_status: null,
  last_duration_ms: null,
  last_message: null,
  last_run_at: null,
  ...more,
});

const TESTS = [
  row("tests/test_area.py::test_total", {
    line: 3,
    last_status: "passed",
    last_duration_ms: 12,
    last_run_at: "2026-12-12T09:00:00Z",
    symbol_id: "py:tests/test_area.py:test_total",
    covers: {
      count: 3,
      first: [
        { id: "py:app/area.py:area", name: "area" },
        { id: "py:app/area.py:Shape.scale", name: "Shape.scale" },
      ],
    },
  }),
  row("tests/test_area.py::TestShape::test_scale[2]", {
    line: 9,
    params: { k: "2" },
    last_status: "failed",
    last_duration_ms: 1500,
    last_message: "assert 4 == 5",
    covers: { count: 0, first: [] },
  }),
  row("tests/test_io.py::test_read", { line: 2 }),
  row("tests/test_broken.py", {
    state: "broken",
    collect_error: "ImportError while importing test module\nE   ImportError: no module named nope",
  }),
];

type Seen = { url: URL; method: string; body: unknown };

function setup(
  fail?: string,
  opts: {
    tests?: TestRow[];
    running?: boolean;
    noSymbol?: boolean;
    noFile?: boolean;
    path?: string;
    closedWorkspace?: boolean;
    coverageError?: boolean;
    flaky?: string[]; // ids the server calls flaky
    historyError?: boolean;
    flakyError?: boolean;
    listError?: boolean;
    // The first job fails or is cancelled; its retry (j2) ends well. "mixed": discovery (j1) is cancelled
    // and a test run (j3) fails. "both": each of the two fails.
    jobFails?: boolean | "cancelled" | "mixed" | "both";
    notInstalled?: { framework: string; folder: string }[]; // folders the discovery left out
    // The workspace starts untrusted: starts are refused as untrusted_workspace until `trust.now` is set.
    untrusted?: boolean;
    trusted?: boolean; // the server says the workspace is trusted
    // The server's command for the refused start (a Windows folder name the shells would expand: "trust .").
    trustCommand?: string;
  } = {},
) {
  const trust = { now: !opts.untrusted };
  const tests = opts.tests ?? TESTS;
  const seen: Seen[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    const body = req.method === "POST" ? await req.text().then((t) => (t ? JSON.parse(t) : undefined)) : undefined;
    seen.push({ url, method: req.method, body });
    const json = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws")
        return [
          {
            id: "w1",
            name: "shapes",
            root: "/s",
            watch: "off",
            ...(opts.untrusted || opts.trusted ? { trusted: trust.now } : {}),
          },
        ];
      if (url.pathname === "/api/v1/ws/w1/tests" && url.searchParams.get("last") === "flaky") {
        if (opts.flakyError) return "404";
        const items = tests.filter((t) => (opts.flaky ?? []).includes(t.id));
        return { total: items.length, offset: 0, items };
      }
      if (url.pathname === "/api/v1/ws/w1/errors") {
        const test_id = url.searchParams.get("test_id");
        return { total: 1, items: test_id?.includes("test_scale") ? [{ id: "e7", test_id }] : [] };
      }
      if (url.pathname === "/api/v1/ws/w1/tests" && opts.listError) return "404";
      if (url.pathname === "/api/v1/ws/w1/tests") return { total: tests.length, offset: 0, items: tests };
      if (url.pathname === "/api/v1/ws/w1/tests/history") {
        if (opts.historyError) return "404";
        const test = url.searchParams.get("test") ?? "";
        if (!test.includes("test_scale")) return { test_id: test, flaky: false, runs: [] };
        return {
          test_id: test,
          flaky: (opts.flaky ?? []).includes(test),
          runs: [
            {
              run_id: "r2",
              status: "failed",
              duration_ms: 1500,
              message: "assert 4 == 5\nmore",
              started_at: "2026-12-11T09:00:00+00:00",
              code_rev: "abcdef0123456789",
            },
            {
              run_id: "r1",
              status: "passed",
              duration_ms: 40,
              message: null,
              started_at: "2026-12-11T08:00:00+00:00",
              code_rev: null,
            },
          ],
        };
      }
      if (
        url.pathname.endsWith("/tests/run") ||
        url.pathname.endsWith("/tests/discover") ||
        (url.pathname.endsWith("/tests/coverage") && req.method === "POST")
      ) {
        if (fail) return undefined;
        if (!trust.now) return "untrusted";
        if ((opts.jobFails === "mixed" || opts.jobFails === "both") && url.pathname.endsWith("/tests/run"))
          return { job_id: "j3" };
        return { job_id: "j1" };
      }
      if (url.pathname === "/api/v1/ws/w1/jobs/j1" && opts.jobFails)
        return opts.jobFails === "cancelled" || opts.jobFails === "mixed"
          ? { state: "cancelled", result: null }
          : { state: "failed", result: { error: "pytest crashed" } };
      if (url.pathname === "/api/v1/ws/w1/jobs/j1")
        return { state: opts.running ? "running" : "done", result: { not_installed: opts.notInstalled } };
      if (url.pathname === "/api/v1/ws/w1/jobs/j1/retry") return { job_id: "j2", retry_of: "j1" };
      if (url.pathname === "/api/v1/ws/w1/jobs/j2") return { state: "done", result: {} };
      if (url.pathname === "/api/v1/ws/w1/jobs/j3") return { state: "failed", result: { error: "pytest crashed" } };
      if (url.pathname === "/api/v1/ws/w1/tests/links") {
        const test = url.searchParams.get("test") ?? "";
        // test_scale has no symbol of its own: its class TestShape links it to Shape (ADR-33).
        const sym = test.endsWith("test_total")
          ? { id: "py:app/area.py:total_area", name: "total_area", path: "app/area.py", link_confidence: "high" }
          : test.includes("TestShape")
            ? { id: "py:app/area.py:Shape", name: "Shape", path: "app/area.py", link_confidence: "medium" }
            : undefined;
        if (sym) return { test_id: test, items: [sym] };
        return opts.closedWorkspace
          ? "404"
          : { problem: { title: "No such test", status: 404, code: "unknown_test", detail: `no test ${test}` } };
      }
      if (url.pathname === "/api/v1/ws/w1/tests/coverage" && req.method === "GET") {
        const test = url.searchParams.get("test") ?? "";
        if (opts.coverageError) return "404";
        if (test.endsWith("test_read"))
          return { problem: { title: "No such test", status: 404, code: "unknown_test", detail: `no test ${test}` } };
        return test.endsWith("test_total")
          ? {
              test_id: test,
              run_id: "c1",
              measured: true,
              items: [
                { symbol_id: "py:app/area.py:total_area", lines: [4, 5], line_ratio: 0.5 },
                { symbol_id: "py:app/area.py:helper", lines: [9], line_ratio: 1 },
              ],
            }
          : test.includes("TestShape")
            ? { test_id: test, run_id: "c1", measured: true, items: [] }
            : { test_id: test, run_id: null, measured: false, items: [] };
      }
      if (url.pathname === "/api/v1/ws/w1/tests/unreached") {
        const prefix = url.searchParams.get("prefix") ?? "";
        const head = { path_prefix: prefix, offset: Number(url.searchParams.get("offset") ?? 0) };
        if (prefix === "docs") return { ...head, files: 0, executable: 0, reached: 0, total: 0, items: [] };
        if (prefix === "lib") return { ...head, files: 1, executable: 4, reached: 4, total: 0, items: [] };
        if (prefix === "broken") return "404";
        // Two files with lines left over two pages; area.py has module-level lines (1, 2) outside any function.
        const area = {
          path: "app/area.py",
          executable: 12,
          reached: 6,
          missing: [1, 2, 5, 6, 7, 10],
          symbols: [
            { id: "py:app/area.py:total_area", name: "total_area", start_line: 4, end_line: 7, missing: [5, 6, 7] },
            { id: "py:app/area.py:perimeter", name: "perimeter", start_line: 9, end_line: 11, missing: [10] },
          ],
        };
        const shapes = { path: "app/shapes.py", executable: 6, reached: 5, missing: [3], symbols: [] };
        return {
          ...head,
          files: 3,
          executable: 22,
          reached: 15,
          total: 2,
          items: head.offset === 0 ? [area] : [shapes],
        };
      }
      if (url.pathname === "/api/v1/ws/w1/tests/map") {
        const prefix = url.searchParams.get("prefix") ?? "";
        if (prefix === "docs")
          return { path_prefix: "docs", functions: 0, truncated: false, symbols: [], tests: [], links: [] };
        const fn = (qualname: string, line: number) => ({
          id: `py:app/area.py:${qualname}`,
          name: qualname.split(".").at(-1),
          qualname,
          kind: qualname.includes(".") ? "method" : "function",
          path: "app/area.py",
          start_line: line,
          end_line: line + 2,
          lang: "py",
          signature: null,
          docstring: null,
          parent_id: null,
          is_test: false,
        });
        const [total, scale] = TESTS as [TestRow, TestRow];
        return {
          path_prefix: prefix,
          functions: 4,
          truncated: true,
          symbols: [fn("area", 4), fn("Shape.scale", 9), fn("perimeter", 14)],
          // The server lists test_scale first (file order); it sits lower, nearer the one function it tests.
          tests: [scale, total],
          links: [
            { test_id: total.id, symbol_id: "py:app/area.py:area", confidence: "high", types: ["coverage", "static"] },
            { test_id: total.id, symbol_id: "py:app/area.py:Shape.scale", confidence: "low", types: ["naming"] },
            { test_id: scale.id, symbol_id: "py:app/area.py:Shape.scale", confidence: "medium", types: ["coverage"] },
          ],
        };
      }
      if (url.pathname === "/api/v1/ws/w1/tests/gaps") {
        const prefix = url.searchParams.get("prefix") ?? "";
        if (prefix === "docs") return { path_prefix: "docs", functions: 0, tested: 0, total: 0, offset: 0, items: [] };
        if (prefix === "lib") return { path_prefix: "lib", functions: 2, tested: 2, total: 0, offset: 0, items: [] };
        if (prefix === "broken") return "404";
        const fn = (name: string, line: number) => ({
          id: `py:app/area.py:${name}`,
          name,
          qualname: name,
          kind: "function",
          path: "app/area.py",
          start_line: line,
          end_line: line + 2,
          lang: "py",
          signature: null,
          docstring: null,
          parent_id: null,
          is_test: false,
        });
        // Two untested functions over two pages, so Show more must follow the server's counts.
        const offset = Number(url.searchParams.get("offset") ?? 0);
        return {
          path_prefix: prefix,
          functions: 3,
          tested: 1,
          total: 2,
          offset,
          items: offset === 0 ? [fn("area", 4)] : [fn("perimeter", 9)],
        };
      }
      if (url.pathname === "/api/v1/ws/w1/editor") {
        if (opts.noSymbol && url.searchParams.has("id")) return "404";
        if (opts.noFile && url.searchParams.has("path")) return "404";
        const line = url.searchParams.has("id") ? 3 : 1;
        return { path: "tests/test_area.py", line, column: 1, links: {}, command: null };
      }
      if (url.pathname === "/api/v1/ws/w1/jobs") return [];
      return {};
    })();
    if (json && typeof json === "object" && "problem" in json)
      return new Response(JSON.stringify(json.problem), {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      });
    if (json === "untrusted")
      return new Response(
        JSON.stringify({
          title: "Untrusted workspace",
          status: 403,
          code: "untrusted_workspace",
          detail: "test discovery runs project code; trust this workspace first with: codeithax trust /srv/s",
          command: opts.trustCommand ?? "codeithax trust /srv/s",
        }),
        { status: 403, headers: { "content-type": "application/problem+json" } },
      );
    if (json === "404")
      return new Response(JSON.stringify({ title: "not found", status: 404, detail: "no such symbol" }), {
        status: 404,
        headers: { "content-type": "application/problem+json" },
      });
    if (json === undefined)
      return new Response(JSON.stringify({ title: fail, status: 409, detail: fail }), {
        status: 409,
        headers: { "content-type": "application/problem+json" },
      });
    return new Response(JSON.stringify(json), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [opts.path ?? "/tests"] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  const posts = (end: string) => seen.filter((s) => s.method === "POST" && s.url.pathname.endsWith(end));
  return { seen, posts, history, trust, client };
}

afterEach(cleanup);

/** The files in the list, in order. */
const filesShown = () =>
  screen
    .getAllByRole("rowgroup")
    .map((g) => g.getAttribute("aria-label"))
    .filter(Boolean);

it("opens a failing test's error on Errors", async () => {
  const user = userEvent.setup();
  const { history } = setup(undefined, {
    path: `/tests?test=${encodeURIComponent("pytest:tests/test_area.py::TestShape::test_scale[2]")}`,
  });
  await user.click(await screen.findByRole("button", { name: /^See the path to this error/ }));
  await waitFor(() => expect(history.location.pathname).toBe("/errors"));
  expect(history.location.search).toBe("?error=e7");
});

const openView = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
  await user.click(await screen.findByRole("button", { name: /^More views/ }));
  await user.click(await screen.findByRole("menuitem", { name }));
  expect(await screen.findByRole("heading", { name })).toBeTruthy();
};

describe("Tests screen", () => {
  it("looks for the tests itself, once, in a trusted project that lists none, and never in an untrusted one", async () => {
    const { posts } = setup(undefined, { tests: [], trusted: true });
    await waitFor(() => expect(posts("/tests/discover")).toHaveLength(1));
    // Nothing found: the project has no tests, and is not asked again and again.
    await new Promise((r) => setTimeout(r, 100));
    expect(posts("/tests/discover")).toHaveLength(1);
    cleanup();
    for (const opts of [
      { tests: [], untrusted: true },
      { tests: [] }, // an older server does not say
      { trusted: true }, // tests are listed already
    ]) {
      const other = setup(undefined, opts);
      await screen.findByRole("button", { name: "Find tests" });
      await new Promise((r) => setTimeout(r, 50));
      expect(other.posts("/tests/discover")).toHaveLength(0);
      cleanup();
    }
  });

  it("lists tests by file as tables, broken files last, with each last result in words", async () => {
    const user = userEvent.setup();
    const { history } = setup();
    const table = await screen.findByRole("table", { name: "Tests by file" });
    // The first group is the head, shared by every file.
    const files = within(table).getAllByRole("rowgroup").slice(1);
    expect(files.map((f) => f.getAttribute("aria-label"))).toEqual([
      "tests/test_area.py",
      "tests/test_io.py",
      "tests/test_broken.py",
    ]);
    // One row per test: name, result, time, when it last ran.
    const rows = (file: HTMLElement) =>
      within(file)
        .getAllByRole("row")
        .map((r) => r.textContent);
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Test", "Result", "Covers", "Time", "Last run"]);
    expect(rows(files[0] as HTMLElement).slice(1)).toEqual([
      expect.stringMatching(/^test_totalPassedareaShape\.scale\+1 more12 ms/),
      expect.stringMatching(/^TestShape::test_scale\[2\]FailedNothing linked1\.5 s/),
    ]);
    expect(rows(files[1] as HTMLElement).slice(1)).toEqual(["test_readNot run"]);
    // Last run says how long ago, with the full date and time on hover; a test never run leaves it empty.
    const lastRun = (file: HTMLElement, i: number) =>
      within(file).getAllByRole("row")[i]?.querySelectorAll("td")[4] as HTMLElement;
    const ran = lastRun(files[0] as HTMLElement, 1).querySelector("time");
    expect(ran?.textContent).toMatch(/ ago$/);
    expect(ran?.getAttribute("dateTime")).toBe("2026-12-12T09:00:00Z");
    expect(ran?.getAttribute("title")).toBeTruthy();
    expect(lastRun(files[1] as HTMLElement, 1).textContent).toBe("");
    // A broken file is one row, its collect error under the name.
    expect(rows(files[2] as HTMLElement).slice(1)).toEqual([
      "(collecting the file)ImportError: no module named nopeBroken",
    ]);
    // The header counts as the tabs do: a broken test is not counted as not run.
    expect(screen.getByText("4 tests · 1 passed · 1 failed · 1 not run · 1 broken")).toBeTruthy();
    // Each view's tab says how many tests it holds.
    const words = (group: string) =>
      within(screen.getByRole("radiogroup", { name: group }))
        .getAllByRole("radio")
        .map((r) => r.textContent);
    expect(words("Show")).toEqual(["All 4", "Failed 1", "Flaky 0", "Broken 1", "Not run 1"]);
    // The other views are under one button, so the list is all there is to see first.
    await user.click(screen.getByRole("button", { name: /^More views/ }));
    expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual([
      "Map of tests and functions",
      "Functions without a test",
      "Lines no test reaches",
    ]);
    await user.keyboard("{Escape}");
    // A file's row says how many of its tests failed.
    expect(within(files[0] as HTMLElement).getByRole("button", { expanded: true }).textContent).toContain("2 1 failed");
    expect(within(files[2] as HTMLElement).getByRole("button", { expanded: true }).textContent).not.toContain("failed");
    await user.click(within(files[0] as HTMLElement).getByRole("button", { name: "Shape.scale" }));
    // Its code shows beside the list, which stays (Beside.test.tsx shows the code itself).
    await waitFor(() =>
      expect(new URLSearchParams(history.location.search).get("at")).toBe("py:app/area.py:Shape.scale"),
    );
    expect(history.location.pathname).toBe("/tests");
  });

  it("is as it was left after going to a symbol and Back (NAV-04)", async () => {
    const user = userEvent.setup();
    const { history } = setup();
    await user.click(await screen.findByRole("radio", { name: /^Not run/ }));
    const filter = screen.getByRole("searchbox", { name: "Filter tests by name" });
    await user.type(filter, "area");
    // Typing is written once it rests, over the same history entry.
    await waitFor(() => expect(history.location.search).toBe("?show=none&name=area"));
    expect(history.length).toBe(1);
    await user.click(screen.getByRole("link", { name: "Explorer" }));
    await waitFor(() => expect(screen.queryByRole("searchbox", { name: "Filter tests by name" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Back" }));
    const back = (await screen.findByRole("searchbox", { name: "Filter tests by name" })) as HTMLInputElement;
    expect(back.value).toBe("area");
    expect(screen.getByRole("radio", { name: /^Not run/ }).getAttribute("aria-checked")).toBe("true");
  });

  it("opens the failing files and the first ones, up to 100 tests, and folds the rest", async () => {
    const user = userEvent.setup();
    const many = (file: string, n: number, more: Partial<TestRow> = {}) =>
      Array.from({ length: n }, (_, i) => row(`${file}::test_${i}`, { line: i + 1, ...more }));
    setup(undefined, {
      tests: [
        ...many("tests/a.py", 60),
        ...many("tests/b.py", 60),
        ...many("tests/c.py", 250),
        ...many("tests/d.py", 3, { last_status: "failed" }),
      ],
    });
    const fold = (name: string) =>
      within(screen.getByRole("rowgroup", { name })).getAllByRole("button")[0] as HTMLElement;
    await screen.findByRole("rowgroup", { name: "tests/a.py" });
    const open = () => filesShown().filter((f) => fold(f as string).getAttribute("aria-expanded") === "true");
    expect(open()).toEqual(["tests/a.py", "tests/d.py"]);
    expect(fold("tests/b.py").textContent).toContain("tests/b.py 60");
    // A file opens and folds on its row, and a large one draws its tests a part at a time.
    await user.click(fold("tests/c.py"));
    const c = screen.getByRole("rowgroup", { name: "tests/c.py" });
    expect(within(c).getAllByRole("row")).toHaveLength(102); // its row, 100 tests, the rest's button
    await user.click(within(c).getByRole("button", { name: "Show 100 more of 250 tests" }));
    await user.click(within(c).getByRole("button", { name: "Show 50 more of 250 tests" }));
    expect(within(c).getAllByRole("row")).toHaveLength(251);
    // Picking a test there folds no other file.
    await user.click(within(c).getByRole("button", { name: /^test_7$/ }));
    await screen.findByRole("complementary", { name: "Inspector" });
    expect(open()).toEqual(["tests/a.py", "tests/c.py", "tests/d.py"]);
    await user.click(fold("tests/a.py"));
    expect(open()).toEqual(["tests/c.py", "tests/d.py"]);
    // A filter that leaves few tests opens what it finds, but not a file the person folded.
    await user.type(screen.getByRole("searchbox", { name: "Filter tests by name" }), "test_59");
    expect(filesShown()).toEqual(["tests/a.py", "tests/b.py", "tests/c.py"]);
    expect(open()).toEqual(["tests/b.py", "tests/c.py"]);
  });

  it("lists only the tests in the folder chosen, with their counts, in every view (D9)", async () => {
    const user = userEvent.setup();
    const { history } = setup(undefined, {
      tests: [row("tests/unit/a.py::t1", { last_status: "failed" }), row("tests/unit2/b.py::t2"), row("lib/c.py::t3")],
    });
    await screen.findByRole("rowgroup", { name: "tests/unit/a.py" });
    inFolder(history, "tests/unit");
    await waitFor(() => expect(filesShown()).toEqual(["tests/unit/a.py"]));
    expect(screen.getByRole("radio", { name: /^All/ }).textContent).toBe("All 1");
    await openView(user, "Functions without a test");
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("tests/unit");
    await user.click(screen.getByRole("button", { name: /Back to the list/ }));
    inFolder(history, "docs");
    expect(await screen.findByText("No tests in docs.")).toBeTruthy();
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await waitFor(() => expect(filesShown()).toHaveLength(3));
  });

  it("reads a typed folder with slashes around it, and says no test is flaky in that folder only", async () => {
    const user = userEvent.setup();
    setup(undefined, {
      tests: [row("tests/a.py::t1"), row("lib/c.py::t3")],
      flaky: [row("lib/c.py::t3").id],
      path: "/tests?in=/tests/",
    });
    await waitFor(() => expect(filesShown()).toEqual(["tests/a.py"]));
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("tests");
    await user.click(screen.getByRole("radio", { name: /^Flaky/ }));
    expect(
      await screen.findByText("No flaky tests in tests: none has passed and failed on the same code."),
    ).toBeTruthy();
  });

  it("starts another workspace with no file folded by hand", () => {
    const groups = [{ file: "tests/a.py", tests: [row("tests/a.py::one")] }];
    const { result, rerender } = renderHook(({ ws }) => useFolds(ws, groups), { initialProps: { ws: "w1" } });
    act(() => result.current[1]("tests/a.py", false));
    expect(result.current[0]).toEqual({ "tests/a.py": false });
    rerender({ ws: "w2" });
    expect(result.current[0]).toEqual({});
  });

  it("goes Back from a test picked right after typing to the list as it was filtered", async () => {
    const user = userEvent.setup();
    const { history } = setup();
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.type(screen.getByRole("searchbox", { name: "Filter tests by name" }), "area");
    await user.click(screen.getAllByRole("button", { name: /test_total/ })[0] as HTMLElement);
    await waitFor(() => expect(history.location.search).toContain("test="));
    expect(history.location.search).toContain("name=area");
    act(() => history.back());
    await waitFor(() => expect(history.location.search).toBe("?name=area"));
  });

  it("opens the file again when the same test is picked again, after another pick on the Map or after none", () => {
    const a = row("tests/a.py::one");
    const b = row("tests/b.py::two");
    const list = [
      { file: "tests/a.py", tests: [a] },
      { file: "tests/b.py", tests: [b] },
    ];
    type Props = { groups: typeof list; selected?: string };
    const { result, rerender } = renderHook(({ groups, selected }: Props) => useFolds("w1", groups, selected), {
      initialProps: { groups: list, selected: a.id } as Props,
    });
    const foldA = () => {
      act(() => result.current[1]("tests/a.py", false));
      expect(result.current[0]).toEqual({ "tests/a.py": false });
    };
    foldA();
    // The Map lists no groups.
    for (const selected of [a.id, b.id, a.id]) rerender({ groups: [], selected });
    rerender({ groups: list, selected: a.id });
    expect(result.current[0]).toEqual({});
    foldA();
    rerender({ groups: list });
    expect(result.current[0]).toEqual({ "tests/a.py": false });
    rerender({ groups: list, selected: a.id });
    expect(result.current[0]).toEqual({});
  });

  it("opens a file folded by hand when one of its tests is picked elsewhere", async () => {
    const user = userEvent.setup();
    const { history } = setup(undefined, { tests: [row("tests/a.py::one"), row("tests/b.py::two")] });
    const fold = async () =>
      within(await screen.findByRole("rowgroup", { name: "tests/a.py" })).getAllByRole("button")[0];
    await user.click((await fold()) as HTMLElement);
    expect((await fold())?.getAttribute("aria-expanded")).toBe("false");
    act(() => history.push(`/tests?test=${encodeURIComponent(row("tests/a.py::one").id)}`));
    await waitFor(async () => expect((await fold())?.getAttribute("aria-expanded")).toBe("true"));
    // It is not held open: the person can fold it again.
    await user.click((await fold()) as HTMLElement);
    expect((await fold())?.getAttribute("aria-expanded")).toBe("false");
  });

  it("opens the picked test's file, however far down it is", () => {
    const groups = [
      { file: "a.py", tests: Array.from({ length: 90 }, (_, i) => row(`a.py::t${i}`)) },
      { file: "b.py", tests: Array.from({ length: 300 }, (_, i) => row(`b.py::t${i}`)) },
      { file: "c.py", tests: [row("c.py::t", { last_status: "failed" })] },
    ];
    expect([...openAtFirst(groups)]).toEqual(["c.py", "a.py"]);
    expect([...openAtFirst(groups, "pytest:b.py::t250")]).toEqual(["b.py"]);
    expect([...openAtFirst(groups.slice(1, 2))]).toEqual(["b.py"]); // one large file alone still opens
  });

  it("does not count a broken file that errored as a failed test", async () => {
    setup(undefined, {
      tests: [
        row("tests/test_area.py::test_total", { last_status: "passed" }),
        row("tests/test_broken.py", { state: "broken", last_status: "error", collect_error: "ImportError: x" }),
      ],
    });
    await screen.findByRole("rowgroup", { name: "tests/test_broken.py" });
    expect(screen.getByRole("radio", { name: /^Failed/ }).textContent).toBe("Failed 0");
    const runFailed = screen.getByRole("button", { name: "Run failed tests" });
    expect(runFailed.hasAttribute("disabled")).toBe(true);
    expect(runFailed.className).not.toContain("cx-primary");
    expect(screen.getByRole("button", { name: "Run all tests" }).className).toContain("cx-primary");
  });

  it("shows broken files on their own tab, and filters tests by name or file", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("rowgroup", { name: "tests/test_io.py" });
    await user.click(screen.getByRole("radio", { name: /^Broken/ }));
    expect(filesShown()).toEqual(["tests/test_broken.py"]);
    await user.click(screen.getByRole("radio", { name: /^All/ }));
    await user.type(screen.getByRole("searchbox", { name: "Filter tests by name" }), "SCALE");
    expect(filesShown()).toEqual(["tests/test_area.py"]);
    expect(screen.getByRole("button", { name: /test_scale/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /test_total/ })).toBeNull();
    await user.clear(screen.getByRole("searchbox", { name: "Filter tests by name" }));
    await user.type(screen.getByRole("searchbox", { name: "Filter tests by name" }), "test_io");
    expect(filesShown()).toEqual(["tests/test_io.py"]);
    await user.type(screen.getByRole("searchbox", { name: "Filter tests by name" }), "x");
    expect(screen.getByText("No test or file name here contains “test_iox”.")).toBeTruthy();
  });

  it("shows only failed or never-run tests when asked", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("rowgroup", { name: "tests/test_io.py" });
    await user.click(screen.getByRole("radio", { name: /^Failed/ }));
    expect(screen.queryByRole("rowgroup", { name: "tests/test_io.py" })).toBeNull();
    expect(screen.getByRole("button", { name: /test_scale/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /test_total/ })).toBeNull();
    await user.click(screen.getByRole("radio", { name: /^Not run/ }));
    expect(screen.getByRole("button", { name: /test_read/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /test_scale/ })).toBeNull();
  });

  it("shows flaky tests, tags them, and lists a test's runs with the code they ran on", async () => {
    const user = userEvent.setup();
    const scale = "pytest:tests/test_area.py::TestShape::test_scale[2]";
    const { seen } = setup(undefined, { flaky: [scale] });
    await screen.findByRole("rowgroup", { name: "tests/test_io.py" });
    expect(await screen.findByRole("button", { name: /test_scale.*Flaky/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /test_total.*Flaky/ })).toBeNull();
    await user.click(screen.getByRole("radio", { name: /^Flaky/ }));
    expect(screen.queryByRole("rowgroup", { name: "tests/test_io.py" })).toBeNull();
    // A name that matches no flaky test blames the filter, not the flaky list.
    const filter = screen.getByRole("searchbox", { name: "Filter tests by name" });
    await user.type(filter, "nomatch");
    expect(screen.getByText("No test or file name here contains “nomatch”.")).toBeTruthy();
    expect(screen.queryByText(/^No flaky tests/)).toBeNull();
    await user.clear(filter);
    await user.click(screen.getByRole("button", { name: /test_scale/ }));
    // The open test is marked for assistive tech too.
    expect(screen.getByRole("button", { name: /test_scale/ }).getAttribute("aria-current")).toBe("true");
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const runs = await within(inspector).findByRole("region", { name: "Run history" });
    // Screens.md lists Run history before Tests these.
    const linked = await within(inspector).findByRole("region", { name: "Tests these" });
    expect(runs.compareDocumentPosition(linked) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(await within(runs).findByText("Flaky: this test has passed and failed on the same code.")).toBeTruthy();
    const items = within(within(runs).getByRole("list", { name: "Runs" })).getAllByRole("listitem");
    expect(items[0]?.textContent).toContain("Failed");
    expect(items[0]?.textContent).toContain("1.5 s · code version abcdef0");
    expect(items[0]?.textContent).toContain("assert 4 == 5");
    expect(items[0]?.textContent).not.toContain("more");
    expect(items[1]?.textContent).toContain("Passed");
    expect(items[1]?.textContent).toContain("40 ms · code version not recorded");
    expect(
      seen.some((x) => x.url.pathname.endsWith("/tests/history") && x.url.searchParams.get("test") === scale),
    ).toBe(true);
  });

  it("says when no test is flaky, when a test has not run, and when its runs fail to load", async () => {
    const user = userEvent.setup();
    setup();
    await screen.findByRole("rowgroup", { name: "tests/test_io.py" });
    await user.click(screen.getByRole("radio", { name: /^Flaky/ }));
    expect(await screen.findByText("No flaky tests: none has passed and failed on the same code.")).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: /^All/ }));
    await user.click(screen.getByRole("button", { name: /test_read/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("This test has not run yet.")).toBeTruthy();
    cleanup();
    setup(undefined, { historyError: true });
    await user.click(await screen.findByRole("button", { name: /test_read/ }));
    const again = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(again).findByText(/Could not load the run history\./)).toBeTruthy();
  });

  it("does not say no test is flaky while the flaky list loads or when it fails to load", async () => {
    const user = userEvent.setup();
    setup(undefined, { flakyError: true });
    await screen.findByRole("rowgroup", { name: "tests/test_io.py" });
    await user.click(screen.getByRole("radio", { name: /^Flaky/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the flaky tests. no such symbol");
    expect(screen.queryByText(/No flaky tests/)).toBeNull();
  });

  it("retries a test job that failed", async () => {
    const user = userEvent.setup();
    const { posts } = setup(undefined, { jobFails: true });
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The test discovery failed: pytest crashed");
    await user.click(screen.getByRole("button", { name: "Retry the test discovery" }));
    await waitFor(() => expect(posts("/jobs/j1/retry")).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.queryByRole("button", { name: "Retry the test discovery" })).toBeNull();
  });

  it("names the projects whose tests were not looked for, after finding tests (ADR-88)", async () => {
    const folders = ["web", "docs", "tools", "site"].map((folder) => ({ framework: "vitest", folder }));
    const user = userEvent.setup();
    setup(undefined, { notInstalled: folders });
    await user.click(await screen.findByRole("button", { name: /^Find tests/ }));
    expect(
      await screen.findByText(
        "Tests in web (vitest), docs (vitest), tools (vitest) and 1 more were not looked for: the packages there are not installed. Install them, then find tests again.",
      ),
    ).toBeTruthy();
  });

  it("shows a later run's failure over an earlier cancelled discovery", async () => {
    const user = userEvent.setup();
    setup(undefined, { jobFails: "mixed" });
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await screen.findByRole("button", { name: "Retry the test discovery" });
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The test run failed: pytest crashed");
    expect(screen.getByRole("button", { name: "Retry the test run" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry the test discovery" })).toBeNull();
  });

  it("shows the failure of the run started last, not an earlier one's (NFR-11)", async () => {
    const user = userEvent.setup();
    setup(undefined, { jobFails: "both" });
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    const alert = () => screen.queryByRole("alert")?.textContent;
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(alert()).toContain("The test discovery failed"));
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    await waitFor(() => expect(alert()).toContain("The test run failed"));
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(alert()).toContain("The test discovery failed"));
    // Two runs that fail in the same words: a new alert each time, or a screen reader has nothing new to read.
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    await waitFor(() => expect(alert()).toContain("The test run failed"));
    const first = screen.getByRole("alert");
    await user.click(screen.getByRole("button", { name: /^Run failed tests/ }));
    await waitFor(() => expect(screen.getByRole("alert")).not.toBe(first));
    await waitFor(() => expect(alert()).toContain("The test run failed"));
  });

  it("retries a test job that was cancelled", async () => {
    const user = userEvent.setup();
    const { posts } = setup(undefined, { jobFails: "cancelled" });
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    await user.click(await screen.findByRole("button", { name: "Retry the test run" }));
    await waitFor(() => expect(posts("/jobs/j1/retry")).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry the test run" })).toBeNull());
  });

  it("retries a test's own run from its inspector when it was cancelled", async () => {
    const user = userEvent.setup();
    const { posts } = setup(undefined, { jobFails: "cancelled" });
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: /test_scale/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Run this test" }));
    await user.click(await within(inspector).findByRole("button", { name: "Retry the test run" }));
    expect(within(inspector).queryByRole("alert")).toBeNull();
    await waitFor(() => expect(posts("/jobs/j1/retry")).toHaveLength(1));
    await waitFor(() => expect(within(inspector).queryByRole("button", { name: "Retry the test run" })).toBeNull());
  });

  it("says that it looked and found no tests, unlike before it looked", async () => {
    const user = userEvent.setup();
    setup(undefined, { tests: [] });
    expect(await screen.findByText(/^No tests found yet\. Find tests to look for them/)).toBeTruthy();
    // The step that is needed is the primary button, not one that is off.
    expect(screen.getByRole("button", { name: "Find tests" }).className).toContain("cx-primary");
    expect(screen.getByRole("button", { name: "Run all tests" }).className).not.toContain("cx-primary");
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    expect((await screen.findByText(/^Looked for tests and found none\./)).textContent).toContain("Vitest");
    expect(screen.queryByText(/^No tests found yet/)).toBeNull();
  });

  it("does not point at Find tests while it cannot tell whether there are tests", async () => {
    setup(undefined, { listError: true });
    expect(await screen.findByText(/^Could not load the tests\./)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Find tests" }).className).not.toContain("cx-primary");
  });

  it("does not claim to have looked where it could not", () => {
    expect(emptyText(undefined)).toMatch(/^No tests found yet/);
    expect(emptyText({ state: "failed", result: {} })).toMatch(/^No tests found yet/);
    expect(emptyText({ state: "done", result: { python: "/v/bin/python" } })).toContain("that pytest, Vitest");
    const noPython = emptyText({ state: "done", result: { python: null } });
    expect(noPython).toContain("Python tests were not looked for");
    expect(noPython).not.toContain("pytest");
    expect(emptyText({ state: "done", result: { not_installed: [{ framework: "vitest", folder: "web" }] } })).toBe(
      "No tests found where the app could look.",
    );
  });

  it("gives a broken file's own reason, not only that importing it failed", () => {
    const text =
      "ImportError while importing test module '/p/tests/test_x.py'.\nTraceback:\n/usr/lib/python3.12/importlib/__init__.py:90: in import_module\ntests/test_x.py:1: in <module>\n    import nope\nE   ModuleNotFoundError: No module named 'nope'";
    expect(brokenCause(text)).toBe("ModuleNotFoundError: No module named 'nope'");
    expect(
      brokenCause("  File \"t.py\", line 3\nE       def f(\nE            ^\nE   SyntaxError: '(' was never closed"),
    ).toBe("SyntaxError: '(' was never closed");
    expect(brokenCause("cannot find module x\nmore")).toBe("cannot find module x");
    // The error raised while handling another, whatever its name; and a message of several lines.
    const chained =
      "conf.py:3: in <module>\n    os.environ['X']\nE   KeyError: 'X'\n\nDuring handling of the above exception, another exception occurred:\nconf.py:5: in <module>\n    raise ImproperlyConfigured('Set X')\nE   django.core.exceptions.ImproperlyConfigured: Set X";
    expect(brokenCause(chained)).toBe("django.core.exceptions.ImproperlyConfigured: Set X");
    expect(brokenCause("a.py:1: in <module>\nE   ValueError: bad config:\nE     Error in section two")).toBe(
      "ValueError: bad config:",
    );
    expect(brokenCause("a.py:1: in <module>\nE   Stop")).toBe("Stop");
    expect(brokenCause("a.py:2: in <module>\n    assert X == 2\nE   assert 1 == 2")).toBe("assert 1 == 2");
  });

  it("opens a test in the Explorer from beside its code", async () => {
    const user = userEvent.setup();
    const { history } = setup();
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    await user.click(await screen.findByRole("button", { name: "Open in Explorer" }));
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(history.location.search).toContain("symbol=");
  });

  it("finds tests, runs all, runs only the failed ones, and runs one from its inspector", async () => {
    const user = userEvent.setup();
    const { posts, seen } = setup();
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(posts("/tests/discover")).toHaveLength(1));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Run all tests" }).hasAttribute("disabled")).toBe(false),
    );
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    await waitFor(() => expect(posts("/tests/run").at(-1)?.body).toEqual({}));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Run failed tests (1)" }).hasAttribute("disabled")).toBe(false),
    );
    // While a test fails, running the failed ones is the screen's one primary action.
    expect(screen.getByRole("button", { name: "Run failed tests (1)" }).className).toContain("cx-primary");
    expect(screen.getByRole("button", { name: "Run all tests" }).className).not.toContain("cx-primary");
    expect(screen.getByRole("button", { name: "Find tests" }).className).not.toContain("cx-primary");
    await user.click(screen.getByRole("button", { name: "Run failed tests (1)" }));
    await waitFor(() =>
      expect(posts("/tests/run").at(-1)?.body).toEqual({
        test_ids: ["pytest:tests/test_area.py::TestShape::test_scale[2]"],
      }),
    );
    // The inspector: the failure message, parameters, and Run this test.
    await user.click(screen.getByRole("button", { name: /test_scale/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByText("assert 4 == 5", { selector: "pre" })).toBeTruthy();
    expect(within(inspector).getByText("k=2")).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Run this test" }));
    await waitFor(() =>
      expect(posts("/tests/run").at(-1)?.body).toEqual({
        test_ids: ["pytest:tests/test_area.py::TestShape::test_scale[2]"],
      }),
    );
    expect(posts("/tests/run")).toHaveLength(3);
    // The error it raised is one click away (TRACE-01).
    expect(await within(inspector).findByRole("button", { name: /^See the path to this error/ })).toBeTruthy();
    // A test with a symbol shows its code; a broken test cannot be run.
    await user.click(screen.getByRole("button", { name: /test_total/ }));
    expect(within(inspector).getByRole("button", { name: "Open in Explorer" })).toBeTruthy();
    expect(within(inspector).queryByRole("button", { name: /^See the path to this error/ })).toBeNull(); // it passed
    // The symbols the test is linked to, each showing its code here.
    const linked = await within(inspector).findByRole("region", { name: "Tests these" });
    const asked = seen.filter((x) => x.url.pathname.endsWith("/tests/links")).at(-1)?.url.searchParams;
    expect(asked?.get("test")).toBe("pytest:tests/test_area.py::test_total");
    expect(
      await within(linked).findByRole("button", { name: /total_area.*high confidence.*50% of its lines run/ }),
    ).toBeTruthy();
    // A covered symbol the links do not name is shown by its id, with its bar.
    expect(within(linked).getByRole("button", { name: /py:app\/area\.py:helper.*100% of its lines run/ })).toBeTruthy();
    // Measure coverage starts a coverage job for this test.
    await user.click(within(inspector).getByRole("button", { name: "Measure coverage" }));
    await waitFor(() =>
      expect(posts("/tests/coverage").at(-1)?.body).toEqual({ test_ids: ["pytest:tests/test_area.py::test_total"] }),
    );
    // A test with no symbol of its own still lists what its class is linked to.
    await user.click(screen.getByRole("button", { name: /test_scale\[2\]/ }));
    const byClass = await within(inspector).findByRole("region", { name: "Tests these" });
    expect(await within(byClass).findByRole("button", { name: /Shape.*medium confidence/ })).toBeTruthy();
    expect(await within(byClass).findByText("The last coverage run reached no project code.")).toBeTruthy();
    // A test the server links to nothing (404) says so instead of failing.
    await user.click(screen.getByRole("button", { name: /test_read/ }));
    expect(await within(inspector).findByText("No symbol is linked to this test yet.")).toBeTruthy();
    expect(within(inspector).getByText("Coverage not measured yet.")).toBeTruthy();
    // A file that failed to collect has no test name of its own.
    await user.click(screen.getByRole("button", { name: "(collecting the file)" }));
    expect(within(inspector).getByRole("button", { name: "Run this test" }).hasAttribute("disabled")).toBe(true);
  });

  it("keeps a run on the test it was started for, and waits for a running tests job", async () => {
    const user = userEvent.setup();
    setup(undefined, { running: true });
    await user.click(await screen.findByRole("button", { name: /test_scale/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Run this test" }));
    expect(await within(inspector).findByRole("button", { name: "Running this test" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /test_total/ }));
    expect(within(inspector).getByRole("button", { name: "Run this test" }).hasAttribute("disabled")).toBe(false);
    // A tests job the server reports as running blocks another run.
    act(() => useLive.setState((s) => ({ jobs: { ...s.jobs, j9: { id: "j9", workspace: "w1", type: "tests.run" } } })));
    expect(within(inspector).getByRole("button", { name: "Run this test" }).hasAttribute("disabled")).toBe(true);
    act(() => useLive.setState({ jobs: {} }));
  });

  it("blocks Measure coverage and the toolbar while a coverage job runs, and for a broken test", async () => {
    const user = userEvent.setup();
    setup();
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const measure = () => within(inspector).getByRole("button", { name: "Measure coverage" });
    expect(measure().hasAttribute("disabled")).toBe(false);
    act(() =>
      useLive.setState((s) => ({ jobs: { ...s.jobs, j9: { id: "j9", workspace: "w1", type: "tests.coverage" } } })),
    );
    expect(measure().hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Run all tests" }).hasAttribute("disabled")).toBe(true);
    act(() => useLive.setState({ jobs: {} }));
    await user.click(screen.getByRole("button", { name: "(collecting the file)" }));
    expect(measure().hasAttribute("disabled")).toBe(true);
  });

  it("lists the lines no test reaches, by file and function, under a folder, page by page", async () => {
    const user = userEvent.setup();
    const { seen, history } = setup();
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await openView(user, "Lines no test reaches");
    const panel = await screen.findByRole("region", { name: "Lines no test reaches" });
    expect(screen.queryByRole("rowgroup", { name: "tests/test_area.py" })).toBeNull();
    expect(
      await within(panel).findByText("15 of 22 lines reached in 3 measured files in the project · 2 with lines left"),
    ).toBeTruthy();
    const area = within(panel).getByRole("region", { name: "app/area.py" });
    expect(within(area).getByText("6 of 12 lines reached")).toBeTruthy();
    expect(within(area).getByRole("button", { name: /total_area.*lines 5-7/ })).toBeTruthy();
    expect(within(area).getByRole("button", { name: /perimeter.*lines 10/ })).toBeTruthy();
    expect(within(area).getByText("Outside any function: lines 1-2")).toBeTruthy();
    await user.click(within(panel).getByRole("button", { name: "Show more (1 left)" }));
    const shapes = await within(panel).findByRole("region", { name: "app/shapes.py" });
    expect(within(shapes).getByText("Outside any function: lines 3")).toBeTruthy();
    // A folder narrows the files.
    inFolder(history, "docs");
    expect(await within(panel).findByText("No measured files under docs.")).toBeTruthy();
    expect(within(panel).getByText(/Measure coverage from a test/)).toBeTruthy();
    expect(
      seen
        .filter((x) => x.url.pathname.endsWith("/tests/unreached"))
        .at(-1)
        ?.url.searchParams.get("prefix"),
    ).toBe("docs");
    inFolder(history, "lib");
    expect(await within(panel).findByText("Every measured line under lib is reached by a test.")).toBeTruthy();
    inFolder(history, "broken");
    expect(await within(panel).findByText(/Could not load the unreached lines\./)).toBeTruthy();
    // A function shows its code beside them.
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await user.click(await within(panel).findByRole("button", { name: /total_area.*lines 5-7/ }));
    await waitFor(() => expect(history.location.search).toContain("at=py%3Aapp%2Farea.py%3Atotal_area"));
    expect(history.location.pathname).toBe("/tests");
    expect(await screen.findByRole("button", { name: "Close" })).toBeTruthy(); // its code, beside the list
  });

  it("lets go of a folder on Coverage gaps while no tests are found", async () => {
    const user = userEvent.setup();
    const { history } = setup(undefined, { tests: [], path: "/tests?view=gaps&in=lib" });
    await screen.findByRole("combobox", { name: "Folder" });
    expect((screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement).value).toBe("lib");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await waitFor(() => expect(history.location.search).not.toContain("in="));
  });

  it("words line numbers as runs", () => {
    expect(lineRuns([9, 3, 4, 5, 5])).toBe("3-5, 9");
    expect(lineRuns([])).toBe("");
    expect(lineRuns([7])).toBe("7");
  });

  it("maps tests to the functions they test, lit on hover and recoloured live as results arrive", async () => {
    const user = userEvent.setup();
    const { seen, history, client } = setup();
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await openView(user, "Map of tests and functions");
    const map = await screen.findByRole("region", { name: "Test map" });
    expect(screen.queryByRole("rowgroup", { name: "tests/test_area.py" })).toBeNull();
    expect(
      (await within(map).findByText(/3 of 4 functions in the project · 2 linked tests · 1 untested/)).textContent,
    ).toContain("showing the first ones");
    const names = (list: string) =>
      within(within(map).getByRole("list", { name: list }))
        .getAllByRole("button")
        .map((b) => b.textContent);
    // Tests sit by the mean row of what they test: test_total (rows 0 and 1) above test_scale (row 1).
    expect(names("Tests")).toEqual(["test_total Passed", "TestShape::test_scale[2] Failed"]);
    expect(names("Functions")).toEqual(["area passing", "Shape.scale failing", "perimeter no test"]);
    // Only passing goes unsaid on screen: every other result is a word beside its dot.
    expect([...map.querySelectorAll(".cx-tmap-node .cx-faint")].map((w) => w.textContent)).toEqual([
      "Failed",
      "failing",
      "no test",
    ]);
    const lines = () => [...map.querySelectorAll("path")].map((p) => p.getAttribute("class"));
    expect(lines()).toEqual([
      "cx-tmap-line cx-tmap-pass cx-tmap-high",
      "cx-tmap-line cx-tmap-pass cx-tmap-low",
      "cx-tmap-line cx-tmap-fail cx-tmap-medium",
    ]);
    // Each line names its ends, result and confidence on hover; the line's look says how sure it is
    // (the last class above), and nothing is written on it.
    expect([...map.querySelectorAll("path title")].map((t) => t.textContent)).toEqual([
      "test_total → area · Passed · linked by coverage, a call, high confidence",
      "test_total → Shape.scale · Passed · linked by its name, low confidence",
      "TestShape::test_scale[2] → Shape.scale · Failed · linked by coverage, medium confidence",
    ]);
    expect(map.querySelector(".cx-tmap-wires")?.querySelector("span, text")).toBeNull();
    expect(
      within(map).getByText(/A thick line is a confirmed link, a thin one likely, a dashed one a guess/),
    ).toBeTruthy();
    // A function takes its worst test's result: Shape.scale has a failing test.
    const dot = (name: string) =>
      within(map).getByRole("button", { name }).querySelector("span")?.getAttribute("class");
    expect(dot("area passing")).toBe("cx-dot cx-dot-pass");
    expect(dot("Shape.scale failing")).toBe("cx-dot cx-dot-fail");
    expect(dot("perimeter no test")).toBe("cx-tmap-untested");
    // Hovering a function lights its lines and the tests at their other ends.
    await user.hover(within(map).getByRole("button", { name: "area passing" }));
    expect(lines().map((c) => c?.includes("cx-tmap-on"))).toEqual([true, false, false]);
    expect(within(map).getByRole("button", { name: "test_total Passed" }).closest("li")?.className).toBe("cx-tmap-lit");
    expect(
      within(map)
        .getByRole("button", { name: /test_scale/ })
        .closest("li")?.className,
    ).toBe("");
    await user.unhover(within(map).getByRole("button", { name: "area passing" }));
    // A result arriving during a run recolours the test, its lines and its functions at once.
    act(() =>
      applyEvent(client, {
        type: "tests.result",
        workspace: "w1",
        data: { run_id: "j9", test_id: "pytest:tests/test_area.py::test_total", status: "failed", duration_ms: 5 },
      } as never),
    );
    expect(await within(map).findByRole("button", { name: "test_total Failed" })).toBeTruthy();
    expect(lines()[0]).toBe("cx-tmap-line cx-tmap-fail cx-tmap-high");
    expect(dot("area failing")).toBe("cx-dot cx-dot-fail");
    // The same links as a table.
    await user.click(within(map).getByRole("button", { name: "Show as table" }));
    expect(
      within(map)
        .getAllByRole("row")
        .map((r) => r.textContent),
    ).toEqual([
      "TestResultFunctionLinked byConfidence",
      "test_totalFailedareacoverage, a callhigh",
      "test_totalFailedShape.scaleits namelow",
      "TestShape::test_scale[2]FailedShape.scalecoveragemedium",
    ]);
    await user.click(within(map).getByRole("button", { name: "Show as table" }));
    // A test opens in the inspector; a function on the Explorer.
    await user.click(within(map).getByRole("button", { name: /test_scale/ }));
    await waitFor(() => expect(history.location.search).toContain("test_scale"));
    expect(
      within(map)
        .getByRole("button", { name: /test_scale/ })
        .getAttribute("aria-current"),
    ).toBe("true");
    // A folder narrows the map.
    inFolder(history, "docs");
    expect(await within(map).findByText("No functions under docs.")).toBeTruthy();
    expect(
      seen
        .filter((x) => x.url.pathname.endsWith("/tests/map"))
        .at(-1)
        ?.url.searchParams.get("prefix"),
    ).toBe("docs");
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await user.click(await within(map).findByRole("button", { name: /^area / }));
    await waitFor(() => expect(history.location.search).toContain("at=py%3Aapp%2Farea.py%3Aarea"));
    expect(history.location.pathname).toBe("/tests");
    expect(await screen.findByRole("button", { name: "Close" })).toBeTruthy(); // its code, beside the list
  });

  it("lists coverage gaps with the tested share, under a folder, page by page", async () => {
    const user = userEvent.setup();
    const { seen, history } = setup();
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await openView(user, "Functions without a test");
    const gaps = await screen.findByRole("region", { name: "Functions without a test" });
    expect(screen.queryByRole("rowgroup", { name: "tests/test_area.py" })).toBeNull();
    expect(
      (await within(gaps).findByText(/1 of 3 functions in the project have a linked test · 2 untested/)).textContent,
    ).toBeTruthy();
    expect(within(gaps).getByRole("button", { name: /area.*app\/area\.py:4/ })).toBeTruthy();
    await user.click(within(gaps).getByRole("button", { name: "Show more (1 left)" }));
    expect(await within(gaps).findByRole("button", { name: /perimeter.*app\/area\.py:9/ })).toBeTruthy();
    // A folder narrows the gaps.
    inFolder(history, "docs");
    expect(await within(gaps).findByText("No functions under docs.")).toBeTruthy();
    expect(
      seen
        .filter((x) => x.url.pathname.endsWith("/tests/gaps"))
        .at(-1)
        ?.url.searchParams.get("prefix"),
    ).toBe("docs");
    inFolder(history, "lib");
    expect(await within(gaps).findByText("Every function under lib has a linked test.")).toBeTruthy();
    inFolder(history, "broken");
    expect(await within(gaps).findByText(/Could not load the coverage gaps\./)).toBeTruthy();
    // Finding tests reads the gaps again, since links may change.
    const asked = () => seen.filter((x) => x.url.pathname.endsWith("/tests/gaps")).length;
    const before = asked();
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(asked()).toBeGreaterThan(before));
    // A function shows its code beside them.
    await user.selectOptions(screen.getByRole("combobox", { name: "Folder" }), "All folders");
    await user.click(await within(gaps).findByRole("button", { name: /area.*app\/area\.py:4/ }));
    await waitFor(() => expect(history.location.search).toContain("at=py%3Aapp%2Farea.py%3Aarea"));
    expect(history.location.pathname).toBe("/tests");
    expect(await screen.findByRole("button", { name: "Close" })).toBeTruthy(); // its code, beside the list
  });

  it("says why coverage could not load or start", async () => {
    const user = userEvent.setup();
    setup("Trust this workspace first.", { coverageError: true });
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText(/Could not load this test's coverage\./)).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Measure coverage" }));
    expect((await within(inspector).findByRole("alert")).textContent).toMatch(
      /Could not start the coverage run\..*Trust this workspace/,
    );
  });

  it("opens a test with a symbol at the test itself", async () => {
    const user = userEvent.setup();
    const { seen } = setup();
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    await user.click(screen.getByRole("button", { name: "Open in editor" }));
    await waitFor(() =>
      expect(seen.find((s) => s.url.pathname.endsWith("/editor"))?.url.searchParams.get("id")).toBe(
        "py:tests/test_area.py:test_total",
      ),
    );
  });

  it("opens the test's file when the index has no symbol for it", async () => {
    const user = userEvent.setup();
    const { seen } = setup(undefined, { noSymbol: true });
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    await user.click(screen.getByRole("button", { name: "Open in editor" }));
    const popover = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(await within(popover).findByText("tests/test_area.py:1")).toBeTruthy();
    const asked = seen.filter((s) => s.url.pathname.endsWith("/editor")).map((s) => [...s.url.searchParams.keys()]);
    expect(asked).toEqual([["id"], ["path"]]);
  });

  it("says the file is gone when neither the test's symbol nor its file is in the index", async () => {
    const user = userEvent.setup();
    setup(undefined, { noSymbol: true, noFile: true });
    await user.click(await screen.findByRole("button", { name: /test_total/ }));
    await user.click(screen.getByRole("button", { name: "Open in editor" }));
    const popover = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(await within(popover).findByText("This file is not in the index any more. Re-index to check.")).toBeTruthy();
  });

  it("shows any other 404 from the test's links as an error, not as no links", async () => {
    const user = userEvent.setup();
    setup(undefined, { closedWorkspace: true });
    await user.click(await screen.findByRole("button", { name: /test_read/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText(/Could not load what this test is linked to/)).toBeTruthy();
  });

  it("opens with the test a link names selected", async () => {
    setup(undefined, { path: "/tests?test=pytest%3Atests%2Ftest_area.py%3A%3ATestShape%3A%3Atest_scale%5B2%5D" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("assert 4 == 5", { selector: "pre" })).toBeTruthy();
  });

  it("asks for a full run when more tests failed than one run can name", async () => {
    const many = Array.from({ length: 1001 }, (_, i) => row(`tests/t.py::t${i}`, { last_status: "failed" }));
    setup(undefined, { tests: many });
    expect(await screen.findByText("More than 1,000 tests failed: run all tests instead.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run failed tests (1,001)" }).hasAttribute("disabled")).toBe(true);
  });

  it("shows how to trust the workspace, up front and where a start is refused, until it is trusted", async () => {
    const user = userEvent.setup();
    const { seen, trust } = setup(undefined, { untrusted: true });
    // Before any start: the command for the workspace's folder.
    const notice = await screen.findByRole("note", { name: "Trust this workspace" });
    expect(within(notice).getByText("codeithax trust /s")).toBeTruthy();
    // A refused start shows the server's command in place of an error, and no Retry.
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(within(notice).getByText("codeithax trust /srv/s")).toBeTruthy());
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    // Trusted with the CLI, Check again reads the workspace again and the notice goes.
    trust.now = true;
    const before = seen.filter((r) => r.url.pathname === "/api/v1/ws").length;
    await user.click(within(notice).getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(screen.queryByRole("note", { name: "Trust this workspace" })).toBeNull());
    expect(seen.filter((r) => r.url.pathname === "/api/v1/ws").length).toBeGreaterThan(before);
  });

  it("says where to run `codeithax trust .`", async () => {
    const user = userEvent.setup();
    setup(undefined, { untrusted: true, trustCommand: "codeithax trust ." });
    const notice = await screen.findByRole("note", { name: "Trust this workspace" });
    await user.click(screen.getByRole("button", { name: "Find tests" }));
    await waitFor(() => expect(within(notice).getByText("codeithax trust .")).toBeTruthy());
    expect(notice.textContent).toContain("go to /s, run this");
  });

  it("quotes the folder in the trust command as the server does", () => {
    expect(trustCommandFor("/home/me/proj")).toBe("codeithax trust /home/me/proj");
    expect(trustCommandFor("/home/me/my $x")).toBe("codeithax trust '/home/me/my $x'");
    expect(trustCommandFor("/tmp/it's")).toBe(`codeithax trust '/tmp/it'"'"'s'`);
    expect(trustCommandFor("C:\\Users\\me\\a b")).toBe('codeithax trust "C:\\Users\\me\\a b"');
    expect(trustCommandFor("C:\\proj")).toBe('codeithax trust "C:\\proj"');
    expect(trustCommandFor("C:\\R&D")).toBe('codeithax trust "C:\\R&D"');
    expect(trustCommandFor("C:\\100%")).toBe("codeithax trust .");
    expect(trustCommandFor("C:\\")).toBe('codeithax trust "C:\\\\"');
  });

  it("says why a run could not start", async () => {
    const user = userEvent.setup();
    setup("Trust this workspace first.");
    await screen.findByRole("rowgroup", { name: "tests/test_area.py" });
    await user.click(screen.getByRole("button", { name: "Run all tests" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /Could not start the test run\..*Trust this workspace/,
    );
  });
});

describe("test helpers", () => {
  it("names a test inside its file and words its status", () => {
    expect(testName(row("a/t.py::K::t[1]"))).toEqual({ file: "a/t.py", name: "K::t[1]" });
    expect(testName(row("a/t.py::K::t[1]", { file: null }))).toEqual({ file: "a/t.py", name: "K::t[1]" });
    expect(testName(row("a/broken.py", { file: null }))).toEqual({
      file: "a/broken.py",
      name: "(collecting the file)",
    });
    expect(testStatus(row("x", { last_status: "error" }))).toEqual({ word: "Error", tone: "fail" });
    expect(testStatus(row("x", { last_status: "skipped" }))).toEqual({ word: "Skipped", tone: "warn" });
    expect(testStatus(row("x", { state: "broken", last_status: "passed" })).word).toBe("Broken");
  });

  it("orders each file's tests by line", () => {
    const g = groupTests([row("t.py::b", { line: 9 }), row("t.py::a", { line: 2 })], "all");
    expect(g[0]?.tests.map((t) => t.id)).toEqual(["pytest:t.py::a", "pytest:t.py::b"]);
  });

  it("shows a finished test's result as soon as its event arrives", () => {
    const client = new QueryClient();
    client.setQueryData(["tests", "w1"], [row("t.py::a"), row("t.py::b", { last_message: "assert 1 == 2" })]);
    applyEvent(client, {
      type: "tests.result",
      workspace: "w1",
      data: { run_id: "j1", test_id: "pytest:t.py::b", status: "passed", duration_ms: 40 },
    } as never);
    const rows = client.getQueryData<TestRow[]>(["tests", "w1"]);
    // The old failure message goes with the old result: the reload brings this run's message.
    expect(rows?.map((t) => [t.last_status, t.last_duration_ms, t.last_message])).toEqual([
      [null, null, null],
      ["passed", 40, null],
    ]);
    expect(rows?.[1]?.last_run_at).toBeTruthy();
  });
});
