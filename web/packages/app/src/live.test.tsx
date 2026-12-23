import { createApiClient, type SocketLike } from "@codeithax/api-client";
import { applyEvent, useLive } from "@codeithax/ui-core/live.ts";
import { QueryClient, QueryClientProvider, type QueryKey } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App.tsx";
import { aloud } from "./aloud.ts";

class FakeSocket implements SocketLike {
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  send(data: string) {
    this.sent.push(data);
  }
  close() {}
  emit(msg: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(msg) }));
  }
}

function setup(jobs: unknown[] = [], gate?: () => Promise<void>, jobsStatus: () => number = () => 200) {
  const requests: URL[] = [];
  const sockets: FakeSocket[] = [];
  const fetch = (async (req: Request) => {
    const url = new URL(req.url);
    requests.push(url);
    if (url.pathname === "/api/v1/ws/w1/jobs" && gate) await gate();
    const body = (() => {
      switch (url.pathname) {
        case "/api/v1/hello":
          return { version: "0.1.0" };
        case "/api/v1/ws":
          return [{ id: "w1", name: "shapes", root: "/src/shapes", watch: "watching" }];
        case "/api/v1/ws/w1/jobs":
          return jobs;
        case "/api/v1/ws/w1/files":
          return { counts: { fresh: 1, stale: 0, failed: 0, skipped: 0 }, items: [] };
        default:
          return { items: [] };
      }
    })();
    const status = url.pathname === "/api/v1/ws/w1/jobs" ? jobsStatus() : 200;
    return new Response(JSON.stringify(status === 200 ? body : { detail: "busy" }), {
      status,
      headers: { "content-type": "application/json" },
    });
  }) as unknown as typeof globalThis.fetch;
  const connect = () => {
    const s = new FakeSocket();
    sockets.push(s);
    queueMicrotask(() => {
      s.onopen?.();
      s.emit({ type: "hello", seq: 1 });
    });
    return s;
  };
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App
        api={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}
        history={createMemoryHistory({ initialEntries: ["/index-status"] })}
        events={connect}
      />
    </QueryClientProvider>,
  );
  return { requests, sockets };
}

afterEach(() => {
  cleanup();
  useLive.setState({ status: "connecting", watch: {}, jobs: {} });
});

describe("live updates", () => {
  it("shows the watcher state from the workspace, then from watch.state events", async () => {
    const { sockets } = setup();
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(footer.textContent).toContain("Watching for changes"));
    await waitFor(() => expect(sockets).toHaveLength(1));
    sockets[0]?.emit({
      seq: 2,
      type: "watch.state",
      workspace: "w1",
      data: { state: "stopped", reason: "too many files" },
    });
    expect(footer.textContent).toContain("Not watching: saved files are not re-indexed (too many files)");
  });

  it("shows a system index job's progress until it ends, then refreshes the files", async () => {
    const { sockets, requests } = setup();
    await screen.findByText("Server 0.1.0");
    await waitFor(() => expect(sockets).toHaveLength(1));
    const s = sockets[0] as FakeSocket;
    s.emit({ seq: 2, type: "job.created", workspace: "w1", data: { id: "j1", type: "index", started_by: "system" } });
    s.emit({ seq: 3, type: "job.progress", workspace: "w1", data: { id: "j1", progress: 0.42 } });
    expect(screen.getAllByText(/Indexing 42% because files changed/).length).toBeGreaterThan(0);
    const before = requests.filter((u) => u.pathname.endsWith("/files")).length;
    s.emit({ seq: 4, type: "job.done", workspace: "w1", data: { id: "j1", type: "index" } });
    expect(screen.queryByText(/Indexing 42%/)).toBeNull();
    await waitFor(() => expect(requests.filter((u) => u.pathname.endsWith("/files")).length).toBeGreaterThan(before));
  });

  it("refetches what an index.updated event touched, and says when the stream drops", async () => {
    const { sockets, requests } = setup();
    await screen.findByText("Server 0.1.0");
    await waitFor(() => expect(sockets).toHaveLength(1));
    const s = sockets[0] as FakeSocket;
    const before = requests.filter((u) => u.pathname.endsWith("/files")).length;
    s.emit({ seq: 2, type: "index.updated", workspace: "w1", data: { paths: ["app/area.py"] } });
    await waitFor(() => expect(requests.filter((u) => u.pathname.endsWith("/files")).length).toBeGreaterThan(before));
    act(() => s.onclose?.());
    expect(await screen.findByText("Reconnecting to the server")).toBeTruthy();
  });

  it("ignores watcher and job events from other workspaces", async () => {
    const { sockets } = setup();
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(sockets).toHaveLength(1));
    const s = sockets[0] as FakeSocket;
    s.emit({ seq: 2, type: "watch.state", workspace: "w2", data: { state: "stopped", reason: "elsewhere" } });
    s.emit({ seq: 3, type: "job.created", workspace: "w2", data: { id: "j9", type: "index", started_by: "system" } });
    expect(footer.textContent).toContain("Watching for changes");
    expect(footer.textContent).not.toContain("Indexing");
  });

  it("says aloud how the person's own job ended here, not one in another workspace (NFR-11)", async () => {
    const { sockets } = setup();
    await screen.findByText("Server 0.1.0");
    await screen.findByRole("navigation", { name: "Location" });
    await waitFor(() => expect(sockets).toHaveLength(1));
    await waitFor(() => expect(screen.getByText(/Watching for changes/, { selector: "footer *" })).toBeTruthy());
    const run = (workspace: string, id: string) => {
      const job = { id, type: "tests.run", started_by: "user" };
      sockets[0]?.emit({ seq: 2, type: "job.created", workspace, data: job });
      sockets[0]?.emit({ seq: 3, type: "job.failed", workspace, data: job });
    };
    run("w2", "o1");
    expect(aloud()).toBe("");
    run("w1", "o2");
    expect(aloud()).toBe("Running tests: failed");
  });

  it("loads running jobs on connect and drops stale state on resync", async () => {
    const { sockets } = setup([
      { id: "j1", type: "index", state: "running", progress: 0.1, detail: null, started_by: "user" },
      { id: "j0", type: "index", state: "done", progress: 1, detail: null, started_by: "user" },
    ]);
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(footer.textContent).toContain("Indexing 10%"));
    expect(footer.textContent).not.toContain("Reconnecting"); // first connect is not a reconnect
    const s = sockets[0] as FakeSocket;
    s.emit({ seq: 2, type: "watch.state", workspace: "w1", data: { state: "polling" } });
    expect(footer.textContent).toContain("Checking for changes every second");
    s.emit({ type: "resync", seq: 90 });
    await waitFor(() => expect(footer.textContent).toContain("Watching for changes"));
  });

  it("asks for the job list when an event names a job it does not know, keeping the event's progress", async () => {
    const jobs: unknown[] = [];
    const { sockets, requests } = setup(jobs);
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(requests.some((u) => u.pathname.endsWith("/jobs"))).toBe(true));
    jobs.push({ id: "p7", type: "precise", state: "running", progress: 0.2, detail: null, started_by: "system" });
    (sockets[0] as FakeSocket).emit({
      seq: 2,
      type: "job.progress",
      workspace: "w1",
      data: { id: "p7", progress: 0.3 },
    });
    await waitFor(() => expect(footer.textContent).toContain("Checking calls with Jedi 30% after indexing"));
  });

  it("does not bring back a job that ended while the job list was loading", async () => {
    let release = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    const { sockets, requests } = setup(
      [
        { id: "j1", type: "index", state: "running", progress: 0.1, detail: null, started_by: "user" },
        { id: "p2", type: "precise", state: "running", progress: 0.5, detail: null, started_by: "user" },
      ],
      () => held,
    );
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(requests.some((u) => u.pathname.endsWith("/jobs"))).toBe(true));
    (sockets[0] as FakeSocket).emit({ seq: 2, type: "job.done", workspace: "w1", data: { id: "j1", type: "index" } });
    await act(async () => {
      release();
      await held;
    });
    // The other job in the same list shows once the list is applied; only then is j1's absence meaningful.
    await waitFor(() => expect(footer.textContent).toContain("Checking calls with Jedi 50%"));
    expect(footer.textContent).not.toContain("Indexing");
  });

  it("asks again for a job it does not know after the job list failed to load", async () => {
    const jobs: unknown[] = [];
    let status = 200;
    const { sockets, requests } = setup(jobs, undefined, () => status);
    const footer = (await screen.findByText("Server 0.1.0")).closest("footer") as HTMLElement;
    await waitFor(() => expect(requests.some((u) => u.pathname.endsWith("/jobs"))).toBe(true));
    const loads = () => requests.filter((u) => u.pathname.endsWith("/jobs")).length;
    status = 503;
    const before = loads();
    const s = sockets[0] as FakeSocket;
    s.emit({ seq: 2, type: "job.progress", workspace: "w1", data: { id: "p7", progress: 0.3 } });
    await waitFor(() => expect(loads()).toBe(before + 1));
    await waitFor(() => expect(useLive.getState().jobs.p7).toBeUndefined());
    status = 200;
    jobs.push({ id: "p7", type: "precise", state: "running", progress: 0.3, detail: null, started_by: "system" });
    s.emit({ seq: 3, type: "job.progress", workspace: "w1", data: { id: "p7", progress: 0.4 } });
    await waitFor(() => expect(footer.textContent).toContain("Checking calls with Jedi 40%"));
  });
});

describe("job end", () => {
  it("marks the files, tests and every test-link query stale, and only when the job ends", () => {
    const client = new QueryClient();
    const keys: QueryKey[] = [
      ["files", "w1"],
      ["tests", "w1"],
      ["test-status", "w1"],
      ["tests-for", "w1", "py:a.py:f"],
      ["test-links", "w1", "pytest:t.py::test_f"],
      ["test-coverage", "w1", "pytest:t.py::test_f"],
      ["test-gaps", "w1", ""],
      ["test-unreached", "w1", ""],
      ["test-map", "w1", ""],
      ["history", "w1", "py:a.py:f"],
      ["hotspots", "w1", "", 500],
      ["test-summary", "w1", ""],
      ["tests-flaky", "w1"],
      ["test-history", "w1", "pytest:t.py::test_f"],
      ["stats-trend", "w1"],
      ["stats-health", "w1", ""],
      ["flow-trace", "w1", "py:a.py:main", 3],
      ["impact", "w1", { symbol_id: "py:a.py:f" }, 3],
      ["error-suspects", "w1", "e1", 20],
      ["error-graph", "w1", "e1"],
      ["tests-count", "w1"],
    ];
    for (const k of keys) client.setQueryData(k, {});
    const stale = () => keys.map((k) => client.getQueryState(k)?.isInvalidated);
    applyEvent(client, {
      seq: 1,
      at: "2026-12-11T00:00:00Z",
      type: "job.progress",
      workspace: "w1",
      data: { id: "j1", type: "tests.run" },
    });
    expect(stale()).toEqual(keys.map(() => false));
    applyEvent(client, {
      seq: 2,
      at: "2026-12-11T00:00:00Z",
      type: "job.done",
      workspace: "w1",
      data: { id: "j1", type: "tests.run" },
    });
    expect(stale()).toEqual(keys.map(() => true));
  });

  it("reads the Overview's No test marks again when a tests job ends, and no other module graph (VIEW-07)", () => {
    const client = new QueryClient();
    const marked: QueryKey = ["modules", "w1", "", "file", false, "low", undefined, "untested"];
    const plain: QueryKey = ["modules", "w1", "", "file", false, "low", undefined, "none"];
    for (const k of [marked, plain]) client.setQueryData(k, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-22T00:00:00Z",
      type: "job.done",
      workspace: "w1",
      data: { id: "t1", type: "tests.discover" },
    });
    expect([marked, plain].map((k) => client.getQueryState(k)?.isInvalidated)).toEqual([true, false]);
  });

  it("reads every view of edges again when a precise check ends, wherever it was started (IDX-07)", () => {
    const client = new QueryClient();
    const edges: QueryKey[] = [
      ["symbol", "w1", "py:a.py:f", false],
      ["references", "w1", "py:a.py:f"],
      ["calls", "w1", "py:a.py:f", "out", 2],
      ["focus", "w1", "py:a.py:f", 1],
      ["modules", "w1", "", "file"],
    ];
    const other: QueryKey = ["focus", "w2", "py:a.py:f", 1];
    const summaries: QueryKey = ["summaries", "w1", "draft"];
    for (const k of [...edges, other, summaries]) client.setQueryData(k, {});
    const stale = (k: QueryKey) => client.getQueryState(k)?.isInvalidated;
    const ev = (seq: number, type: string, data: Record<string, unknown>) =>
      applyEvent(client, { seq, at: "2026-12-13T00:00:00Z", type, workspace: "w1", data });
    // A tests run ending leaves edges alone.
    ev(1, "job.done", { id: "t1", type: "tests.run" });
    expect(edges.map(stale)).toEqual(edges.map(() => false));
    // The lsp job's end names only its id: its type is known from when it started.
    ev(2, "job.created", { id: "l1", type: "lsp", started_by: "user" });
    expect(useLive.getState().jobs.l1 && edges.map(stale)).toEqual(edges.map(() => false));
    ev(3, "job.done", { id: "l1" });
    expect(edges.map(stale)).toEqual(edges.map(() => true));
    expect(stale(other)).toBe(false);
    expect(stale(summaries)).toBe(false);
    // Jedi and SCIP checks change edges too, each named on its end event.
    for (const [seq, type] of [
      [5, "precise"],
      [6, "scip"],
      [7, "pyright"],
    ] as const) {
      for (const k of edges) client.setQueryData(k, {});
      expect(edges.map(stale)).toEqual(edges.map(() => false));
      ev(seq, "job.done", { id: `${type}1`, type });
      expect(edges.map(stale)).toEqual(edges.map(() => true));
    }
    ev(4, "job.done", { id: "s1", type: "summary" });
    expect(stale(summaries)).toBe(true);
  });

  it("reads an error's suggested causes again when an explanation ends or a batch comes in (TRACE-06)", () => {
    const client = new QueryClient();
    const e1: QueryKey = ["error-hypotheses", "w1", "e1"];
    const e2: QueryKey = ["error-hypotheses", "w1", "e2"];
    for (const k of [e1, e2]) client.setQueryData(k, {});
    const stale = (k: QueryKey) => client.getQueryState(k)?.isInvalidated;
    applyEvent(client, {
      seq: 1,
      at: "2026-12-13T00:00:00Z",
      type: "error.explained",
      workspace: "w1",
      data: { error: "e1", batch: "b1" },
    });
    expect([stale(e1), stale(e2)]).toEqual([true, false]);
    applyEvent(client, {
      seq: 2,
      at: "2026-12-13T00:00:00Z",
      type: "job.cancelled",
      workspace: "w1",
      data: { id: "x1", type: "explain" },
    });
    expect(stale(e2)).toBe(true);
    // A check's verdict, from here or an agent (ADR-77).
    for (const k of [e1, e2]) client.setQueryData(k, {});
    applyEvent(client, {
      seq: 3,
      at: "2026-12-13T00:00:00Z",
      type: "hypothesis.checked",
      workspace: "w1",
      data: { error: "e2", hypothesis: "h1", verdict: "confirmed" },
    });
    expect([stale(e1), stale(e2)]).toEqual([false, true]);
  });

  it("reads a symbol's suggested call targets again when the model answers (TRACE-09)", () => {
    const client = new QueryClient();
    const a: QueryKey = ["call-suggestions", "w1", "py:a.py:f"];
    const b: QueryKey = ["call-suggestions", "w1", "py:a.py:g"];
    const edges: QueryKey = ["symbol", "w1", "py:a.py:f", false];
    for (const k of [a, b, edges]) client.setQueryData(k, {});
    const stale = (k: QueryKey) => client.getQueryState(k)?.isInvalidated;
    applyEvent(client, {
      seq: 1,
      at: "2026-12-13T00:00:00Z",
      type: "calls.suggested",
      workspace: "w1",
      data: { symbol: "py:a.py:f", batch: "b1" },
    });
    // Suggestions change no edge.
    expect([stale(a), stale(b), stale(edges)]).toEqual([true, false, false]);
    applyEvent(client, {
      seq: 2,
      at: "2026-12-13T00:00:00Z",
      type: "job.done",
      workspace: "w1",
      data: { id: "s1", type: "suggest_calls" },
    });
    expect([stale(b), stale(edges)]).toEqual([true, false]);
  });
});

describe("test results", () => {
  it("patches the Tests list's row and leaves other queries under its key alone", () => {
    const client = new QueryClient();
    const row = { id: "t1", last_status: null, last_duration_ms: null, last_run_at: null, last_message: "old" };
    client.setQueryData(["tests", "w1"], [row]);
    client.setQueryData(["tests", "w1", "other"], 412);
    expect(() =>
      applyEvent(client, {
        seq: 1,
        at: "2026-12-11T00:00:00Z",
        type: "tests.result",
        workspace: "w1",
        data: { test_id: "t1", status: "passed", duration_ms: 4 },
      }),
    ).not.toThrow();
    expect(client.getQueryData<(typeof row)[]>(["tests", "w1"])?.[0]).toMatchObject({
      last_status: "passed",
      last_duration_ms: 4,
      last_message: null,
    });
    expect(client.getQueryData(["tests", "w1", "other"])).toBe(412);
  });
});

describe("error traced", () => {
  it("reads the errors list and that error again (TRACE-10)", () => {
    const client = new QueryClient();
    const keys: QueryKey[] = [
      ["errors", "w1"],
      ["error", "w1", "e1"],
      ["error", "w1", "e2"],
      ["error-suspects", "w1", "e1", 20],
      ["error-graph", "w1", "e1"],
    ];
    for (const k of keys) client.setQueryData(k, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-11T00:00:00Z",
      type: "error.traced",
      workspace: "w1",
      data: { error: "e1", repeated: true },
    });
    expect(keys.map((k) => client.getQueryState(k)?.isInvalidated)).toEqual([true, true, false, true, true]);
  });
});

describe("index pass", () => {
  it("marks the project stats, trend, health and test stats stale, since a pass may take a snapshot", () => {
    const client = new QueryClient();
    const keys: QueryKey[] = [
      ["start-here", "w1", ""],
      ["symbol-docs", "w1", "py:a.py:f"],
      ["stats", "w1", "folder", true, false],
      ["stats-trend", "w1"],
      ["stats-health", "w1", ""],
      ["test-summary", "w1", "", "framework"],
      ["notes", "w1", { id: "py:a.py:f" }],
      // Clusters are computed again from the new index (ADPT-01).
      ["clusters", "w1"],
      // Bookmarks may follow their code or lose it in a pass (ADPT-08).
      ["bookmarks", "w1", {}],
      // The Workspaces inspector's counts and index time.
      ["workspace", "w1"],
      // A symbol's inner blocks are read from its file now (ADR-49).
      ["symbol-blocks", "w1", "py:a.py:f"],
      // What a change affects is worked out from the index (ADPT-03).
      ["impact", "w1", { diff: "x" }, 3],
      // Uncommitted changes and symbol diffs are read from the files again (ADR-54).
      ["uncommitted", "w1", ""],
      ["symbol-diff", "w1", "py:a.py:f", "HEAD"],
      ["graph-changes", "w1", "HEAD", "", ""],
      ["hotspots", "w1", "", 500],
      // Suspects are ranked from the index (TRACE-05).
      ["error-suspects", "w1", "e1", 20],
      ["error-graph", "w1", "e1"],
    ];
    // An error's line, the editor's link and suggested callers follow the code as it moves.
    keys.push(["error-line", "w1", "a.py", 3], ["editor", "w1", "py:a.py:f"], ["call-suggestions", "w1", "py:a.py:f"]);
    keys.push(["views", "w1"]); // a pull brings saved views with the code
    // Edges too: with no precise check after the pass, nothing else would read them again.
    keys.push(["modules", "w1", "", "folder"], ["focus", "w1", "py:a.py:f"], ["references", "w1", "py:a.py:f"]);
    for (const k of keys) client.setQueryData(k, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-11T00:00:00Z",
      type: "index.updated",
      workspace: "w1",
      data: { paths: ["a.py"] },
    });
    expect(keys.map((k) => client.getQueryState(k)?.isInvalidated)).toEqual(keys.map(() => true));
  });
});

describe("note events", () => {
  it("marks the workspace's notes stale when a note moves, comes from a file or is deleted there", () => {
    for (const type of ["note.anchor_changed", "note.updated", "note.deleted"]) {
      const client = new QueryClient();
      const mine: QueryKey = ["notes", "w1", { status: "open" }];
      const other: QueryKey = ["notes", "w2", {}];
      client.setQueryData(mine, {});
      client.setQueryData(other, {});
      applyEvent(client, { seq: 1, at: "2026-12-11T00:00:00Z", type, workspace: "w1", data: { notes: ["n1"] } });
      expect([client.getQueryState(mine)?.isInvalidated, client.getQueryState(other)?.isInvalidated]).toEqual([
        true,
        false,
      ]);
    }
  });
});

describe("node style events", () => {
  it("marks the workspace's node styles stale when one changes (ADPT-07)", () => {
    const client = new QueryClient();
    const mine: QueryKey = ["node-styles", "w1"];
    const other: QueryKey = ["node-styles", "w2"];
    client.setQueryData(mine, {});
    client.setQueryData(other, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-11T00:00:00Z",
      type: "node_style.changed",
      workspace: "w1",
      data: { symbols: ["py:a.py:f"] },
    });
    expect([client.getQueryState(mine)?.isInvalidated, client.getQueryState(other)?.isInvalidated]).toEqual([
      true,
      false,
    ]);
  });
});

describe("saved view events", () => {
  it("marks the workspace's saved views stale when another window saves or deletes one (VIEW-09)", () => {
    const client = new QueryClient();
    const [mine, other]: [QueryKey, QueryKey] = [
      ["views", "w1"],
      ["views", "w2"],
    ];
    client.setQueryData(mine, { items: [], skipped: 0 });
    client.setQueryData(other, { items: [], skipped: 0 });
    applyEvent(client, {
      seq: 1,
      at: "2026-12-22T00:00:00Z",
      type: "view.changed",
      workspace: "w1",
      data: { view: "mine" },
    });
    expect([client.getQueryState(mine)?.isInvalidated, client.getQueryState(other)?.isInvalidated]).toEqual([
      true,
      false,
    ]);
  });
});

describe("folder rule events", () => {
  it("reads the workspace's health again when a rule is added or deleted (STATS-10)", () => {
    const client = new QueryClient();
    const [mine, other]: [QueryKey, QueryKey] = [
      ["stats-health", "w1", "app"],
      ["stats-health", "w2", ""],
    ];
    client.setQueryData(mine, {});
    client.setQueryData(other, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-23T00:00:00Z",
      type: "rules.changed",
      workspace: "w1",
      data: { rule: "r1" },
    });
    expect([client.getQueryState(mine)?.isInvalidated, client.getQueryState(other)?.isInvalidated]).toEqual([
      true,
      false,
    ]);
  });
});

describe("bookmark events", () => {
  it("marks the workspace's bookmarks stale when one follows its code or loses it (ADPT-08)", () => {
    const client = new QueryClient();
    const mine: QueryKey = ["bookmarks", "w1", { category: "Docs" }];
    const other: QueryKey = ["bookmarks", "w2", {}];
    client.setQueryData(mine, {});
    client.setQueryData(other, {});
    applyEvent(client, {
      seq: 1,
      at: "2026-12-11T00:00:00Z",
      type: "bookmark.anchor_changed",
      workspace: "w1",
      data: { bookmarks: ["b1"] },
    });
    expect([client.getQueryState(mine)?.isInvalidated, client.getQueryState(other)?.isInvalidated]).toEqual([
      true,
      false,
    ]);
  });
});
