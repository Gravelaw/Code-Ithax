import "@codeithax/ui-core/fonts.css";
import "@codeithax/ui-core/tokens.css";
import "@codeithax/ui-core/base.css";
import "@codeithax/ui-core/panel/panel.css";
import "@codeithax/ui-core/views/styles.ts";
import { createApiClient } from "@codeithax/api-client";
import { ApiContext, EventsContext } from "@codeithax/ui-core/api.tsx";
import { useLiveEvents } from "@codeithax/ui-core/live.ts";
import { onHostMessage } from "@codeithax/ui-core/panel/follow.ts";
import { PanelRoot } from "@codeithax/ui-core/panel/PanelRoot.tsx";
import { FALLBACKS, makeRouteTree } from "@codeithax/ui-core/routes.tsx";
import { applyTheme } from "@codeithax/ui-core/theme.ts";
import { useChosenWorkspace, useWorkspace } from "@codeithax/ui-core/workspace.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRouter, RouterProvider } from "@tanstack/react-router";
import { StrictMode, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { Bridge, PANEL_BASE } from "./bridge.ts";
import { themeFor } from "./theme.ts";

declare function acquireVsCodeApi(): { postMessage(message: unknown): void };

const vscode = acquireVsCodeApi();
const bridge = new Bridge((m) => vscode.postMessage(m));
const api = createApiClient({ baseUrl: PANEL_BASE, fetch: bridge.fetch });
const mount = document.getElementById("root");
const start = mount?.dataset;
if (start?.ws) useChosenWorkspace.getState().choose(start.ws);

// Following the cursor is on until the person turns it off; the switch lives outside React so the
// message listener reads the current value.
let following = true;
const listeners = new Set<() => void>();
const setFollowing = (on: boolean) => {
  following = on;
  for (const l of listeners) l();
};
function Root() {
  const on = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => following,
  );
  // Live results, job ends and index passes reach the panel's views as they do the browser app's.
  useLiveEvents(api, useWorkspace().workspace?.id, true, bridge.connect);
  return <PanelRoot following={on} onFollow={setFollowing} />;
}

const router = createRouter({
  routeTree: makeRouteTree(Root),
  ...FALLBACKS,
  history: createMemoryHistory({ initialEntries: [start?.to || "/explorer"] }),
});

window.addEventListener("message", (e: MessageEvent) => {
  onHostMessage(e.data, {
    bridge,
    location: () => ({
      pathname: router.state.location.pathname,
      search: router.state.location.search as Record<string, unknown>,
    }),
    following: () => following,
    choose: (ws) => useChosenWorkspace.getState().choose(ws),
    push: (to) => router.history.push(to),
  });
});

// VS Code's theme picks Paper or Ink, and follows when the person switches themes.
const theme = () => applyTheme(themeFor(document.body.className));
theme();
new MutationObserver(theme).observe(document.body, { attributes: true, attributeFilter: ["class"] });

if (mount) {
  createRoot(mount).render(
    <StrictMode>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ApiContext.Provider value={api}>
          <EventsContext.Provider value={bridge.connect}>
            <RouterProvider router={router} />
          </EventsContext.Provider>
        </ApiContext.Provider>
      </QueryClientProvider>
    </StrictMode>,
  );
  vscode.postMessage({ kind: "ready" });
}
