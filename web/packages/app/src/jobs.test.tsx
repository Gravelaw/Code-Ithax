import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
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
