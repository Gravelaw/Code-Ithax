import { createApiClient, type SocketLike } from "@codeithax/api-client";
import { useLive } from "@codeithax/ui-core/live.ts";
import { type JobRow, jobName, took } from "@codeithax/ui-core/views/Jobs.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App.tsx";

class FakeSocket implements SocketLike {
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  send() {}
  close() {}
  emit(msg: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(msg) }));
  }
}

const job = (id: string, type: string, state: string, more: Partial<JobRow> = {}): JobRow => ({
  id,
  type,
  state,
  progress: state === "done" ? 1 : 0,
  detail: null,
  started_by: "user",
  created_at: "2026-12-12T09:00:00Z",
  finished_at: state === "running" || state === "queued" ? null : "2026-12-12T09:00:02.500Z",
  result: null,
  attempt: 1,
  ...more,
});

const JOBS: JobRow[] = [
  job("r1", "index", "running", { progress: 0.4, detail: "120 of 300 files" }),
  job("f1", "tests.run", "failed", { result: { error: "pytest crashed", counts: { passed: 3 } } }),
  job("c1", "blocks.run", "cancelled", { result: { retried_by: "c2" } }),
  job("d1", "history.walk", "done", { result: { commits: 40 }, attempt: 2 }),
];

/** The app on /jobs with one workspace; `retry` is the status POST /jobs/f1/retry answers. */
function setup(path = "/jobs", retry = 200, stop = 200) {
  const posts: string[] = [];
  let list = [...JOBS];
  const sockets: FakeSocket[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    if (req.method === "POST") posts.push(url.pathname);
    const [status, body] = (() => {
      const p = url.pathname;
      if (p === "/api/v1/hello") return [200, { version: "0.1.0" }];
      if (p === "/api/v1/ws") return [200, [{ id: "w1", name: "shapes", root: "/s", watch: "off" }]];
      if (p === "/api/v1/ws/w1/jobs") return [200, list];
      if (p === "/api/v1/ws/w1/jobs/r1/cancel" && stop !== 200) return [stop, { status: stop, detail: "store busy" }];
      if (p === "/api/v1/ws/w1/jobs/r1/cancel") {
        list = list.map((j) => (j.id === "r1" ? { ...j, state: "cancelled", finished_at: "2026-12-12T09:01:00Z" } : j));
        return [200, { cancelled: true }];
      }
      if (p === "/api/v1/ws/w1/jobs/f1/retry") {
        if (retry !== 200) return [retry, { status: retry, code: "conflict", detail: "already retried" }];
        list = [job("f2", "tests.run", "running", { attempt: 2 }), ...list];
        return [200, { job_id: "f2", retry_of: "f1" }];
      }
      if (p === "/api/v1/ws/w1/approvals") return [200, { items: [] }];
      return [200, { items: [], counts: { fresh: 0, stale: 0, failed: 0, skipped: 0 } }];
    })();
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const connect = () => {
    const s = new FakeSocket();
    sockets.push(s);
    queueMicrotask(() => s.onopen?.());
    return s;
  };
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })} history={history} events={connect} />
    </QueryClientProvider>,
  );
  return { posts, history, sockets };
}

afterEach(() => {
  cleanup();
  useLive.setState({ status: "connecting", watch: {}, jobs: {} });
});

describe("Jobs screen", () => {
  it("shows what runs with its progress and Stop, and the jobs that ended", async () => {
    const user = userEvent.setup();
    const { posts } = setup();
    const running = await screen.findByRole("region", { name: "Running jobs" });
    const bar = await within(running).findByRole("progressbar", { name: "Index progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("40");
    expect(within(running).getByText("120 of 300 files")).toBeTruthy();
    const table = screen.getByRole("table", { name: "Ended jobs" });
    const rows = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.textContent);
    expect(rows).toEqual([
      expect.stringMatching(/^Test run.*Failed.*user.*1.*2\.5 s$/),
      expect.stringMatching(/^Block run.*Cancelled/),
      expect.stringMatching(/^History read.*Done.*2/),
    ]);
    // Started times read as how long ago, with the full date and time on hover.
    const started = table.querySelector("time");
    expect(started?.textContent).toMatch(/ ago$/);
    expect(started?.getAttribute("dateTime")).toBe("2026-12-12T09:00:00Z");
    expect(started?.getAttribute("title")).toBeTruthy();
    await user.click(within(running).getByRole("button", { name: "Stop the index" }));
    await waitFor(() => expect(posts).toContain("/api/v1/ws/w1/jobs/r1/cancel"));
    expect(await within(running).findByText("Nothing is running.")).toBeTruthy();
  });

  it("says at once that a job could not be stopped (NFR-11)", async () => {
    const user = userEvent.setup();
    setup("/jobs", 200, 500);
    await user.click(await screen.findByRole("button", { name: "Stop the index" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Could not stop the job. store busy");
  });

  it("shows a failed job's error and result, retries it and opens the new job", async () => {
    const user = userEvent.setup();
    const { posts, history } = setup();
    await user.click(await screen.findByRole("button", { name: "Test run" }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    const details = within(inspector).getByRole("region", { name: "Job Test run" });
    expect(within(details).getByRole("alert").textContent).toBe("pytest crashed");
    // The rest of the result, as JSON; the error is said above, not again.
    const result = within(details).getByLabelText("Result").textContent ?? "";
    expect(JSON.parse(result)).toEqual({ counts: { passed: 3 } });
    await user.click(within(details).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(history.location.search).toBe("?job=f2"));
    expect(posts).toContain("/api/v1/ws/w1/jobs/f1/retry");
    expect(await within(inspector).findByText("2", { selector: "dd" })).toBeTruthy();
  });

  it("links a retried job to its retry and offers no second Retry; a refused retry says why", async () => {
    const user = userEvent.setup();
    setup("/jobs?job=c1", 409);
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    const details = await within(inspector).findByRole("region", { name: "Job Block run" });
    expect(within(details).getByText(/Retried as/).textContent).toBe("Retried as attempt 2.");
    expect(within(details).queryByRole("button", { name: "Retry" })).toBeNull();
    await user.click(
      within(screen.getByRole("table", { name: "Ended jobs" })).getByRole("button", { name: "Test run" }),
    );
    await user.click(await within(inspector).findByRole("button", { name: "Retry" }));
    expect(await within(inspector).findByText(/retried already, or a job of its kind is running/)).toBeTruthy();
  });

  it("says when the asked job is not among the 50 newest jobs, and links the running job from the status line", async () => {
    const user = userEvent.setup();
    const { history, sockets } = setup("/jobs?job=gone");
    const inspector = await screen.findByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText("This job is not among the 50 newest jobs.")).toBeTruthy();
    await waitFor(() => expect(sockets.length).toBeGreaterThan(0));
    sockets[0]?.emit({
      seq: 1,
      type: "job.progress",
      workspace: "w1",
      data: { id: "r1", type: "index", progress: 0.4 },
    });
    const status = await screen.findByRole("link", { name: /Indexing 40%/ });
    await user.click(status);
    expect(history.location.search).toBe("?job=r1");
    expect(await within(inspector).findByRole("region", { name: "Job Index" })).toBeTruthy();
  });

  it("names job types and how long a job took", () => {
    expect(jobName("tests.coverage")).toBe("Coverage run");
    expect(jobName("custom.thing")).toBe("custom.thing");
    expect(took({ created_at: "2026-12-12T09:00:00Z", finished_at: null })).toBe("");
    expect(took({ created_at: "2026-12-12T09:00:00Z", finished_at: "2026-12-12T09:00:00.250Z" })).toBe("250 ms");
    expect(took({ created_at: "2026-12-12T09:00:00Z", finished_at: "2026-12-12T09:02:05Z" })).toBe("2 min 5 s");
    expect(took({ created_at: "bad", finished_at: "2026-12-12T09:02:05Z" })).toBe("");
  });
});
