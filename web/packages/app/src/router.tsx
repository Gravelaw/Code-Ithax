import { createRootRoute, createRoute, createRouter, type RouterHistory, redirect } from "@tanstack/react-router";
import { ExplorerScreen } from "./screens/Explorer.tsx";
import { IndexStatusScreen } from "./screens/IndexStatus.tsx";
import { Shell } from "./shell/Shell.tsx";

const root = createRootRoute({ component: Shell });
const home = createRoute({
  getParentRoute: () => root,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/explorer" });
  },
});
const explorer = createRoute({ getParentRoute: () => root, path: "/explorer", component: ExplorerScreen });
const indexStatus = createRoute({ getParentRoute: () => root, path: "/index-status", component: IndexStatusScreen });

export const routeTree = root.addChildren([home, explorer, indexStatus]);

export function makeRouter(history?: RouterHistory) {
  return createRouter({ routeTree, ...(history ? { history } : {}) });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
