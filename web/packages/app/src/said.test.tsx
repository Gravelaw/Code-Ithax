import { applyEvent, endWords, polledJob, useLive } from "@codeithax/ui-core/live.ts";
import { useSaid } from "@codeithax/ui-core/said.ts";
import { Announcer, said } from "@codeithax/ui-core/views/Announcer.tsx";
import { QueryClient, QueryClientProvider, useMutation } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

afterEach(() => {
  cleanup();
  useSaid.setState({ words: "", count: 0 });
  useLive.setState({ jobs: {} });
});

function Buttons() {
  const add = useMutation({ meta: said("Note added"), mutationFn: async () => 1 });
  const trace = useMutation({
    meta: said((e: { type: string }) => `Traced: ${e.type}`),
    mutationFn: async () => ({ type: "KeyError" }),
  });
  const fails = useMutation({ meta: said("Never said"), mutationFn: async () => Promise.reject(new Error("no")) });
  const quiet = useMutation({ mutationFn: async () => 1 });
  return [add, trace, fails, quiet].map((m, i) => (
    // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list
    <button key={i} type="button" data-state={m.status} onClick={() => m.mutate()}>
      {["add", "trace", "fails", "quiet"][i]}
    </button>
  ));
}

describe("what is said aloud when something is done (NFR-11, WCAG 4.1.3)", () => {
  const status = () => screen.getByRole("status");
  const show = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Announcer />
        <Buttons />
      </QueryClientProvider>,
    );
  const press = async (name: string, ends: string) => {
    act(() => screen.getByRole("button", { name }).click());
    await waitFor(() => expect(screen.getByRole("button", { name }).dataset.state).toBe(ends));
  };

  it("says what a change's meta holds, from the answer too, and nothing for a failure or a quiet change", async () => {
    show();
    expect(status().textContent).toBe("");
    await press("fails", "error");
    await press("quiet", "success");
    expect(status().textContent).toBe("");
    await press("trace", "success");
    expect(status().textContent).toBe("Traced: KeyError");
    await press("add", "success");
    const first = status().firstElementChild;
    expect(first?.textContent).toBe("Note added");
    act(() => screen.getByRole("button", { name: "add" }).click());
    await waitFor(() => expect(status().firstElementChild).not.toBe(first)); // said again, not left as it was
    expect(status().textContent).toBe("Note added");
  });

  it("says how a job the person started ended, and not the server's own, an agent's or one it does not know the starter of", () => {
    show();
    const client = new QueryClient();
    const job = (type: string, id: string, data: object = {}) =>
      act(() => applyEvent(client, { seq: 1, type, workspace: "w1", ts: "", data: { id, ...data } } as never));
    job("job.done", "j0", { type: "tests.run" });
    job("job.created", "j1", { type: "index", started_by: "system" });
    job("job.done", "j1", { type: "index" });
    // An agent's run is not the person's, and a job first seen as it starts does not say whose it is.
    job("job.created", "a1", { type: "tests.run", started_by: "agent" });
    job("job.done", "a1", { type: "tests.run" });
    job("job.started", "s1", { type: "tests.run" });
    job("job.done", "s1", { type: "tests.run" });
    expect(status().textContent).toBe("");
    job("job.created", "j2", { type: "tests.run", started_by: "user" });
    job("job.done", "j2", { type: "tests.run", result: { counts: { passed: 1204, failed: 2, skipped: 0, error: 1 } } });
    expect(status().textContent).toBe("Running tests: finished, 1,204 passed, 2 failed, 1 with an error");
  });

  it("says an end once when it came by poll and the event stream, back again, replays it", () => {
    show();
    const client = new QueryClient();
    useLive.setState({ status: "reconnecting" });
    act(() => polledJob(client, "w1", "p1", { type: "tests.run", state: "running" }));
    act(() => polledJob(client, "w1", "p1", { type: "tests.run", state: "done" }));
    expect(status().textContent).toBe("Running tests: finished");
    useLive.setState({ status: "live" });
    for (const type of ["job.created", "job.done"])
      act(() =>
        applyEvent(client, {
          seq: 1,
          at: "",
          type,
          workspace: "w1",
          data: { id: "p1", type: "tests.run", started_by: "user" },
        }),
      );
    expect(useSaid.getState().count).toBe(1);
    useLive.setState({ status: "connecting" });
  });

  it("has words for each end", () => {
    expect(endWords("tests.discover", "job.done", { counts: { passed: 1 } })).toBe("Finding tests: finished");
    expect(endWords("blocks.run", "job.done")).toBe("Running the code: finished");
    expect(endWords("tests.run", "job.failed")).toBe("Running tests: failed");
    expect(endWords("explain", "job.cancelled", null)).toBe("Explaining an error: stopped");
  });
});
