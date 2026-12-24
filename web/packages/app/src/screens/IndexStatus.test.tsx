import { createApiClient } from "@codeithax/api-client";
import { checkWords } from "@codeithax/ui-core/views/IndexStatus.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";
import { aloudAtEnd } from "../aloud.ts";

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

function setup(
  opts: {
    startStatus?: number;
    jobStatus?: number;
    pyright?: "ok" | "untrusted" | "stopped";
    precise?: boolean;
    preciseStatus?: number;
    preciseUntrusted?: boolean;
    preciseFails?: boolean;
    editorLinks?: 404;
    fresh?: number;
  } = {},
) {
  const requests: Request[] = [];
  let jobPolls = 0;
  const fetch = (async (req: Request) => {
    requests.push(req);
    const url = new URL(req.url);
    const status = url.searchParams.get("status");
    const body = (() => {
      if (url.pathname === "/api/v1/hello")
        return {
          version: "0.1.0",
          capabilities: [
            "index.run",
            ...(opts.precise ? ["index.precise"] : []),
            ...(opts.pyright ? ["index.pyright"] : []),
          ],
        };
      if (url.pathname === "/api/v1/ws") return [{ id: "w1", name: "shapes", root: "/src/shapes" }];
      if (url.pathname === "/api/v1/ws/w1/files")
        return {
          counts: { fresh: opts.fresh ?? 2, stale: 0, failed: 1, skipped: 1 },
          // Many files: a full first page of them.
          items: opts.fresh
            ? Array.from({ length: 100 }, (_, i) => ({ ...FILES[0], path: `app/f${i}.py` }))
            : FILES.filter((f) => !status || f.status === status),
        };
      if (url.pathname === "/api/v1/ws/w1/index") return { job_id: "j1" };
      if (url.pathname === "/api/v1/ws/w1/jobs/j1") return { state: ++jobPolls > 1 ? "done" : "running" };
      if (url.pathname === "/api/v1/ws/w1/precise")
        return !opts.preciseUntrusted
          ? { job_id: "p1" }
          : { code: "untrusted_workspace", detail: "not trusted", command: "codeithax trust /src/shapes" };
      if (url.pathname === "/api/v1/ws/w1/jobs/p1")
        return ++jobPolls > 1
          ? opts.preciseFails
            ? { state: "failed", result: { error: "the workspace is no longer trusted" } }
            : { state: "done", result: { files: 3, calls: 40, confirmed: 31 } }
          : { state: "running", progress: 0.5 };
      if (url.pathname === "/api/v1/ws/w1/precise/pyright")
        return opts.pyright !== "untrusted"
          ? { job_id: "r1" }
          : { code: "untrusted_workspace", detail: "not trusted", command: "codeithax trust /src/shapes" };
      if (url.pathname === "/api/v1/ws/w1/jobs/r1")
        return opts.pyright === "stopped"
          ? { state: "cancelled", result: { files: 1, calls: 9, reads: 0, confirmed: 7, cancelled: true } }
          : { state: "done", result: { files: 3, calls: 40, reads: 0, confirmed: 36, disputed: 2, skipped: 0 } };
      if (url.pathname === "/api/v1/ws/w1/jobs/p1/retry") return { job_id: "p2", retry_of: "p1" };
      if (url.pathname === "/api/v1/ws/w1/jobs/p2")
        return { state: "done", result: { files: 3, calls: 40, confirmed: 31 } };
      if (url.pathname === "/api/v1/ws/w1/editor") {
        const path = url.searchParams.get("path") ?? "";
        const full = `/src/shapes/${path}`;
        return {
          path: full,
          line: 1,
          column: 1,
          links: {
            vscode: `vscode://file${full}:1:1`,
            jetbrains: `idea://open?file=${encodeURIComponent(full)}&line=1`,
          },
          command: false,
        };
      }
      return { status: 404 };
    })();
    const status_ = url.pathname.endsWith("/index")
      ? (opts.startStatus ?? 200)
      : url.pathname.endsWith("/precise")
        ? opts.preciseUntrusted
          ? 403
          : (opts.preciseStatus ?? 200)
        : url.pathname.endsWith("/pyright")
          ? opts.pyright !== "untrusted"
            ? 200
            : 403
          : url.pathname.includes("/jobs/")
            ? (opts.jobStatus ?? 200)
            : url.pathname.endsWith("/editor")
              ? (opts.editorLinks ?? 200)
              : 200;
    return new Response(JSON.stringify(status_ === 200 ? body : { detail: "boom", ...body, status: status_ }), {
      status: status_,
      headers: { "content-type": "application/json" },
    });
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

  it("writes large counts with separators, in the heading, the filter and Show more", async () => {
    setup({ fresh: 1500 });
    expect(await screen.findByText(/^1,502 files · 1,500 fresh/)).toBeTruthy();
    expect(screen.getByRole("radio", { name: "All 1,502" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show 100 more of 1,402" })).toBeTruthy();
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
    const busy = await within(inspector).findByRole("button", { name: "Re-indexing the workspace" });
    expect(busy.hasAttribute("disabled") || busy.getAttribute("aria-disabled") === "true").toBe(true);
    const filesBefore = requests.filter((r) => r.url.includes("/files")).length;
    await within(inspector).findByRole("button", { name: "Re-index the workspace" }, { timeout: 3000 });
    await waitFor(() => expect(requests.filter((r) => r.url.includes("/files")).length).toBeGreaterThan(filesBefore));
  });

  it("opens the selected file in an editor at its first line (NAV-03)", async () => {
    const user = userEvent.setup();
    const requests = setup();
    await user.click(await screen.findByText("app/half.py"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Open in editor" }));
    const dialog = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(await within(dialog).findByText("/src/shapes/app/half.py:1")).toBeTruthy();
    expect(within(dialog).getByRole("link", { name: "VS Code" }).getAttribute("href")).toBe(
      "vscode://file/src/shapes/app/half.py:1:1",
    );
    expect(within(dialog).getByText(/codeithax editor set/)).toBeTruthy();
    const asked = requests.map((r) => new URL(r.url)).find((u) => u.pathname === "/api/v1/ws/w1/editor");
    expect(asked?.searchParams.get("path")).toBe("app/half.py");
    expect(asked?.searchParams.has("id")).toBe(false);
  });

  it("says a file left the index when the editor links are not found", async () => {
    const user = userEvent.setup();
    setup({ editorLinks: 404 });
    await user.click(await screen.findByText("app/bad.py"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Open in editor" }));
    const dialog = await screen.findByRole("dialog", { name: "Open in editor" });
    expect(
      await within(dialog).findByText("This file is not in the project any more. Re-index to check."),
    ).toBeTruthy();
  });

  it("says so when the re-index cannot start, and keeps the button usable", async () => {
    const user = userEvent.setup();
    setup({ startStatus: 500 });
    await user.click(await screen.findByText("app/bad.py"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Re-index the workspace" }));
    expect((await within(inspector).findByRole("alert")).textContent).toMatch(/Could not start the re-index/);
    expect(within(inspector).getByRole("button", { name: "Re-index the workspace" })).toBeTruthy();
  });

  it("frees the button when the job can no longer be read", async () => {
    const user = userEvent.setup();
    setup({ jobStatus: 404 });
    await user.click(await screen.findByText("app/bad.py"));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    await user.click(within(inspector).getByRole("button", { name: "Re-index the workspace" }));
    expect((await within(inspector).findByRole("alert")).textContent).toMatch(/Lost track of the re-index job/);
    expect(within(inspector).getByRole("button", { name: "Re-index the workspace" })).toBeTruthy();
  });

  it("offers the Jedi check only when the server can run it", async () => {
    setup();
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByRole("button", { name: "Re-index the workspace" })).toBeTruthy();
    expect(within(inspector).queryByRole("button", { name: "Check Python calls with Jedi" })).toBeNull();
  });

  it("runs the Jedi check and reports what it confirmed", async () => {
    const user = userEvent.setup();
    const requests = setup({ precise: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Jedi" }));
    expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/ws/w1/precise"))).toBe(true);
    expect((await within(inspector).findByRole("status", {}, { timeout: 3000 })).textContent).toBe(
      "Jedi confirmed 31 of 40 calls in 3 files.",
    );
    expect(aloudAtEnd("p1", "precise", "done", { confirmed: 31 })).toBe("");
    expect(aloudAtEnd("p1", "precise", "cancelled")).toBe("Checking Python calls: stopped"); // no result to show
    expect(within(inspector).getByRole("button", { name: "Check Python calls with Jedi" })).toBeTruthy();
  });

  it("says why the Jedi check could not start", async () => {
    const user = userEvent.setup();
    setup({ precise: true, preciseStatus: 403 });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Jedi" }));
    expect((await within(inspector).findByRole("alert")).textContent).toMatch(/Could not start the Jedi check/);
  });

  it("says why the Jedi check failed, in the job's own words", async () => {
    const user = userEvent.setup();
    setup({ precise: true, preciseFails: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Jedi" }));
    expect((await within(inspector).findByRole("alert", {}, { timeout: 3000 })).textContent).toBe(
      "The Jedi check failed: the workspace is no longer trusted. See Jobs for its result.",
    );
    // Retry starts the failed job again and follows the new one.
    await user.click(within(inspector).getByRole("button", { name: "Retry the Jedi check" }));
    expect(await within(inspector).findByText(/31 of 40 calls/, {}, { timeout: 3000 })).toBeTruthy();
    expect(within(inspector).queryByRole("alert")).toBeNull();
    expect(within(inspector).queryByRole("button", { name: "Retry the Jedi check" })).toBeNull();
  });
});

describe("Pyright check", () => {
  it("runs beside the Jedi check and reports what it confirmed", async () => {
    const user = userEvent.setup();
    const requests = setup({ pyright: "ok" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Pyright" }));
    expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/ws/w1/precise/pyright"))).toBe(true);
    expect((await within(inspector).findByRole("status", {}, { timeout: 3000 })).textContent).toBe(
      "Pyright confirmed 36 of 40 calls in 3 files; 2 calls it could not confirm are hidden unless Show calls that are not confirmed is on.",
    );
  });

  it("says what a check that was stopped had confirmed", async () => {
    const user = userEvent.setup();
    setup({ pyright: "stopped" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Pyright" }));
    expect((await within(inspector).findByRole("status", {}, { timeout: 3000 })).textContent).toBe(
      "The check was stopped. Pyright confirmed 7 of 9 calls in 1 file.",
    );
  });

  it("shows how to trust the folder when it is not trusted", async () => {
    const user = userEvent.setup();
    setup({ pyright: "untrusted" });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Pyright" }));
    expect(await within(inspector).findByText("codeithax trust /src/shapes")).toBeTruthy();
    expect(within(inspector).queryByRole("button", { name: /Retry/ })).toBeNull();
    expect(within(inspector).getByText(/^Pyright reads the project's settings, which can run its code/)).toBeTruthy();
  });

  it("says why Jedi needs trust, which is not Pyright's reason", async () => {
    const user = userEvent.setup();
    setup({ precise: true, preciseUntrusted: true });
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    await user.click(await within(inspector).findByRole("button", { name: "Check Python calls with Jedi" }));
    expect(await within(inspector).findByText(/^Jedi can load compiled code from this project/)).toBeTruthy();
    expect(within(inspector).queryByText(/settings/)).toBeNull();
  });
});

describe("Check words", () => {
  it("names calls and reads confirmed and calls disputed, and falls back when counts are missing", () => {
    expect(checkWords("Jedi", { confirmed: 31, calls: 40, files: 3 })).toBe(
      "Jedi confirmed 31 of 40 calls in 3 files.",
    );
    expect(checkWords("Jedi", { confirmed: 31, calls: 40, confirmed_reads: 5, reads: 8, files: 3, disputed: 2 })).toBe(
      "Jedi confirmed 31 of 40 calls and 5 of 8 reads in 3 files; 2 calls it could not confirm are hidden unless Show calls that are not confirmed is on.",
    );
    expect(checkWords("Jedi", { confirmed: 1, calls: 1, reads: 0, confirmed_reads: 0, files: 1, disputed: 1 })).toBe(
      "Jedi confirmed 1 of 1 calls in 1 file; 1 call it could not confirm is hidden unless Show calls that are not confirmed is on.",
    );
    expect(
      checkWords("Jedi", {
        confirmed: 4210,
        calls: 5120,
        confirmed_reads: 1005,
        reads: 1200,
        files: 3,
        disputed: 1001,
      }),
    ).toBe(
      "Jedi confirmed 4,210 of 5,120 calls and 1,005 of 1,200 reads in 3 files; 1,001 calls it could not confirm are hidden unless Show calls that are not confirmed is on.",
    );
    expect(checkWords("Pyright", { confirmed: 4, calls: 5, files: 2, cancelled: true })).toBe(
      "The check was stopped. Pyright confirmed 4 of 5 calls in 2 files.",
    );
    expect(checkWords("Jedi", { files: 3 })).toBe("The Jedi check finished.");
    // Files the Jedi worker did not check are said, after any disputed calls.
    expect(checkWords("Jedi", { confirmed: 4, calls: 5, files: 2, skipped: 3 })).toBe(
      "Jedi confirmed 4 of 5 calls in 2 files; 3 files were not checked.",
    );
    expect(checkWords("Jedi", { confirmed: 4, calls: 5, files: 2, disputed: 1, skipped: 1 })).toBe(
      "Jedi confirmed 4 of 5 calls in 2 files; 1 call it could not confirm is hidden unless Show calls that are not confirmed is on; 1 file was not checked.",
    );
  });
});
