// @vitest-environment jsdom
import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { PanelRoot } from "@codeithax/ui-core/panel/PanelRoot.tsx";
import { makeRouteTree } from "@codeithax/ui-core/routes.tsx";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRouter, RouterProvider } from "@tanstack/react-router";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

afterEach(cleanup);
// jsdom runs no animations, which react-aria's sliding selection mark asks for.
Element.prototype.getAnimations ??= () => [];

// What the root's Follow cursor switch was last rendered with.
const seen: boolean[] = [];

function Root() {
  const [on, setOn] = useState(true);
  seen.push(on);
  return <PanelRoot following={on} onFollow={setOn} />;
}

describe("the panel's root", () => {
  it("switches screens from its strip and turns Follow cursor off and on", async () => {
    const user = userEvent.setup();
    // No server: every request fails, which the screens show as their own errors.
    const api = createApiClient({
      baseUrl: "http://x",
      fetch: (async () => new Response("", { status: 503 })) as never,
    });
    const router = createRouter({
      routeTree: makeRouteTree(Root),
      history: createMemoryHistory({ initialEntries: ["/explorer"] }),
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <RouterProvider router={router} />
        </ApiContext.Provider>
      </QueryClientProvider>,
    );
    // The first screen's code loads on demand here, longer than the usual second on a busy machine.
    const graph = await screen.findByRole("radio", { name: "Graph" }, { timeout: 15_000 });
    expect(graph.getAttribute("aria-checked")).toBe("true");
    await user.click(screen.getByRole("radio", { name: "Stats" }));
    expect(router.state.location.pathname).toBe("/stats");
    expect(screen.getByRole("radio", { name: "Stats" }).getAttribute("aria-checked")).toBe("true");
    await user.click(screen.getByRole("radio", { name: "Tests" }));
    expect(router.state.location.pathname).toBe("/tests");
    // Graph opens beside the code of each use (Split).
    await user.click(screen.getByRole("radio", { name: "Graph" }));
    expect([router.state.location.pathname, router.state.location.search]).toEqual(["/explorer", { view: "split" }]);
    await user.click(screen.getByRole("radio", { name: "Tests" }));
    const follow = screen.getByRole("button", { name: "Follow cursor" });
    expect(follow.getAttribute("aria-pressed")).toBe("true");
    await user.click(follow);
    expect(follow.getAttribute("aria-pressed")).toBe("false");
    expect(seen.at(-1)).toBe(false);
  }, 20_000);
});
