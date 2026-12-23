import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { applyEvent } from "@codeithax/ui-core/live.ts";
import { useSaid } from "@codeithax/ui-core/said.ts";
import { useJobRun } from "@codeithax/ui-core/views/jobs.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

it("reads again what an ended job changed in its own workspace, and leaves the others alone", async () => {
  const fetch = (async () =>
    new Response(JSON.stringify({ id: "j1", state: "done" }), {
      status: 200,
      headers: { "content-type": "application/json" },
    })) as unknown as typeof globalThis.fetch;
  const client = new QueryClient();
  for (const ws of ["w1", "w2"]) client.setQueryData(["history", ws, "x"], {});
  const { result } = renderHook(
    () => useJobRun("w1", () => Promise.resolve({ job_id: "j1" }), "history read", ["history"]),
    {
      wrapper: ({ children }) => (
        <ApiContext.Provider value={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}>
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        </ApiContext.Provider>
      ),
    },
  );
  act(() => result.current.run());
  await waitFor(() => expect(result.current.job?.state).toBe("done"));
  expect(client.getQueryState(["history", "w1", "x"])?.isInvalidated).toBe(true);
  expect(client.getQueryState(["history", "w2", "x"])?.isInvalidated).toBe(false);
});

it("leaves an end to the view that shows it, also when the job ends before its start is answered (NFR-11)", async () => {
  let state = "failed";
  const fetch = (async () =>
    new Response(JSON.stringify({ state, result: { error: "no server" } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    })) as unknown as typeof globalThis.fetch;
  const client = new QueryClient();
  let answer: (job: { job_id: string }) => void = () => {};
  const { result, unmount } = renderHook(
    () => useJobRun("w1", () => new Promise((go) => (answer = go)), "language server check"),
    {
      wrapper: ({ children }) => (
        <ApiContext.Provider value={createApiClient({ baseUrl: "http://127.0.0.1:1", fetch })}>
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        </ApiContext.Provider>
      ),
    },
  );
  const fails = (id: string) => {
    for (const type of ["job.created", "job.failed"])
      applyEvent(client, { seq: 1, type, workspace: "w1", at: "", data: { id, type: "lsp", started_by: "user" } });
  };
  const words = () => useSaid.getState().words;
  useSaid.setState({ words: "", count: 0 });
  act(() => result.current.run());
  await waitFor(() => expect(result.current.running).toBe(true));
  act(() => fails("q1"));
  answer({ job_id: "q1" });
  await waitFor(() => expect(result.current.error).toContain("no server"));
  expect(words()).toBe(""); // the view's alert says it
  // Another job's end that came meanwhile is held, not lost.
  act(() => result.current.run());
  await waitFor(() => expect(result.current.running).toBe(true));
  act(() => fails("other"));
  expect(words()).toBe("");
  answer({ job_id: "q1" });
  await waitFor(() => expect(words()).toBe("Checking calls with a language server: failed"));
  // The view went while its job ran: nothing shows the end any more.
  state = "running";
  act(() => result.current.run());
  await waitFor(() => expect(result.current.id).toBeUndefined());
  answer({ job_id: "q2" });
  await waitFor(() => expect(result.current.id).toBe("q2"));
  unmount();
  useSaid.setState({ words: "", count: 0 });
  act(() => fails("q2"));
  expect(words()).toBe("Checking calls with a language server: failed");
});
