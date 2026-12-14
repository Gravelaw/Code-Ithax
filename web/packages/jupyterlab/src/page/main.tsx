import "@codeithax/ui-core/fonts.css";
import "@codeithax/ui-core/tokens.css";
import "@codeithax/ui-core/base.css";
import "@codeithax/ui-core/panel/panel.css";
import { createApiClient } from "@codeithax/api-client";
import { ApiContext } from "@codeithax/ui-core/api.tsx";
import { onHostMessage } from "@codeithax/ui-core/panel/follow.ts";
import { PanelRoot } from "@codeithax/ui-core/panel/PanelRoot.tsx";
import { makeRouteTree } from "@codeithax/ui-core/routes.tsx";
import { applyTheme } from "@codeithax/ui-core/theme.ts";
import { useChosenWorkspace } from "@codeithax/ui-core/workspace.ts";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory, createRouter, RouterProvider } from "@tanstack/react-router";
import { StrictMode, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { apiBase, jupyterFetch, openWorkspace, themeFor } from "./client.ts";

// The page the Jupyter server extension serves at /codeithax/panel (NB-04, NB-05): ui-core's screens,
// shown in a JupyterLab panel's frame or on their own in a tab. Its data-base is Jupyter's base URL.
const mount = document.getElementById("root");
const base = mount?.dataset.base ?? "/";
const send = jupyterFetch(() => document.cookie);
const api = createApiClient({ baseUrl: apiBase(location.origin, base), fetch: send });
const asked = new URLSearchParams(location.search).get("to");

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
  return <PanelRoot following={on} onFollow={setFollowing} />;
}

const router = createRouter({
  routeTree: makeRouteTree(Root),
  history: createMemoryHistory({ initialEntries: [asked?.startsWith("/") ? asked : "/explorer?view=split"] }),
});

// JupyterLab (the frame's parent, same origin) moves the panel: a command opens a screen, the active
// cell is followed. Messages from anything else are ignored.
window.addEventListener("message", (e: MessageEvent) => {
  if (e.origin !== location.origin || e.source !== window.parent) return;
  onHostMessage(e.data, {
    location: () => ({
      pathname: router.state.location.pathname,
      search: router.state.location.search as Record<string, unknown>,
    }),
    following: () => following,
    choose: (ws) => useChosenWorkspace.getState().choose(ws),
    push: (to) => router.history.push(to),
  });
});

// JupyterLab's theme picks Paper or Ink, and follows when the person switches themes.
const host = window.parent === window ? undefined : window.parent.document.body;
const theme = () => applyTheme(themeFor(host?.dataset.jpThemeLight));
theme();
if (host) new MutationObserver(theme).observe(host, { attributes: true, attributeFilter: ["data-jp-theme-light"] });

if (mount) {
  // Jupyter's root folder is the workspace: opened (and the server started) before the screens ask.
  void openWorkspace(base, send).then((opened) => {
    if (typeof opened === "string") useChosenWorkspace.getState().choose(opened);
    else mount.dataset.problem = opened.detail;
    createRoot(mount).render(
      <StrictMode>
        {typeof opened === "string" ? (
          <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
            <ApiContext.Provider value={api}>
              <RouterProvider router={router} />
            </ApiContext.Provider>
          </QueryClientProvider>
        ) : (
          <p className="cx-empty">{opened.detail}</p>
        )}
      </StrictMode>,
    );
  });
}
