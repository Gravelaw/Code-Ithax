import { createApiClient } from "@codeithax/api-client";
import type { Edge } from "@codeithax/ui-core/model.ts";
import { CARDS_SHOWN, cardsOf } from "@codeithax/ui-core/views/explorer/CallCards.tsx";
import { zoomed } from "@codeithax/ui-core/views/explorer/ExplorerToolbar.tsx";
import { NO_FILTERS } from "@codeithax/ui-core/views/explorer/FocusFilters.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../App.tsx";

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
// Ten callers, so the list shows CARDS_SHOWN and offers the rest.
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

function setup(path: string) {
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
              is_test: false,
              children: [],
              callers: CALLERS,
              callees: CALLEES,
            },
          ];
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
              ],
              edges: [{ src: "billing/invoice.py", dst: "billing/tax.py", kind: "calls", count: 5 }],
              truncated: false,
            },
          ];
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
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} />
    </QueryClientProvider>,
  );
  return { requests, history };
}

afterEach(cleanup);

describe("Explorer zoom levels", () => {
  it("opens a symbol at the Function level: callers left, callees right, reads and tests below it", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    const level = await screen.findByRole("region", { name: "Function level" });
    expect(screen.getByRole("radio", { name: "Function" }).getAttribute("aria-checked")).toBe("true");
    // Every card names its file; a call card shows the line of the call and the arguments it passes.
    const callers = within(level).getByRole("region", { name: "Called by · 10" });
    const first = within(callers).getByRole("button", {
      name: "function checkout_view in api/checkout.py, line 44, passing (cart.invoice, region=r)",
    });
    expect(within(first).getByText("line 44 · (cart.invoice, region=r)")).toBeTruthy();
    expect(within(callers).getAllByRole("button", { name: /^function / })).toHaveLength(CARDS_SHOWN);
    await user.click(within(callers).getByRole("button", { name: "Show 2 more" }));
    expect(within(callers).getAllByRole("button", { name: /^function / })).toHaveLength(10);
    const calls = within(level).getByRole("region", { name: "Calls · 2" });
    expect(within(calls).getByText("line 121 · (invoice, subtotal)")).toBeTruthy();
    // A value read on two lines and a test linked twice get one card each.
    expect(within(level).getByRole("region", { name: "Reads · 1" })).toBeTruthy();
    expect(within(level).getByRole("region", { name: "Covered by · 1" })).toBeTruthy();
    expect(within(level).getByText("def compute_total(invoice, *, region)")).toBeTruthy();
    expect(within(level).getByText(/\? low: matched by name only/)).toBeTruthy();
    // A card click focuses that symbol.
    await user.click(within(calls).getByRole("button", { name: /apply_discount/ }));
    await waitFor(() => expect(history.location.search).toContain("apply_discount"));
    expect(screen.getByRole("region", { name: "Function level" })).toBeTruthy();
  });

  it("steps out to File and Project with − and the keys, and back in with +", async () => {
    const user = userEvent.setup();
    const { requests } = setup(`/explorer?symbol=${encodeURIComponent(ID)}`);
    await screen.findByRole("region", { name: "Function level" });
    expect(screen.getByRole("button", { name: "Zoom in" }).hasAttribute("disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
    await user.click(document.body);
    await user.keyboard("-");
    const project = await screen.findByRole("region", { name: "Project level" });
    expect(screen.getByRole("button", { name: "Zoom out" }).hasAttribute("disabled")).toBe(true);
    // The files of the symbol's folder, its own marked, with the number of uses on each edge.
    const modules = requests.filter((u) => u.pathname.endsWith("/graph/modules")).at(-1);
    expect(modules?.searchParams.get("prefix")).toBe("billing");
    expect(modules?.searchParams.get("level")).toBe("file");
    const own = within(project).getByRole("button", {
      name: "billing/invoice.py: 6 symbols (holds the symbol in focus)",
    });
    expect(own.getAttribute("aria-current")).toBe("true");
    expect(within(project).getByText("5")).toBeTruthy();
    expect(within(project).queryByRole("button", { name: /billing\/deep\/x.py/ })).toBeNull(); // not its own file
    await user.keyboard("+");
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
    await user.keyboard("=");
    expect(await screen.findByRole("region", { name: "Function level" })).toBeTruthy();
    // The level control picks a level; at Project a click on the symbol's own file goes back in to File.
    await user.click(screen.getByRole("radio", { name: "Project" }));
    await screen.findByRole("region", { name: "Project level" });
    await user.click(
      within(screen.getByRole("region", { name: "Project level" })).getByRole("button", { name: /holds/ }),
    );
    expect(await screen.findByRole("region", { name: "Focus" })).toBeTruthy();
  });

  it("opens another file's summary from the Project level, and deep links to a level", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=project`);
    const project = await screen.findByRole("region", { name: "Project level" });
    await user.click(await within(project).findByRole("button", { name: "billing/tax.py: 3 symbols" }));
    await waitFor(() => expect(history.location.search).toBe(""));
    expect(screen.queryByRole("region", { name: "Project level" })).toBeNull();
    expect(await screen.findAllByText(/billing\/tax.py/)).not.toHaveLength(0);
  });

  it("keeps the level while other symbols open, and shows the legend on request", async () => {
    const user = userEvent.setup();
    const { history } = setup(`/explorer?symbol=${encodeURIComponent(ID)}&zoom=file`);
    await screen.findByRole("region", { name: "Focus" });
    history.push(`/explorer?symbol=${encodeURIComponent("py:billing/tax.py:tax_for")}`);
    await waitFor(() => expect(history.location.search).toContain("tax_for"));
    expect(screen.getByRole("radio", { name: "File" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByRole("complementary", { name: "Legend" })).toBeNull();
    await user.click(screen.getByRole("button", { name: /Legend/ }));
    const legend = screen.getByRole("complementary", { name: "Legend" });
    expect(within(legend).getByText("calls · arrow points to the function being called")).toBeTruthy();
    expect(within(legend).getByText(/medium and low confidence/)).toBeTruthy();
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

  it("zooms one level at a time and stops at the ends", () => {
    expect(zoomed("function", 1)).toBe("function");
    expect(zoomed("function", -1)).toBe("file");
    expect(zoomed("file", -1)).toBe("project");
    expect(zoomed("project", -1)).toBe("project");
    expect(zoomed("project", 1)).toBe("file");
  });
});
