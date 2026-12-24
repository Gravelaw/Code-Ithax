import { createApiClient } from "@codeithax/api-client";
import type { Edge, SymbolDetail } from "@codeithax/ui-core/model.ts";
import { CARDS_SHOWN, cardsOf, testCard, unfollowedNote } from "@codeithax/ui-core/views/explorer/CallCards.tsx";
import { filtersLabel, zoomed } from "@codeithax/ui-core/views/explorer/ExplorerToolbar.tsx";
import { NO_FILTERS } from "@codeithax/ui-core/views/explorer/FocusFilters.tsx";
import { relationCount } from "@codeithax/ui-core/views/explorer/SymbolInspector.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, onTestFinished } from "vitest";
import { App } from "../../App.tsx";
import { withMotion } from "../../frames.ts";
import { filter, options } from "./filterBar.ts";
import { openTab } from "./inspectorTabs.ts";

const ID = "py:billing/invoice.py:compute_total";
const edge = (name: string, path: string, kind: string, line: number | null, args: string | null, over = {}) => ({
  other_id: `py:${path}:${name}`,
  other_name: name,
  other_path: path,
  other_kind: kind === "tests" ? "test" : kind === "reads" ? "constant" : "function",
  other_parent: null,
  kind,
  confidence: "high",
  resolver: "jedi",
  line,
  args,
  disputed: false,
  ...over,
});
// Ten callers, so the list shows CARDS_SHOWN and offers the rest. Covered by reads /tests/for, not these
// tests and covers edges.
const CALLERS = [
  edge("checkout_view", "api/checkout.py", "calls", 44, "(cart.invoice, region=r)"),
  ...Array.from({ length: 9 }, (_, i) => edge(`job_${i}`, "jobs/rebill.py", "calls", 10 + i, "(inv)")),
  edge("test_total", "tests/test_invoice.py", "tests", 3, null),
  edge("test_total", "tests/test_invoice.py", "covers", null, null),
];
const CALLEES = [
  edge("apply_discount", "billing/discounts.py", "calls", 121, "(invoice, subtotal)"),
  edge("guess", "billing/misc.py", "calls", 125, "(x)", { confidence: "low", resolver: "naming" }),
  edge("TAX_RATES", "billing/tax.py", "reads", 123, null),
  edge("TAX_RATES", "billing/tax.py", "reads", 124, null),
];

// doubted: its only callers and callees are disputed calls; "beside": it also has a test and a read, no call.
// isTest: the symbol is a test, and nothing links a test to it; testsFound: what GET /tests totals.
function setup(
  path: string,
  opts: {
    isTest?: boolean;
    testsFound?: number;
    doubted?: boolean | "beside";
    callers?: Edge[];
    getter?: boolean;
    unmeasured?: boolean;
  } = {},
) {
  const requests: URL[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    const [status, body] = ((): [number, unknown] => {
      switch (url.pathname) {
        case "/api/v1/hello":
          return [200, { version: "0.1.0" }];
        case "/api/v1/ws":
          return [200, [{ id: "w1", name: "billing", root: "/b", watch: "off", counts: {}, trusted: true }]];
        case "/api/v1/ws/w1/symbol":
          return [
            200,
            {
              id: url.searchParams.get("id"),
              kind: "function",
              name: "compute_total",
              qualname: "compute_total",
              path: "billing/invoice.py",
              lang: "py",
              start_line: 118,
              end_line: 128,
              signature: "def compute_total(invoice, *, region)",
              docstring: null,
              parent_id: null,
              is_test: Boolean(opts.isTest),
              getter: Boolean(opts.getter),
              children: [],
              callers: opts.callers
                ? opts.callers
                : opts.doubted
                  ? url.searchParams.get("include_disputed")
                    ? [
                        edge("checkout_view", "api/checkout.py", "calls", 44, "(r)", {
                          confidence: "low",
                          disputed: true,
                        }),
                      ]
                    : opts.doubted === "beside"
                      ? [edge("test_total", "tests/test_invoice.py", "tests", 3, null)]
                      : []
                  : opts.isTest || opts.testsFound === 0
                    ? CALLERS.filter((e) => e.kind !== "tests" && e.kind !== "covers")
                    : CALLERS,
              callees: opts.doubted ? [] : CALLEES,
              disputed: { calls_in: opts.doubted ? 1 : 0, calls_out: opts.doubted ? 2 : 0 },
              unfollowed: { calls_in: opts.doubted ? 0 : 106, calls_out: 0 },
            },
          ];
        case "/api/v1/ws/w1/references": {
          const items =
            opts.doubted === "beside"
              ? [
                  {
                    user_id: "py:tests/test_invoice.py:test_total",
                    user_name: "test_total",
                    user_kind: "test",
                    path: "tests/test_invoice.py",
                    lang: "py",
                    line: 3,
                    kind: "tests",
                    confidence: "high",
                    resolver: "jedi",
                    disputed: false,
                  },
                ]
              : [];
          return [200, { items, total: items.length, limit: 50, offset: 0 }];
        }
        case "/api/v1/ws/w1/flows/trace":
          return [200, { root: ID, depth: 3, flows: [], truncated: false }];
        case "/api/v1/ws/w1/symbol/calls":
          return [200, { root: ID, direction: url.searchParams.get("dir"), nodes: [], edges: [], truncated: false }];
        case "/api/v1/ws/w1/graph/focus":
          return [
            200,
            {
              root: ID,
              hops: 1,
              nodes: [
                { id: ID, name: "compute_total", kind: "function", path: "billing/invoice.py", parent: null, hop: 0 },
              ],
              edges: [],
              truncated: false,
            },
          ];
        case "/api/v1/ws/w1/graph/modules":
          return [
            200,
            {
              level: "file",
              prefix: "billing",
              nodes: [
                { id: "billing/invoice.py", files: 1, symbols: 6, external_in: 0, external_out: 0 },
                { id: "billing/tax.py", files: 1, symbols: 3, external_in: 0, external_out: 0 },
                { id: "billing/deep/x.py", files: 1, symbols: 1, external_in: 0, external_out: 0 },
                { id: "billing/__init__.py", files: 1, symbols: 1, external_in: 0, external_out: 0, aside: true },
              ],
              edges: [
                { src: "billing/invoice.py", dst: "billing/tax.py", kind: "calls", count: 5 },
                { src: "billing/tax.py", dst: "billing/__init__.py", kind: "imports", count: 2 },
              ],
              truncated: false,
            },
          ];
        case "/api/v1/ws/w1/tests":
          if (opts.testsFound === undefined) return [404, { status: 404 }];
          return [200, { total: opts.testsFound, offset: 0, items: [] }];
        case "/api/v1/ws/w1/source":
          return [
            200,
            {
              path: "billing/invoice.py",
              lang: "py",
              start_line: 118,
              end_line: 120,
              total_lines: 200,
              lines: ["def compute_total(invoice, *, region):", "    sub = 1", "    return sub"],
              stale: false,
            },
          ];
        case "/api/v1/ws/w1/tests/for":
          if (opts.isTest || opts.testsFound === 0) return [200, { items: [] }];
          return [
            200,
            {
              items: [
                {
                  id: "pytest:tests/test_invoice.py::test_total",
                  symbol_id: "py:tests/test_invoice.py:test_total",
                  framework: "pytest",
                  file: "tests/test_invoice.py",
                  line: 3,
                  params: {},
                  state: "runnable",
                  collect_error: null,
                  last_status: "passed",
                  last_duration_ms: 1,
                  last_message: null,
                  last_run_at: null,
                  link_confidence: "high",
                  link_types: opts.unmeasured ? ["static"] : ["coverage", "static"],
                },
                {
                  id: "pytest:tests/test_receipt.py::test_receipt",
                  symbol_id: "py:tests/test_receipt.py:test_receipt",
                  framework: "pytest",
                  file: "tests/test_receipt.py",
                  line: 5,
                  params: {},
                  state: "runnable",
                  collect_error: null,
                  last_status: "passed",
                  last_duration_ms: 1,
                  last_message: null,
                  last_run_at: null,
                  link_confidence: "medium",
                  link_types: ["static"],
                },
              ],
            },
          ];
        case "/api/v1/ws/w1/tests/coverage":
          if (opts.unmeasured) return [200, { test_id: "", run_id: null, measured: false, items: [] }];
          return [
            200,
            {
              test_id: "pytest:tests/test_invoice.py::test_total",
              run_id: "r",
              measured: true,
              items: [
                {
                  symbol_id: url.searchParams.get("test") === "pytest:tests/test_invoice.py::test_total" ? ID : "",
                  lines: [118, 119],
                  line_ratio: 1,
                  stale: false,
                },
              ],
            },
          ];
        case "/api/v1/ws/w1/tests/unreached":
          if (opts.unmeasured)
            return [200, { path_prefix: "", files: 0, executable: 0, reached: 0, total: 0, items: [] }];
          return [
            200,
            {
              path_prefix: "billing/invoice.py",
              files: 1,
              executable: 3,
              reached: 2,
              total: 1,
              offset: 0,
              items: [{ path: "billing/invoice.py", executable: 3, reached: 2, missing: [120], symbols: [] }],
            },
          ];
        case "/api/v1/ws/w1/notes":
          return [200, { items: [], total: 2, limit: 0, offset: 0 }];
        case "/api/v1/ws/w1/files":
          return [
            200,
            {
              items: [
                { path: "billing/invoice.py", lang: "py", status: "fresh", state: "", size: 1, mtime_ns: 0 },
                { path: "billing/tax.py", lang: "py", status: "fresh", state: "", size: 1, mtime_ns: 0 },
              ],
              counts: { fresh: 2 },
              limit: 500,
              offset: 0,
            },
          ];
        default:
          return [404, { status: 404, title: "Not found" }];
      }
    })();
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { requests, history, client };
}

afterEach(cleanup);

describe("Explorer zoom levels", () => {
  it("opens a symbol at the Function level: callers left, callees right, reads and tests below it", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    const level = await screen.findByRole("region", { name: "Function level" });
    expect(screen.getByRole("radio", { name: "Function" }).getAttribute("aria-checked")).toBe("true");
    // Every card names its file; a call card shows the line of the call and the arguments it passes.
    const callers = within(level).getByRole("region", { name: "Called by · 10" });
    const first = within(callers).getByRole("button", {
      name: "fn checkout_view api/checkout.py line 44 · (cart.invoice, region=r)",
    });
    expect(within(first).getByText("line 44 · (cart.invoice, region=r)")).toBeTruthy();
    expect(within(callers).getAllByRole("button", { name: /^fn / })).toHaveLength(CARDS_SHOWN);
    await user.click(within(callers).getByRole("button", { name: "Show 2 more" }));
    expect(within(callers).getAllByRole("button", { name: /^fn / })).toHaveLength(10);
    const calls = within(level).getByRole("region", { name: "Calls · 2" });
    expect(within(calls).getByText("line 121 · (invoice, subtotal)")).toBeTruthy();
    // Calls the index could not follow are said under the list they may belong to, and only there.
    expect(
      within(callers).getByText("106 calls named compute_total could not be followed; some may call it."),
    ).toBeTruthy();
    expect(within(calls).queryByText(/could not be followed/)).toBeNull();
    // A value read on two lines and a test linked twice get one card each.
    expect(within(level).getByRole("region", { name: "Reads · 1" })).toBeTruthy();
    expect(within(level).queryByRole("region", { name: /^Handed on by/ })).toBeNull();
    // Covered by lists the tests the inspector's Tests tab lists (tutorial run: 0 beside Tests 2).
    // The second test reaches it through its module, so no edge of its own leads here.
    const covered = await within(level).findByRole("region", { name: "Covered by · 2" });
    expect(within(covered).getByRole("button", { name: /^test test_total tests\/test_invoice\.py/ })).toBeTruthy();
    expect(within(covered).queryByText(/coverage/)).toBeNull();
    expect(within(covered).getByText("likely")).toBeTruthy();
    expect(within(level).getByText("def compute_total(invoice, *, region)")).toBeTruthy();
    expect(within(level).getByText(/\? a guess: only the name matches/)).toBeTruthy();
    // A card click focuses that symbol.
    await user.click(within(calls).getByRole("button", { name: /apply_discount/ }));
    await waitFor(() => expect(history.location.search).toContain("apply_discount"));
    expect(screen.getByRole("region", { name: "Function level" })).toBeTruthy();
  });

  it("names who hands a function on by name, which something else calls later (ADR-87)", async () => {
    const callers = [7, 9].map((line) => edge("tests", "api/app.py", "reads", line, null)) as Edge[];
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { callers });
    const level = await screen.findByRole("region", { name: "Function level" });
    const handed = within(level).getByRole("region", { name: "Handed on by · 1" });
    expect(within(handed).getByText("line 7")).toBeTruthy();
    expect(within(level).getByRole("region", { name: "Called by · 0" })).toBeTruthy();
    cleanup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { callers, getter: true }); // a property runs there
    const read = await screen.findByRole("region", { name: "Read by · 1" });
    expect(read.textContent).toContain(
      "only reads through self in its own class, and as an argument of a call, are found",
    );
    expect(screen.queryByRole("region", { name: /^Handed on by/ })).toBeNull();
  });

  it("says a test is a test, and that no test was found yet, rather than that none is linked", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { isTest: true, testsFound: 3 });
    let level = await screen.findByRole("region", { name: "Function level" });
    expect(
      within(within(level).getByRole("region", { name: "Covered by · 0" })).getByText("It is a test itself."),
    ).toBeTruthy();
    // The inspector's Tests tab says the same.
    let inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Tests");
    expect(await within(inspector).findByText("It is a test itself.")).toBeTruthy();
    cleanup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { testsFound: 0 });
    level = await screen.findByRole("region", { name: "Function level" });
    const covered = within(level).getByRole("region", { name: "Covered by · 0" });
    const none = "No tests found in this folder yet. Find tests on the Tests screen to link them.";
    expect(await within(covered).findByText(none)).toBeTruthy();
    inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Tests");
    expect(await within(inspector).findByText(none)).toBeTruthy();
  });

  it("steps out to File and Project with the − key, and back in with +", async () => {
    const user = userEvent.setup();
    const { requests } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    await screen.findByRole("region", { name: "Function level" });
    // The toolbar has no − and + buttons: the zoom level control and the keys do the same.
    expect(screen.queryByRole("button", { name: /^Zoom/ })).toBeNull();
    await user.click(document.body);
    await user.keyboard("+"); // already the closest level: it stays
    expect(screen.getByRole("radio", { name: "Function" }).getAttribute("aria-checked")).toBe("true");
    await user.keyboard("-");
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
    await user.keyboard("-");
    const project = await screen.findByRole("region", { name: "Project level" });
    expect(await within(project).findByText("Tests, generated files and fixtures")).toBeTruthy();
    await user.keyboard("-"); // the farthest level: it stays
    expect(screen.getByRole("region", { name: "Project level" })).toBeTruthy();
    // The files of the symbol's folder, its own marked, with the number of uses on each edge.
    const modules = requests.filter((u) => u.pathname.endsWith("/graph/modules")).at(-1);
    expect(modules?.searchParams.get("prefix")).toBe("billing");
    expect(modules?.searchParams.get("level")).toBe("file");
    const own = within(project).getByRole("button", {
      name: "invoice.py 6 names",
    });
    expect(own.getAttribute("aria-current")).toBe("true");
    expect(within(project).getByText("5")).toBeTruthy();
    expect(within(project).queryByRole("button", { name: /^(deep\/)?x\.py / })).toBeNull(); // not its own file
    // the name sits in an isolated <bdi>, so the start-side ellipsis cannot reorder `__init__.py`
    const init = within(project).getByRole("button", { name: /^__init__.py / });
    expect(init.querySelector(".cx-mod-name > bdi")?.textContent).toBe("__init__.py");
    await user.keyboard("+");
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
    await user.keyboard("=");
    expect(await screen.findByRole("region", { name: "Function level" })).toBeTruthy();
    // The level control picks a level; at Project a click on the symbol's own file goes back in to File.
    await user.click(screen.getByRole("radio", { name: "Project" }));
    await screen.findByRole("region", { name: "Project level" });
    await user.click(
      within(screen.getByRole("region", { name: "Project level" })).getByRole("button", { name: /^invoice\.py / }),
    );
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
  });

  it("lists the Project level's lines as a table, whose names open what they name (D14)", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=project`);
    const project = await screen.findByRole("region", { name: "Project level" });
    await user.click(within(project).getByRole("button", { name: "Show as table" }));
    const table = within(project).getByRole("table", { name: "Dependencies, most used first" });
    expect(within(project).queryByRole("figure")).toBeNull();
    const row = within(table).getAllByRole("row")[1] as HTMLElement;
    expect(within(row).getByRole("cell", { name: "5" })).toBeTruthy();
    const other = within(row)
      .getAllByRole("button")
      .find((b) => b.textContent !== "invoice.py") as HTMLElement;
    const at = history.location.href;
    await user.click(other);
    await waitFor(() => expect(history.location.href).not.toBe(at));
    expect(screen.queryByRole("region", { name: "Project level" })).toBeNull();
  });

  it("draws the Project level's counts after every line, so that no line runs over one (D14)", async () => {
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=project`);
    const project = await screen.findByRole("region", { name: "Project level" });
    await within(project).findByRole("button", { name: "tax.py 3 names" });
    const drawn = [...project.querySelectorAll(".cx-mod-edge, .cx-level-count")];
    expect(drawn.map((x) => x.textContent && x.classList[0])).toEqual([
      "cx-mod-edge",
      "cx-mod-edge",
      "cx-level-count",
      "cx-level-count",
    ]);
    // The lines of the open file have heads in their own colour, from a marker that is there.
    for (const line of project.querySelectorAll(".cx-mod-edge")) {
      const id = /^url\(#(.*)\)$/.exec(line.getAttribute("marker-end") ?? "")?.[1] ?? "";
      const head = project.querySelector(`marker[id="${id}"] path`)?.getAttribute("class");
      expect(head).toBe(line.classList.contains("cx-mod-edge-sel") ? "cx-mk cx-mk-hot" : "cx-mk");
    }
    expect(project.querySelectorAll(".cx-mod-edge-sel").length).toBeGreaterThan(0);
  });

  it("opens another file's summary from the Project level, and deep links to a level", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=project`);
    const project = await screen.findByRole("region", { name: "Project level" });
    await user.click(await within(project).findByRole("button", { name: "tax.py 3 names" }));
    await waitFor(() => expect(history.location.search).toBe("?in=billing%2Ftax.py"));
    expect(screen.queryByRole("region", { name: "Project level" })).toBeNull();
    expect(await screen.findAllByText(/billing\/tax.py/)).not.toHaveLength(0);
  });

  it("shares the Project level's answer with the Overview's view of the same folder", async () => {
    const { history, client } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=project`);
    const project = await screen.findByRole("region", { name: "Project level" });
    await within(project).findByRole("button", { name: "tax.py 3 names" });
    history.push("/overview?path=billing");
    await screen.findByRole("heading", { name: "Overview" });
    await waitFor(() => expect(client.isFetching()).toBe(0));
    const kept = client.getQueryCache().findAll({ queryKey: ["modules", "w1", "billing"] });
    expect(kept.map((q) => [q.state.dataUpdateCount > 1, q.getObserversCount()])).toEqual([[true, 1]]);
  });

  it("keeps the level while other symbols open, and shows the legend on request", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=file`);
    await screen.findByRole("region", { name: "Focus" });
    history.push(`/explorer?symbol=${encodeURIComponent("py:billing/tax.py:tax_for")}`);
    await waitFor(() => expect(history.location.search).toContain("tax_for"));
    expect(screen.getByRole("radio", { name: "File" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByRole("complementary", { name: "Legend" })).toBeNull();
    // The rarer tools wait behind Options, which Filters leaves while it narrows the view.
    expect(screen.queryByRole("button", { name: /^Filters/ })).toBeNull();
    await options(user);
    await user.click(screen.getByRole("button", { name: /Legend/ }));
    const legend = screen.getByRole("complementary", { name: "Legend" });
    expect(within(legend).getByText("Likely: the name leads here through this file and its imports")).toBeTruthy();
    expect(within(legend).getByText("A guess: only the name matches")).toBeTruthy();
    expect(within(legend).getByText(/^calls, inherits or imports; point at a line/)).toBeTruthy();
    expect(within(legend).getByText(/the same in lists: ~ likely, \? a guess/)).toBeTruthy();
    expect(within(legend).getByText(/fn function, .* iface interface, .* ns namespace, mod a whole file/)).toBeTruthy();
    expect(legend.textContent).not.toContain("Jedi"); // no tool names
  });
});

describe("Explorer code view and inspector sections", () => {
  it("explains no coverage colours when no line has one", async () => {
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=code`, { unmeasured: true });
    const own = await screen.findByRole("region", { name: "Its code" });
    expect(await within(own).findByText("No linked test has measured coverage yet.")).toBeTruthy();
    expect(within(own).queryByRole("img")).toBeNull();
    expect(within(own).queryByText("failing test runs here")).toBeNull();
    expect(own.textContent).not.toContain("coverage marks");
  });

  it("shows the symbol's code with a coverage mark beside each line in the Code view", async () => {
    setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    const own = await screen.findByRole("region", { name: "Its code" });
    const code = await within(own).findByRole("list", { name: "billing/invoice.py, lines 118 to 128" });
    expect(code.tabIndex).toBe(0); // it scrolls sideways, also by keys
    await waitFor(() => expect(within(code).getAllByRole("img")).toHaveLength(3));
    expect(
      within(code)
        .getAllByRole("img")
        .map((m) => m.getAttribute("aria-label")),
    ).toEqual(["covered", "covered", "not covered"]);
    expect(own.textContent).toContain("coverage marks beside each line");
    expect(within(own).getByText("failing test runs here")).toBeTruthy();
    // Long lines scroll instead of wrapping, and keywords are coloured (Python, by the file's extension).
    expect(code.className).toContain("cx-reading-scroll");
    expect(code.querySelector(".cx-syn-kw")).not.toBeNull();
    expect(screen.queryByRole("region", { name: "Function level" })).toBeNull();
  });

  it("opens a symbol at its code, with its relations beside it, and keeps the view the person picks", async () => {
    onTestFinished(() => localStorage.removeItem("codeithax.explorerView"));
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    expect(await screen.findByRole("region", { name: "Its code" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Function level" })).toBeNull();
    const tab = async (name: string) =>
      (await screen.findByRole("tab", { name: new RegExp(`^${name}`) })).getAttribute("aria-selected");
    expect(await tab("Relations")).toBe("true");
    // The graph shows the relations, so there the code is beside it; a tab picked by hand stays.
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    expect(await screen.findByRole("region", { name: "Function level" })).toBeTruthy();
    expect(await tab("Code")).toBe("true");
    await user.click(screen.getByRole("tab", { name: /^Notes/ }));
    await user.click(screen.getByRole("radio", { name: "Code" }));
    expect(await tab("Notes")).toBe("true");
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    cleanup();
    // The view picked last opens the next time too, but not over the one a link asks for.
    setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    expect(await screen.findByRole("region", { name: "Function level" })).toBeTruthy();
    cleanup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=code`);
    expect(await screen.findByRole("region", { name: "Its code" })).toBeTruthy();
    expect(localStorage.getItem("codeithax.explorerView")).toBe("graph");
  });

  it("offers the symbol search only while no symbol is open (the palette and tree find others)", async () => {
    setup("/explorer");
    expect(await screen.findByRole("region", { name: "Search" })).toBeTruthy();
    cleanup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    await screen.findByRole("region", { name: "Function level" });
    expect(screen.queryByRole("region", { name: "Search" })).toBeNull();
  });

  it("applies a repeated ?zoom= link after the person changed level", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=file`);
    await screen.findByRole("region", { name: "Focus" });
    await user.click(screen.getByRole("radio", { name: "Project" }));
    await screen.findByRole("region", { name: "Project level" });
    history.push(`/explorer?symbol=${encodeURIComponent("py:billing/tax.py:tax_for")}`);
    await waitFor(() => expect(history.location.search).toContain("tax_for"));
    expect(screen.getByRole("region", { name: "Project level" })).toBeTruthy(); // no ask: the level stays
    history.push(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=file`);
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
  });

  it("glides the card that was clicked to the middle, and no symbol opened another way (ADR-98)", async () => {
    const user = userEvent.setup();
    const { slides } = withMotion();
    const rect = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function (this: Element) {
      if (this.matches(".cx-callcard-root")) return new DOMRect(600, 200, 200, 60);
      if (this.matches(".cx-callcard")) return new DOMRect(300, 340, 200, 60);
      return rect.call(this);
    };
    onTestFinished(() => {
      Element.prototype.getBoundingClientRect = rect;
    });
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    const card = await screen.findByRole("button", { name: /checkout_view/ });
    const middle = () => slides.filter((s) => s.el.matches(".cx-callcard-root")).map((s) => s.frames[0]?.transform);
    expect(middle()).toEqual([]); // opened by a link
    await user.click(card);
    await waitFor(() => expect(middle()).toEqual(["translate(-300px, 140px)"]));
  });

  it("starts each symbol's card lists short again", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    const level = await screen.findByRole("region", { name: "Function level" });
    const callers = within(level).getByRole("region", { name: "Called by · 10" });
    await user.click(within(callers).getByRole("button", { name: "Show 2 more" }));
    await user.click(within(callers).getByRole("button", { name: /job_8/ }));
    await waitFor(() =>
      expect(
        within(screen.getByRole("region", { name: "Called by · 10" })).getByRole("button", { name: "Show 2 more" }),
      ).toBeTruthy(),
    );
  });

  it("folds each relation group to its heading and count, and counts relations, tests and notes on the tabs", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&tab=relations`);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const fold = await within(inspector).findByRole("button", { name: /Called by/ });
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    const group = within(inspector).getByRole("region", { name: "Called by" });
    expect(within(group).getByRole("button", { name: /checkout_view/ })).toBeTruthy();
    await user.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(within(group).queryByRole("button", { name: /checkout_view/ })).toBeNull();
    expect(fold.textContent).toContain("10");
    // Counts sit after the tab names, outside their accessible names.
    const tab = (name: string) => within(inspector).getByRole("tab", { name });
    expect(tab("Relations").textContent).toBe("Relations16");
    await waitFor(() => expect(tab("Tests").textContent).toBe("Tests2"));
    await waitFor(() => expect(tab("Notes").textContent).toBe("Notes2"));
    expect(within(inspector).getByRole("button", { name: /^More/ }).textContent).toBe("More ▾");
  });

  it("opens every relation group again when another symbol shows, also one already loaded", async () => {
    const user = userEvent.setup();
    const B = encodeURIComponent("py:billing/tax.py:tax_for");
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&tab=relations`);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await within(inspector).findByRole("button", { name: /Called by/ });
    history.push(`/explorer?symbol=${B}&tab=relations`);
    await waitFor(() => expect(history.location.search).toContain("tax_for"));
    await user.click(await within(inspector).findByRole("button", { name: /Called by/ }));
    expect(
      within(inspector)
        .getByRole("button", { name: /Called by/ })
        .getAttribute("aria-expanded"),
    ).toBe("false");
    // Back to the first symbol, whose detail is cached, so the inspector switches without a Loading step.
    history.push(`/explorer?symbol=${encodeURIComponent(ID)}&tab=relations`);
    await waitFor(() => expect(history.location.search).toContain("compute_total"));
    await waitFor(() =>
      expect(
        within(inspector)
          .getByRole("button", { name: /Called by/ })
          .getAttribute("aria-expanded"),
      ).toBe("true"),
    );
  });

  it("counts on the Relations tab only the relations the filters leave", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const tab = () => within(inspector).getByRole("tab", { name: "Relations" });
    await waitFor(() => expect(tab().textContent).toBe("Relations16"));
    await user.click(await filter(user, /^How sure/));
    await user.click(screen.getByRole("radio", { name: "Sure only" }));
    await user.keyboard("{Escape}"); // close the filter's popover, which hides the rest of the page
    await waitFor(() => expect(tab().textContent).toBe("Relations15")); // the low guess is left out
  });

  it("shows the daily tabs and keeps the rest under More, one picked there shown after them", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const names = () =>
      within(inspector)
        .getAllByRole("tab")
        .map((t) => t.textContent?.replace(/\d+$/, ""));
    await waitFor(() => expect(names()).toEqual(["Code", "Relations", "Tests", "Notes"]));
    await user.click(within(inspector).getByRole("button", { name: /^More/ }));
    expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual([
      "References",
      "Call tree",
      "Flows",
      "Run",
      "History",
      "Style",
    ]);
    await user.click(screen.getByRole("menuitem", { name: "Call tree" }));
    const picked = within(inspector).getByRole("tab", { name: "Call tree" });
    expect(picked.getAttribute("aria-selected")).toBe("true");
    expect(names()).toEqual(["Code", "Relations", "Tests", "Notes", "Call tree"]);
    // Back on a daily tab, the extra one leaves the row.
    await user.click(within(inspector).getByRole("tab", { name: /^Notes/ }));
    expect(names()).toEqual(["Code", "Relations", "Tests", "Notes"]);
  });

  it("counts only the rows Relations lists", () => {
    const s = { callers: CALLERS, callees: CALLEES } as unknown as SymbolDetail;
    expect(relationCount(s, NO_FILTERS)).toBe(16);
    expect(relationCount(s, { ...NO_FILTERS, minConfidence: "high" })).toBe(15); // the low guess is left out
    // A test's own edges to the code it tests are listed in no group, so they are not counted.
    const test = { callers: [], callees: [edge("compute_total", "billing/invoice.py", "tests", 3, null)] };
    expect(relationCount(test as unknown as SymbolDetail, NO_FILTERS)).toBe(0);
  });
});

describe("call cards", () => {
  it("lists each call line once and each read or test once, under the filters", () => {
    const edges = [...CALLERS, ...CALLEES] as Edge[];
    expect(cardsOf(edges, ["calls"], NO_FILTERS).map((e) => e.other_name)).toHaveLength(12);
    expect(cardsOf(edges, ["reads"], NO_FILTERS, true)).toHaveLength(1);
    expect(cardsOf(edges, ["tests", "covers"], NO_FILTERS, true)).toHaveLength(1);
    const high = cardsOf(edges, ["calls"], { ...NO_FILTERS, minConfidence: "high" });
    expect(high.some((e) => e.other_name === "guess")).toBe(false);
  });

  it("keeps a card for each test with no symbol of its own, and one for a test listed twice", () => {
    const ctest = (name: string) => ({
      id: `build/tests::${name}`,
      framework: "ctest",
      file: "tests/CMakeLists.txt",
      line: null,
      symbol_id: null,
      params: { name },
      state: "runnable" as const,
      link_types: ["naming" as const],
      link_confidence: "low" as const,
      collect_error: null,
      last_status: null,
      last_message: null,
      last_duration_ms: null,
      last_run_at: null,
    });
    const cards = [ctest("parses"), ctest("prints"), ctest("parses")].map(testCard);
    const kept = cardsOf(cards, ["tests", "covers"], NO_FILTERS, true);
    expect(kept.map((e) => e.other_name)).toHaveLength(2);
    expect(new Set(kept.map((e) => e.other_name)).size).toBe(2);
  });

  it("names the filters on and disputed calls on the Filters button", () => {
    expect(filtersLabel(0, false)).toBe("Filters");
    expect(filtersLabel(2, false)).toBe("Filters · 2 on");
    expect(filtersLabel(0, true)).toBe("Filters · with not confirmed");
    expect(filtersLabel(1, true)).toBe("Filters · 1 on, with not confirmed");
  });

  it("words the note on calls not followed, and has none when every call was followed", () => {
    expect(unfollowedNote(0, "in", "mean")).toBeUndefined();
    expect(unfollowedNote(1, "in", "mean")).toBe("1 call named mean could not be followed; some may call it.");
    expect(unfollowedNote(1200, "out", "mean")).toBe(
      "1,200 calls it makes are not listed: the code alone does not say what they reach. Often these are methods of lists, strings and other values.",
    );
  });

  it("says a caller is hidden as disputed, never that nothing calls it, and shows it when asked", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: true });
    expect(await screen.findByText("No confirmed caller.")).toBeTruthy();
    expect(screen.queryByText("Nothing calls it.")).toBeNull();
    const level = screen.getByRole("region", { name: "Function level" });
    expect(within(level).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    expect(within(level).getByText("No confirmed call into the project.")).toBeTruthy();
    expect(within(level).getByText(/^2 possible calls are hidden/)).toBeTruthy();
    // The File level's graph has no link either, and says why.
    await user.click(screen.getByRole("radio", { name: "File" }));
    expect(await screen.findByText("No confirmed link to this.")).toBeTruthy();
    expect(screen.queryByText("Nothing calls, reads or tests this.")).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Function" }));
    const again = await screen.findByRole("region", { name: "Function level" });
    await user.click(within(again).getByRole("button", { name: "Show it" }));
    expect(await screen.findByRole("region", { name: "Called by · 1" })).toBeTruthy();
    expect(screen.queryByText(/possible caller is hidden/)).toBeNull();
    expect(screen.getByRole("button", { name: /with not confirmed/ })).toBeTruthy();
  });

  it("says so in the inspector's lists and the code of each use too, both ways", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, /^Relations/);
    expect(await within(inspector).findByText("No confirmed relations found yet.")).toBeTruthy();
    expect(within(inspector).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    expect(within(inspector).getByText(/^2 possible calls are hidden/)).toBeTruthy();
    await openTab(user, inspector, "References");
    expect(await within(inspector).findByText("No confirmed use.")).toBeTruthy();
    expect(within(inspector).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    await openTab(user, inspector, "Call tree");
    expect(await within(inspector).findByText("No confirmed call.")).toBeTruthy();
    expect(within(inspector).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    await user.click(within(inspector).getByRole("radio", { name: "Callees" }));
    expect(await within(inspector).findByText(/^2 possible calls are hidden/)).toBeTruthy();
    expect(within(inspector).queryByText(/possible caller/)).toBeNull();
    await user.click(screen.getByRole("radio", { name: "Code" }));
    const code = await screen.findByRole("region", { name: "Where it is used" });
    expect(await within(code).findByText("No confirmed use, so there is no calling code to show.")).toBeTruthy();
    expect(within(code).getByText(/^1 possible caller is hidden/)).toBeTruthy();
  });

  it("says so beside a list that is only short: a test alone does not read as no caller", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: "beside" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, /^Relations/);
    expect(await within(inspector).findByRole("button", { name: /test_total/ })).toBeTruthy();
    expect(within(inspector).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    expect(within(inspector).getByText(/^2 possible calls are hidden/)).toBeTruthy();
    await openTab(user, inspector, "References");
    expect(await within(inspector).findByText("1 use")).toBeTruthy();
    expect(within(inspector).getByText(/^1 possible caller is hidden/)).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: "Code" }));
    const code = await screen.findByRole("region", { name: "Where it is used" });
    expect(await within(code).findByText("1 use")).toBeTruthy();
    expect(within(code).getByText(/^1 possible caller is hidden/)).toBeTruthy();
  });

  it("shows a disputed caller even when the Symbols filter would still hide it", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: true });
    await screen.findByText("No confirmed caller.");
    await user.keyboard("f");
    await user.click(await screen.findByRole("button", { name: /^Kinds/ }));
    await user.click(await screen.findByRole("checkbox", { name: "Functions" }));
    await user.keyboard("{Escape}");
    const level = screen.getByRole("region", { name: "Function level" });
    await user.click(await within(level).findByRole("button", { name: "Show it" }));
    expect(await screen.findByRole("region", { name: "Called by · 1" })).toBeTruthy();
  });

  it("says so in Flows, and follows disputed calls there once they are shown", async () => {
    const user = userEvent.setup();
    const { requests } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await openTab(user, inspector, "Flows");
    const panel = await within(inspector).findByRole("region", { name: "Flows through this" });
    expect(
      await within(panel).findByText("No confirmed flow from where the program starts reaches this within 3 calls."),
    ).toBeTruthy();
    const asked = () => requests.filter((u) => u.pathname.endsWith("/flows/trace")).at(-1)?.searchParams;
    expect(asked()?.get("include_disputed")).toBeNull();
    await user.click(within(panel).getByRole("button", { name: "Show it" }));
    await waitFor(() => expect(asked()?.get("include_disputed")).toBe("true"));
    expect(asked()?.get("min_confidence")).toBe("low");
    expect(
      await within(panel).findByText("No place where the program starts reaches this within 3 calls."),
    ).toBeTruthy();
    expect(within(panel).queryByText(/possible caller/)).toBeNull();
  });

  it("says the filters hide disputed callers when Edges has calls off", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`, { doubted: true });
    await screen.findByText("No confirmed caller.");
    await user.keyboard("f");
    await user.click(await screen.findByRole("button", { name: /^Edges/ }));
    await user.click(await screen.findByRole("checkbox", { name: /^Calls/ }));
    expect(await screen.findByText("The filters hide its callers.")).toBeTruthy();
    expect(screen.getByText("The filters hide what it calls.")).toBeTruthy();
    expect(screen.queryByText("Nothing calls it.")).toBeNull();
  });

  it("says the filters hide the callers when they emptied the list", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    await screen.findByRole("region", { name: /^Called by/ });
    await user.keyboard("f");
    await user.click(await screen.findByRole("button", { name: /^Kinds/ }));
    await user.click(await screen.findByRole("checkbox", { name: "Functions" }));
    expect(await screen.findByText("The filters hide its callers.")).toBeTruthy();
    expect(screen.queryByText("No caller found.")).toBeNull();
  });

  it("keeps the keyboard in the toolbar when the button that closed the filters or the legend goes away", async () => {
    const user = userEvent.setup();
    setup(`/explorer?symbol=${encodeURIComponent(ID)}&view=graph`);
    await screen.findByRole("region", { name: /^Called by/ });
    await user.keyboard("f");
    await user.click(await screen.findByRole("button", { name: /^Filters/ }));
    expect(screen.queryByRole("button", { name: /^Filters/ })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Options/ }));
    await options(user);
    const legend = screen.getByRole("button", { name: /^Legend/ });
    await user.click(legend);
    // While the options are out the button stays, and so does the keyboard.
    await user.click(legend);
    expect(document.activeElement).toBe(legend);
    const filters = screen.getByRole("button", { name: /^Filters/ });
    await user.click(filters);
    await user.click(filters);
    expect(document.activeElement).toBe(filters);
    await user.click(legend);
    await user.click(screen.getByRole("button", { name: "Fewer options" }));
    await user.click(screen.getByRole("button", { name: /^Legend/ }));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Options/ }));
  });

  it("zooms one level at a time and stops at the ends", () => {
    expect(zoomed("function", 1)).toBe("function");
    expect(zoomed("function", -1)).toBe("file");
    expect(zoomed("file", -1)).toBe("project");
    expect(zoomed("project", -1)).toBe("project");
    expect(zoomed("project", 1)).toBe("file");
  });
});
