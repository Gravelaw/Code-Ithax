import { createApiClient } from "@codeithax/api-client";
import { applyTheme, useTheme } from "@codeithax/ui-core/theme.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "./App.tsx";

type Routes = Record<string, [number, unknown]>;

function renderApp(routes: Routes, path = "/") {
  const fetch = (async (req: Request) => {
    const [status, body] = routes[new URL(req.url).pathname] ?? [404, { status: 404 }];
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  }) as unknown as typeof globalThis.fetch;
  const api = createApiClient({ baseUrl: "http://127.0.0.1:1", fetch });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <App api={api} history={createMemoryHistory({ initialEntries: [path] })} />
    </QueryClientProvider>,
  );
}

const SERVER: Routes = {
  "/api/v1/hello": [200, { version: "0.1.0", api_version: "1.0" }],
  "/api/v1/ws": [200, [{ id: "w1", name: "billing", root: "/src/billing" }]],
};

afterEach(() => {
  cleanup();
  useTheme.getState().setChoice("system");
  localStorage.clear();
});

describe("shell", () => {
  it("opens on the Explorer with the three panes", async () => {
    renderApp(SERVER);
    expect(await screen.findByRole("heading", { name: "Explorer" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Screens" })).toBeTruthy();
    expect(screen.getByRole("complementary", { name: "Inspector" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Explorer" }).getAttribute("aria-current")).toBe("page");
    expect(await screen.findByText("billing")).toBeTruthy();
    expect(await screen.findByText("Server 0.1.0")).toBeTruthy();
  });

  it("serves deep links", async () => {
    renderApp(SERVER, "/index-status");
    expect(await screen.findByRole("heading", { name: "Index status" })).toBeTruthy();
  });

  it("says how to open a workspace when none is open", async () => {
    renderApp({ ...SERVER, "/api/v1/ws": [200, []] });
    expect(await screen.findByText(/No workspace open\. Run/)).toBeTruthy();
  });

  it("explains how to sign in on 401", async () => {
    renderApp({ "/api/v1/hello": [401, { title: "Unauthorized", status: 401 }] });
    expect(await screen.findByText(/Not signed in/)).toBeTruthy();
  });

  it("runs commands from the palette with the keyboard", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Command palette" });
    await user.keyboard("ink");
    expect(
      within(dialog)
        .getAllByRole("menuitem")
        .map((m) => m.textContent),
    ).toEqual(["Use the Ink theme (dark)"]);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(document.documentElement.dataset.theme).toBe("ink");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("navigates from the palette", async () => {
    const user = userEvent.setup();
    renderApp(SERVER);
    await screen.findByRole("heading", { name: "Explorer" });
    await user.click(screen.getByRole("button", { name: /Search symbols or run a command/ }));
    await user.keyboard("index status");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(await screen.findByRole("heading", { name: "Index status" })).toBeTruthy();
  });
});

describe("theme", () => {
  it("restores the saved choice on load", async () => {
    localStorage.setItem("codeithax.theme", JSON.stringify({ state: { choice: "paper" }, version: 0 }));
    await useTheme.persist.rehydrate();
    expect(useTheme.getState().choice).toBe("paper");
    expect(document.documentElement.dataset.theme).toBe("paper");
  });

  it("sets or clears data-theme", () => {
    const el = document.createElement("html");
    applyTheme("paper", el);
    expect(el.dataset.theme).toBe("paper");
    applyTheme("system", el);
    expect(el.dataset.theme).toBeUndefined();
  });
});
