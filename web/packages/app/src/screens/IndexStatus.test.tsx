import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

const FILES = [
  { path: "app/ok.py", lang: "py", status: "fresh", parse_errors: 0, error: null, indexed_at: "2026-12-10" },
  {
    path: "app/half.py",
    lang: "py",
    status: "fresh",
    parse_errors: 2,
    error: "line 4: invalid syntax",
    indexed_at: "2026-12-10",
  },
  {
    path: "app/big.py",
    lang: "py",
    status: "skipped",
    parse_errors: 0,
    error: "file over 2 MB",
    indexed_at: "2026-12-10",
  },
  {
    path: "app/bad.py",
    lang: "py",
    status: "failed",
    parse_errors: 0,
    error: "UnicodeDecodeError at byte 12",
    indexed_at: "2026-12-10",
  },
];

function setup() {
  const requests: Request[] = [];
  let jobPolls = 0;
  const fetch = (async (req: Request) => {
    requests.push(req);
    const url = new URL(req.url);
    const status = url.searchParams.get("status");
    const body = (() => {
      if (url.pathname === "/api/v1/hello") return { version: "0.1.0" };
      if (url.pathname === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/src/shapes" }];
      if (url.pathname === "/api/v1/ws/w1/files")
        return {
          counts: { fresh: 2, stale: 0, failed: 1, skipped: 1 },
          items: FILES.filter((f) => !status || f.status === status),
        };
      if (url.pathname === "/api/v1/ws/w1/index") return { job_id: "j1" };
      if (url.pathname === "/api/v1/ws/w1/jobs/j1") return { state: ++jobPolls > 1 ? "done" : "running" };
      return { status: 404 };
    })();
    return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App
        api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}
        history={createMemoryHistory({ initialEntries: ["/index-status"] })}
      />
    </QueryClientProvider>,
  );
  return requests;
}

afterEach(cleanup);

describe("index status", () => {
  it("lists files with a word for each status and counts per filter", async () => {
    setup();
    const table = await screen.findByRole("grid", { name: "Files" });
    expect(await within(table).findByText("app/bad.py")).toBeTruthy();
    expect(within(table).getByText("Failed")).toBeTruthy();
    expect(within(table).getByText("Skipped")).toBeTruthy();
    expect(within(table).getByText(/2 parse errors/)).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Failed 1" })).toBeTruthy();
  });

  it("filters by status on the server", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.click(await screen.findByRole("radio", { name: "Skipped 1" }));
    await waitFor(() =>
      expect(requests.some((r) => new URL(r.url).searchParams.get("status") === "skipped")).toBe(true),
    );
    const table = screen.getByRole("grid", { name: "Files" });
    await waitFor(() => expect(within(table).queryByText("app/ok.py")).toBeNull());
    expect(within(table).getByText("app/big.py")).toBeTruthy();
  });

  it("shows the parser error and re-indexes from the inspector", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.click(await screen.findByText("app/bad.py"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(within(inspector).getByText("UnicodeDecodeError at byte 12")).toBeTruthy();
    expect(within(inspector).getByText(/Fixed it\? Re-index to check/)).toBeTruthy();
    await user.click(within(inspector).getByRole("button", { name: "Re-index the workspace" }));
    expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/api/v1/ws/w1/index"))).toBe(true);
    await waitFor(
      () => expect(within(inspector).getByRole("button", { name: "Re-index the workspace" })).toBeTruthy(),
      {
        timeout: 3000,
      },
    );
  });
});
