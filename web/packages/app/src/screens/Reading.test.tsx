import { createApiClient } from "@codeithax/api-client";
import { lineMarks } from "@codeithax/ui-core/views/MarkedCode.tsx";
import { neighbours, noteLine, readable } from "@codeithax/ui-core/views/Reading.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

const ID = "py:billing/invoice.py:compute_total";
const call = (name: string, confidence: string) => ({
  other_id: `py:billing/tax.py:${name}`,
  other_name: name,
  other_path: "billing/tax.py",
  kind: "calls",
  confidence,
  resolver: "treesitter",
});
const SYMBOL = {
  id: ID,
  kind: "function",
  name: "compute_total",
  qualname: "compute_total",
  path: "billing/invoice.py",
  lang: "py",
  start_line: 10,
  end_line: 14,
  signature: "def compute_total(invoice)",
  docstring: "Sums line items, then adds tax.\n\nArgs: invoice.",
  parent_id: null,
  is_test: false,
  // A function defined inside it, at line 13, with a note of its own.
  children: [{ id: `${ID}.inner`, kind: "function", name: "inner", qualname: "compute_total.inner", start_line: 13 }],
  // One call and one import: "1 caller" counts the call only.
  callers: [
    { other_id: "py:api.py:checkout", other_name: "checkout", kind: "calls" },
    { other_id: "py:api.py", other_name: "api", kind: "imports" },
  ],
  // Called twice, itself once: one link, to the other function.
  callees: [
    call("tax_for", "high"),
    call("tax_for", "low"), // a second call, less sure: the surest one counts
    call("round_to", "low"),
    { other_id: ID, other_name: "compute_total", other_path: "billing/invoice.py", kind: "calls" },
    { other_id: "py:billing/tax.py:RATE", other_name: "RATE", other_path: "billing/tax.py", kind: "reads" },
  ],
  disputed: { calls_in: 3, calls_out: 0 },
};
const item = (kind: string, name: string, start_line: number, end_line: number, children: unknown[] = []) => ({
  ...SYMBOL,
  id: name === "compute_total" ? ID : `py:billing/invoice.py:${name}`,
  kind,
  name,
  qualname: name,
  start_line,
  end_line,
  children,
});
const OUTLINE = [
  item("module", "invoice", 1, 40, [
    item("constant", "LIMIT", 1, 1),
    item("class", "Line", 3, 8, [item("method", "Line.net", 5, 8)]),
    item("function", "compute_total", 10, 14, [item("function", "inner", 13, 13)]),
    item("constant", "LAST", 16, 16),
    item("function", "refund", 20, 24),
  ]),
];
const test = (id: string, last_status: string) => ({
  id,
  symbol_id: null,
  framework: "pytest",
  file: "tests/test_invoice.py",
  line: 1,
  params: {},
  state: "runnable",
  collect_error: null,
  last_status,
  last_duration_ms: 3,
  last_message: null,
  last_run_at: null,
  link_confidence: "high",
  link_types: ["coverage"],
});

const note = (id: string, body: string, anchor: string, block_lines: number[] | null) => ({
  id,
  body,
  tags: [],
  status: "open",
  visibility: "shared",
  author: "Priya",
  author_kind: "human",
  created_at: "",
  updated_at: "",
  anchor_symbol: anchor,
  anchor_state: "attached",
  block_path: block_lines ? "if[1]" : null,
  block_lines,
});

const LINE = "py:billing/invoice.py:Line";
const symbolOf = (id: string, is_test: boolean) => {
  if (id === ID) return { ...SYMBOL, is_test };
  const name = id.split(":").at(-1) ?? "";
  const [start_line, end_line] = name === "refund" ? [20, 24] : name === "Line.net" ? [5, 8] : [3, 8];
  return { ...SYMBOL, id, name, qualname: name, start_line, end_line, children: [], callees: [] };
};

/** Set by a test that holds the next /definition answers back until it says so. */
let held: Promise<void> | undefined;

function setup(
  path: string,
  symbolStatus = 200,
  stale = false,
  isTest = false,
  linkedBy = "coverage",
  measured: boolean | "fails" = true,
) {
  held = undefined;
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    if (url.pathname.endsWith("/definition")) await held;
    const [status, body] = ((): [number, unknown] => {
      switch (url.pathname) {
        case "/api/v1/hello":
          return [200, { version: "0.1.0" }];
        case "/api/v1/ws":
          return [200, [{ id: "w1", name: "billing", root: "/b", watch: "off", counts: {}, trusted: true }]];
        case "/api/v1/ws/w1/symbol":
          return symbolStatus === 200
            ? [200, symbolOf(url.searchParams.get("id") ?? "", isTest)]
            : [symbolStatus, { status: symbolStatus, title: "Not found" }];
        case "/api/v1/ws/w1/outline":
          return [200, { path: "billing/invoice.py", items: OUTLINE }];
        case "/api/v1/ws/w1/definition": {
          const at = `${url.searchParams.get("line")}:${url.searchParams.get("column")}`;
          if (at === "11:11") return [200, { match: "reference", how: "external", name: "sum", symbol: null }];
          return [200, { match: "reference", how: "import", name: "invoice", symbol: { id: LINE } }];
        }
        case "/api/v1/ws/w1/source":
          return [
            200,
            {
              path: "billing/invoice.py",
              lang: "py",
              start_line: 10,
              end_line: 14,
              total_lines: 40,
              lines: [
                "def compute_total(invoice):",
                "    sub = sum(invoice)",
                "    if invoice.eu:",
                "        sub += 1",
                "\treturn sub",
              ],
              stale,
            },
          ];
        case "/api/v1/ws/w1/tests/for":
          return [
            200,
            {
              items: [test("t-pass", "passed"), test("t-fail", "failed")].map((t) => ({
                ...t,
                link_types: [linkedBy],
              })),
            },
          ];
        case "/api/v1/ws/w1/tests/coverage": {
          if (measured === "fails") return [500, { status: 500, title: "Broken" }];
          const t = url.searchParams.get("test");
          const lines = t === "t-pass" ? [10, 11, 12, 14] : [10, 11];
          return [
            200,
            {
              test_id: t,
              run_id: measured ? "r" : null,
              measured,
              // A test linked another way ran none of the symbol when it was measured.
              items:
                linkedBy !== "coverage"
                  ? []
                  : [
                      { symbol_id: ID, lines, line_ratio: 0.5, stale: false },
                      // Coverage measured before the file changed: its lines are not marked.
                      ...(stale && t === "t-fail"
                        ? [{ symbol_id: ID, lines: [12], line_ratio: 0.1, stale: true }]
                        : []),
                    ],
            },
          ];
        }
        case "/api/v1/ws/w1/tests/unreached":
          return [
            200,
            {
              path_prefix: "billing/invoice.py",
              files: 1,
              executable: 5,
              reached: 4,
              total: 1,
              offset: 0,
              items: [{ path: "billing/invoice.py", executable: 5, reached: 4, missing: [13, 30], symbols: [] }],
            },
          ];
        case "/api/v1/ws/w1/notes":
          return [
            200,
            {
              items: [
                note("n1", "Tax goes after the discount.", ID, [12, 13]),
                note("n2", "Inner helper.", `${ID}.inner`, null),
                // On another symbol of the file, whose block overlaps these lines: not shown here.
                note("n3", "Elsewhere.", "py:billing/invoice.py:other", [11, 11]),
              ],
              total: 3,
            },
          ];
        case "/api/v1/ws/w1/files":
          return [200, { items: [], counts: {}, limit: 500, offset: 0 }];
        default:
          // The Explorer's other panels (graph, approvals) say they could not load; enough here.
          return [404, { status: 404, title: "Not found" }];
      }
    })();
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { history };
}

afterEach(cleanup);

describe("Reading mode", () => {
  it("calls a test a test instead of counting the tests linked to it", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`, 200, false, true);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    expect(within(page).getByText("Function · 1 caller · 3 more not confirmed · a test")).toBeTruthy();
  });

  it("shows one symbol with nothing else: meta, name, summary, code with coverage marks and notes beside their lines", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    expect(screen.queryByRole("navigation", { name: "Screens" })).toBeNull();
    expect(within(page).getByText("Function · 1 caller · 3 more not confirmed · 2 tests")).toBeTruthy();
    expect(within(page).getByRole("heading", { level: 1, name: "compute_total" })).toBeTruthy();
    expect(within(page).getByText("Sums line items, then adds tax.")).toBeTruthy();
    const code = within(page).getByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await waitFor(() => expect(within(code).getAllByRole("img").length).toBe(5));
    const marks = within(code)
      .getAllByRole("listitem")
      .map((li) => li.querySelector("[role=img]")?.getAttribute("aria-label") ?? "none");
    // 10 and 11 ran in the failing test; 12 and 14 only in the passing one; 13 is a statement no test ran.
    expect(marks).toEqual([
      "a failing test runs here",
      "a failing test runs here",
      "covered",
      "not covered",
      "covered",
    ]);
    const notes = within(code).getByRole("complementary", { name: "Notes on line 12" });
    expect(notes.textContent).toBe("Line 12 · PriyaTax goes after the discount.");
    // A note on a function inside it sits beside that function's first line; another symbol's does not show.
    expect(within(code).getByRole("complementary", { name: "Notes on line 13" }).textContent).toContain(
      "Inner helper.",
    );
    expect(within(code).queryByText("Elsewhere.")).toBeNull();
    expect(within(page).queryByText(/The file changed since it was indexed/)).toBeNull();
  });

  it("leaves coverage measured before the file changed unmarked, and says when the file changed", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`, 200, true);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await waitFor(() => expect(within(code).getAllByRole("img").length).toBe(5));
    // Line 12 is in the failing test's stale coverage only: it stays "covered" from the passing test.
    const line12 = within(code).getAllByRole("listitem")[2];
    expect(line12?.querySelector("[role=img]")?.getAttribute("aria-label")).toBe("covered");
    expect(within(page).getByText("The file changed since it was indexed: lines may be off.")).toBeTruthy();
  });

  it("calls no line not covered while its linked tests were never measured", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`, 200, false, false, "static", false);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    expect(await within(page).findByText("No linked test has measured coverage yet.")).toBeTruthy();
    expect(within(page).queryByText("failing test runs here")).toBeNull(); // no colours to explain
    const code = within(page).getByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await within(code).findByRole("complementary", { name: "Notes on line 12" });
    expect(within(code).queryAllByRole("img")).toEqual([]);
    // A wrapped line goes on past its own indentation.
    const text = within(code).getAllByRole("listitem")[3]?.querySelector("code") as HTMLElement;
    expect([text.style.paddingLeft, text.style.textIndent]).toEqual(["10ch", "-10ch"]);
    // After a tab, to a whole tab stop, where the browser draws the tab at its full width.
    const tabbed = within(code)
      .getAllByRole("listitem")
      .map((l) => l.querySelector("code"))
      .find((c) => c?.textContent === "\treturn sub") as HTMLElement;
    expect([tabbed.style.paddingLeft, tabbed.style.textIndent]).toEqual(["8ch", "-8ch"]);
  });

  it("calls lines not covered when a linked test was measured and ran none of them", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`, 200, false, false, "static");
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    expect((await within(code).findAllByRole("img")).map((m) => m.getAttribute("aria-label"))).toEqual(["not covered"]);
    expect(within(page).getByText("failing test runs here")).toBeTruthy();
    expect(within(page).queryByText("No linked test has measured coverage yet.")).toBeNull();
  });

  it("does not say that no linked test was measured when their coverage could not be read", async () => {
    for (const linkedBy of ["coverage", "static"]) {
      setup(`/read?symbol=${encodeURIComponent(ID)}`, 200, false, false, linkedBy, "fails");
      const page = await screen.findByRole("article", { name: "Reading compute_total" });
      const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
      await within(code).findByRole("complementary", { name: "Notes on line 12" });
      // A test linked by its coverage was measured, so the line no test reaches is still known.
      if (linkedBy === "coverage") expect(await within(code).findByRole("img", { name: "not covered" })).toBeTruthy();
      else expect(within(code).queryAllByRole("img")).toEqual([]);
      expect(within(page).queryByText("No linked test has measured coverage yet.")).toBeNull();
      cleanup();
    }
  });

  it("goes back to the Explorer on Esc, and R opens it from the Explorer", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    await screen.findByRole("complementary", { name: "Inspector" });
    await screen.findByText("Reading mode");
    // Typing in the search box is not a shortcut, so leave it first.
    await user.click(document.body);
    await user.keyboard("r");
    expect(await screen.findByRole("article", { name: "Reading compute_total" })).toBeTruthy();
    expect(history.location.pathname).toBe("/read");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe(ID);
  });

  it("goes back on G too", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/read?symbol=${encodeURIComponent(ID)}`);
    await screen.findByRole("article", { name: "Reading compute_total" });
    await user.keyboard("g");
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe(ID);
  });

  it("opens from the palette while a symbol is open on the Explorer, and only then", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    await screen.findByRole("complementary", { name: "Inspector" });
    await user.keyboard("{Control>}k{/Control}");
    let dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard(">read");
    await user.click(within(dialog).getByRole("menuitem", { name: "Read the open symbol in Reading mode" }));
    expect(await screen.findByRole("article", { name: "Reading compute_total" })).toBeTruthy();
    expect(new URLSearchParams(history.location.search).get("symbol")).toBe(ID);
    cleanup();
    setup("/explorer");
    await screen.findByRole("heading", { level: 1, name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard(">read");
    expect(within(dialog).queryByRole("menuitem", { name: /Reading mode/ })).toBeNull();
  });

  it("opens what a name in the code refers to, and says when that is not in the project", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await user.click(within(code).getByRole("button", { name: "sum" }));
    expect((await within(page).findByRole("status")).textContent).toBe("sum is from a library.");
    await user.click(within(code).getAllByRole("button", { name: "invoice" })[1] as HTMLElement);
    const next = await screen.findByRole("article", { name: "Reading Line" });
    expect(history.location.pathname).toBe("/read");
    expect(within(next).queryByRole("status")).toBeNull();
    history.back();
    expect(await screen.findByRole("article", { name: "Reading compute_total" })).toBeTruthy();
  });

  it("links the functions it calls and its neighbours in the file, J and K going to those", async () => {
    const user = userEvent.setup();
    setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const on = await within(page).findByRole("navigation", { name: "Read on" });
    await waitFor(() =>
      expect(
        within(on)
          .getAllByRole("link")
          .map((a) => a.textContent),
      ).toEqual(["tax_for", "round_to", "← Line.net", "refund →"]),
    );
    // A guess is marked as one; what is sure is not.
    expect(within(on).getByText("?").title).toMatch(/^Low confidence: only the name matches/);
    expect(within(on).getByText("?").parentElement?.textContent).toBe("?round_to");
    expect(within(on).getByText(/\? low: only the name matches/)).toBeTruthy();
    await user.keyboard("j");
    const last = await screen.findByRole("article", { name: "Reading refund" });
    await within(last).findByRole("link", { name: /compute_total/ });
    await user.keyboard("j"); // the last one: stays
    await user.keyboard("k");
    expect(await screen.findByRole("article", { name: "Reading compute_total" })).toBeTruthy();
    await within(await screen.findByRole("navigation", { name: "Read on" })).findByRole("link", { name: /Line\.net/ });
    await user.keyboard("k");
    expect(await screen.findByRole("article", { name: "Reading Line.net" })).toBeTruthy();
  });

  it("keeps what it said about a name, and an answer still on its way, to the symbol they are about", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await within(page).findByRole("link", { name: /refund/ });
    await user.click(within(code).getByRole("button", { name: "sum" }));
    await within(page).findByRole("status");
    let answer = () => {};
    held = new Promise((done) => {
      answer = done;
    });
    await user.click(within(code).getAllByRole("button", { name: "invoice" })[1] as HTMLElement);
    await user.keyboard("j");
    const next = await screen.findByRole("article", { name: "Reading refund" });
    expect(within(next).queryByRole("status")).toBeNull();
    answer();
    await new Promise((r) => setTimeout(r, 50));
    expect(history.location.search).toContain("refund");
  });

  it("starts afresh on a symbol left and opened again: no old note, no late answer", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    await within(page).findByRole("link", { name: /refund/ });
    await user.click(within(code).getByRole("button", { name: "sum" }));
    await within(page).findByRole("status");
    let answer = () => {};
    held = new Promise((done) => {
      answer = done;
    });
    await user.click(within(code).getAllByRole("button", { name: "invoice" })[1] as HTMLElement);
    await user.keyboard("j");
    await within(await screen.findByRole("article", { name: "Reading refund" })).findByRole("link", {
      name: /compute_total/,
    });
    await user.keyboard("k");
    const again = await screen.findByRole("article", { name: "Reading compute_total" });
    expect(within(again).queryByRole("status")).toBeNull();
    answer();
    await new Promise((r) => setTimeout(r, 50));
    expect(history.location.search).toContain("compute_total");
  });

  it("stays where Esc went when an answer about a name comes after it", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/read?symbol=${encodeURIComponent(ID)}`);
    const page = await screen.findByRole("article", { name: "Reading compute_total" });
    const code = await within(page).findByRole("list", { name: "billing/invoice.py, lines 10 to 14" });
    let answer = () => {};
    held = new Promise((done) => {
      answer = done;
    });
    await user.click(within(code).getAllByRole("button", { name: "invoice" })[1] as HTMLElement);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(history.location.pathname).toBe("/explorer"));
    answer();
    await new Promise((r) => setTimeout(r, 50));
    expect(history.location.pathname).toBe("/explorer");
  });

  it("says when the symbol is gone", async () => {
    setup(`/read?symbol=${encodeURIComponent(ID)}`, 404);
    expect(await screen.findByText(/This symbol is not in the index any more\./)).toBeTruthy();
  });
});

describe("reading helpers", () => {
  it("reads a file's functions, classes and methods in order, and steps past what a class holds", () => {
    const items = OUTLINE as unknown as Parameters<typeof readable>[0];
    expect(readable(items).map((s) => s.name)).toEqual(["Line", "Line.net", "compute_total", "refund"]);
    const around = (start_line: number, end_line: number) => {
      const { before, after } = neighbours(items, { start_line, end_line });
      return [before?.name, after?.name];
    };
    expect(around(3, 8)).toEqual([undefined, "compute_total"]);
    expect(around(5, 8)).toEqual([undefined, "compute_total"]); // the class that holds it is not before it
    expect(around(20, 24)).toEqual(["compute_total", undefined]);
  });

  it("steps through a notebook's cells and the functions in them", () => {
    const items = [
      item("module", "report", 1, 12, [
        item("cell", "cell[a]", 1, 6, [item("function", "load", 1, 2), item("function", "clean", 4, 6)]),
        item("cell", "cell[b]", 8, 12),
      ]),
    ] as unknown as Parameters<typeof readable>[0];
    expect(readable(items).map((s) => s.name)).toEqual(["cell[a]", "load", "clean", "cell[b]"]);
    const { before, after } = neighbours(items, { start_line: 4, end_line: 6 });
    expect([before?.name, after?.name]).toEqual(["load", "cell[b]"]);
  });

  it("ranks a line's marks failing over covered over not covered", () => {
    const m = lineMarks(new Set([1, 2]), new Set([2]), new Set([2, 3]));
    expect([...m.entries()].sort()).toEqual([
      [1, "covered"],
      [2, "failing"],
      [3, "missed"],
    ]);
  });

  it("puts a note beside its block's first line, else the first line of the symbol it is on", () => {
    const n = { block_lines: null, anchor_symbol: "a" } as unknown as Parameters<typeof noteLine>[0];
    const starts = new Map([
      ["a", 10],
      ["a.b", 13],
    ]);
    expect(noteLine(n, starts)).toBe(10);
    expect(noteLine({ ...n, anchor_symbol: "a.b" }, starts)).toBe(13);
    expect(noteLine({ ...n, block_lines: [12, 13] }, starts)).toBe(12);
    expect(noteLine({ ...n, anchor_symbol: "a.b.c" }, starts)).toBeUndefined();
  });
});
