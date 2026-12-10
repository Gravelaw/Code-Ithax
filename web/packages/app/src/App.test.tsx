import { createApiClient } from "@codeithax/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App.tsx";

function renderWith(status: number, body: unknown) {
  const fetch = (async () =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    })) as unknown as typeof globalThis.fetch;
  const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={api} />
    </QueryClientProvider>,
  );
}

describe("App", () => {
  it("shows the server version", async () => {
    renderWith(200, { version: "0.1.0", api_version: 1 });
    expect(await screen.findByText("Server 0.1.0 is running.")).toBeTruthy();
  });

  it("explains how to sign in on 401", async () => {
    renderWith(401, { title: "Unauthorized", status: 401 });
    expect(await screen.findByText(/Not signed in/)).toBeTruthy();
  });
});
