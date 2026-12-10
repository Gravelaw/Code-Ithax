import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { shareSeries } from "./Stats.tsx";

const lang = (l: string, code: number, share: number) => ({
  lang: l,
  files: 1,
  code,
  file_share: share,
  code_share: share,
});

function setup() {
  const requests: URL[] = [];
  const history = createMemoryHistory({ initialEntries: ["/stats"] });
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    const body = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/s", watch: "off" }];
      if (url.pathname === "/api/v1/ws/w1/stats")
        return {
          path_prefix: "",
          group_by: url.searchParams.get("group_by"),
          include_tests: url.searchParams.get("include_tests") === "true",
          include_generated: url.searchParams.get("include_generated") === "true",
          app: { files: 12, code: 1200, comment: 80, blank: 100 },
          tests: { files: 4, code: 300, comment: 5, blank: 20 },
          generated_files: 2,
          languages: [lang("py", 900, 0.75), lang("ts", 300, 0.25)],
          groups: [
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
      return {};
    })();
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
  it("shows totals, language share with words, groups and the largest functions", async () => {
    const user = userEvent.setup();
    const { requests, history } = setup();
    expect(await screen.findByText("1,200")).toBeTruthy(); // code lines
    expect(screen.getByText("Test code lines")).toBeTruthy();
    expect(screen.getByText("36")).toBeTruthy(); // symbols
    const legend = screen.getByRole("region", { name: "Languages" });
    expect(within(legend).getAllByText("75%").length).toBeGreaterThan(0);
    expect(within(legend).getByRole("table")).toBeTruthy();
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

    await user.click(screen.getByRole("link", { name: "Routes.create" }));
    await waitFor(() => expect(history.location.search).toContain("symbol=py"));
  });
});

describe("shareSeries", () => {
  it("keeps four languages in chart order and folds the rest into Other", () => {
    const langs = [
      lang("a", 1, 0.4),
      lang("b", 1, 0.2),
      lang("c", 1, 0.15),
      lang("d", 1, 0.15),
      lang("e", 1, 0.06),
      lang("f", 1, 0.04),
    ];
    const series = shareSeries(langs, "code");
    expect(series.map((s) => s.label)).toEqual(["a", "b", "c", "d", "Other"]);
    expect(series[0]?.color).toBe("var(--chart-1)");
    expect(series[4]?.share).toBeCloseTo(0.1);
  });
});
